"""FastAPI 应用装配：/health + 各业务路由 + M7 极简鉴权（全局依赖，仅拦 /api/*）+ 前端静态挂载。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from app import __version__
from app.api.auth import auth_router
from app.api.chat import chat_router
from app.api.conversations import conversations_router
from app.api.deps import get_embedder  # noqa: F401  deps 其余工厂按路由按需注入
from app.api.files import files_router
from app.api.kb import kb_router
from app.api.mcp import mcp_router
from app.api.users import users_router
from app.db.base import get_engine, init_db
from app.security import get_current_user

# M6：前端构建产物（npm run build 生成）。存在才挂载——纯 API 部署行为不变。
_WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


class SpaStaticFiles(StaticFiles):
    """SPA fallback：未命中静态文件且非 /api 路径 → 返回 index.html（前端路由刷新不 404）。
    注意 StaticFiles 未命中是抛 HTTPException(404)，不是返回 404 响应。"""

    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:  # starlette 的，不是 fastapi 子类
            if exc.status_code == 404 and not path.startswith("api"):
                return await super().get_response("index.html", scope)
            raise


@asynccontextmanager
async def lifespan(app_: FastAPI):
    init_db()
    from app.services.storage_service import migrate_storage_dirs

    with Session(get_engine()) as _s:
        migrate_storage_dirs(_s)  # M9b：存量 {name} 目录 → {kb.id}，幂等
    yield


def create_app() -> FastAPI:
    app_ = FastAPI(
        title="ragbase",
        version=__version__,
        lifespan=lifespan,
        dependencies=[Depends(get_current_user)],  # M9：全局鉴权（api_token 主密钥或 JWT），仅拦 /api/*
    )

    @app_.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    app_.include_router(auth_router)
    app_.include_router(users_router)
    app_.include_router(kb_router)
    app_.include_router(files_router)
    app_.include_router(conversations_router)
    app_.include_router(chat_router)
    app_.include_router(mcp_router)
    if _WEB_DIST.exists():  # API 路由全部在前；dist 不存在（纯 API 部署）完全不挂载
        app_.mount("/", SpaStaticFiles(directory=str(_WEB_DIST), html=True), name="web")
    return app_


if __name__ == "__main__":
    # 从配置读取绑定地址/端口（本地手动启动用；生产建议直接 uvicorn 命令行）
    from app.core.config import get_settings

    _s = get_settings()
    uvicorn.run("app.main:create_app", host=_s.api_host, port=_s.api_port)
