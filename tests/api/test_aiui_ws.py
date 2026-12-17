"""AIUI WebSocket 通道契约测试（P1 Task 1：握手鉴权 + subscribe/ping + 会话扇出）。"""
import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.aiui.ui_routes import aiui_router
from app.aiui.ws import Manager, ws_router
from app.core.config import get_settings
from app.db.base import get_session


def _app(session=None, auth: bool = True):
    """独立 app：auth=True 时挂全局守卫（token 生效）；False = 仅路由（直连豁免路径）。"""
    from app.security import Principal, get_current_user

    app = FastAPI()
    if auth:
        app.add_api_route("/_whoami", lambda user: {"u": user.id},
                          methods=["GET"], dependencies=[])
    app.include_router(aiui_router)
    app.include_router(ws_router)
    if session is not None:
        app.dependency_overrides[get_session] = lambda: session
    if not auth:
        app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="aiui", is_admin=True)
    return app


@pytest.fixture()
def ws_env(session, monkeypatch):
    """token 已配置的隔离环境（握手鉴权路径）。"""
    s = get_settings()
    monkeypatch.setattr(s, "api_token", "ws-token", raising=False)
    client = TestClient(_app(session, auth=True))
    yield client
    client.close()


def _sign_ticket(ws_env):
    r = ws_env.post("/api/auth/ws-ticket",
                    headers={"Authorization": "Bearer ws-token"})
    assert r.status_code == 200
    return r.json()["ticket"]


def test_ticket_requires_auth(ws_env, session, monkeypatch):
    """签发必须过全局守卫：无 token → 401。"""
    plain = TestClient(_app(session, auth=False))
    plain.close()
    # auth=True 的 app 不带头 → get_current_user 401
    r = ws_env.post("/api/auth/ws-ticket")
    assert r.status_code == 401


# ── token 攒帧节流（WinError 10055 防线）──────────────────────
def test_send_stream_coalesced_batches_tokens_and_keeps_order():
    """长回答逐 token 小帧高频写耗尽 Windows 发送缓冲（10055）→ 服务端合并：
    连续 token 攒到 max_chars 一帧发出，非 token 事件即时发送且顺序保持。"""
    from app.aiui.ws import send_stream_coalesced

    async def gen():
        for _ in range(1000):
            yield {"type": "token", "token": "a", "run_id": "r1"}
        yield {"type": "references", "references": [{"filename": "f"}], "run_id": "r1"}
        for _ in range(300):
            yield {"type": "token", "token": "b", "run_id": "r1"}
        yield {"type": "run_completed", "run_id": "r1", "content": ""}

    sent: list[dict] = []

    async def send(ev):
        sent.append(ev)

    n = asyncio.run(send_stream_coalesced("s1", gen(), send))

    tokens = [e for e in sent if e["type"] == "token"]
    assert n == len(sent)
    assert len(sent) < 20, f"1300 帧应被合并为少量帧，实际 {len(sent)}"
    assert "".join(t["token"] for t in tokens) == "a" * 1000 + "b" * 300, "拼接内容必须逐字相等"
    types = [e["type"] for e in sent]
    assert types.index("references") < types.index("run_completed"), "非 token 事件顺序保持"
    assert types[-1] == "run_completed", "收口帧最后发出"
    assert all(e.get("run_id") == "r1" for e in tokens), "合并帧携带 run_id"
    assert "session_id" not in (sent[0] or {}), "session_id 由发送方（扇出层）注入"


def test_ping_with_valid_ticket(ws_env):
    ticket = _sign_ticket(ws_env)
    with ws_env.websocket_connect(f"/api/chat/ws?ticket={ticket}") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_ticket_is_single_use(ws_env):
    ticket = _sign_ticket(ws_env)
    with ws_env.websocket_connect(f"/api/chat/ws?ticket={ticket}") as ws:
        ws.send_json({"type": "ping"})
        ws.receive_json()
    with pytest.raises(WebSocketDisconnect):
        with ws_env.websocket_connect(f"/api/chat/ws?ticket={ticket}"):
            ws_env.websocket_connect  # 重放同 ticket → 1008 拒绝


