"""skills 表（P3 计划 Task 5：技能指令包，agent 两段式注入）

Revision ID: d9eaf1b2c3d4
Revises: c8d9e0f1a2b4
Create Date: 2026-12-16

普通表（无 pgvector 依赖）——sqlite 测试库与 PG 都执行，无方言守卫。
user_id 无 FK（项目统一模式，0 = 系统托管池）；(user_id, name) 复合唯一。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'd9eaf1b2c3d4'
down_revision: Union[str, Sequence[str], None] = 'c8d9e0f1a2b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "skills",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("description", sa.String(200), nullable=False, server_default=""),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("update_time", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("name", "user_id", name="uq_skill_name_user"),
    )
    op.create_index("ix_skills_user_id", "skills", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_skills_user_id", table_name="skills")
    op.drop_table("skills")
