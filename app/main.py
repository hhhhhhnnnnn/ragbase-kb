"""FastAPI 应用装配：/health + kb 路由；鉴权中间件为设计非目标，接入时在此添加。"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api.kb import kb_router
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
    return app_
