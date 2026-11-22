"""FastAPI 应用装配：/health + kb 路由；鉴权中间件为设计非目标，接入时在此添加。"""
from __future__ import annotations

from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app import __version__
from app.api.chat import chat_router
from app.api.conversations import conversations_router
from app.api.files import files_router
from app.api.kb import kb_router
from app.api.mcp import mcp_router
from app.db.base import init_db


@asynccontextmanager
async def lifespan(app_: FastAPI):
    init_db()
    yield


def create_app() -> FastAPI:
    app_ = FastAPI(title="ragbase", version=__version__, lifespan=lifespan)

    @app_.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    app_.include_router(kb_router)
    app_.include_router(files_router)
    app_.include_router(conversations_router)
    app_.include_router(chat_router)
    app_.include_router(mcp_router)
    return app_


if __name__ == "__main__":
    uvicorn.run("app.main:create_app", host="0.0.0.0", port=8000, reload=True)
