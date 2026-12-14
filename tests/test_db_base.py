"""PG 数据层切换（plan Task 1）：database_conninfo 派生 + get_engine 方言分支。

纯函数为主：sqlite URL 原样返回 None（无 PG 检查点）；postgresql+psycopg 派生
psycopg 直连 DSN（剥 +psycopg）；URL 里的用户/密码按 config 原样透传（要求配置
侧已 URL 编码，本函数不做二次编码）。get_engine 对 pg URL 不带 sqlite 专属
connect_args、带 pool_pre_ping（产品级：断连自愈）。"""
import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.db.base import database_conninfo, get_engine


def test_conninfo_sqlite_returns_none(settings):
    assert settings.database_url.startswith("sqlite:///")
    assert database_conninfo() is None


def test_conninfo_psycopg_url_stripped(settings, monkeypatch):
    monkeypatch.setattr(settings, "database_url",
                        "postgresql+psycopg://admin:admin@127.0.0.1:5432/ragbase", raising=False)
    assert database_conninfo() == "postgresql://admin:admin@127.0.0.1:5432/ragbase"


def test_conninfo_plain_pg_url_passthrough(settings, monkeypatch):
    monkeypatch.setattr(settings, "database_url",
                        "postgresql://u:pw@db.internal:5433/ragbase", raising=False)
    assert database_conninfo() == "postgresql://u:pw@db.internal:5433/ragbase"


def test_conninfo_url_encoded_password_untouched(settings, monkeypatch):
    """密码含特殊字符时配置侧必须已 URL 编码——派生只剥 +psycopg，不做二次编码。"""
    monkeypatch.setattr(settings, "database_url",
                        "postgresql+psycopg://u:p%40ss%3Aw@127.0.0.1:5432/ragbase", raising=False)
    assert database_conninfo() == "postgresql://u:p%40ss%3Aw@127.0.0.1:5432/ragbase"


def test_engine_pg_branch_pre_ping(settings, monkeypatch):
    monkeypatch.setattr(settings, "database_url",
                        "postgresql+psycopg://admin:admin@127.0.0.1:5432/ragbase", raising=False)
    eng = get_engine()
    try:
        assert eng.url.drivername == "postgresql+psycopg"
        assert eng.dialect.name == "postgresql"
        assert eng.pool._pre_ping is True  # 断连自愈（产品级）
    finally:
        eng.dispose()


def test_engine_sqlite_branch_functional(settings, monkeypatch):
    monkeypatch.setattr(settings, "database_url", "sqlite:///test-engine.db", raising=False)
    eng = get_engine()
    try:
        assert eng.dialect.name == "sqlite"
        with eng.connect() as conn:  # check_same_thread=False 注入后可正常建连查询
            assert conn.execute(text("select 1")).scalar() == 1
    finally:
        eng.dispose()


def test_checkpointer_closer_roundtrip(settings):
    """plan Task 2：init_checkpointer 泛化异步 closer（PG saver 的池/ctx 关闭路径），
    close_checkpointer 优先调 closer；未传 closer 回落 legacy conn 关闭。"""
    import asyncio

    from langgraph.checkpoint.memory import MemorySaver

    from app.agent.graph import close_checkpointer, init_checkpointer

    flags: list[str] = []

    async def closer():
        flags.append("closed")

    async def legacy_conn():
        class _Conn:
            async def close(self):
                flags.append("conn-closed")

        return _Conn()

    async def scenario():
        saver = MemorySaver()
        init_checkpointer(saver, closer=closer)
        await close_checkpointer()
        assert flags == ["closed"], "closer 优先"

        saver2 = MemorySaver()
        init_checkpointer(saver2)  # 旧签名：saver.conn 不存在 → 无 closer 无 conn → 幂等无操作
        await close_checkpointer()
        assert flags == ["closed"], "无 closer 时幂等"

    asyncio.run(scenario())
