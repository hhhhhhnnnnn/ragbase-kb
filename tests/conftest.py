import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.base import Base, get_session
from app.main import create_app


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    """全部测试与开发者本地 config.yaml 隔离：yaml 源指向不存在的文件 → 内置默认值生效。

    （config.yaml 是固定路径加载的实配置文件——真实凭据写进去后，"默认值断言"
    类测试会被本地配置击穿；任何本地改动也不应影响测试结果。根因修复而非逐个测试打补丁。）"""
    monkeypatch.setitem(Settings.model_config, "yaml_file", tmp_path / "no-config.yaml")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


@pytest.fixture()
def session(settings):
    engine = create_engine(f"sqlite:///{settings.root}/test.db")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture()
def client(session):
    """API 测试客户端：与 session fixture 共用同一个 Session，
    保证测试内直插的行对路由可见（同一事务视图）。"""
    from app.api.deps import get_embedder, get_llm
    from app.security import Principal, get_current_user
    from tests.fakes import FakeChat, FakeEmbedder

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    app.dependency_overrides[get_llm] = lambda: FakeChat()
    # M9：旧测试统一以 admin 主密钥身份运行（职责隔离，鉴权本身由 test_auth_api 专测）
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="api-token", is_admin=True)
    with TestClient(app) as c:
        yield c
