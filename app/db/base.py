"""SQLAlchemy 2.0 引擎与会话：按 URL 缓存的 engine + FastAPI 依赖 get_session + M8 迁移化 init_db。"""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Optional

from loguru import logger
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session

from app.core.config import PROJECT_ROOT, get_settings


class Base(DeclarativeBase):
    pass


_engine: Optional[Engine] = None
_engine_url: str = ""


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


def database_conninfo() -> Optional[str]:
    """PG 数据层（plan Task 1）：psycopg 直连 DSN——`postgresql+psycopg://` 剥成
    `postgresql://`，其余 pg URL 原样；sqlite 返回 None（检查点无 PG 通道）。
    URL 里的用户/密码要求配置侧已 URL 编码，此处不做二次编码。"""
    url = _resolve_database_url()
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url[len("postgresql+psycopg://"):]
    if url.startswith("postgresql"):
        return url
    return None


def get_engine() -> Engine:
    """按解析后的 URL 缓存 engine——同进程多 URL（测试 tmp root）互不串扰，真实应用单 URL 单 engine。"""
    global _engine, _engine_url
    url = _resolve_database_url()
    if _engine is None or _engine_url != url:
        kwargs = {}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        elif url.startswith("postgresql"):
            kwargs["pool_pre_ping"] = True  # 产品级：断连自愈
        _engine = create_engine(url, **kwargs)
        _engine_url = url
    return _engine


def _alembic_ready() -> bool:
    ini = PROJECT_ROOT / "alembic.ini"
    return ini.is_file() and (PROJECT_ROOT / "migrations" / "env.py").is_file()


def _alembic_command():
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    return command, cfg


def _has_version_table(engine: Engine) -> bool:
    import sqlalchemy as sa

    return sa.inspect(engine).has_table("alembic_version")


def init_db() -> None:
    """M8 三态：有版本表 → upgrade head；无版本表（全新/存量旧库）→ create_all + stamp head。

    失败语义（终审 Important#1，裁定覆盖计划"init_db 永不抛"约束）：
    - alembic 骨架缺失 / alembic 不可安装（环境性缺失）→ warning + 裸 create_all，保证本地可启动
    - 有版本表的库迁移失败 → **fail-fast 向上抛**，绝不带旧/半迁移 schema 静默继续运行
    - stamp 失败 → 仅告警（create_all 已是最新 schema，下次启动会重试 stamp）
    """
    import app.db.models  # noqa: F401  确保全部表已注册到 metadata

    engine = get_engine()
    if not _alembic_ready():
        logger.warning("alembic 骨架缺失（alembic.ini/migrations），回退裸 create_all")
        Base.metadata.create_all(engine)
        return
    try:
        command, cfg = _alembic_command()
    except Exception as exc:  # alembic 未安装等环境性缺失
        logger.warning(f"alembic 不可用（{exc}），回退裸 create_all")
        Base.metadata.create_all(engine)
        return
    if _has_version_table(engine):
        command.upgrade(cfg, "head")  # 迁移失败直接抛——阻断启动而非静默降级
        logger.info("数据库已升级到最新迁移（alembic upgrade head）")
    else:
        Base.metadata.create_all(engine)
        try:
            command.stamp(cfg, "head")
            logger.info("数据库初始化完成并标记为最新迁移版本（stamp head）")
        except Exception as exc:
            logger.warning(f"stamp head 失败（schema 已最新，下次启动重试）: {exc}")


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
