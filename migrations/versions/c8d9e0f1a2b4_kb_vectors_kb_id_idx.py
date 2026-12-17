"""kb_vectors 补 kb_id 普通索引（P2 终审 I1：设计 §5.2/§5.5 要求，b3c5d7e9f1a3 漏建）

Revision ID: c8d9e0f1a2b4
Revises: b3c5d7e9f1a3
Create Date: 2026-12-15

WHERE kb_id 过滤、remove_ids/reset 批删与 FK CASCADE 都走该索引；
HNSW 索引只服务 <-> 相似度排序，不覆盖 kb_id 等值过滤。

方言守卫：kb_vectors 仅 PG——sqlite 测试库直接跳过（stamp 前进）。
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'c8d9e0f1a2b4'
down_revision: Union[str, Sequence[str], None] = 'b3c5d7e9f1a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return  # sqlite 测试库：无 kb_vectors，跳过 DDL（stamp 前进）
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_kb_vectors_kb_id ON kb_vectors (kb_id)")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP INDEX IF EXISTS ix_kb_vectors_kb_id")
