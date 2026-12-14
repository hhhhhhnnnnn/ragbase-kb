"""aiui_attachments.user_id（终审 C3：附件归属——普通用户仅可注入本人附件）

Revision ID: e5f6a7b8c9d0
Revises: d1e2f3a4b5c6
Create Date: 2026-12-10

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5f6a7b8c9d0'
down_revision: Union[str, Sequence[str], None] = 'd1e2f3a4b5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('aiui_attachments',
                  sa.Column('user_id', sa.Integer(), nullable=False,
                            server_default=sa.text('0')))


def downgrade() -> None:
    op.drop_column('aiui_attachments', 'user_id')
