"""AIUI 认证桥接（plan Task 1）：GET /api/auth/status + POST /aiui/auth/login。

语义（plan Review Focus #1/#2）：
- status 自校验 Bearer（api_token 主密钥 / JWT），无效一律 200 {authenticated:false}（绝不 401/500）
  ——前端 auth.ts verifyAndStoreToken 只认 res.ok + data.authenticated。
- login 复用 security 语义（user 查询 + verify_password + create_access_token），
  响应形状与 /api/v1/auth/login 逐字一致，401 泛化文案防枚举。
- 端点不声明 get_current_user——纯自校验（aiui_router 无全局守卫依赖）。
"""
import json
import time

import jwt as pyjwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.aiui import aiui_router
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import User
from app.security import _jwt_secret, create_access_token, hash_password


@pytest.fixture()
def auth_bridge_client(session, settings, monkeypatch):
    """aiui_router + 真库 session，不 override get_current_user——专测自校验。"""
    monkeypatch.setattr(settings, "jwt_secret", "test-bridge-secret-0123456789abcdef-0123456789abcdef", raising=False)
    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as c:
        yield c


def _seed(session, username: str, password: str, is_admin: bool = False) -> User:
    session.add(User(username=username, password_hash=hash_password(password), is_admin=is_admin))
    session.commit()
    return session.query(User).filter_by(username=username).one()


# ── status：五态 ──────────────────────────────────────────────────────────────

def test_status_without_auth_is_false(auth_bridge_client):
    """① 无 Authorization → 200 {authenticated:false}，绝无 username 泄漏。"""
    r = auth_bridge_client.get("/api/auth/status")
    assert r.status_code == 200
    body = r.json()
    assert body["authenticated"] is False
    assert "username" not in body and "is_admin" not in body


def test_status_with_api_token(auth_bridge_client, settings, monkeypatch):
    """② Bearer=api_token → true + api-token admin（与 get_current_user 同规则）。"""
    monkeypatch.setattr(settings, "api_token", "bridge-main-token", raising=False)
    r = auth_bridge_client.get(
        "/api/auth/status", headers={"Authorization": "Bearer bridge-main-token"}
    )
    assert r.status_code == 200
    body = r.json()
    assert body == {"authenticated": True, "username": "api-token", "is_admin": True}


