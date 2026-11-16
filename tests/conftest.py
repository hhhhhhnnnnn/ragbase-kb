import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import Base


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
