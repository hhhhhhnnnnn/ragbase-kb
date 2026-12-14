# -*- coding: utf-8 -*-
"""P1 终审修复通道测试（review d9514fc8：C1-C5 + Important 收编）。"""
import asyncio
import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.aiui.ui_routes import aiui_router
from app.aiui.ws import ws_router
from app.core.config import get_settings
from app.db.base import get_session


def _agen(frames):
    async def gen():
        for f in frames:
            yield f
    return gen()


APPROVAL_FRAMES = [{"event": "approval_required", "data": json.dumps({"calls": [
    {"name": "web_search", "args": {"query": "x"}}]})}]


@pytest.fixture()
def fx(session, monkeypatch):
    """admin 连接 + gateway/resume 替身 + 可换身份。"""
    from types import SimpleNamespace

    from app.security import Principal, get_current_user

    import app.aiui.gateway as g
    import app.aiui.ui_routes as ur

    holder = {"frames": []}
    captured = {"resume": [], "chat_resume": []}

    async def fake_resume(pending, decision, session):
        captured["resume"].append(decision)
        return SimpleNamespace(body_iterator=_agen(holder["frames"]))

    orig_resume = ur._resume_response  # 真实实现（c2 恢复用）

    monkeypatch.setattr(g, "_chat_response",
                        lambda **kw: SimpleNamespace(body_iterator=_agen(holder["frames"])))
    monkeypatch.setattr(g, "_deps", lambda session, user=None: {"user": user})
    monkeypatch.setattr(ur, "_resume_response", fake_resume)
    monkeypatch.setattr(ur, "_new_session", lambda: session)

    app = FastAPI()
    app.include_router(aiui_router)
    app.include_router(ws_router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="aiui", is_admin=True)
    client = TestClient(app)
    yield {"client": client, "session": session, "holder": holder,
           "captured": captured, "orig_resume": orig_resume}
    client.close()


def _sub_chat(ws, sid, content="hi", agent="通用智能体", turn=None, ids=None):
    ws.send_json({"type": "subscribe", "session_ids": [sid]})
    assert ws.receive_json()["type"] == "subscribed"
    payload = {"type": "chat", "content": content, "session_id": sid,
               "agent_name": agent, "attachment_ids": ids}
    if turn:
        payload["client_turn_id"] = turn
    ws.send_json(payload)


def _collect(ws, limit=30, terminal=("run_completed", "run_error", "run_cancelled")):
    events = []
    for _ in range(limit):
        ev = ws.receive_json()
        events.append(ev)
        if ev.get("type") in terminal:
            break
    return events


def test_c1_events_carry_session_id(fx):
    """终审 C1：所有 WS 聊天事件必须含 session_id（前端 transports.ts:633 否则丢弃）。"""
    fx["holder"]["frames"] = [
        {"event": "delta", "data": json.dumps({"text": "你好"}, ensure_ascii=False)},
        {"event": "done", "data": json.dumps({"message_id": 1})},
    ]
    with fx["client"].websocket_connect("/api/chat/ws") as ws:
        _sub_chat(ws, "c1-sid")
        events = _collect(ws)
    assert [e["type"] for e in events] == ["run_started", "token", "run_completed"]
    for ev in events:
        assert ev.get("session_id") == "c1-sid", f"事件缺 session_id: {ev}"


def test_c1_run_started_fanout_to_all_subscribers(fx):
    """终审 I1：run_started 经会话扇出——同会话第二订阅者同样可见。"""
    fx["holder"]["frames"] = [{"event": "done", "data": json.dumps({"message_id": 1})}]
    with fx["client"].websocket_connect("/api/chat/ws") as ws_a, \
            fx["client"].websocket_connect("/api/chat/ws") as ws_b:
        for ws in (ws_a, ws_b):
            ws.send_json({"type": "subscribe", "session_ids": ["c1-multi"]})
            ws.receive_json()
        ws_a.send_json({"type": "chat", "content": "hi", "session_id": "c1-multi",
                        "agent_name": None, "attachment_ids": None})
        ev_b = ws_b.receive_json()
        assert ev_b["type"] == "run_started" and ev_b.get("session_id") == "c1-multi"


def test_c2_deny_maps_to_reject(fx, monkeypatch):
    """终审 C2：前端 deny → 真实 _resume_response 映射 → chat_resume 收到 reject。"""
    import app.api.chat as chat_mod
    import app.aiui.ui_routes as ur

    client, holder, captured = fx["client"], fx["holder"], fx["captured"]
    monkeypatch.setattr(ur, "_resume_response", fx["orig_resume"])  # 恢复真实映射

    async def spy_resume(body, **kw):
        captured["chat_resume"].append(body.decision)
        return SimpleNamespace(body_iterator=_agen(holder["frames"]))

    monkeypatch.setattr(chat_mod, "chat_resume", spy_resume)
    holder["frames"] = list(APPROVAL_FRAMES)
    with client.websocket_connect("/api/chat/ws") as ws:
        _sub_chat(ws, "c2-sid")
        paused = None
        for _ in range(10):
            ev = ws.receive_json()
            if ev.get("type") == "run_paused":
                paused = ev
                break
        aid = paused["extra_data"]["id"]
        holder["frames"] = [{"event": "delta", "data": json.dumps({"text": "拒答"}, ensure_ascii=False)},
                            {"event": "done", "data": json.dumps({"message_id": 2})}]
        r = client.post(f"/api/approvals/{aid}/deny", json={"reason": ""})
        assert r.status_code == 200
        assert captured["chat_resume"] == ["reject"]  # 真实映射断言


