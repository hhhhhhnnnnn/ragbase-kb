"""M9 admin 用户管理 API：仅 admin 可用（403 拒绝普通用户）；停用/重置密码联动 token_version。"""
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_embedder, get_llm
from app.db.base import get_session
from app.db.models import User
from app.main import create_app
from app.security import hash_password
from tests.fakes import FakeChat, FakeEmbedder


@pytest.fixture()
def uclient(session):
    """不 override get_current_user 的客户端（各测试自行登录取身份）。"""
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    app.dependency_overrides[get_llm] = lambda: FakeChat()
    with TestClient(app) as c:
        yield c


def _seed(session, username: str, password: str, is_admin: bool = False) -> int:
    u = User(username=username, password_hash=hash_password(password), is_admin=is_admin)
    session.add(u)
    session.commit()
    return u.id


def _token(client, username: str, password: str) -> str:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _H(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_non_admin_403(uclient, session):
    _seed(session, "bob", "pw-b")
    tok = _token(uclient, "bob", "pw-b")
    assert uclient.get("/api/v1/users", headers=_H(tok)).status_code == 403
    assert uclient.post("/api/v1/users", headers=_H(tok), json={"username": "x", "password": "y"}).status_code == 403
    assert uclient.patch("/api/v1/users/1", headers=_H(tok), json={"disabled": True}).status_code == 403


def test_admin_create_list_no_hash_leak(uclient, session):
    admin_id = _seed(session, "root", "pw-root", is_admin=True)
    tok = _token(uclient, "root", "pw-root")
    r = uclient.post("/api/v1/users", headers=_H(tok), json={"username": "bob", "password": "pw-b"})
    assert r.status_code == 200
    listing = uclient.get("/api/v1/users", headers=_H(tok)).json()
    names = {u["username"] for u in listing}
    assert {"root", "bob"} <= names
    assert all("password_hash" not in u and "password" not in u for u in listing)


def test_disable_and_reset_bump_token_version(uclient, session):
    _seed(session, "root", "pw-root", is_admin=True)
    _seed(session, "bob", "pw-b")
    atok = _token(uclient, "root", "pw-root")
    btok = _token(uclient, "bob", "pw-b")
    bob = session.query(User).filter_by(username="bob").one()

    # 停用：旧 JWT 即死、登录被拒
    r = uclient.patch(f"/api/v1/users/{bob.id}", headers=_H(atok), json={"disabled": True})
    assert r.status_code == 200
    assert uclient.get("/api/v1/auth/me", headers=_H(btok)).status_code == 401
    assert _token_err(uclient, "bob", "pw-b") == 401

    # 重置密码：ver 再 +1；重新启用后新密码可用、旧密码不可用
    r = uclient.patch(f"/api/v1/users/{bob.id}", headers=_H(atok), json={"password": "new-pw"})
    assert r.status_code == 200
    assert _token_err(uclient, "bob", "pw-b") == 401
    uclient.patch(f"/api/v1/users/{bob.id}", headers=_H(atok), json={"disabled": False})
    assert _token(uclient, "bob", "new-pw")


def _token_err(client, username: str, password: str) -> int:
    return client.post("/api/v1/auth/login", json={"username": username, "password": password}).status_code


def test_admin_cannot_disable_self(uclient, session):
    admin_id = _seed(session, "root", "pw-root", is_admin=True)
    tok = _token(uclient, "root", "pw-root")
    r = uclient.patch(f"/api/v1/users/{admin_id}", headers=_H(tok), json={"disabled": True})
    assert r.status_code == 409
    r2 = uclient.patch(f"/api/v1/users/{admin_id}", headers=_H(tok), json={"is_admin": False})
    assert r2.status_code == 409


def test_password_over_72_bytes_rejected_422(uclient, session):
    # 终审 Important#3：bcrypt 上限 72 字节；超限必须 422（utf-8 字节数而非字符数），不能 500
    admin_id = _seed(session, "root", "pw-root", is_admin=True)
    tok = _token(uclient, "root", "pw-root")
    long_pw = "密" * 25  # 75 utf-8 字节
    r = uclient.post("/api/v1/users", headers=_H(tok), json={"username": "big", "password": long_pw})
    assert r.status_code == 422
    r2 = uclient.patch(f"/api/v1/users/{admin_id}", headers=_H(tok), json={"password": long_pw})
    assert r2.status_code == 422
