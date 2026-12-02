"""M9 鉴权：登录签发 JWT、恒需登录（api_token=admin 主密钥）、token_version 撤销、豁免路径。

取代 M7 语义（空 api_token = 关闭）：M9 起 api_token 为空且无 JWT → 一律 401。
"""
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_embedder, get_llm
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import User
from app.main import create_app
from app.security import hash_password
from tests.fakes import FakeChat, FakeEmbedder


@pytest.fixture()
def auth_client(session):
    """不 override get_current_user——专测鉴权本身。"""
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    app.dependency_overrides[get_llm] = lambda: FakeChat()
    with TestClient(app) as c:
        yield c


def _seed(session, username: str, password: str, is_admin: bool = False):
    session.add(User(username=username, password_hash=hash_password(password), is_admin=is_admin))
    session.commit()


def _login(client, username: str, password: str):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def test_login_success_returns_working_jwt(auth_client, session):
    _seed(session, "alice", "pw-a", is_admin=True)
    r = _login(auth_client, "alice", "pw-a")
    assert r.status_code == 200
    token = r.json()["access_token"]
    me = auth_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == "alice" and me.json()["is_admin"] is True


def test_wrong_password_generic_401(auth_client, session):
    _seed(session, "alice", "pw-a")
    r = _login(auth_client, "alice", "WRONG")
    assert r.status_code == 401
    assert r.json()["detail"] == "用户名或密码错误"  # 不暴露"用户存在"


def test_unknown_user_same_generic_401(auth_client, session):
    r = _login(auth_client, "ghost", "x")
    assert r.status_code == 401
    assert r.json()["detail"] == "用户名或密码错误"


def test_disabled_user_cannot_login(auth_client, session):
    _seed(session, "bob", "pw-b")
    bob = session.query(User).filter_by(username="bob").one()
    bob.disabled = True
    session.commit()
    r = _login(auth_client, "bob", "pw-b")
    assert r.status_code == 401


def test_disabled_user_existing_jwt_rejected(auth_client, session):
    _seed(session, "bob", "pw-b")
    token = _login(auth_client, "bob", "pw-b").json()["access_token"]
    bob = session.query(User).filter_by(username="bob").one()
    bob.disabled = True
    bob.token_version += 1
    session.commit()
    r = auth_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401  # Review Focus #1：撤销即时生效


def test_token_version_bump_invalidates_jwt(auth_client, session):
    _seed(session, "bob", "pw-b")
    token = _login(auth_client, "bob", "pw-b").json()["access_token"]
    bob = session.query(User).filter_by(username="bob").one()
    bob.token_version += 1  # 仅重置密码场景：未停用，旧 token 仍应失效
    session.commit()
    r = auth_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_expired_jwt_rejected(auth_client, session, monkeypatch):
    _seed(session, "bob", "pw-b")
    import time

    import jwt as pyjwt

    from app.core.config import get_settings
    from app.security import _jwt_secret

    claims = {"sub": "1", "is_admin": False, "ver": 0, "exp": int(time.time()) - 60}
    stale = pyjwt.encode(claims, _jwt_secret(), algorithm="HS256")
    r = auth_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {stale}"})
    assert r.status_code == 401


def test_api_token_as_admin_master_key(auth_client, session, monkeypatch):
    monkeypatch.setenv("RAGBASE_API_TOKEN", "master-tk")
    get_settings.cache_clear()
    r = auth_client.get("/api/v1/auth/me", headers={"Authorization": "Bearer master-tk"})
    assert r.status_code == 200
    assert r.json()["is_admin"] is True
    wrong = auth_client.get("/api/v1/auth/me", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401


def test_requires_login_when_no_token_and_no_jwt(auth_client, monkeypatch):
    # M9 新语义：api_token 空 + 无 JWT → 一律 401（M7"空=关闭"废止）
    assert auth_client.get("/api/v1/kb").status_code == 401


def test_health_static_docs_stay_open(auth_client):
    assert auth_client.get("/health").status_code == 200
    assert auth_client.get("/").status_code != 401
    assert auth_client.get("/docs").status_code == 200