def test_i6_second_pause_echoes_client_turn_id(fx):
    """终审 I6：二次审批 run_paused 回显 client_turn_id。"""
    client, holder = fx["client"], fx["holder"]
    holder["frames"] = list(APPROVAL_FRAMES)
    with client.websocket_connect("/api/chat/ws") as ws:
        _sub_chat(ws, "i6-sid", turn="t-i6")
        paused = None
        for _ in range(10):
            ev = ws.receive_json()
            if ev.get("type") == "run_paused":
                paused = ev
                break
        assert paused.get("client_turn_id") == "t-i6"
        holder["frames"] = [
            {"event": "approval_required", "data": json.dumps({"calls": [
                {"name": "web_search", "args": {"query": "y"}}]})},
            {"event": "done", "data": json.dumps({"message_id": 3})},
        ]
        aid = paused["extra_data"]["id"]
        client.post(f"/api/approvals/{aid}/approve", json={"reason": ""})
        paused2 = None
        for _ in range(10):
            ev = ws.receive_json()
            if ev.get("type") == "run_paused":
                paused2 = ev
                break
            if ev.get("type") in ("run_completed", "run_error"):
                break
        assert paused2 is not None
        assert paused2.get("client_turn_id") == "t-i6"  # 二次审批继续回显


def test_i2_pending_expired_decision_404(fx):
    """终审 I2：pending 过期后决策 → 404（pop 时检查过期）。"""
    from app.aiui import ws as ws_mod

    ws_mod.register_pending("exp-1", run_id="r", conversation_id=1, session_id="s")
    ws_mod._pending["exp-1"]["ts"] = time.time() - 7200  # 伪造 2h 前登记
    r = fx["client"].post("/api/approvals/exp-1/approve", json={"reason": ""})
    assert r.status_code == 404


def test_c5_disconnect_cancels_run(fx, monkeypatch):
    """终审 C5：断连 → 正在跑的 chat 任务被取消 + 内层流关闭 + runs 表清理。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g
    from app.aiui import ws as ws_mod

    closed = {"v": False}

    class SlowIt:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(30)
            raise StopAsyncIteration

        async def aclose(self):
            closed["v"] = True

    monkeypatch.setattr(g, "_chat_response",
                        lambda **kw: SimpleNamespace(body_iterator=SlowIt()))
    with fx["client"].websocket_connect("/api/chat/ws") as ws:
        _sub_chat(ws, "c5-sid", content="慢慢来")
        run_id = None
        for _ in range(5):
            ev = ws.receive_json()
            if ev.get("type") == "run_started":
                run_id = ev["run_id"]
                break
        assert run_id in ws_mod.runs
    # 连接关闭（with 退出）→ 断连取消
    for _ in range(50):
        if run_id not in ws_mod.runs and closed["v"]:
            break
        time.sleep(0.1)
    assert run_id not in ws_mod.runs  # 任务被取消并清理
    assert closed["v"]  # 内层流关闭（chat._gen finally 触发）


# ── C3：身份贯穿（单元级：_owned_session / resolve_for_session / ticket）────


def test_c3_owned_session_matrix(session):
    from app.aiui.ws import _owned_session
    from app.db.models import Conversation
    from app.security import Principal

    conv = Conversation(title="别人的会话", user_id=9)
    session.add(conv)
    session.commit()
    assert _owned_session(session, Principal(id=7, username="u", is_admin=False),
                          str(conv.id)) is False
    assert _owned_session(session, Principal(id=9, username="owner", is_admin=False),
                          str(conv.id)) is True
    assert _owned_session(session, Principal(id=0, username="admin", is_admin=True),
                          str(conv.id)) is True
    assert _owned_session(session, Principal(id=7, username="u", is_admin=False),
                          "unmapped-uuid") is True  # 未映射 uuid 将由本人新建


def test_c3_resolve_for_session_user_scoped(session):
    from app.aiui.session_map import resolve_for_session
    from app.security import Principal

    conv = resolve_for_session(session, "c3-uuid-1", "用户A会话",
                               user=Principal(id=7, username="a", is_admin=False))
    assert conv.user_id == 7  # 普通用户会话归属本人
    user_b = Principal(id=8, username="b", is_admin=False)
    with pytest.raises(PermissionError):
        resolve_for_session(session, str(conv.id), "x",
                            user=user_b)  # B 访问 A 的 int 会话 → 拒绝
    conv_b = resolve_for_session(session, str(conv.id), "x",
                                 user=Principal(id=0, username="admin", is_admin=True))
    assert conv_b.id == conv.id  # admin 直用


def test_c3_ticket_carries_identity(session):
    from app.aiui.ws import consume_ticket, create_ticket
    from app.security import Principal

    t = create_ticket(Principal(id=7, username="usera", is_admin=False))
    p = consume_ticket(t)
    assert p is not None and p.id == 7 and p.username == "usera" and not p.is_admin
    assert consume_ticket(t) is None  # 单次


# ── C4：知识库删除归属（跨用户组在 test_aiui_sessions.py 补）────────────────


def test_i5_duplicate_kb_422(session, monkeypatch):
    """终审 I5：重复建库 → 422（KbExistsError 非 ValueError）。"""
    from app.security import Principal, get_current_user
    from app.db.base import get_session as _gs

    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="a", is_admin=True)
    client = TestClient(app)
    with client:
        r1 = client.post("/api/knowledge", json={"name": "重名库", "description": ""})
        assert r1.status_code == 200
        r2 = client.post("/api/knowledge", json={"name": "重名库", "description": ""})
        assert r2.status_code == 422
    client.close()
