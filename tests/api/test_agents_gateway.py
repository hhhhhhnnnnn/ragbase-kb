"""P4 网关智能体解析 + 会话绑定测试（p4-agents 计划 Task 3）。

resolve_agent 矩阵（design「名称与引用解析」节）：会话绑定优先不漂移；own > 共享池 >
静态；悬空/停用回落通用对话（列值保留，供 sessions 行 agent_missing 渲染）；
HTTP /run 与 WS 两通道同用一 resolver（Review Focus #1/#2/#5 的解析面）。
"""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.aiui import aiui_router
from app.aiui.session_map import resolve_for_session
from app.aiui.ws import ws_router
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import AgentDefinition, AiuiSessionMap


def _agen(frames):
    async def gen():
        for f in frames:
            yield f
    return gen()


def _agent(name: str, mode: str = "agent", user_id: int = 0, enabled: bool = True) -> AgentDefinition:
    return AgentDefinition(name=name, mode=mode, user_id=user_id, enabled=enabled,
                           description="d", system_prompt="")


# ── resolve_agent 单元矩阵 ──────────────────────────────────────────────────

def _resolve(session, user, conv, requested):
    from app.aiui.gateway import resolve_agent

    return resolve_agent(session, user, conv, requested)


def test_resolve_binds_new_conversation(session):
    from app.security import Principal

    session.add(_agent("财务助手", mode="rag", user_id=0))
    session.commit()
    conv = resolve_for_session(session, "uuid-t3a", "新对话", user=Principal(id=0, username="t0", is_admin=True))
    d, mode, bound = _resolve(session, Principal(id=0, username="t0", is_admin=True), conv, "财务助手")
    assert d is not None and mode == "rag" and bound == "财务助手"
    assert conv.agent_id == d.id


def test_resolve_precedence_own_over_pool(session):
    from app.security import Principal

    session.add_all([
        _agent("dup", mode="agent", user_id=1),
        _agent("dup", mode="rag", user_id=0),
    ])
    session.commit()
    user = Principal(id=1, username="t1", is_admin=False)
    conv = resolve_for_session(session, "uuid-t3b", "新对话", user=user)
    d, mode, _ = _resolve(session, user, conv, "dup")
    assert d.mode == "agent" and d.user_id == 1 and mode == "agent"
    assert conv.agent_id == d.id


def test_resolve_static_and_unknown_no_binding(session):
    from app.security import Principal

    user = Principal(id=0, username="t0", is_admin=True)
    conv = resolve_for_session(session, "uuid-t3c", "新对话", user=user)
    d, mode, bound = _resolve(session, user, conv, None)
    assert (d, mode, bound) == (None, "agent", None)
    d, mode, bound = _resolve(session, user, conv, "知识库问答")
    assert (d, mode, bound) == (None, "rag", None)  # 静态映射，不建绑定
    d, mode, bound = _resolve(session, user, conv, "不存在")
    assert (d, mode, bound) == (None, "agent", None)
    assert conv.agent_id is None


def test_resolve_dangling_and_disabled_fall_back(session):
    from app.security import Principal

    user = Principal(id=0, username="t0", is_admin=True)
    disabled = _agent("停用的", user_id=0, enabled=False)
    session.add(disabled)
    session.commit()
    conv = resolve_for_session(session, "uuid-t3d", "新对话", user=user)
    conv.agent_id = 99999  # 悬空
    d, mode, bound = _resolve(session, user, conv, "随便")
    assert (d, mode, bound) == (None, "agent", None)
    assert conv.agent_id == 99999  # 列值保留（agent_missing 渲染），不重绑
    conv2 = resolve_for_session(session, "uuid-t3e", "新对话", user=user)
    conv2.agent_id = disabled.id  # 停用 → 已绑会话回落通用
    d, mode, _ = _resolve(session, user, conv2, "停用的")
    assert d is None and mode == "agent"


def test_resolve_no_rebind_existing(session):
    from app.security import Principal

    a = _agent("甲", mode="rag", user_id=0)
    b = _agent("乙", mode="agent", user_id=0)
    session.add_all([a, b])
    session.commit()
    user = Principal(id=0, username="t0", is_admin=True)
    conv = resolve_for_session(session, "uuid-t3f", "新对话", user=user)
    conv.agent_id = a.id
    d, mode, bound = _resolve(session, user, conv, "乙")  # 请求带别的名 → 绑定优先
    assert d.id == a.id and mode == "rag" and bound == "甲"


# ── HTTP /run 集成 ──────────────────────────────────────────────────────────

@pytest.fixture()
def run_env(session, monkeypatch):
    """/run 翻译层测试环境（_chat_response 替身；/run 走 contract_user anon admin）。"""
    from app.aiui import gateway as g

    holder: dict = {"frames": []}

    def fake_chat_response(**kwargs):
        holder["kwargs"] = kwargs
        return SimpleNamespace(body_iterator=_agen(holder["frames"]))

    monkeypatch.setattr(g, "_chat_response", fake_chat_response)
    monkeypatch.setattr(g, "_deps", lambda session, user=None: {"user": user})
    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as c:
        yield {"client": c, "holder": holder}