def test_token_fallback(ws_env):
    with ws_env.websocket_connect("/api/chat/ws?token=ws-token") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_wrong_token_rejected(ws_env):
    with pytest.raises(WebSocketDisconnect):
        with ws_env.websocket_connect("/api/chat/ws?token=nope"):
            pass


def test_empty_token_allows_plain_connect(session, monkeypatch):
    """api_token 空 = 鉴权关闭（本地开发语义）：裸连可用。"""
    s = get_settings()
    monkeypatch.setattr(s, "api_token", "", raising=False)
    client = TestClient(_app(session, auth=False))
    with client, client.websocket_connect("/api/chat/ws") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
    client.close()


def test_subscribe_ack(ws_env):
    ticket = _sign_ticket(ws_env)
    with ws_env.websocket_connect(f"/api/chat/ws?ticket={ticket}") as ws:
        ws.send_json({"type": "subscribe", "session_ids": ["s1", "s2"]})
        assert ws.receive_json() == {"type": "subscribed"}


def test_manager_fans_out_only_to_subscribers():
    """扇出单元语义：只送达订阅者；未订阅会话不投递。"""
    mgr = Manager()

    class FakeWS:
        def __init__(self):
            self.sent = []

        async def send_json(self, data):
            self.sent.append(data)

    a, b = FakeWS(), FakeWS()
    conn_a = mgr.register(a, None, {"s1"})
    conn_b = mgr.register(b, None, {"s2"})
    delivered = asyncio.run(mgr.send_to_session("s1", {"type": "token", "token": "x"}))
    assert delivered is True
    # 终审 C1：扇出事件注入 session_id（前端按其路由）
    assert a.sent == [{"type": "token", "token": "x", "session_id": "s1"}]
    assert b.sent == []
    assert asyncio.run(mgr.send_to_session("s9", {"type": "token"})) is False
    mgr.unregister(conn_a)
    mgr.unregister(conn_b)


# ── Task 2：翻译器抽取 + WS chat 全流 ───────────────────────────────────────


def _agen(frames):
    async def gen():
        for f in frames:
            yield f
    return gen()


@pytest.fixture()
def ws_run(ws_env, monkeypatch):
    """WS 客户端 + gateway 替身（翻译层纯单测，不触真实 LLM/依赖物化）。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g

    holder = {"frames": []}

    def fake_chat_response(**kwargs):
        return SimpleNamespace(body_iterator=_agen(holder["frames"]))

    monkeypatch.setattr(g, "_chat_response", fake_chat_response)
    monkeypatch.setattr(g, "_deps", lambda session, user=None: {"user": user})
    return {"client": ws_env, "holder": holder}


def _ws_chat(ws, session_id, content="hi", agent="通用智能体", client_turn_id=None, extra=None):
    payload = {"type": "chat", "content": content, "session_id": session_id,
               "agent_name": agent, "attachment_ids": None}
    if client_turn_id:
        payload["client_turn_id"] = client_turn_id
    if extra:
        payload.update(extra)
    ws.send_json({"type": "subscribe", "session_ids": [session_id]})
    assert ws.receive_json()["type"] == "subscribed"
    ws.send_json(payload)


@pytest.fixture()
def ws_bridge(session, monkeypatch):
    """auth 覆盖（admin）+ gateway/resume 替身——审批闭环测试环境。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g
    import app.aiui.ui_routes as ur

    holder = {"frames": []}
    orig = {"resume": ur._resume_response, "deps": g._deps}

    def fake_chat_response(**kwargs):
        return SimpleNamespace(body_iterator=_agen(holder["frames"]))

    async def fake_resume_response(pending, decision, session=None):
        return SimpleNamespace(body_iterator=_agen(holder["frames"]))

    monkeypatch.setattr(g, "_chat_response", fake_chat_response)
    monkeypatch.setattr(g, "_deps", lambda session, user=None: {"user": user})
    monkeypatch.setattr(ur, "_resume_response", fake_resume_response)
    monkeypatch.setattr(ur, "_new_session", lambda: session)
    app = _app(session, auth=False)
    client = TestClient(app)
    yield {"client": client, "holder": holder, "orig": orig}
    client.close()


def _collect_until(ws, terminal="run_completed", limit=50):
    events = []
    for _ in range(limit):
        ev = ws.receive_json()
        events.append(ev)
        if ev.get("type") in (terminal, "run_error", "run_cancelled"):
            break
    return events


