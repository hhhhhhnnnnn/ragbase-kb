"""产品级启动入口（PG 切换 plan Task 2）：Windows 下 uvicorn 的 `python -m uvicorn`
入口先建 Proactor 循环、后导入 app——psycopg async 在 Proactor 上不可用（官方限制），
策略修正在那里为时已晚。此入口在 `uvicorn.run`（asyncio.run）之前把策略设为 Selector。

用法：.venv\\Scripts\\python.exe scripts\\run_server.py   （host/port 读 config.yaml）
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def selector_loop_factory(use_subprocess: bool = False) -> asyncio.AbstractEventLoop:
    """uvicorn 0.56 在 win32 非 reload 下硬编码返回 ProactorEventLoop（psycopg async
    不可用）。经 Config.get_loop_factory 的导入路径通道直接提供 Selector 循环工厂。"""
    return asyncio.SelectorEventLoop()


import uvicorn

if __name__ == "__main__":
    from app.core.config import get_settings

    s = get_settings()
    uvicorn.run("app.main:create_app", host=s.api_host, port=s.api_port,
                loop="scripts.run_server:selector_loop_factory")
