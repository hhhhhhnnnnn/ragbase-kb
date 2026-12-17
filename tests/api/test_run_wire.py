"""run-ledger Task 4 测试：wire 翻译 step 直通、ledger_wrap 台账生命周期、三通道接线。

- 状态迁移唯一写者 = chat._gen（账本裁定）；ledger_wrap 只做 seq 分配 + registry 缓冲
  + 终态 events_json 持久化 + registry 出栈（run_paused 保持登记可 reattach）
- v1 pause→resume 复用同一 run 行（Review Focus #4）；取消 = cancelled（Review Focus #3）
"""
import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from types import SimpleNamespace

from app.aiui import aiui_router
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import Conversation, Run, User
from app.main import create_app
from app.security import Principal, get_current_user, hash_password
from tests.fakes import FakeChat, FakeEmbedder, make_store

RID = "b" * 32


def _agen(frames):
    async def gen():
        for f in frames:
            yield f
    return gen()


def _fake_response(frames):
    return SimpleNamespace(body_iterator=_agen(frames))


# ── 1) translate_events step 直通（纯翻译，_chat_response 替身）─────────────

@pytest.fixture()
def run_client(bridge_client, monkeypatch):
    from app.aiui import gateway

    holder: dict = {"frames": []}

    def fake_chat_response(**kwargs):
        return _fake_response(holder["frames"])

    monkeypatch.setattr(gateway, "_chat_response", fake_chat_response)
    monkeypatch.setattr(gateway, "_deps", lambda session, user=None: {"user": user})
    holder["client"] = bridge_client
    return holder


@pytest.fixture()
def bridge_client(session):
    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="aiui", is_admin=True)
    with TestClient(app) as c:
        yield c


def _post_run(holder, message="你好", session_id="uuid-run-1", agent=None):
    client = holder["client"] if isinstance(holder, dict) else holder
    r = client.post("/run", json={"message": message, "session_id": session_id, "agent": agent})
    assert r.status_code == 200
    return [json.loads(line[len("data:"):].strip()) for line in r.text.splitlines()
            if line.startswith("data:")]


def test_step_frames_pass_through(run_client):
    run_client["frames"] = [
        {"event": "step_start", "data": json.dumps(
            {"step_id": "n1", "name": "retrieve", "label": "检索知识库",
             "kind": "tool", "parent_id": "g1", "start": 100})},
        {"event": "step_end", "data": json.dumps(
            {"step_id": "n1", "end": 150, "status": "done"})},
        {"event": "done", "data": json.dumps({"message_id": 1})},
    ]
    ev = _post_run(run_client)
    assert [e["type"] for e in ev] == ["run_started", "step_start", "step_end", "run_completed"]
    assert ev[1]["step_id"] == "n1" and ev[1]["kind"] == "tool"
    assert ev[1]["label"] == "检索知识库" and ev[1]["parent_id"] == "g1" and ev[1]["start"] == 100
    assert ev[2]["step_id"] == "n1" and ev[2]["status"] == "done" and ev[2]["end"] == 150


# ── 2) /run 集成：真实 chat（_deps 注入）→ seq + registry 生命周期 ──────────

@pytest.fixture()
def wire_client(session, settings, monkeypatch):
    from app.aiui import gateway

    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    monkeypatch.setattr(gateway, "_deps", lambda s, user=None: {
        "user": user, "session": s,
        "embedder": FakeEmbedder(), "store_factory": make_store(settings),
        "llm": FakeChat(tool_script=[{"name": "web_search", "arguments": {"query": "x"}}],
                        tokens=["答案"])})
    with TestClient(app) as c:
        yield c


