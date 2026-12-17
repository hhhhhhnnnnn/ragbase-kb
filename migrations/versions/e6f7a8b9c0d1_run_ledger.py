"""run 台账表：run-ledger 计划 Task 1——每次 agent 执行的元数据与用量登记。

Revision ID: e6f7a8b9c0d1
Revises: d9eaf1b2c3d4
Create Date: 2026-12-16

普通表（无 pgvector 依赖）——sqlite 测试库与 PG 都执行，无方言守卫。
user_id 无 FK（项目统一模式，0 = 系统托管池）；status 词表 = 前端 RunStatus
五值；(user_id, create_time) 复合索引服务 /api/runs 列表与 KPI 聚合。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'e6f7a8b9c0d1'
down_revision: Union[str, Sequence[str], None] = 'd9eaf1b2c3d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "run",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("conversation_id", sa.Integer(), nullable=False, index=True),
        sa.Column("session_id", sa.String(64), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("agent_name", sa.String(100), nullable=True),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="running"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("llm_calls", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tool_calls", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("model", sa.String(100), nullable=True),
        sa.Column("events_json", sa.Text(), nullable=True),
        sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("end_time", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_run_user_time", "run", ["user_id", "create_time"])


def downgrade() -> None:
    op.drop_index("ix_run_user_time", table_name="run")
    op.drop_table("run")