def test_status_with_valid_jwt(auth_bridge_client, session):
    """③ 有效 JWT → true + 真实用户名（M9 claims 全过：存在/未停用/ver 一致）。"""
    user = _seed(session, "alice", "pw-a")
    token = create_access_token(user.id, user.is_admin, user.token_version)
    r = auth_bridge_client.get("/api/auth/status", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    body = r.json()
    assert body == {"authenticated": True, "username": "alice", "is_admin": False}


def test_status_disabled_user_jwt_false(auth_bridge_client, session):
    """④ 停用用户 JWT → false（token_version/disabled 语义同 get_current_user）。"""
    user = _seed(session, "bob", "pw-b")
    token = create_access_token(user.id, user.is_admin, user.token_version)
    user.disabled = True
    session.commit()
    r = auth_bridge_client.get("/api/auth/status", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["authenticated"] is False


def test_status_expired_jwt_false(auth_bridge_client, session):
    """⑤ 过期 JWT → false（PyJWTError 归入未认证，不抛 500）。"""
    user = _seed(session, "carol", "pw-c")
    claims = {
        "sub": str(user.id),
        "is_admin": False,
        "ver": user.token_version,
        "exp": int(time.time()) - 10,
    }
    token = pyjwt.encode(claims, _jwt_secret(), algorithm="HS256")
    r = auth_bridge_client.get("/api/auth/status", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json() == {"authenticated": False}


def test_status_garbage_bearer_false(auth_bridge_client):
    """补：非 Bearer / 乱码 token → false（覆盖 PyJWTError 全部分支）。"""
    for headers in ({"Authorization": "Basic abc"}, {"Authorization": "Bearer not-a-jwt"}):
        r = auth_bridge_client.get("/api/auth/status", headers=headers)
        assert r.status_code == 200
        assert r.json()["authenticated"] is False


# ── status：api_token 未配置 ─────────────────────────────────────────────────

def test_status_empty_api_token_no_jwt_false(auth_bridge_client, settings, monkeypatch):
    """⑨ api_token 未配置 + 无 JWT → 200 {authenticated:false}（不是 500/401）。"""
    monkeypatch.setattr(settings, "api_token", "", raising=False)
    r = auth_bridge_client.get("/api/auth/status")
    assert r.status_code == 200
    assert r.json() == {"authenticated": False}


# ── login：四态 ──────────────────────────────────────────────────────────────

def test_login_success_shape_and_token_works(auth_bridge_client, session):
    """⑥ 正确凭据 → 200 四字段形状与 /api/v1/auth/login 一致；token 在 status 通行。"""
    _seed(session, "dave", "pw-d", is_admin=True)
    r = auth_bridge_client.post("/aiui/auth/login", json={"username": "dave", "password": "pw-d"})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["username"] == "dave"
    assert body["is_admin"] is True
    assert isinstance(body["access_token"], str) and body["access_token"]
    status = auth_bridge_client.get(
        "/api/auth/status", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert status.json() == {"authenticated": True, "username": "dave", "is_admin": True}


def test_login_wrong_password_generic_401(auth_bridge_client, session):
    """⑦ 错误凭据/未知用户 → 401 泛化文案（防枚举，与 auth.py 同文案）。"""
    _seed(session, "erin", "pw-e")
    for creds in ({"username": "erin", "password": "WRONG"}, {"username": "ghost", "password": "x"}):
        r = auth_bridge_client.post("/aiui/auth/login", json=creds)
        assert r.status_code == 401
        assert r.json()["detail"] == "用户名或密码错误"


def test_login_missing_password_422(auth_bridge_client):
    """⑧ 缺密码 → 422（pydantic 校验，不是 401/500）。"""
    r = auth_bridge_client.post("/aiui/auth/login", json={"username": "frank"})
    assert r.status_code == 422


def test_login_disabled_user_generic_401(auth_bridge_client, session):
    """补：停用用户凭据 → 同一泛化 401（auth.py 同语义，不特判泄漏存在性）。"""
    user = _seed(session, "gina", "pw-g")
    user.disabled = True
    session.commit()
    r = auth_bridge_client.post("/aiui/auth/login", json={"username": "gina", "password": "pw-g"})
    assert r.status_code == 401
    assert r.json()["detail"] == "用户名或密码错误"


# ── Task 4/D3：契约路径（/sessions*、/run）接受 JWT 且归属收敛 ────────────────

def _jwt(user: User) -> str:
    return create_access_token(user.id, user.is_admin, user.token_version)


def test_contract_paths_accept_jwt_and_converge(auth_bridge_client, session, settings, monkeypatch):
    """登录适配（plan Task 4 D3）：require_api_token 只认 api_token 字面量时，
    JWT 用户登录后 /sessions* 全 401（真实前端 api.ts 的会话列表/改名/删除）。
    修后：JWT 通行；非 admin 只见/只改/只删本人会话（跨用户 404 不暴露存在性）。"""
    monkeypatch.setattr(settings, "api_token", "bridge-main-token", raising=False)

    from app.db.models import Conversation

    alice = _seed(session, "henry", "pw-h")
    bob = _seed(session, "iris", "pw-i")
    ca = Conversation(title="conv-a", user_id=alice.id)
    cb = Conversation(title="conv-b", user_id=bob.id)
    session.add_all([ca, cb])
    session.commit()
    head_a = {"Authorization": f"Bearer {_jwt(alice)}"}

    r = auth_bridge_client.get("/sessions", headers=head_a)
    assert r.status_code == 200, f"JWT /sessions 回退形态通行（修正前 401）：{r.status_code}"
    ids = {row["id"] for row in r.json().get("sessions", [])}
    assert str(ca.id) in ids and str(cb.id) not in ids, "回退形态同样按 user_id 收敛"

    r = auth_bridge_client.get("/api/sessions", headers=head_a)
    assert r.status_code == 200 and {row["id"] for row in r.json().get("sessions", [])} == {str(ca.id)}

    r = auth_bridge_client.patch(f"/sessions/{ca.id}", headers=head_a, json={"title": "renamed"})
    assert r.status_code == 200, f"JWT 改名本人会话通行（修正前 401）：{r.status_code}"
    r = auth_bridge_client.patch(f"/sessions/{cb.id}", headers=head_a, json={"title": "x"})
    assert r.status_code == 404, "跨用户改名 → 404 不暴露存在性"

    r = auth_bridge_client.delete(f"/sessions/{cb.id}", headers=head_a)
    assert r.status_code == 404, "跨用户删除 → 404"
    r = auth_bridge_client.delete(f"/sessions/{ca.id}", headers=head_a)
    assert r.status_code == 200

    # 不回归：api_token 通行、错误凭据 401
    assert auth_bridge_client.get(
        "/sessions", headers={"Authorization": "Bearer bridge-main-token"}).status_code == 200
    assert auth_bridge_client.get(
        "/sessions", headers={"Authorization": "Bearer nope"}).status_code == 401


def _sse_frames(client, headers, payload):
    """POST /run 的 SSE 帧解析（TestClient 流式消费）。"""
    frames = []
    with client.stream("POST", "/run", headers=headers, json=payload) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("data:"):
                try:
                    frames.append(json.loads(line[len("data:"):].strip()))
                except json.JSONDecodeError:
                    pass
    return frames


def test_run_sse_threads_jwt_identity(auth_bridge_client, session, settings, monkeypatch):
    """终审 #1（Important）：D3 让 JWT 可达 /run 后，身份必须贯穿——不得再以
    DEV_PRINCIPAL(admin) 执行：(a) 他人 digit 会话 → run_error 拒绝且消息不落库；
    (b) 新会话归属本人（user_id=JWT 用户 id，历史/列表可见）。"""
    monkeypatch.setattr(settings, "api_token", "bridge-main-token", raising=False)

    from app.db.models import Conversation, Message

    alice = _seed(session, "jack", "pw-j")
    bob = _seed(session, "kate", "pw-k")
    cb = Conversation(title="conv-b", user_id=bob.id)
    session.add(cb)
    session.commit()
    head = {"Authorization": f"Bearer {_jwt(alice)}"}

    # (a) 他人会话 → run_error（身份贯穿前：admin 语义直接续写他人会话）
    frames = _sse_frames(auth_bridge_client, head,
                         {"message": "hi", "session_id": str(cb.id)})
    types = [f.get("type") for f in frames]
    assert "run_error" in types, f"他人会话应被拒（身份贯穿后），实际 types={types}"
    foreign_msgs = session.query(Message).filter(Message.conversation_id == cb.id).count()
    assert foreign_msgs == 0, "他人会话不得落任何消息"

    # (b) 新会话（uuid 形态）→ 归属 alice（修正前 user_id=0 → 本人列表/历史不可见）
    frames = _sse_frames(auth_bridge_client, head,
                         {"message": "一句 Hello", "session_id": "p15-run-jack"})
    assert any(f.get("type") in ("run_completed", "run_error") for f in frames), types if frames else frames
    conv = session.query(Conversation).filter(Conversation.title == "一句 Hello").one()
    assert conv.user_id == alice.id, f"新会话应归属 alice，实际 user_id={conv.user_id}"

    # 不回归：api_token（admin）仍可对他人会话续写
    frames = _sse_frames(auth_bridge_client,
                         {"Authorization": "Bearer bridge-main-token"},
                         {"message": "admin Hi", "session_id": str(cb.id)})
    assert any(f.get("type") in ("run_started", "run_error", "run_completed") for f in frames)
