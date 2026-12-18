"""V2-4 MCP 合流：agent 模式请求级 open_bundle → 工具进图 + mcp_warning 帧；rag 不合流。"""
import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.tools import tool

from app.api.deps import get_llm
from app.db.base import get_session
from app.db.models import Conversation, User
from app.main import create_app
from app.security import hash_password
from tests.fakes import FakeChat


class _FakeBundle:
    def __init__(self, tools, warnings, closed_flag):
        self.tools = tools
        self.warnings = warnings
        self._closed_flag = closed_flag

    def close(self):
        self._closed_flag.append(True)


@pytest.fixture()
def mcp_client(session, settings):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_llm] = lambda: FakeChat(tokens=["完成"])
    with TestClient(app) as c:
        yield c


def _user_and_conv(session, name="eve"):
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=True)
    session.add(u)
    session.commit()
    conv = Conversation(title="c", user_id=u.id)
    session.add(conv)
    session.commit()
    return u, conv


def _collect(client, headers, payload):
    with client.stream("POST", "/api/v1/chat", headers=headers, json=payload) as resp:
        assert resp.status_code == 200
        events = []
        for line in resp.iter_lines():
            if line.startswith("event:"):
                events.append([line.split(":", 1)[1].strip(), None])
            elif line.startswith("data:") and events:
                events[-1][1] = json.loads(line.split(":", 1)[1].strip())
    return [(n, d) for n, d in events]


def _login(client, name, pw):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": pw})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_agent_mode_merges_mcp_tools_and_warns(mcp_client, session, monkeypatch):
    from app.api import chat as chat_mod

    closed = []

    @tool
    def mcp_demo_echo(text: str) -> str:
        """echo"""
        return f"echo: {text}"

    fake = _FakeBundle([mcp_demo_echo],
                       [{"server": "demo", "detail": "子进程起不来"}], closed)
    opened = {}

    def fake_open_bundle(db_session, runner, existing_names=None, transport_factories=None,
                         conn_ids=None):
        opened["existing"] = set(existing_names or ())
        opened["conn_ids"] = conn_ids
        return fake

    monkeypatch.setattr(chat_mod, "open_bundle", fake_open_bundle)
    u, conv = _user_and_conv(session)
    headers = _login(mcp_client, "eve", "pw-eve")
    mcp_client.app.dependency_overrides[get_llm] = lambda: FakeChat(
        tokens=["好了"], tool_script=[{"name": "mcp_demo_echo", "arguments": {"text": "hi"}}])

    events = _collect(mcp_client, headers, {
        "conversation_id": conv.id, "query": "echo hi", "mode": "agent"})

    names = [n for n, _ in events]
    # 警告帧先于工具帧（v1 顺序）；内置工具名已在 existing_names 里（重名防御的输入）
    assert names[:2] == ["mcp_warning", "tool_call"]
    assert events[0][1] == {"server": "demo", "detail": "子进程起不来"}
    assert "web_search" in opened["existing"]
    assert opened["conn_ids"] is None  # 未绑定 agent → conn_ids=None = 现状全量连接
    assert events[1][1]["name"] == "mcp_demo_echo"
    tr = dict(events)["tool_result"]
    assert tr["name"] == "mcp_demo_echo" and "echo: hi" in tr["result"]
    assert names[-1] == "done"
    assert closed == [True]  # 请求结束 bundle 必关（连接/线程不泄漏）


def test_rag_mode_never_opens_mcp_bundle(mcp_client, session, monkeypatch):
    from app.api import chat as chat_mod

    def fail_open(*a, **k):
        raise AssertionError("rag 模式不得打开 MCP bundle")

    monkeypatch.setattr(chat_mod, "open_bundle", fail_open)
    u, conv = _user_and_conv(session, "frank")
    headers = _login(mcp_client, "frank", "pw-frank")
    events = _collect(mcp_client, headers, {
        "conversation_id": conv.id, "query": "你好", "mode": "rag"})
    names = [n for n, _ in events]
    assert names[0] == "no_hit" and names[-1] == "done"  # 检索未命中 → 通识直答，全程无 MCP