def test_ws_chat_full_flow(ws_run):
    ws_run["holder"]["frames"] = [
        {"event": "delta", "data": json.dumps({"text": "你好"}, ensure_ascii=False)},
        {"event": "delta", "data": json.dumps({"text": "！"}, ensure_ascii=False)},
        {"event": "done", "data": json.dumps({"message_id": 7})},
    ]
    with ws_run["client"].websocket_connect("/api/chat/ws?token=ws-token") as ws:
        _ws_chat(ws, "ws-s1", content="hi", client_turn_id="t-42")
        events = _collect_until(ws)
    types = [e["type"] for e in events]
    assert types == ["run_started", "token", "token", "run_completed"]
    assert events[0]["run_id"] and events[0]["client_turn_id"] == "t-42"  # 回显
    assert all(e.get("run_id") for e in events)
    assert events[-1]["content"] == "你好！"


def test_ws_unbound_rag_fusion_not_error(ws_run, monkeypatch):
    """终审 I8：WS 未绑库 rag 不再 run_error（P2 全库融合）——曾因 ws.py 残留
    P1 守卫在真实 UI 上回归过，此测试钉住双通道一致语义。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g

    captured: dict = {}

    def spy(**kwargs):
        captured["mode"] = kwargs["body"].mode
        captured["query"] = kwargs["body"].query
        return SimpleNamespace(body_iterator=_agen(ws_run["holder"]["frames"]))

    monkeypatch.setattr(g, "_chat_response", spy)
    ws_run["holder"]["frames"] = [
        {"event": "delta", "data": json.dumps({"text": "融合"}, ensure_ascii=False)},
        {"event": "done", "data": json.dumps({"message_id": 1})},
    ]
    with ws_run["client"].websocket_connect("/api/chat/ws?token=ws-token") as ws:
        _ws_chat(ws, "ws-fusion", content="毕业设计流程要求", agent="知识库问答")
        events = _collect_until(ws)
    types = [e["type"] for e in events]
    assert types == ["run_started", "token", "run_completed"], \
        f"未绑库 rag 不得 run_error（帧序列 {types}）"
    assert captured["mode"] == "rag", "未绑库 rag 以 mode=rag 进入 gateway（全库融合语义）"
    assert captured["query"] == "毕业设计流程要求"


def test_ws_translation_equivalent_to_core(ws_run):
    """同一 FAKE_V1 下，WS 事件序列 == translate_events 核心序列（双通道等价）。"""
    import asyncio

    from types import SimpleNamespace

    import app.aiui.gateway as g

    frames = [
        {"event": "refs", "data": json.dumps({"refs": [
            {"chunk_id": 1, "file_id": 2, "filename": "g.md", "title": "t", "score": 0.9}]})},
        {"event": "delta", "data": json.dumps({"text": "答"}, ensure_ascii=False)},
        {"event": "error", "data": json.dumps({"detail": "boom"})},
        {"event": "done", "data": json.dumps({"message_id": 1})},
    ]
    ws_run["holder"]["frames"] = frames

    # 核心单元：translate_events 直接消费
    async def collect():
        resp = SimpleNamespace(body_iterator=_agen(frames))
        return [e async for e in g.translate_events(resp, "r-unit")]

    core = asyncio.run(collect())

    with ws_run["client"].websocket_connect("/api/chat/ws?token=ws-token") as ws:
        _ws_chat(ws, "ws-eq")
        events = _collect_until(ws, terminal="run_error")
    assert [e["type"] for e in core] == ["references", "token", "run_error"]
    assert [e["type"] for e in events] == ["run_started"] + [e["type"] for e in core]


def test_ws_connection_reusable(ws_run):
    ws_run["holder"]["frames"] = [{"event": "done", "data": json.dumps({"message_id": 1})}]
    with ws_run["client"].websocket_connect("/api/chat/ws?token=ws-token") as ws:
        for i in range(2):
            _ws_chat(ws, f"ws-reuse-{i}")
            events = _collect_until(ws)
            assert events[-1]["type"] == "run_completed"  # 连接可连续多轮


# ── Task 3：审批闭环（run_paused + REST /api/approvals → chat_resume）────────

APPROVAL_FRAMES = [
    {"event": "approval_required", "data": json.dumps({"calls": [
        {"name": "web_search", "args": {"query": "x"}},
        {"name": "calculator", "args": {"expr": "1+1"}},
    ]})},
]


def test_ws_approval_roundtrip(ws_bridge, monkeypatch):
    """① run_paused 六字段可见 → ② REST approve → 续跑帧扇出 → 连接仍可用。"""
    from types import SimpleNamespace

    client, holder = ws_bridge["client"], ws_bridge["holder"]
    holder["frames"] = list(APPROVAL_FRAMES)
    with client.websocket_connect("/api/chat/ws") as ws:
        _ws_chat(ws, "ws-ap")
        events = _collect_until(ws, terminal="run_paused")
        types = [e["type"] for e in events]
        assert types == ["run_started", "run_paused"]
        paused = events[-1]
        assert paused["pause_type"] == "approval_required"
        extra = paused["extra_data"]
        assert extra["type"] == "approval_required"
        assert extra["tool_name"] == "web_search" and extra["arguments"] == {"query": "x"}
        assert extra["id"]  # 服务端签发的 approval_id（REST 决策回传键）
        assert "calculator" in extra["description"]  # 多项时描述注明
        holder["frames"] = [
            {"event": "tool_call", "data": json.dumps({"name": "web_search", "args": {"query": "x"}})},
            {"event": "tool_result", "data": json.dumps({"name": "web_search", "result": "ok"})},
            {"event": "delta", "data": json.dumps({"text": "答"}, ensure_ascii=False)},
            {"event": "done", "data": json.dumps({"message_id": 9})},
        ]
        r = client.post(f"/api/approvals/{extra['id']}/approve", json={"reason": ""})
        assert r.status_code == 200 and r.json() == {"ok": True}
        # 续跑帧按原 run_id 扇出（前端 turn 未关，run_id 绑定即可，无需合成 run_started）
        events2 = _collect_until(ws)
        assert [e["type"] for e in events2] == [
            "tool_call_started", "tool_call_completed", "token", "run_completed"]
        assert events2[0]["run_id"] == paused["run_id"]
        assert events2[-1]["content"] == "答"
        # 连接仍可用（流未关闭）
        holder["frames"] = [{"event": "done", "data": json.dumps({"message_id": 10})}]
        _ws_chat(ws, "ws-ap-2")
        assert _collect_until(ws)[-1]["type"] == "run_completed"


def test_ws_approval_deny(ws_bridge):
    client, holder = ws_bridge["client"], ws_bridge["holder"]
    holder["frames"] = list(APPROVAL_FRAMES)
    with client.websocket_connect("/api/chat/ws") as ws:
        _ws_chat(ws, "ws-deny")
        paused = _collect_until(ws, terminal="run_paused")[-1]
        approval_id = paused["extra_data"]["id"]
        holder["frames"] = [
            {"event": "delta", "data": json.dumps({"text": "用户拒绝了该工具调用"}, ensure_ascii=False)},
            {"event": "done", "data": json.dumps({"message_id": 11})},
        ]
        r = client.post(f"/api/approvals/{approval_id}/deny", json={"reason": "不要搜"})
        assert r.status_code == 200
        events = _collect_until(ws)
        assert events[-1]["type"] == "run_completed"
        assert "拒绝" in events[-1]["content"]


def test_ws_approval_unknown_id_404(ws_bridge):
    client = ws_bridge["client"]
    r = client.post("/api/approvals/not-exist/approve", json={"reason": ""})
    assert r.status_code == 404


def test_ws_approval_always_field_accepted(ws_bridge):
    """always（记住决定）字段被接受忽略——P1 不做工具级记忆。"""
    client, holder = ws_bridge["client"], ws_bridge["holder"]
    holder["frames"] = list(APPROVAL_FRAMES)
    with client.websocket_connect("/api/chat/ws") as ws:
        _ws_chat(ws, "ws-always")
        paused = _collect_until(ws, terminal="run_paused")[-1]
        approval_id = paused["extra_data"]["id"]
        holder["frames"] = [{"event": "done", "data": json.dumps({"message_id": 12})}]
        r = client.post(f"/api/approvals/{approval_id}/approve",
                        json={"reason": "", "always": True})
        assert r.status_code == 200


def test_ws_approval_real_resume_409(ws_bridge, monkeypatch):
    """真实 _resume_response（→ chat_resume）：决策端点桥接真实 resume 路径，
    其报错（隔离配置下依赖解析失败）以 run_error 扇出，不吞不挂。"""
    import app.aiui.ui_routes as ur

    client, holder = ws_bridge["client"], ws_bridge["holder"]
    monkeypatch.setattr(ur, "_resume_response", ws_bridge["orig"]["resume"])
    holder["frames"] = list(APPROVAL_FRAMES)
    with client.websocket_connect("/api/chat/ws") as ws:
        _ws_chat(ws, "ws-409")
        paused = _collect_until(ws, terminal="run_paused")[-1]
        approval_id = paused["extra_data"]["id"]
        r = client.post(f"/api/approvals/{approval_id}/approve", json={"reason": ""})
        assert r.status_code == 200  # 决策受理（resume 异步扇出）
        events = _collect_until(ws)
        assert events[-1]["type"] == "run_error"  # 真实 resume 报错不吞


# ── Task 4：真取消（chat_abort）────────────────────────────────────────────


def test_ws_abort_cancels_run(ws_bridge):
    """慢速流中 abort → chat_abort_result + run_cancelled + 内层流关闭。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g

    closed = {"v": False}

    class SlowIt:
        def __init__(self):
            self.n = 0

        def __aiter__(self):
            return self

        async def __anext__(self):
            self.n += 1
            if self.n == 1:
                return {"event": "delta", "data": json.dumps({"text": "a"}, ensure_ascii=False)}
            await asyncio.sleep(30)  # 挂在第二帧：等待被取消

        async def aclose(self):
            closed["v"] = True

    import app.aiui.gateway as gw

    gw._chat_response = lambda **kw: SimpleNamespace(body_iterator=SlowIt())
    client, holder = ws_bridge["client"], ws_bridge["holder"]
    with client.websocket_connect("/api/chat/ws") as ws:
        _ws_chat(ws, "ws-abort")
        run_id = None
        events = []
        for _ in range(5):
            ev = ws.receive_json()
            events.append(ev)
            if ev.get("type") == "run_started":
                run_id = ev["run_id"]
            if ev.get("type") == "token":
                break
        assert run_id and events[-1]["type"] == "token"
        ws.send_json({"type": "chat_abort", "run_id": run_id})
        result = ws.receive_json()
        assert result == {"type": "chat_abort_result", "status": "ok", "run_id": run_id}
        cancelled = ws.receive_json()
        assert cancelled["type"] == "run_cancelled" and cancelled["run_id"] == run_id
        assert closed["v"]  # 内层流被关闭（chat._gen finally 触发）