def test_seq_on_wire_and_registry_lifecycle(wire_client, session):
    from app.services.run_registry import run_registry

    ev = _post_run(wire_client, message="查一下", session_id="wire-1", agent="通用智能体")
    types = [e["type"] for e in ev]
    # with_steps=True：agent 节点出 step 帧（tools 节点不发）——节点先闭合，
    # 工具执行在 tools 节点链下（实测顺序，见账本 Task 4 Ruling）
    assert types == ["run_started", "step_start", "step_end", "tool_call_started",
                     "tool_call_completed", "step_start", "token", "step_end",
                     "run_completed"]
    run_id = ev[0]["run_id"]
    seqs = [e["seq"] for e in ev if "seq" in e]
    assert seqs == [1, 2, 3, 4, 5, 6, 7, 8]
    # registry 已出栈；run 行终态 + events_json 只留非 token 事件
    assert run_registry.is_alive(run_id) is False
    row = session.query(Run).one()
    assert row.status == "completed" and row.end_time is not None
    assert row.session_id == "wire-1" and row.agent_name == "通用智能体"
    assert row.mode == "agent" and row.tool_calls == 1
    evs = json.loads(row.events_json)
    assert [e["type"] for e in evs] == ["step_start", "step_end", "tool_call_started",
                                        "tool_call_completed", "step_start", "step_end",
                                        "run_completed"]
    assert all("token" not in e for e in evs)


# ── 3) ledger_wrap 单元：非 token 事件持久化 + token 合并 seq ──────────────

def test_ledger_wrap_persists_non_token_events(session):
    from app.aiui.gateway import ledger_wrap
    from app.services.run_registry import run_registry
    from app.services import run_ledger

    run_ledger.ensure_run(RID, 1, "s", 0, None, "agent", session=session)

    async def events():
        yield {"type": "token", "token": "a"}
        yield {"type": "references", "references": [{"name": "x"}]}
        yield {"type": "token", "token": "b"}
        yield {"type": "run_completed", "run_id": RID, "content": "ab"}

    async def run():
        return [ev async for ev in ledger_wrap(events(), run_id=RID, session_id="s",
                                               session=session)]

    out = asyncio.run(run())
    assert [e["seq"] for e in out] == [1, 2, 3, 4]  # token 合并（a+b）占 seq1
    assert run_registry.is_alive(RID) is False
    evs = json.loads(session.query(Run).one().events_json)
    assert [e["type"] for e in evs] == ["references", "run_completed"]


# ── 4) v1 审批暂停/resume：waiting → 同行 completed（Review Focus #4）───────

@pytest.fixture()
def approval_client(session, settings, monkeypatch):
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    app = create_app()
    from app.api.deps import get_embedder, get_llm, get_store_factory

    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="api-token", is_admin=True)
    # 固定单实例（不能 lambda 内新建——resume 跨请求共享 tool_script 消费进度，
    # 每请求新建会重置脚本导致 resume 二次暂停；照 test_resume_flow.py:101 模式）
    llm = FakeChat(tokens=["最终", "回答"],
                   tool_script=[{"name": "web_search", "arguments": {"query": "x"}}])
    app.dependency_overrides[get_llm] = lambda: llm
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    app.dependency_overrides[get_store_factory] = lambda: make_store(settings)
    with TestClient(app) as c:
        yield c


def _parse_lines(resp):
    events = []
    for line in resp.iter_lines():
        if line.startswith("event:"):
            events.append([line.split(":", 1)[1].strip(), None])
        elif line.startswith("data:") and events:
            events[-1][1] = json.loads(line.split(":", 1)[1].strip())
    return [(n, d) for n, d in events]


def test_pause_marks_waiting(approval_client, session):
    u = User(username="hal", password_hash=hash_password("pw-hal"), is_admin=True)
    session.add(u)
    conv = Conversation(title="c", user_id=u.id)
    session.add(conv)
    session.commit()
    r = approval_client.post("/api/v1/auth/login", json={"username": "hal", "password": "pw-hal"})
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    with approval_client.stream("POST", "/api/v1/chat", headers=headers,
                                json={"conversation_id": conv.id, "query": "查",
                                      "mode": "agent"}) as resp:
        events = _parse_lines(resp)
    assert [n for n, _ in events] == ["approval_required", "done"]
    row = session.query(Run).one()
    assert row.status == "waiting" and row.end_time is None


