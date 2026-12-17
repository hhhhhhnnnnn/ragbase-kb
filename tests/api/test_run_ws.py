"""run-ledger Task 5 测试：WS run_attach（快照认领）与 run_status（存活探测）。

哨兵 ping 技巧：run_attach/run_status 未实现时服务端静默 continue——先发目标帧再发
ping，若先收到 pong 即证明目标帧未处理（确定性失败，不悬挂）。
registry 为模块单例——每个测试 finally pop 清理防跨测试泄漏。
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.aiui.ui_routes import aiui_router
from app.aiui.ws import ws_router
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import Conversation, User
from app.security import hash_password

R1 = "a" * 32


def _app(session):
    app = FastAPI()
    app.include_router(aiui_router)
    app.include_router(ws_router)
    app.dependency_overrides[get_session] = lambda: session
    return app


@pytest.fixture()
def ws_client(session, monkeypatch):
    # 显式空 api_token → 握手 anon admin（本地开发语义）
    monkeypatch.setattr(get_settings(), "api_token", "", raising=False)
    client = TestClient(_app(session))
    yield client
    client.close()


@pytest.fixture()
def reg():
    """直接用模块单例（服务端 handler 引用的就是它）；测试后清理防跨测泄漏。"""
    from app.services.run_registry import run_registry

    yield run_registry
    for k in (R1, "b" * 32):
        run_registry.pop(k)


def test_run_attach_returns_live_run(ws_client, session, reg):
    reg.register(R1, "s1", question="帮我查部署", client_turn_id="t-9")
    reg.append(R1, {"type": "token", "token": "你好"})
    with ws_client.websocket_connect("/api/chat/ws") as ws:
        ws.send_json({"type": "run_attach", "session_id": "s1"})
        ws.send_json({"type": "ping"})
        first = ws.receive_json()
        assert first["type"] == "run_snapshot"  # 未实现时先收到 pong → 失败
        assert ws.receive_json() == {"type": "pong"}
        runs = first["runs"]
        assert [x["run_id"] for x in runs] == [R1]
        assert runs[0]["session_id"] == "s1"
        assert runs[0]["seq"] == 1
        assert runs[0]["events"][0]["token"] == "你好"
        assert runs[0]["events"][0]["seq"] == 1
        # parseRunSnapshot（transports.ts:115）消费的认领元数据
        assert runs[0]["question"] == "帮我查部署"
        assert runs[0]["client_turn_id"] == "t-9"
        assert runs[0]["adoptable"] is True
        assert runs[0]["last_seq"] == 1


def test_run_attach_empty_and_forbidden(ws_client, session, reg):
    # 无活运行 → 空 runs（非错误帧）
    with ws_client.websocket_connect("/api/chat/ws") as ws:
        ws.send_json({"type": "run_attach", "session_id": "no-such"})
        ws.send_json({"type": "ping"})
        first = ws.receive_json()
        assert first["type"] == "run_snapshot"
        assert first["runs"] == []
        assert ws.receive_json() == {"type": "pong"}


def test_run_attach_filters_unowned_session(session, monkeypatch):
    """普通用户 attach 他人会话 → 空 runs（终审 C3 归属收敛）。"""
    monkeypatch.setattr(get_settings(), "api_token", "ws-token", raising=False)
    session.add(User(username="alice", password_hash=hash_password("pw-a"), is_admin=False))
    session.add(User(username="bob", password_hash=hash_password("pw-b"), is_admin=False))
    session.commit()
    alice = session.query(User).filter_by(username="alice").one()
    conv = Conversation(title="c", user_id=alice.id)  # alice 的会话
    session.add(conv)
    session.commit()
    sid = str(conv.id)  # 数字 sid → 归属校验按 conversation.user_id

    from app.services.run_registry import run_registry

    run_registry.register("b" * 32, sid)
    try:
        client = TestClient(_app(session))
        with client:
            r = client.post("/aiui/auth/login", json={"username": "bob", "password": "pw-b"})
            assert r.status_code == 200
            jwt = r.json()["access_token"]
            r = client.post("/api/auth/ws-ticket", headers={"Authorization": f"Bearer {jwt}"})
            assert r.status_code == 200
            ticket = r.json()["ticket"]
            with client.websocket_connect(f"/api/chat/ws?ticket={ticket}") as ws:
                ws.send_json({"type": "run_attach", "session_id": sid})
                ws.send_json({"type": "ping"})
                first = ws.receive_json()
                assert first["type"] == "run_snapshot"
                assert first["runs"] == []  # 他人会话 → 收敛为空
                assert ws.receive_json() == {"type": "pong"}
    finally:
        run_registry.pop("b" * 32)


def test_run_status_unknown_run_is_inactive(ws_client, reg):
    with ws_client.websocket_connect("/api/chat/ws") as ws:
        ws.send_json({"type": "run_status", "run_id": "ghost"})
        ws.send_json({"type": "ping"})
        first = ws.receive_json()
        assert first == {"type": "run_status", "run_id": "ghost", "session_id": None,
                         "active": False}  # 未知 run → active:false 立即回（前端据此收尾）
        assert ws.receive_json() == {"type": "pong"}


def test_run_status_active(ws_client, reg):
    reg.register(R1, "s1")
    with ws_client.websocket_connect("/api/chat/ws") as ws:
        ws.send_json({"type": "run_status", "run_id": R1})
        ws.send_json({"type": "ping"})
        first = ws.receive_json()
        assert first["type"] == "run_status" and first["active"] is True
        assert ws.receive_json() == {"type": "pong"}
