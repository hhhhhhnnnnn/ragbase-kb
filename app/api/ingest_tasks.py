"""P1 异步摄取任务注册表：上传立即返回 pending，后台线程池摄取（设计 §4.1）。

单进程假设（run_server.py）：注册表/锁均为进程内存态，不做跨进程恢复。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

import asyncio
from loguru import logger
from sqlalchemy.orm import Session

from app.db.base import get_engine
from app.db.models import KB, KBFile
from app.services import ingest_service as ing

# 摄取串行锁：worker 线程内阻塞等待（事件循环不受阻；跨事件循环安全）
_MUTEX = threading.Lock()
# 注册表锁：sync 路由线程查询与事件循环 register/pop 并发（终审 Important#4）
_REG_LOCK = threading.Lock()


@dataclass
class _Entry:
    kb_id: int
    task: "asyncio.Task"


_registry: dict[int, _Entry] = {}


def session_factory() -> Session:
    """后台任务专用会话工厂——默认走应用引擎；测试 monkeypatch 覆盖。"""
    return Session(get_engine())


def register(file_id: int, kb_id: int, task: "asyncio.Task") -> None:
    with _REG_LOCK:
        _registry[file_id] = _Entry(kb_id=kb_id, task=task)


def pop(file_id: int) -> None:
    with _REG_LOCK:
        _registry.pop(file_id, None)


def has_active(file_id: int) -> bool:
    with _REG_LOCK:
        return file_id in _registry


def has_active_for_kb(kb_id: int) -> bool:
    with _REG_LOCK:
        return any(e.kb_id == kb_id for e in _registry.values())


def _mark_failed(file_id: int, exc: Exception) -> None:
    """后台任务在 ingest_file 之前/之外失败（store 构造、会话异常等）→
    兜底把行落 failed（终审 Important#3）：否则行永挂非终态，前端无限轮询。"""
    try:
        with session_factory() as session:
            f = session.get(KBFile, file_id)
            if f is not None and f.status not in ("success", "failed"):
                f.status = "failed"
                f.error_msg = f"后台摄取异常: {type(exc).__name__}: {exc}"[:500]
                session.commit()
    except Exception:
        logger.error("失败状态落库失败 file_id={}——行将保持非终态，可重新索引重试", file_id)


# ── 后台摄取协程（files.py 上传路由 spawn） ──

def _sync_ingest(file_id: int, kb_id: int, embedder, store_factory) -> None:
    """worker 线程内执行：独立会话重取 KB/KBFile（注册期间可能已被并发删除）；
    store 在 worker 线程内构造（终审 Important#1：FaissVectorStore.__init__ 同步
    读 FAISS 索引，不得阻塞事件循环；构造异常走 run_ingest 失败落库）。"""
    with _MUTEX:  # 设计 §4.1：摄取串行化
        with session_factory() as session:
            kb = session.get(KB, kb_id)
            f = session.get(KBFile, file_id)
            if kb is None or f is None:
                return  # 并发删除先到——无事可做
            store = store_factory(kb.id)
            ing.ingest_file(session, kb, f, embedder=embedder, store=store)


async def run_ingest(file_id: int, kb_id: int, embedder, store_factory) -> None:
    try:
        await asyncio.to_thread(_sync_ingest, file_id, kb_id, embedder, store_factory)
    except Exception as exc:
        # ingest_file 自身失败已落 failed + error_msg；store 构造/会话异常在此兜底
        logger.exception("后台摄取异常 file_id={}（兜底落 failed，可重新索引重试）", file_id)
        await asyncio.to_thread(_mark_failed, file_id, exc)
    finally:
        pop(file_id)


def spawn(file_id: int, kb_id: int, embedder, store_factory) -> "asyncio.Task":
    """创建后台摄取任务并注册（供并发操作 409 检查）。"""
    task = asyncio.create_task(run_ingest(file_id, kb_id, embedder, store_factory))
    register(file_id, kb_id, task)
    return task
