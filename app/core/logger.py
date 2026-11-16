"""日志：loguru 双 sink（控制台 + 文件），文件按名称区分、10MB 轮转。"""
from __future__ import annotations

import sys

from loguru import logger

from app.core.config import get_settings

_configured = False


def get_logger(name: str):
    global _configured
    if not _configured:
        settings = get_settings()
        settings.logs_dir.mkdir(parents=True, exist_ok=True)
        logger.remove()
        logger.add(sys.stderr, level=settings.log_level)
        logger.add(
            settings.logs_dir / f"{name}.log",
            level=settings.log_level,
            rotation="10 MB",
            retention=5,
            enqueue=True,
        )
        _configured = True
    return logger
