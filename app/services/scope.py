"""M9b 归属裁决：KB 名寻址（自己 → 0 托管[admin]）与会话归属校验。"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Conversation, KB
from app.security import Principal


def resolve_kb(session: Session, name: str, principal: Principal) -> KB:
    """按名寻址：普通用户仅命中自己的；admin 命中顺序 = 自己的 → 0 托管；跨身份一律 404 不暴露存在性。"""
    rows = session.scalars(select(KB).where(KB.name == name)).all()
    if principal.is_admin:
        own = [r for r in rows if r.user_id == principal.id]
        if own:  # 终审 Important#2：自己命中的绝不让位给托管行（否则 admin 被 409 死锁）
            return own[0]
        pool = [r for r in rows if r.user_id == 0]
    else:
        pool = [r for r in rows if r.user_id == principal.id]
    if not pool:
        raise HTTPException(status_code=404, detail=f"知识库不存在: {name}")
    if len(pool) > 1:
        raise HTTPException(status_code=409, detail=f"同名托管知识库冲突，请清理: {name}")
    return pool[0]


def ensure_conv_owner(conv: Conversation, principal: Principal) -> None:
    """会话归属校验：admin 全放行；普通用户仅自己的（否则 404，不暴露存在性）。"""
    if principal.is_admin or conv.user_id == principal.id:
        return
    raise HTTPException(status_code=404, detail=f"会话不存在: {conv.id}")
