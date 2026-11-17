import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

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
def client(settings):
    engine = create_engine(
        f"sqlite:///{settings.root}/api.db",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    def _override():
        with Session(engine) as s:
            yield s

    from app.api.deps import get_embedder
    from tests.fakes import FakeEmbedder

    app = create_app()
    app.dependency_overrides[get_session] = _override
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    with TestClient(app) as c:
        yield c
