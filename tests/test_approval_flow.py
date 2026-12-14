"""M10b-3 审批流：命中 approval_tools → approve 节点 interrupt → approval_required 帧
+ done(pending_approval=true)；approval_tools=[] 与现状零差异。"""
import json

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_llm
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import Conversation, Message, User
from app.main import create_app
from app.security import get_current_user, hash_password
from tests.fakes import FakeChat


@pytest.fixture()
def ap_client(session, settings):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = _admin
    with TestClient(app) as c:
        yield c


def _admin():
    from app.security import Principal

    return Principal(id=0, username="api-token", is_admin=True)


def _user_and_conv(session, name="hal"):
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=True)
    session.add(u)
    session.commit()
    conv = Conversation(title="审批测试", user_id=u.id)
    session.add(conv)
    session.commit()
    return u, conv


def _login(client, name, pw):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": pw})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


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


def test_approval_tools_trigger_interrupt_frame(ap_client, session, settings, monkeypatch):
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    u, conv = _user_and_conv(session, "hal")
    llm = FakeChat(tokens=["好的"], tool_script=[
        {"name": "web_search", "arguments": {"query": "x"}}])
    ap_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(ap_client, "hal", "pw-hal")

    events = _collect(ap_client, headers, {
        "conversation_id": conv.id, "query": "查一下", "mode": "agent"})

    names = [n for n, _ in events]
    assert "approval_required" in names and names[-1] == "done"
    idx = names.index("approval_required")
    assert events[idx][1]["calls"][0]["name"] == "web_search"
    assert events[idx][1]["conversation_id"] == conv.id
    assert names[idx + 1] == "done"                      # approval_required 后直接 done
    done = events[-1][1]
    assert done["message_id"] is None and done["pending_approval"] is True
    assert "tool_call" not in names and "tool_result" not in names  # 未执行不记账
    rows = session.query(Message).filter_by(conversation_id=conv.id).all()
    assert [r.role for r in rows] == ["user"]            # 待审轮不落 assistant 行


def test_empty_approval_tools_keeps_v1_behavior(ap_client, session, settings, monkeypatch):
    monkeypatch.setattr(get_settings(), "approval_tools", [])
    u, conv = _user_and_conv(session, "iris")
    llm = FakeChat(tokens=["回答完成"], tool_script=[
        {"name": "web_search", "arguments": {"query": "x"}}])
    ap_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(ap_client, "iris", "pw-iris")

    events = _collect(ap_client, headers, {
        "conversation_id": conv.id, "query": "查一下", "mode": "agent"})

    names = [n for n, _ in events]
    assert "approval_required" not in names              # 空名单零差异
    assert names == ["tool_call", "tool_result", "delta", "done"]
    assert events[-1][1]["message_id"] is not None       # 正常落库
    rows = session.query(Message).filter_by(conversation_id=conv.id).order_by(Message.id).all()
    assert rows[-1].tool_calls_json[0]["name"] == "web_search"  # 真实执行才记账
