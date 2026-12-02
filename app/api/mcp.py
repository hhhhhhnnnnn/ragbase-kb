"""MCP 连接配置路由：M9 裁定——连接为 admin 托管的共享资源；普通用户只读可见可用连接。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.schemas import (
    McpConnectionOut,
    McpConnectionPublic,
    McpConnectionCreate,
    McpConnectionUpdate,
)
from app.db.base import get_session
from app.security import Principal, get_current_user
from app.services import mcp_service
from app.services.errors import McpExistsError

mcp_router = APIRouter(prefix="/api/v1/mcp", tags=["mcp"])


def _require_admin(user: Principal) -> None:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="MCP 连接管理仅限 admin")


@mcp_router.post("", response_model=McpConnectionOut)
def create_connection(
    body: McpConnectionCreate,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> McpConnectionOut:
    _require_admin(user)
    try:
        conn = mcp_service.create_mcp_connection(session, body, user_id=user.id)
    except McpExistsError as exc:
        raise HTTPException(status_code=409, detail=f"MCP 连接已存在: {body.server_name}") from exc
    return McpConnectionOut.model_validate(conn)


@mcp_router.get("")
def list_connections(
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    # 共享资源：所有登录用户可读（裁定 1）；非 admin 走脱敏视图（终审 Critical#1）
    if user.is_admin:
        return [McpConnectionOut.model_validate(c) for c in mcp_service.list_mcp_connections(session)]
    return [McpConnectionPublic.model_validate(c) for c in mcp_service.list_mcp_connections(session)]


@mcp_router.get("/{sid}")
def get_connection(
    sid: int,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    conn = mcp_service.get_mcp_connection(session, sid)
    if conn is None:
        raise HTTPException(status_code=404, detail=f"MCP 连接不存在: {sid}")
    if user.is_admin:
        return McpConnectionOut.model_validate(conn)
    return McpConnectionPublic.model_validate(conn)


@mcp_router.put("/{sid}", response_model=McpConnectionOut)
def update_connection(
    sid: int,
    body: McpConnectionUpdate,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> McpConnectionOut:
    _require_admin(user)
    conn = mcp_service.get_mcp_connection(session, sid)
    if conn is None:
        raise HTTPException(status_code=404, detail=f"MCP 连接不存在: {sid}")
    return McpConnectionOut.model_validate(mcp_service.update_mcp_connection(session, conn, body))


@mcp_router.delete("/{sid}")
def delete_connection(
    sid: int,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    _require_admin(user)
    conn = mcp_service.get_mcp_connection(session, sid)
    if conn is None:
        raise HTTPException(status_code=404, detail=f"MCP 连接不存在: {sid}")
    mcp_service.delete_mcp_connection(session, conn)
    return {"ok": True}
