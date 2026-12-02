"""M9b 隔离矩阵：双用户互查一律 404；admin 全见（含 0 托管）；MCP CRUD 仅 admin。"""
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_embedder, get_llm, get_store_factory
from app.db.base import get_session
from app.db.models import User
from app.main import create_app
from app.security import hash_password
from tests.fakes import FakeChat, FakeEmbedder


@pytest.fixture()
def c(session):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    app.dependency_overrides[get_llm] = lambda: FakeChat()
    with TestClient(app) as client:
        yield client


def _user(session, name: str, *, admin: bool = False) -> int:
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=admin)
    session.add(u)
    session.commit()
    return u.id


def _tok(client, name: str) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": name, "password": f"pw-{name}"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_kb_isolation_matrix(c, session):
    _user(session, "alice")
    _user(session, "bob")
    ta, tb = _tok(c, "alice"), _tok(c, "bob")

    kb_body = {"name": "shared-name", "description": "x", "embed_model": "bge-large-zh-v1.5"}
    assert c.post("/api/v1/kb", headers=ta, json=kb_body).status_code == 200
    assert c.post("/api/v1/kb", headers=tb, json=kb_body).status_code == 200

    la = {k["name"]: k["id"] for k in c.get("/api/v1/kb", headers=ta).json()}
    lb = {k["name"]: k["id"] for k in c.get("/api/v1/kb", headers=tb).json()}
    assert set(la) == {"shared-name"} and set(lb) == {"shared-name"}
    assert la["shared-name"] != lb["shared-name"]  # 同名双库，物理独立

    assert c.get("/api/v1/kb/shared-name", headers=tb).json()["id"] == lb["shared-name"]
    assert c.delete("/api/v1/kb/shared-name", headers=tb).status_code == 200
    assert c.get("/api/v1/kb/shared-name", headers=ta).status_code == 200  # bob 删的不影响 alice

    root_id = _user(session, "root", admin=True)
    tr = _tok(c, "root")
    names_root = {k["name"] for k in c.get("/api/v1/kb", headers=tr).json()}
    assert "shared-name" in names_root  # admin 全见


def test_conversation_isolation(c, session):
    _user(session, "alice")
    _user(session, "bob")
    ta, tb = _tok(c, "alice"), _tok(c, "bob")
    cid = c.post("/api/v1/conversations", headers=ta, json={"title": "a"}).json()["id"]

    assert c.get(f"/api/v1/conversations/{cid}/messages", headers=tb).status_code == 404
    assert c.delete(f"/api/v1/conversations/{cid}", headers=tb).status_code == 404
    assert c.post("/api/v1/chat", headers=tb,
                  json={"conversation_id": cid, "query": "x", "mode": "rag"}).status_code == 404
    assert {cv["id"] for cv in c.get("/api/v1/conversations", headers=ta).json()} == {cid}
    assert cid not in {cv["id"] for cv in c.get("/api/v1/conversations", headers=tb).json()}


def test_mcp_crud_admin_only(c, session):
    _user(session, "alice")
    ta = _tok(c, "alice")
    body = {"server_name": "fs", "transport": "stdio", "command": "cmd", "args": ["/c", "echo"], "env": {}}
    assert c.post("/api/v1/mcp", headers=ta, json=body).status_code == 403
    assert c.put("/api/v1/mcp/1", headers=ta, json={"enabled": False}).status_code == 403
    assert c.delete("/api/v1/mcp/1", headers=ta).status_code == 403
    assert c.get("/api/v1/mcp", headers=ta).status_code == 200  # 只读可用


def test_mcp_secrets_masked_for_non_admin(c, session):
    # 终审 Critical#1：连接凭据（env/headers/command/args/url/cwd）不得泄露给普通用户
    _user(session, "root", admin=True)
    _user(session, "alice")
    tr, ta = _tok(c, "root"), _tok(c, "alice")
    body = {"server_name": "svc", "transport": "stdio", "command": "npx", "args": ["-y", "pkg"],
            "env": {"GITHUB_TOKEN": "sekret"}, "headers": {"Authorization": "Bearer x"},
            "cwd": "d", "url": None, "timeout": 30, "enabled": True, "description": "d"}
    assert c.post("/api/v1/mcp", headers=tr, json=body).status_code == 200

    masked = c.get("/api/v1/mcp", headers=ta).json()[0]
    for secret_field in ("env_json", "headers_json", "command", "args_json", "url", "cwd"):
        assert secret_field not in masked
    assert masked["server_name"] == "svc" and masked["enabled"] is True  # 可用性信息保留

    full = c.get("/api/v1/mcp", headers=tr).json()[0]
    assert full["env_json"]["GITHUB_TOKEN"] == "sekret"  # admin 全量


def test_admin_own_wins_over_hosted_same_name(c, session):
    # 终审 Important#2：admin 自己的与 0 托管的同名并存时命中自己的，绝不能 409 死锁
    from app.db.models import KB

    aid = _user(session, "root2", admin=True)
    session.add(KB(name="dup", description="hosted", embed_model="e", user_id=0))
    session.add(KB(name="dup", description="own", embed_model="e", user_id=aid))
    session.commit()
    tr = _tok(c, "root2")
    r = c.get("/api/v1/kb/dup", headers=tr)
    assert r.status_code == 200 and r.json()["description"] == "own"
