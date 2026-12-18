"""P4 智能体 CRUD API 测试（p4-agents 计划 Task 2）。

契约要点：admin 创建恒落共享池（user_id=0，照 kb/attachments 惯例）；普通用户落
自己 id；列表 = own + 共享池；保留字（静态智能体名）与空格名 → 422；kb 归属校验
（普通用户仅可绑自己的库）；PUT 显式 null 除 kb_id/mcp_ids 外一律 422（unbind 与
「全部连接」是合法 null 语义——账本 Ruling）；by-name 解析 own > 共享池。
"""
import pytest
from sqlalchemy import select

from app.db.models import AgentDefinition, KB, MCPConnection, Skill

BASE = "/api/v1/agents"
CREATE = {"name": "财务助手", "description": "财报解读", "mode": "agent"}


@pytest.fixture()
def user_client(session):
    """普通用户（id=1）：归属/可见性测试用。"""
    from fastapi.testclient import TestClient

    from app.db.base import get_session
    from app.main import create_app
    from app.security import Principal, get_current_user

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=1, username="alice", is_admin=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def other_client(session):
    """另一个普通用户（id=2）：own 隔离测试用。"""
    from fastapi.testclient import TestClient

    from app.db.base import get_session
    from app.main import create_app
    from app.security import Principal, get_current_user

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=2, username="bob", is_admin=False)
    with TestClient(app) as c:
        yield c


def _row(session, name: str, user_id: int | None = None) -> AgentDefinition:
    q = select(AgentDefinition).where(AgentDefinition.name == name)
    if user_id is not None:
        q = q.where(AgentDefinition.user_id == user_id)
    return session.scalar(q)


# ── 创建归属 ────────────────────────────────────────────────────────────────


def test_create_normal_user_lands_own_id(user_client, session):
    r = user_client.post(BASE, json=CREATE)
    assert r.status_code == 200, r.text
    assert _row(session, "财务助手", 1) is not None


def test_create_admin_lands_pool(api_client, session):
    r = api_client.post(BASE, json=CREATE)
    assert r.status_code == 200, r.text
    assert _row(session, "财务助手", 0) is not None


# ── 名称规则 ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("reserved", ["知识库问答", "通用智能体"])
def test_reserved_name_422(api_client, reserved):
    assert api_client.post(BASE, json={**CREATE, "name": reserved}).status_code == 422


def test_name_with_space_422(api_client):
    assert api_client.post(BASE, json={**CREATE, "name": "my agent"}).status_code == 422


def test_duplicate_name_409(user_client):
    user_client.post(BASE, json=CREATE)
    r = user_client.post(BASE, json=CREATE)
    assert r.status_code == 409 and "财务助手" in r.json()["detail"]


def test_skill_ids_must_be_caller_owned(user_client, session):
    """P4 终审 Important 6：skill_ids 候选 = 调用者自己的技能——他人技能 id 一律 422
    （否则 AgentOut 回显他人技能名 = 私有元数据枚举）。"""
    from app.db.models import Skill

    foreign = Skill(user_id=9, name="secret-skill", content="x")
    mine = Skill(user_id=1, name="mine-skill", content="x")
    session.add_all([foreign, mine])
    session.commit()
    assert user_client.post(BASE, json={**CREATE, "skill_ids": [foreign.id]}).status_code == 422
    ok = user_client.post(BASE, json={**CREATE, "skill_ids": [mine.id]})
    assert ok.status_code == 200, ok.text
    # PUT 同规则
    aid = ok.json()["id"]
    assert user_client.put(f"{BASE}/{aid}", json={"skill_ids": [foreign.id]}).status_code == 422
    assert user_client.put(f"{BASE}/{aid}", json={"skill_ids": [mine.id]}).status_code == 200


# ── kb 归属校验 ─────────────────────────────────────────────────────────────


def test_kb_bind_rules(user_client, api_client, session):
    own_kb = KB(name="财务库", user_id=1, embed_model="embedding-2")
    other_kb = KB(name="他人库", user_id=9, embed_model="embedding-2")
    session.add_all([own_kb, other_kb])
    session.commit()
    # 普通用户绑自己的库 → ok；绑他人库 → 422；绑托管池（0）→ 422（resolve_kb 同语义）
    ok = user_client.post(BASE, json={**CREATE, "name": "a1", "mode": "rag", "kb_id": own_kb.id})
    assert ok.status_code == 200, ok.text
    assert user_client.post(BASE, json={**CREATE, "name": "a2", "mode": "rag", "kb_id": other_kb.id}).status_code == 422
    # admin 绑任意库 → ok
    assert api_client.post(BASE, json={**CREATE, "name": "a3", "mode": "rag", "kb_id": other_kb.id}).status_code == 200


