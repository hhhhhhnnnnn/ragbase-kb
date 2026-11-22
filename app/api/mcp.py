"""MCP 连接配置 CRUD 路由：service 异常映射为 409/404。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.schemas import McpConnectionOut, McpConnectionCreate, McpConnectionUpdate
from app.db.base import get_session
from app.services import mcp_service
from app.services.errors import McpExistsError

mcp_router = APIRouter(prefix="/api/v1/mcp", tags=["mcp"])

@mcp_router.post("",response_model=McpConnectionOut)
def create_connection(body: McpConnectionCreate,session: Session = Depends(get_session)) -> McpConnectionOut:
    try:
        conn = mcp_service.create_mcp_connection(session, body)
    except McpExistsError as exc:
        raise HTTPException(status_code=409, detail=f"MCP 连接已存在: {body.server_name}") from exc

    return McpConnectionOut.model_validate(conn)

@mcp_router.get("", response_model=list[McpConnectionOut])
def list_connections(session: Session = Depends(get_session)) -> list[McpConnectionOut]:
    return [McpConnectionOut.model_validate(c) for c in mcp_service.list_mcp_connections(session)]


@mcp_router.get("/{sid}", response_model=McpConnectionOut)
def get_connection(sid: int, session: Session = Depends(get_session)) -> McpConnectionOut:
    conn = mcp_service.get_mcp_connection(session, sid)
    if conn is None:
        raise HTTPException(status_code=404, detail=f"MCP 连接不存在: {sid}")
    return McpConnectionOut.model_validate(conn)


@mcp_router.put("/{sid}", response_model=McpConnectionOut)
def update_connection(sid: int, body: McpConnectionUpdate, session: Session = Depends(get_session)) -> McpConnectionOut:
    conn = mcp_service.get_mcp_connection(session, sid)
    if conn is None:
        raise HTTPException(status_code=404, detail=f"MCP 连接不存在: {sid}")
    return McpConnectionOut.model_validate(mcp_service.update_mcp_connection(session, conn, body))


@mcp_router.delete("/{sid}")
def delete_connection(sid: int, session: Session = Depends(get_session)) -> dict:
    conn = mcp_service.get_mcp_connection(session, sid)
    if conn is None:
        raise HTTPException(status_code=404, detail=f"MCP 连接不存在: {sid}")
    mcp_service.delete_mcp_connection(session, conn)
    return {"ok": True}
