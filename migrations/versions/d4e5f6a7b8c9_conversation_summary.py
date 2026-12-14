"""conversation.summary 列（M10a 会话记忆压缩的落库点）

Revision ID: d4e5f6a7b8c9
Revises: f91b02ef2e99
Create Date: 2026-12-03

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd4e5f6a7b8c9'
down_revision: Union[str, Sequence[str], None] = 'f91b02ef2e99'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('conversation', sa.Column('summary', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('conversation', 'summary')