def test_resume_reuses_same_run_row(approval_client, session):
    u = User(username="hal2", password_hash=hash_password("pw-hal2"), is_admin=True)
    session.add(u)
    conv = Conversation(title="c2", user_id=u.id)
    session.add(conv)
    session.commit()
    r = approval_client.post("/api/v1/auth/login", json={"username": "hal2", "password": "pw-hal2"})
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    with approval_client.stream("POST", "/api/v1/chat", headers=headers,
                                json={"conversation_id": conv.id, "query": "查",
                                      "mode": "agent"}) as resp:
        ev1 = _parse_lines(resp)
    assert [n for n, _ in ev1] == ["approval_required", "done"]
    with approval_client.stream("POST", "/api/v1/chat/resume", headers=headers,
                                json={"conversation_id": conv.id, "decision": "approve"}) as resp:
        events = _parse_lines(resp)
    assert [n for n, _ in events] == ["tool_call", "tool_result", "delta", "delta", "done"]
    rows = session.query(Run).all()
    assert len(rows) == 1  # resume 复用同 run 行，绝不出第二行
    assert rows[0].status == "completed" and rows[0].end_time is not None
    rows = session.query(Run).all()
    assert len(rows) == 1  # resume 复用同 run 行，绝不出第二行
    assert rows[0].status == "completed" and rows[0].end_time is not None


# ── 5) 取消：aclose 生成器 → cancelled（Review Focus #3）───────────────────

def test_cancel_marks_run_cancelled(session, settings):
    from app.api.chat import chat as chat_fn
    from app.api.schemas import ChatIn

    conv = Conversation(title="c3", user_id=0)
    session.add(conv)
    session.commit()
    resp = chat_fn(body=ChatIn(conversation_id=conv.id, query="q", mode="rag"),
                   user=Principal(id=0, username="api-token", is_admin=True),
                   session=session, embedder=FakeEmbedder(),
                   store_factory=make_store(settings),
                   llm=FakeChat(tokens=["a", "b"]))

    async def consume_then_close():
        it = resp.body_iterator
        await it.__anext__()  # no_hit
        await it.__anext__()  # delta
        await it.aclose()     # 模拟 sse-starlette 断连关闭 → GeneratorExit → finally

    asyncio.run(consume_then_close())
    row = session.query(Run).one()
    assert row.status == "cancelled" and row.end_time is not None


# ── 6) resume fanout：run_id 贯穿 + wrapper 接线 ───────────────────────────

def test_fanout_passes_run_id_and_persists(session, monkeypatch):
    import app.aiui.gateway as gateway
    import app.aiui.ui_routes as ur
    import app.api.chat as chat_mod
    from app.aiui.ws import manager
    from app.services import run_ledger
    from app.services.run_registry import run_registry

    run_ledger.ensure_run(RID, 1, "sess-9", 0, None, "agent", session=session)
    run_registry.register(RID, "sess-9")

    captured: dict = {}

    async def fake_chat_resume(**kwargs):
        captured.update(kwargs)
        return _fake_response([
            {"event": "delta", "data": json.dumps({"text": "续跑"}, ensure_ascii=False)},
            {"event": "done", "data": json.dumps({"message_id": 5})},
        ])

    monkeypatch.setattr(chat_mod, "chat_resume", fake_chat_resume)
    monkeypatch.setattr(gateway, "_deps", lambda s, user=None: {"user": user, "session": s})

    sent: list = []

    async def fake_send(sid, ev):
        sent.append(ev)
        return True

    monkeypatch.setattr(manager, "send_to_session", fake_send)
    engine = session.get_bind()
    monkeypatch.setattr(ur, "_new_session", lambda: Session(engine))

    pending = {"run_id": RID, "conversation_id": 1, "session_id": "sess-9",
               "client_turn_id": "t1", "user_id": 0}
    asyncio.run(ur._ws_resume_fanout(pending, "approve"))

    assert captured["run_id"] == RID
    assert [e["type"] for e in sent] == ["token", "run_completed"]
    assert sent[0]["seq"] == 1 and sent[1]["seq"] == 2
    assert run_registry.is_alive(RID) is False
    evs = json.loads(session.query(Run).one().events_json)
    assert [e["type"] for e in evs] == ["run_completed"]