def _post_run(env, agent=None, session_id="uuid-t3g", message="你好"):
    r = env["client"].post("/run", json={"message": message, "session_id": session_id, "agent": agent})
    assert r.status_code == 200
    return [json.loads(line[len("data:"):].strip()) for line in r.text.splitlines()
            if line.startswith("data:")]


def test_run_binds_and_echoes_bound_name(run_env, session):
    session.add(_agent("财务助手", mode="rag", user_id=0))
    session.commit()
    run_env["holder"]["frames"] = [{"event": "delta", "data": json.dumps({"text": "好"})},
                                   {"event": "done", "data": json.dumps({"message_id": 1})}]
    ev = _post_run(run_env, agent="财务助手")
    assert ev[0]["type"] == "run_started" and ev[0]["agent_name"] == "财务助手"
    row = session.get(AiuiSessionMap, "uuid-t3g")
    conv = row and _conv_of(session, row.conversation_id)
    assert conv is not None and conv.agent_id is not None
    assert run_env["holder"]["kwargs"]["body"].mode == "rag"


def test_run_unknown_agent_static(run_env, session):
    ev = _post_run(run_env, agent=None, session_id="uuid-t3h")
    assert ev[0]["agent_name"] is None and ev[0]["type"] == "run_started"
    assert session.get(AiuiSessionMap, "uuid-t3h").conversation_id is not None
    conv = _conv_of(session, session.get(AiuiSessionMap, "uuid-t3h").conversation_id)
    assert conv.agent_id is None
    assert run_env["holder"]["kwargs"]["body"].mode == "agent"


def test_run_second_turn_stays_bound(run_env, session):
    session.add(_agent("财务助手", mode="rag", user_id=0))
    session.add(_agent("通用", mode="agent", user_id=0))
    session.commit()
    _post_run(run_env, agent="财务助手", session_id="uuid-t3i")
    bound_id = _conv_of(session, session.get(AiuiSessionMap, "uuid-t3i").conversation_id).agent_id
    ev = _post_run(run_env, agent="通用", session_id="uuid-t3i")  # 第二轮换名 → 绑定优先不漂移
    assert ev[0]["agent_name"] == "财务助手"
    assert run_env["holder"]["kwargs"]["body"].mode == "rag"
    assert _conv_of(session, session.get(AiuiSessionMap, "uuid-t3i").conversation_id).agent_id == bound_id


def _conv_of(session, cid):
    from app.db.models import Conversation

    return session.get(Conversation, cid)


# ── WS 通道集成（同一 resolver）─────────────────────────────────────────────

@pytest.fixture()
def ws_run_env(session, monkeypatch):
    """WS chat 测试环境（api_token 隔离 + gateway 替身）——照 test_aiui_ws.ws_run 模式。"""
    import app.aiui.gateway as g

    s = get_settings()
    monkeypatch.setattr(s, "api_token", "ws-token", raising=False)
    holder: dict = {"frames": []}

    def fake_chat_response(**kwargs):
        holder["kwargs"] = kwargs
        return SimpleNamespace(body_iterator=_agen(holder["frames"]))

    monkeypatch.setattr(g, "_chat_response", fake_chat_response)
    monkeypatch.setattr(g, "_deps", lambda session, user=None: {"user": user})
    app = FastAPI()
    app.include_router(aiui_router)
    app.include_router(ws_router)
    app.dependency_overrides[get_session] = lambda: session
    client = TestClient(app)
    yield {"client": client, "holder": holder}
    client.close()


def test_ws_binds_agent_and_echoes(ws_run_env, session):
    session.add(_agent("叙述家", mode="agent", user_id=0, enabled=True))
    session.commit()
    with ws_run_env["client"].websocket_connect("/api/chat/ws?token=ws-token") as ws:
        ws.send_json({"type": "subscribe", "session_ids": ["uuid-t3j"]})
        assert ws.receive_json()["type"] == "subscribed"
        ws.send_json({"type": "chat", "content": "讲个故事", "session_id": "uuid-t3j",
                      "agent_name": "叙述家", "attachment_ids": None})
        events = []
        for _ in range(10):
            ev = ws.receive_json()
            events.append(ev)
            if ev.get("type") in ("run_completed", "run_error"):
                break
    assert events[0]["type"] == "run_started" and events[0]["agent_name"] == "叙述家"
    row = session.get(AiuiSessionMap, "uuid-t3j")
    conv = _conv_of(session, row.conversation_id)
    assert conv is not None and conv.agent_id is not None
    assert ws_run_env["holder"]["kwargs"]["body"].mode == "agent"
