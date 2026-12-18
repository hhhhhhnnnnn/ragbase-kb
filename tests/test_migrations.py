"""M8 alembic 三态启动 + baseline 一致性。alembic.ini/migrations 锚项目根，DB 指向 tmp。"""
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.core.config import get_settings
from app.db.base import init_db

TABLES = {"kb", "kb_file", "kb_chunk", "conversation", "message", "mcp_connection", "user"}


def _db_path() -> Path:
    # 必须经 _resolve_database_url 解析（sqlite 相对路径相对 root，而非 cwd）
    from app.db.base import _resolve_database_url

    url = _resolve_database_url()
    assert url.startswith("sqlite:///")
    return Path(url.removeprefix("sqlite:///"))


def _table_names(db: Path) -> set[str]:
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        ).fetchall()
    engine.dispose()
    return {r[0] for r in rows}


def _schema_of(db: Path) -> dict[str, list[tuple]]:
    """逐表列指纹：[(列名, 类型, nullable), ...]——比表名更强的防漂移断言（终审 Important#2）。"""
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    insp = sa.inspect(engine)
    out: dict[str, list[tuple]] = {}
    for t in insp.get_table_names():
        cols = [(c["name"], str(c["type"]), bool(c["nullable"])) for c in insp.get_columns(t)]
        out[t] = sorted(cols)
    engine.dispose()
    return out


def _alembic_config():
    from alembic.config import Config

    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    return cfg


def test_fresh_db_creates_and_stamps_head(tmp_path, monkeypatch):
    # 全新库：create_all + stamp head（即最新 schema），且幂等
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    init_db()
    names = _table_names(_db_path())
    assert TABLES <= names
    assert "alembic_version" in names
    init_db()  # 再跑一次不炸（有版本 → upgrade head 空转）


def test_baseline_matches_create_all(tmp_path, monkeypatch):
    # 一致性：create_all 版库 与 alembic upgrade head 版库 逐表列指纹必须一致（防漂移，终审 Important#2）
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path / "a"))
    get_settings.cache_clear()
    init_db()
    names_a = _table_names(_db_path())
    schema_a = _schema_of(_db_path())

    (tmp_path / "b").mkdir()
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path / "b"))
    get_settings.cache_clear()
    from alembic import command

    command.upgrade(_alembic_config(), "head")
    names_b = _table_names(_db_path())
    assert names_a == names_b, f"漂移！create_all={names_a - names_b} upgrade={names_b - names_a}"
    schema_b = _schema_of(_db_path())
    assert schema_a == schema_b, (
        f"列指纹漂移！仅 create_all 有: { {k: v for k, v in schema_a.items() if schema_b.get(k) != v} }；"
        f"仅 upgrade 有: { {k: v for k, v in schema_b.items() if schema_a.get(k) != v} }"
    )


def test_legacy_db_gets_stamped(tmp_path, monkeypatch):
    # 存量库（有业务表、无 alembic_version）→ 自动 stamp，数据不动
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    init_db()  # 先造出带版本库
    db = _db_path()
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    with engine.begin() as conn:
        conn.execute(sa.text("DROP TABLE alembic_version"))
    engine.dispose()
    assert "alembic_version" not in _table_names(db)

    init_db()  # 三态判定：无版本 → 补 stamp
    assert "alembic_version" in _table_names(db)
    assert TABLES <= _table_names(db)


def test_degrades_without_alembic_skeleton(tmp_path, monkeypatch):
    # 降级：alembic 骨架缺失（ini/migrations 不在）→ warning + 裸 create_all，仍建出 6 表、不 stamp
    import app.db.base as base

    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    fake_root = tmp_path / "elsewhere"
    fake_root.mkdir()
    monkeypatch.setattr(base, "PROJECT_ROOT", fake_root)
    init_db()
    names = _table_names(_db_path())
    assert TABLES <= names
    assert "alembic_version" not in names


def test_upgrade_failure_blocks_startup(tmp_path, monkeypatch):
    # 终审 Important#1：有版本表的库迁移失败必须 fail-fast 阻断启动，
    # 不能静默回退 create_all 带旧/半迁移 schema 继续跑（那是承诺失效的静默降级）
    import app.db.base as base

    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    init_db()  # 先造出带版本库

    def broken_command():
        class FakeCommand:
            def upgrade(self, *args, **kwargs):
                raise RuntimeError("模拟迁移半途失败")

            def stamp(self, *args, **kwargs):
                raise AssertionError("upgrade 失败路径不应走到 stamp")

        return FakeCommand(), None

    monkeypatch.setattr(base, "_alembic_command", broken_command)
    with pytest.raises(RuntimeError, match="模拟迁移半途失败"):
        init_db()


def test_stamp_failure_warns_but_starts(tmp_path, monkeypatch):
    # 全新/存量路径：stamp 失败只告警不阻断（create_all 已是最新 schema，下次启动会重试 stamp）
    import app.db.base as base

    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()

    def broken_command():
        class FakeCommand:
            def upgrade(self, *args, **kwargs):
                raise AssertionError("无版本表路径不应走到 upgrade")

            def stamp(self, *args, **kwargs):
                raise RuntimeError("模拟 stamp 失败")

        return FakeCommand(), None

    monkeypatch.setattr(base, "_alembic_command", broken_command)
    init_db()  # 不应抛
    assert TABLES <= _table_names(_db_path())


def test_agent_definitions_migration(tmp_path, monkeypatch):
    # P4（p4-agents 计划 Task 1）：agent_definitions 表 + conversation.agent_id 列——up/down 可逆
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    from alembic import command

    command.upgrade(_alembic_config(), "head")
    db = _db_path()
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    insp = sa.inspect(engine)
    names = set(insp.get_table_names())
    assert "agent_definitions" in names, "升级后应有 agent_definitions 表"
    cols = {c["name"]: c for c in insp.get_columns("agent_definitions")}
    conv_cols = {c["name"] for c in insp.get_columns("conversation")}
    engine.dispose()
    assert {"id", "user_id", "name", "description", "system_prompt", "mode", "kb_id",
            "skill_ids", "mcp_ids", "enabled", "create_time", "update_time"} <= set(cols)
    assert "agent_id" in conv_cols

    command.downgrade(_alembic_config(), "-1")
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    insp = sa.inspect(engine)
    names = set(insp.get_table_names())
    conv_cols = {c["name"] for c in insp.get_columns("conversation")}
    engine.dispose()
    assert "agent_definitions" not in names
    assert "agent_id" not in conv_cols

    command.upgrade(_alembic_config(), "head")  # 再升回来：down/up 可逆闭环
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    insp = sa.inspect(engine)
    assert "agent_definitions" in set(insp.get_table_names())
    assert "agent_id" in {c["name"] for c in insp.get_columns("conversation")}
    engine.dispose()
