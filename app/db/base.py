"""SQLAlchemy 2.0 引擎与会话：惰性单例 engine + FastAPI 依赖 get_session。"""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_engine: Optional[Engine] = None


def _resolve_database_url() -> str:
    """sqlite 相对路径相对 root 解析，不随进程 cwd 漂移。"""
    url = get_settings().database_url
    prefix = "sqlite:///"
    if url.startswith(prefix):
        raw = url[len(prefix):]
        if raw and not Path(raw).is_absolute():
            resolved = (get_settings().root / raw).resolve()
            url = prefix + resolved.as_posix()
    return url


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        url = _resolve_database_url()
        kwargs = {}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        _engine = create_engine(url, **kwargs)
    return _engine


def init_db() -> None:
    import app.db.models  # noqa: F401  确保全部表已注册到 metadata

    Base.metadata.create_all(get_engine())


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
