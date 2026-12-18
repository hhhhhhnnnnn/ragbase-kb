"""agent_definitions 表 + conversation.agent_id 列：P4 自定义智能体（p4-agents 计划 Task 1）

Revision ID: a1b2c3d4e5f6
Revises: f8a9b0c1d2e3
Create Date: 2026-12-17

普通表（无 pgvector 依赖）——sqlite 测试库与 PG 都执行，无方言守卫。
AgentDefinition 照 skills 表同款惯例（user_id 无 FK，0 = admin 共享池；(user_id, name)
复合唯一 + user_id 索引）。conversation.agent_id 可空无 FK：null = 通用对话，
绑定由网关在新建会话时写一次（设计裁定：不漂移）；删库联动清 kb_id（kb_service）。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = 'f8a9b0c1d2e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_definitions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("description", sa.String(200), nullable=False, server_default=""),
        sa.Column("system_prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("mode", sa.String(10), nullable=False, server_default="agent"),
        sa.Column("kb_id", sa.Integer(), nullable=True),
        sa.Column("skill_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("mcp_ids", sa.JSON(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("update_time", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("name", "user_id", name="uq_agent_name_user"),
    )
    op.create_index("ix_agent_definitions_user_id", "agent_definitions", ["user_id"])
    op.add_column("conversation", sa.Column("agent_id", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversation", "agent_id")
    op.drop_index("ix_agent_definitions_user_id", table_name="agent_definitions")
    op.drop_table("agent_definitions")
