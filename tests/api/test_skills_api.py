"""Skills CRUD API 测试（P3 计划 Task 5/6）。

Task 5：Skill 模型——同用户名唯一（复合唯一约束）、user_id=0 系统托管池
（api_token 免登录通道）、enabled 默认开。Task 6 续写 API 契约用例。
"""
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.models import Skill


@pytest.fixture()
def two_skills(session):
    session.add_all([
        Skill(user_id=1, name="deploy", description="部署排障", content="## 排查\n1. 端口"),
        Skill(user_id=1, name="weekly", description="周报生成", content="三段式"),
    ])
    session.commit()


def test_unique_name_per_user(session):
    """同 (user_id, name) 第二行触发复合唯一约束。"""
    session.add(Skill(user_id=1, name="deploy", content="a"))
    session.commit()
    session.add(Skill(user_id=1, name="deploy", content="b"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_same_name_across_users_allowed(session):
    """不同 user_id 同名互不冲突（own 隔离的数据面）。"""
    session.add_all([
        Skill(user_id=1, name="deploy", content="a"),
        Skill(user_id=2, name="deploy", content="b"),
    ])
    session.commit()
    names = {s.user_id: s.name for s in session.scalars(select(Skill)).all()}
    assert names == {1: "deploy", 2: "deploy"}


def test_system_pool_user_zero_allowed(session):
    """user_id=0 = 系统托管池（api_token 合成 admin 的归属），合法插入。"""
    session.add(Skill(user_id=0, name="shared", description="免登录共享", content="x"))
    session.commit()
    row = session.scalar(select(Skill).where(Skill.user_id == 0))
    assert row is not None and row.enabled is True


# ── Task 6：CRUD API 契约 ─────────────────────────────────────────────────

BASE = "/api/v1/skills"
CREATE = {"name": "deploy-runbook", "description": "部署排障", "content": "## 排查\n1. 端口"}


@pytest.fixture()
def other_client(session):
    """另一个登录用户（id=2）：own 隔离测试用。"""
    from fastapi.testclient import TestClient

    from app.db.base import get_session
    from app.main import create_app
    from app.security import Principal, get_current_user

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=2, username="bob", is_admin=False)
    with TestClient(app) as c:
        yield c


def test_crud_roundtrip(api_client):
    r = api_client.post(BASE, json=CREATE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "deploy-runbook" and body["enabled"] is True and "排查" in body["content"]

    assert [s["name"] for s in api_client.get(BASE).json()] == ["deploy-runbook"]

    r = api_client.put(f"{BASE}/{body['id']}", json={"description": "部署排障 v2"})
    assert r.status_code == 200 and r.json()["description"] == "部署排障 v2"

    r = api_client.patch(f"{BASE}/{body['id']}/enabled", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False

    assert api_client.delete(f"{BASE}/{body['id']}").status_code == 200
    assert api_client.get(f"{BASE}/{body['id']}").status_code == 404


def test_enabled_patch_flips(api_client):
    sid = api_client.post(BASE, json=CREATE).json()["id"]
    assert api_client.patch(f"{BASE}/{sid}/enabled", json={"enabled": False}).json()["enabled"] is False
    assert api_client.patch(f"{BASE}/{sid}/enabled", json={"enabled": True}).json()["enabled"] is True


def test_duplicate_name_409(api_client):
    api_client.post(BASE, json=CREATE)
    r = api_client.post(BASE, json=CREATE)
    assert r.status_code == 409 and "deploy-runbook" in r.json()["detail"]


def test_content_over_limit_422(api_client):
    r = api_client.post(BASE, json={**CREATE, "content": "x" * 32_001})
    assert r.status_code == 422


def test_name_pattern_422(api_client):
    for bad in ("bad/name", "空 格", "a" * 65):
        r = api_client.post(BASE, json={**CREATE, "name": bad})
        assert r.status_code == 422, f"name={bad!r} 应 422"


def test_other_users_skill_is_404(api_client, other_client):
    sid = api_client.post(BASE, json=CREATE).json()["id"]
    assert other_client.get(f"{BASE}/{sid}").status_code == 404, "他人技能 GET 404 不暴露存在性"
    assert other_client.put(f"{BASE}/{sid}", json={"description": "劫持"}).status_code == 404
    assert other_client.delete(f"{BASE}/{sid}").status_code == 404
    assert other_client.get(BASE).json() == [], "他人技能不出现在自己列表"


def test_api_token_principal_uses_system_pool(api_client):
    """conftest api_client 即合成 admin（id=0）：创建归 user_id=0 共享池，同账号可见。"""
    sid = api_client.post(BASE, json=CREATE).json()["id"]
    row = api_client.get(f"{BASE}/{sid}").json()
    assert row["id"] == sid  # 同一 principal（id=0）own 命中
    assert api_client.get(BASE).json()[0]["id"] == sid


def test_create_with_enabled_false(api_client):
    """终审 I1：创建可带初值 enabled（对话框开关不再是 no-op）。"""
    r = api_client.post(BASE, json={**CREATE, "enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    sid = r.json()["id"]
    assert api_client.patch(f"{BASE}/{sid}/enabled", json={"enabled": True}).json()["enabled"] is True


def test_update_accepts_enabled(api_client):
    sid = api_client.post(BASE, json=CREATE).json()["id"]
    r = api_client.put(f"{BASE}/{sid}", json={"enabled": False, "description": "d2"})
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["description"] == "d2"


def test_update_explicit_null_is_422(api_client):
    """终审 I2：显式 null 不得写非空列（曾落 IntegrityError 被误报 409）。"""
    sid = api_client.post(BASE, json=CREATE).json()["id"]
    for field in ("name", "description", "content"):
        r = api_client.put(f"{BASE}/{sid}", json={field: None})
        assert r.status_code == 422, f"{field}=null 应 422，得到 {r.status_code}"
