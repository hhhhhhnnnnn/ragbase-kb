"""aiui_feedback 表（P1 Task 8：前端消息反馈持久化，session+message 维度）

Revision ID: d1e2f3a4b5c6
Revises: c8d2e4f6a9b1
Create Date: 2026-12-10

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd1e2f3a4b5c6'
down_revision: Union[str, Sequence[str], None] = 'c8d2e4f6a9b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'aiui_feedback',
        sa.Column('session_id', sa.String(64), primary_key=True),
        sa.Column('message_id', sa.String(64), primary_key=True),
        sa.Column('value', sa.SmallInteger(), nullable=False),
        sa.Column('create_time', sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('aiui_feedback')