def test_ws_abort_unknown_run(ws_bridge):
    client = ws_bridge["client"]
    with client.websocket_connect("/api/chat/ws") as ws:
        ws.send_json({"type": "chat_abort", "run_id": "no-such-run"})
        assert ws.receive_json() == {"type": "chat_abort_result", "status": "not_found",
                                     "run_id": "no-such-run"}


# ── tool-permission-mode Task 5：WS chat 消息 tool_mode 透传 ──────────────


def test_ws_chat_tool_mode_passthrough(ws_env, monkeypatch):
    """WS chat 消息顶层 tool_mode → RunIn → _chat_response kwarg。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g

    captured = {}

    def fake_chat_response(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(body_iterator=_agen([]))

    monkeypatch.setattr(g, "_chat_response", fake_chat_response)
    monkeypatch.setattr(g, "_deps", lambda session, user=None: {"user": user})
    ticket = _sign_ticket(ws_env)
    with ws_env.websocket_connect(f"/api/chat/ws?ticket={ticket}") as ws:
        ws.send_json({"type": "subscribe", "session_ids": ["ws-tm"]})
        assert ws.receive_json()["type"] == "subscribed"
        ws.send_json({"type": "chat", "content": "hi", "session_id": "ws-tm",
                      "agent_name": "通用智能体", "attachment_ids": None,
                      "tool_mode": "view"})
        for _ in range(3):  # 消费少量帧即视为流程已跑（空帧流）
            try:
                if ws.receive_json(timeout=2)["type"] == "run_started":
                    break
            except Exception:
                break
    assert captured.get("tool_mode") == "view"
