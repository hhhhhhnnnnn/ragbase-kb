"""conversation.tool_mode 列：工具权限三档模式（tool-permission-mode 计划 Task 2）。

Revision ID: f8a9b0c1d2e3
Revises: e6f7a8b9c0d1
Create Date: 2026-12-17

模式真源列：'ask'(默认=现状审批) | 'allow'(名单直接执行) | 'view'(不装配任何工具)。
普通加列（sqlite batch 兼容，env.py 已全局 render_as_batch）；server_default 保证
存量会话行自动落默认档，行为与升级前逐帧一致。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'f8a9b0c1d2e3'
down_revision: Union[str, Sequence[str], None] = 'e6f7a8b9c0d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversation",
        sa.Column("tool_mode", sa.String(16), nullable=False, server_default="ask"),
    )


def downgrade() -> None:
    op.drop_column("conversation", "tool_mode")
