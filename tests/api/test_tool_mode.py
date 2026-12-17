"""工具权限三档模式（view/ask/allow）——plan 2026-12-17 逐任务追加。

模式真源 = conversation.tool_mode（默认 'ask' = 现状行为）；请求显式传入即持久化会话列。
"""
from pathlib import Path

import sqlalchemy as sa


def test_new_conversation_defaults_to_ask(session):
    from app.db.models import Conversation

    conv = Conversation(title="t")
    session.add(conv)
    session.commit()
    assert conv.tool_mode == "ask"


def _alembic_config():
    from alembic.config import Config

    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    return cfg


def _db_path():
    from app.db.base import _resolve_database_url

    url = _resolve_database_url()
    assert url.startswith("sqlite:///")
    return Path(url.removeprefix("sqlite:///"))


def _conv_columns(db: Path) -> dict[str, dict]:
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    insp = sa.inspect(engine)
    cols = {c["name"]: c for c in insp.get_columns("conversation")}
    engine.dispose()
    return cols


def _conv_ddl(db: Path) -> str:
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    with engine.connect() as conn:
        ddl = conn.execute(
            sa.text("SELECT sql FROM sqlite_master WHERE name = 'conversation'")
        ).scalar()
    engine.dispose()
    return ddl or ""


def test_migration_up_adds_tool_mode_with_server_default(tmp_path, monkeypatch):
    """迁移接在 run-ledger（e6f7a8b9c0d1）之后：up 出列带 server_default='ask'，down 列消失。"""
    from alembic import command

    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = _alembic_config()
    command.upgrade(cfg, "e6f7a8b9c0d1")  # run-ledger 后、本迁移前的基线
    assert "tool_mode" not in _conv_columns(_db_path())

    command.upgrade(cfg, "head")
    col = _conv_columns(_db_path())["tool_mode"]
    assert col["nullable"] is False
    # server_default 用 sqlite_master 的 DDL 校验（sqlite inspector 不稳定暴露 dflt_value）
    ddl = _conv_ddl(_db_path())
    assert "DEFAULT 'ask'" in ddl and "tool_mode" in ddl

    command.downgrade(cfg, "-1")
    assert "tool_mode" not in _conv_columns(_db_path())
    command.upgrade(cfg, "head")  # 再升回来，为后续用例留 head 态