# ── 列表可见性 ──────────────────────────────────────────────────────────────


def test_list_own_plus_pool(user_client, api_client, other_client):
    user_client.post(BASE, json={**CREATE, "name": "mine"})
    api_client.post(BASE, json={**CREATE, "name": "shared"})
    names = {r["name"] for r in other_client.get(BASE).json()}
    assert names == {"shared"}  # 他人私有不可见，共享池可见
    assert {r["name"] for r in user_client.get(BASE).json()} == {"mine", "shared"}


# ── 读/写归属 ───────────────────────────────────────────────────────────────


def test_read_write_visibility(user_client, api_client, other_client, session):
    mine = user_client.post(BASE, json=CREATE).json()["id"]
    shared = api_client.post(BASE, json={**CREATE, "name": "pub"}).json()["id"]
    # 读：own + 共享池可读；他人私有 404
    assert other_client.get(f"{BASE}/{shared}").status_code == 200
    assert other_client.get(f"{BASE}/{mine}").status_code == 404
    # 写：own 可写；共享池仅 admin 可写；他人私有/共享池(普通用户) 404
    assert other_client.put(f"{BASE}/{mine}", json={"description": "x"}).status_code == 404
    assert user_client.put(f"{BASE}/{shared}", json={"description": "x"}).status_code == 404
    assert api_client.put(f"{BASE}/{shared}", json={"description": "共享池可编辑"}).status_code == 200


def test_put_explicit_null_rules(user_client, session):
    aid = user_client.post(BASE, json=CREATE).json()["id"]
    assert user_client.put(f"{BASE}/{aid}", json={"description": None}).status_code == 422
    assert user_client.put(f"{BASE}/{aid}", json={"name": None}).status_code == 422
    # kb_id=null = 解绑；mcp_ids=null = 全部连接——合法 null 语义
    assert user_client.put(f"{BASE}/{aid}", json={"kb_id": None}).status_code == 200
    assert user_client.put(f"{BASE}/{aid}", json={"mcp_ids": None}).status_code == 200


# ── 删除 + by-name ──────────────────────────────────────────────────────────


def test_delete_then_by_name_404(user_client):
    aid = user_client.post(BASE, json=CREATE).json()["id"]
    assert user_client.delete(f"{BASE}/{aid}").status_code == 200
    assert user_client.get(f"{BASE}/{aid}").status_code == 404
    assert user_client.get(f"{BASE}/by-name/财务助手").status_code == 404


def test_by_name_visibility_and_precedence(user_client, api_client, other_client):
    user_client.post(BASE, json={**CREATE, "name": "dup"})          # own (user 1)
    api_client.post(BASE, json={**CREATE, "name": "dup"})           # pool (user 0)
    api_client.post(BASE, json={**CREATE, "name": "pub"})
    user_client.post(BASE, json={**CREATE, "name": "solo"})         # 仅 user 1 私有
    # own > 共享池：user 1 命中自己的行
    got = user_client.get(f"{BASE}/by-name/dup").json()
    assert got["id"] == _own_id(user_client, "dup")
    # 他人私有 404；共享池 200
    assert other_client.get(f"{BASE}/by-name/solo").status_code == 404
    assert other_client.get(f"{BASE}/by-name/dup").status_code == 200  # 共享池同名行可见
    assert other_client.get(f"{BASE}/by-name/pub").status_code == 200


def test_by_name_disabled_404(user_client, api_client):
    """P4 终审 Important 2：停用 agent 不可经深链新开对话（by-name 只认 enabled）。"""
    api_client.post(BASE, json={**CREATE, "name": "停用家", "enabled": False})
    for c in (user_client, api_client):
        assert c.get(f"{BASE}/by-name/停用家").status_code == 404, "停用 = 深链不可进入"


def _own_id(client, name: str) -> int:
    return next(r["id"] for r in client.get(BASE).json() if r["name"] == name and r["user_id"] == 1)
