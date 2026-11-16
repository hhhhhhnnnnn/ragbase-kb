import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import KB, MCPConnection


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/t.db")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_create_all_six_tables(session):
    names = set()
    with session.bind.connect() as c:
        names = {r[0] for r in c.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"kb", "kb_file", "kb_chunk", "conversation", "message",
            "mcp_connection"} <= names


def test_kb_name_unique(session):
    session.add(KB(name="samples", description="", embed_model="bge-large-zh-v1.5"))
    session.commit()
    session.add(KB(name="samples", description="", embed_model="bge-large-zh-v1.5"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_kb_columns_roundtrip(session):
    session.add(KB(name="中文库", description="d", embed_model="bge"))
    session.commit()
    kb = session.execute(select(KB)).scalar_one()
    assert kb.name == "中文库" and kb.id == 1 and kb.create_time is not None


def test_mcp_connection_server_name_unique(session):
    session.add(MCPConnection(server_name="github", transport="stdio", enabled=True))
    session.commit()
    session.add(MCPConnection(server_name="github", transport="sse", enabled=True))
    with pytest.raises(IntegrityError):
        session.commit()
