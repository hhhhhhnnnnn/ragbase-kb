"""kb_vectors 表（P2 计划 Task 2：pgvector 后端向量存储，chunk_id 软关联）

Revision ID: b3c5d7e9f1a3
Revises: e5f6a7b8c9d0
Create Date: 2026-12-15

方言守卫：vector 类型/扩展仅 PG——sqlite 测试库直接跳过（stamp 前进）。
维度 1024 = settings.embedding_dim 默认值（embedding-2）；换模型为显式运维动作
（alter 列维度 + 全库 rebuild），见设计 §5.2。
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'b3c5d7e9f1a3'
down_revision: Union[str, Sequence[str], None] = 'e5f6a7b8c9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return  # sqlite 测试库：无 pgvector，跳过 DDL（stamp 前进）
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""
        CREATE TABLE IF NOT EXISTS kb_vectors (
            chunk_id INTEGER PRIMARY KEY,
            kb_id INTEGER NOT NULL REFERENCES kb(id) ON DELETE CASCADE,
            embedding vector(1024) NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_kb_vectors_hnsw
        ON kb_vectors USING hnsw (embedding vector_l2_ops)
    """)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP TABLE IF EXISTS kb_vectors")
