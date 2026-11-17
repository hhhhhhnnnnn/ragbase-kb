"""日志：loguru 双 sink（控制台 + 文件），文件按名称区分、10MB 轮转。"""
from __future__ import annotations

import sys

from loguru import logger

from app.core.config import get_settings

_configured = False
_configured_console=False
_configured_files: set[str]=set()


def get_logger(name: str)->"Logger":
    global _configured_console
    settings=get_settings()

    if not _configured_console:
        logger.remove()

        logger.add(
            sys.stderr,
            level=settings.log_level,
        )
        _configured_console=True

    if name not in _configured_files:
        logger.add(
           settings.logs_dir /f"{name}.log",
            level=settings.log_level,
            rotation="10 MB",
            retention=5,
            enqueue=False,
            filter=lambda record,_name=name: record["extra"].get("name") == _name
        )
        _configured_files.add(name)
    return logger.bind(name=name)