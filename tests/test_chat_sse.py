"""V2-2 SSE 对话端点测试：事件序列兼容 + 双消息落库（Review Focus #2）。"""
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.deps import get_llm
from app.db.base import get_session
from app.db.models import Conversation, Message
from app.main import create_app
from app.security import hash_password
from tests.fakes import FakeChat


@pytest.fixture()
def sse_client(session):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_llm] = lambda: FakeChat(tokens=["回答", "完成"])
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def conv(session) -> int:
    u = __import__("app.db.models", fromlist=["User"]).User(
        username="alice", password_hash=hash_password("pw-alice"), is_admin=True)
    session.add(u)
    session.commit()
    conv = Conversation(title="测试会话", user_id=u.id)
    session.add(conv)
    session.commit()
    return conv.id


def _login(client, name, pw):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": pw})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _post_sse(client, headers, cid):
    with client.stream("POST", "/api/v1/chat", headers=headers,
                       json={"conversation_id": cid, "query": "你好", "mode": "agent"}) as resp:
        assert resp.status_code == 200
        events = []
        for line in resp.iter_lines():
            if line.startswith("event:"):
                events.append(line.split(":", 1)[1].strip())
            elif line.startswith("data:") and events and events[-1] == "done":
                done_data = line.split(":", 1)[1].strip()
        return events, locals().get("done_data")


def test_sse_event_sequence_and_persistence(sse_client, session, conv):
    # FakeChat 为 BaseChatModel 子类：事件链与真模型一致（delta 真模型验证归 V2-6 实机）
    headers = _login(sse_client, "alice", "pw-alice")
    events, done_data = _post_sse(sse_client, headers, conv)
    assert events[-1] == "done"
    assert "error" not in events
    payload = json.loads(done_data)
    rows = session.query(Message).filter_by(conversation_id=conv).order_by(Message.id).all()
    assert [r.role for r in rows] == ["user", "assistant"]
    assert rows[1].content == "回答完成"
    assert rows[1].id == payload["message_id"]


def test_cross_user_chat_404(sse_client, session, conv):
    _user(session, "mallory")
    headers = _login(sse_client, "mallory", "pw-mallory")
    r = sse_client.post("/api/v1/chat", headers=headers,
                        json={"conversation_id": conv, "query": "x", "mode": "agent"})
    assert r.status_code == 404  # 归属校验在开流前（SSE 状态码锁死陷阱）


def test_error_frame_followed_by_done_last_frame(sse_client, session, conv):
    # 终审 M-1：error 之后仍落库已生成的部分回答并补 done——done 恒为末帧（v1 纪律②）
    from app.api.deps import get_llm as _get_llm

    llm = FakeChat(tokens=["部分", "回答"], error_after=1)  # 第 1 个 token 后 LLM 失败
    sse_client.app.dependency_overrides[_get_llm] = lambda: llm
    headers = _login(sse_client, "alice", "pw-alice")
    events, _ = _post_sse(sse_client, headers, conv)
    assert events[-2] == "error" and events[-1] == "done"  # done 恒末帧
    rows = session.query(Message).filter_by(conversation_id=conv).order_by(Message.id).all()
    assert rows[-1].role == "assistant" and rows[-1].content == "部分"  # 部分回答落库


def _user(session, name, *, admin=False):
    from app.db.models import User
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=admin)
    session.add(u)
    session.commit()
    return u
