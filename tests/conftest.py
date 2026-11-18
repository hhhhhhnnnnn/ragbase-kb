import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import Base, get_session
from app.main import create_app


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
    from tests.fakes import FakeChat, FakeEmbedder

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    app.dependency_overrides[get_llm] = lambda: FakeChat()
    with TestClient(app) as c:
        yield c
