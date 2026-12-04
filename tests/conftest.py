"""v2 测试基建：配置隔离 + settings/session 夹具。

client 级夹具随 V2-2+ 恢复（当前对话/KB 路由未移植）；鉴权/用户/CLI 测试各自
构造轻量客户端（不 override get_current_user，专测鉴权与管理）。
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.base import Base, get_session
from app.main import create_app


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    """全部测试与本地 config.yaml 隔离：yaml 源指向不存在文件 → 内置默认值。"""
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
def api_client(session):
    """已登录视图：override 会话与身份（admin 主密钥合成身份）——业务路由测试用。"""
    from app.security import Principal, get_current_user

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="api-token", is_admin=True)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def client(session, settings):
    """KB/文件 API 客户端：api_client 全部行为 + FakeEmbedder（摄取链不打真实网络）。

    store_factory 不 override——真实 FaissVectorStore 落在 tmp root，覆盖持久化路径。"""
    from app.api.deps import get_embedder
    from app.security import Principal, get_current_user
    from tests.fakes import FakeEmbedder

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="api-token", is_admin=True)
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    with TestClient(app) as c:
        yield c
