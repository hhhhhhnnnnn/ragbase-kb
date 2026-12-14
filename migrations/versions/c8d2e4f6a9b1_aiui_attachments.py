"""aiui_attachments 表 + message.attachments_json 列（P1 Task 5 聊天附件）

Revision ID: c8d2e4f6a9b1
Revises: 8e4f1c2d3a5b
Create Date: 2026-12-10

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c8d2e4f6a9b1'
down_revision: Union[str, Sequence[str], None] = '8e4f1c2d3a5b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'aiui_attachments',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('filename', sa.String(255), nullable=False),
        sa.Column('content_type', sa.String(100), nullable=False),
        sa.Column('size', sa.Integer(), nullable=False),
        sa.Column('path', sa.String(500), nullable=False),
        sa.Column('create_time', sa.DateTime(), nullable=False),
    )
    op.add_column('message', sa.Column('attachments_json', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('message', 'attachments_json')
    op.drop_table('aiui_attachments')
