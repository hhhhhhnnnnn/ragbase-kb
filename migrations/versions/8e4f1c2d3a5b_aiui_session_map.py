"""aiui_session_map 表（M10c PraisonAIUI uuid→conversation 映射，计划 Task 3）

Revision ID: 8e4f1c2d3a5b
Revises: d4e5f6a7b8c9
Create Date: 2026-12-10

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '8e4f1c2d3a5b'
down_revision: Union[str, Sequence[str], None] = 'd4e5f6a7b8c9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'aiui_session_map',
        sa.Column('uuid', sa.String(64), primary_key=True),
        sa.Column('conversation_id', sa.Integer(), nullable=True),
        sa.Column('create_time', sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('aiui_session_map')
