"""ragbase v2.0 FastAPI 壳：health + 鉴权/用户/KB/文件/MCP/会话/对话路由 + lifespan + aiui 静态伺服。"""
from __future__ import annotations

import asyncio
import sys
from contextlib import asynccontextmanager

if sys.platform == "win32":
    # psycopg AsyncConnection 在 Windows 默认 ProactorEventLoop 上不可用（官方限制，
    # PG 切换 plan Task 2 实测）——Selector 循环是 psycopg async + uvicorn 的既定解法；
    # 服务运行不使用依赖 Proactor 的子进程能力（不带 --reload）。
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import uvicorn
from fastapi import Depends, FastAPI
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
import aiosqlite
from sqlalchemy.orm import Session

from app import __version__
from app.agent.graph import init_checkpointer, close_checkpointer
from app.api.auth import auth_router
from app.api.chat import chat_router
from app.api.conversations import conversations_router
from app.api.files import files_router
from app.api.kb import kb_router
from app.api.mcp import mcp_router
from app.api.skills import skills_router
from app.api.users import users_router
from app.db.base import get_engine, init_db
from app.security import get_current_user
from app.core.config import get_settings


@asynccontextmanager
async def lifespan(app_: FastAPI):
    init_db()
    if get_settings().vector_backend == "pgvector":
        # P2 终审 I2：pgvector 后端启动守卫——扩展/表/列维度缺失即快速失败并指路
        from app.rag.vectorstore_pg import ensure_ready

        ensure_ready(get_engine(), get_settings().embedding_dim)
    from app.services.storage_service import migrate_storage_dirs

    with Session(get_engine()) as _s:
        migrate_storage_dirs(_s)  # 存量 {name} 目录 → {kb.id}，幂等；失败快失败

    data_dir = get_settings().data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    if get_settings().database_url.startswith("postgresql"):
        # PG 数据层（plan Task 2）：官方 AsyncPostgresSaver——setup() 幂等建检查点表；
        # 关闭经 closer 释放 from_conn_string 的 ctx/连接池（graph.close_checkpointer）。
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        from app.db.base import database_conninfo

        conninfo = database_conninfo()
        if not conninfo:
            raise RuntimeError("database_url 为 postgresql 但 conninfo 派生失败（检查 URL）")
        # P4 E2E 实测（p4-agents 账本 T9 Ruling）：uvicorn ≥0.56 在 win32 的 loop factory
        # 硬编码 ProactorEventLoop，且循环创建早于 app 导入——main.py 顶部的 Selector
        # 策略来不及生效，psycopg async 直接 InterfaceError（被 uvicorn 吞成 exit 3）。
        # 正确启动方式 = scripts/serve.py（策略先于循环）；此处早失败并指路，不再静默。
        loop = asyncio.get_running_loop()
        if sys.platform == "win32" and "ProactorEventLoop" in type(loop).__name__:
            raise RuntimeError(
                "psycopg async 需要 Selector 事件循环：请用 scripts/serve.py 启动"
                "（python -m uvicorn 在 Windows 上创建 Proactor 循环，早于本 app 的策略设置）"
            )
        saver_ctx = AsyncPostgresSaver.from_conn_string(conninfo)
        saver = await saver_ctx.__aenter__()
        await saver.setup()

        async def _close_pg():
            await saver_ctx.__aexit__(None, None, None)

        init_checkpointer(saver, closer=_close_pg)
    else:
        conn = await aiosqlite.connect(str(data_dir / "checkpoints.db"))
        init_checkpointer(AsyncSqliteSaver(conn))

    try:
        yield
    finally:
        await close_checkpointer()


def create_app() -> FastAPI:
    # 终审 P1 Ruling：全局 dependencies 与 WebSocket scope 不兼容（get_current_user 的
    # Request 参数在 WS 握手无法解析）——改为逐 include 挂同一依赖（auth.py 的 login
    # 本就豁免；aiui/ws 各自有路由级/握手鉴权）。401 语义逐路由保持，测试双向钉住。
    from fastapi import Request  # noqa: F401  (保持原 import 语义)

    app_ = FastAPI(
        title="ragbase",
        version=__version__,
        lifespan=lifespan,
    )

    @app_.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    _guard = [Depends(get_current_user)]
    app_.include_router(auth_router, dependencies=_guard)
    app_.include_router(users_router, dependencies=_guard)
    app_.include_router(kb_router, dependencies=_guard)
    app_.include_router(files_router, dependencies=_guard)
    app_.include_router(mcp_router, dependencies=_guard)
    app_.include_router(skills_router, dependencies=_guard)
    from app.api.agents import agents_router

    app_.include_router(agents_router, dependencies=_guard)  # P4：自定义智能体 /api/v1/agents
    app_.include_router(conversations_router, dependencies=_guard)
    app_.include_router(chat_router, dependencies=_guard)
    from app.api.runs import runs_router

    app_.include_router(runs_router, dependencies=_guard)  # run-ledger：/api/runs*
    # M10c(aiui)：契约路由（具体路径）最先注册；P3 起 legacy web/ 前端已删除，
    # 未匹配 GET 全部由 aiui SPA 兜底（"/" 出注入 HTML，深链回退）。
    from app.aiui import aiui_router
    from app.aiui.static_ui import register_aiui_static
    from app.aiui.ws import ws_router

    app_.include_router(aiui_router)
    app_.include_router(ws_router)  # M10c-P1：WS 通道（/api/chat/ws）
    register_aiui_static(app_)
    return app_


if __name__ == "__main__":
    from app.core.config import get_settings

    _s = get_settings()
    uvicorn.run("app.main:create_app", host=_s.api_host, port=_s.api_port)