def test_events_json_trim_keeps_valid_json(session):
    """超 64KB 时按事件裁剪（丢最旧），落库必须是可解析 JSON——字符串截断会让整条时间线丢失（评审 Important 2）。"""
    import app.aiui.gateway as gateway
    from app.services import run_ledger
    from app.services.run_registry import run_registry

    run_ledger.ensure_run(RID, 1, "s", 0, None, "agent", session=session)
    run_registry.register(RID, "s")
    big = {"type": "tool_call_started", "name": "t", "tool_call_id": "id", "args": {"blob": "x" * 500}}
    for _ in range(200):
        run_registry.append(RID, dict(big))  # ~200×600B ≈ 120KB > 64KB
    gateway._persist_events_snapshot(RID, session)
    raw = session.query(Run).one().events_json
    assert len(raw) <= 65_536
    evs = json.loads(raw)  # 可解析（截半 JSON 会在此抛错）
    assert evs and evs[0]["type"] == "tool_call_started"
    assert evs[-1]["seq"] > evs[0]["seq"]  # 丢的是最旧事件
    run_registry.pop(RID)


def test_fanout_send_error_pops_registry_deterministically(session, monkeypatch):
    """发送路径**流中段**异常时 registry 必须立即出栈（aclosing 关闭），不依赖 GC（评审 Important 3）。

    关键：异常发生在终态帧之前——wrapper 悬挂在 yield 上，未达任何出栈分支；
    无 aclosing 时只能等 GC finalize，测试内不可靠。"""
    import app.aiui.gateway as gateway
    import app.aiui.ui_routes as ur
    import app.api.chat as chat_mod
    from app.aiui.ws import manager
    from app.services import run_ledger
    from app.services.run_registry import run_registry

    run_ledger.ensure_run(RID, 1, "sess-9", 0, None, "agent", session=session)
    run_registry.register(RID, "sess-9")

    async def fake_chat_resume(**kwargs):
        return _fake_response([
            {"event": "delta", "data": json.dumps({"text": "续跑"}, ensure_ascii=False)},
            {"event": "done", "data": json.dumps({"message_id": 5})},
        ])

    monkeypatch.setattr(chat_mod, "chat_resume", fake_chat_resume)
    monkeypatch.setattr(gateway, "_deps", lambda s, user=None: {"user": user, "session": s})

    async def exploding_send(sid, ev):
        raise RuntimeError("socket gone mid-stream")

    monkeypatch.setattr(manager, "send_to_session", exploding_send)
    engine = session.get_bind()
    monkeypatch.setattr(ur, "_new_session", lambda: Session(engine))
    # 持有生成器强引用阻止 CPython 引用计数 GC——否则 GC finalize 会掩盖缺 aclosing 的缺口
    held: dict = {}
    real_wrap = gateway.ledger_wrap

    def holding_wrap(*a, **kw):
        gen = real_wrap(*a, **kw)
        held["gen"] = gen
        return gen

    monkeypatch.setattr(gateway, "ledger_wrap", holding_wrap)
    pending = {"run_id": RID, "conversation_id": 1, "session_id": "sess-9",
               "client_turn_id": "t1", "user_id": 0}
    asyncio.run(ur._ws_resume_fanout(pending, "approve"))
    assert held["gen"] is not None  # 引用仍被测试持有
    assert run_registry.is_alive(RID) is False  # aclosing 立即出栈，不赌 GC
