"""MCP 连接配置 CRUD：重名防御（预查 + IntegrityError 双防）。"""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas import McpConnectionCreate, McpConnectionUpdate
from app.db.models import MCPConnection
from app.services.errors import McpExistsError

# API 字段名 → 列名（create / update 共用一份映射）
_FIELD_MAP = {"args": "args_json", "env": "env_json", "headers": "headers_json"}


def create_mcp_connection(session: Session, data: McpConnectionCreate, user_id: int = 0) -> MCPConnection:
    if get_mcp_connection_by_name(session, data.server_name) is not None:
        raise McpExistsError(f"MCP 连接已存在: {data.server_name}")
    conn = MCPConnection(
        server_name=data.server_name,
        user_id=user_id,  # 创建者（admin 托管共享连接）
        transport=data.transport,
        command=data.command,
        args_json=data.args,
        url=data.url,
        env_json=data.env,
        timeout=data.timeout,
        description=data.description,
        headers_json=data.headers,
        cwd=data.cwd,
        enabled=data.enabled,
    )
    session.add(conn)
    try:
        session.commit()
    except IntegrityError as exc:  # 并发窗口：预查通过后提交撞 server_name 唯一约束
        session.rollback()
        raise McpExistsError(f"MCP 连接已存在: {data.server_name}") from exc

    return conn


def get_mcp_connection(session: Session, sid: int) -> MCPConnection | None:
    return session.get(MCPConnection, sid)


def get_mcp_connection_by_name(session: Session, server_name: str) -> MCPConnection | None:
    return session.scalar(select(MCPConnection).where(MCPConnection.server_name == server_name))


def list_mcp_connections(session: Session) -> list[MCPConnection]:
    return list(session.scalars(select(MCPConnection).order_by(MCPConnection.id)).all())


def update_mcp_connection(session: Session, conn: MCPConnection,
                          data: McpConnectionUpdate) -> MCPConnection:
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(conn, _FIELD_MAP.get(field, field), value)

    session.commit()
    return conn


def delete_mcp_connection(session: Session, conn: MCPConnection) -> None:
    session.delete(conn)
    session.commit()
