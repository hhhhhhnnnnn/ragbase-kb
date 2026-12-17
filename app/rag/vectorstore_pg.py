"""pgvector 后端（P2 计划 Task 2）：实现 VectorStore 协议，向量行存 PG `kb_vectors` 表。

事务边界（设计 §5.2 裁定）：独立连接 autocommit 写入，与调用方事务解耦；
chunk_id 不设 FK（软关联）——一致性由 检索回表过滤幽灵 id + 摄取失败补偿
（store.remove_ids）+ KB 删除显式 reset() 三层保证。
分数语义：平方 L2（POWER(dist, 2)）——与 FAISS IndexFlatL2 数值一致。
"""
from __future__ import annotations

import json

from loguru import logger
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.core.config import get_settings
from app.rag.vectorstore import DimensionMismatch


class PgVectorStore:
    """单 KB 的 pgvector 向量存储（`kb_vectors.kb_id` 隔离）。"""

    def __init__(self, kb_id: int, engine: Engine):
        self.kb_id = int(kb_id)
        self.engine = engine if engine is not None else create_engine(
            get_settings().database_url)  # // ragbase: 允许测试注入引擎；生产复用缓存引擎

    # ——内部——

    def _vec_literal(self, vec: list[float]) -> str:
        """向量 → pgvector 字面量字符串 '[0.1,0.2,...]'（::vector cast 绑定，无注入面）。"""
        return "[" + ",".join(repr(float(x)) for x in vec) + "]"

    def _check_dim(self, vec: list[float]) -> None:
        dim = get_settings().embedding_dim
        if len(vec) != dim:
            raise DimensionMismatch(f"向量维度({len(vec)})与配置维度({dim})不一致")

    # ——VectorStore 协议——

    def add(self, items: list[tuple[int, list[float]]]) -> None:
        if not items:
            return
        for _, vec in items:
            self._check_dim(vec)
        rows = [{"cid": cid, "kid": self.kb_id, "vec": self._vec_literal(vec)}
                for cid, vec in items]
        # CAST 形式而非 ::vector——sqlalchemy text() 里 `::` 会干扰绑定参数解析
        stmt = text(
            "INSERT INTO kb_vectors (chunk_id, kb_id, embedding) "
            "VALUES (:cid, :kid, CAST(:vec AS vector)) "
            "ON CONFLICT (chunk_id) DO UPDATE SET embedding = EXCLUDED.embedding"
        )
        with self.engine.begin() as conn:
            conn.execute(stmt, rows)

    def search(
        self,
        query: list[float],
        top_k: int = 5,
        score_threshold: float | None = None,
    ) -> list[tuple[int, float]]:
        self._check_dim(query)
        stmt = text(
            "SELECT chunk_id, POWER(CAST(:vec AS vector) <-> embedding, 2) AS score "
            "FROM kb_vectors WHERE kb_id = :kid "
            "ORDER BY CAST(:vec AS vector) <-> embedding LIMIT :k"
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt, {"vec": self._vec_literal(query),
                                       "kid": self.kb_id, "k": int(top_k)}).all()
        out: list[tuple[int, float]] = []
        for chunk_id, score in rows:
            score = float(score)
            if score_threshold is not None and score > score_threshold:
                continue  # score=平方 L2，越小越相关；超阈值即不相关
            out.append((int(chunk_id), score))
        return out

    def remove_ids(self, ids: list[int]) -> None:
        if not ids:
            return
        with self.engine.begin() as conn:
            conn.execute(
                text("DELETE FROM kb_vectors WHERE kb_id = :kid AND chunk_id = ANY(:ids)"),
                {"kid": self.kb_id, "ids": [int(i) for i in ids]},
            )

    def reset(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("DELETE FROM kb_vectors WHERE kb_id = :kid"), {"kid": self.kb_id})
        logger.debug("pgvector reset kb_id={}（kb_vectors 行已清）", self.kb_id)

    def save(self) -> None:
        """no-op：pgvector 自动持久化（协议契约占位，FAISS 后端专用语义）。"""


def ensure_ready(engine: Engine, dim: int) -> None:
    """启动守卫（P2 终审 I2，README runbook ④）：pgvector 后端下扩展/表/列维度
    缺失或不匹配 → 启动即失败并给出迁移指引，而不是第一次请求才炸。"""
    with engine.connect() as conn:
        has_ext = conn.execute(text(
            "SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'vector')")).scalar()
        if not has_ext:
            raise RuntimeError(
                "vector_backend=pgvector 但 vector 扩展未安装："
                "请以超级用户执行 CREATE EXTENSION vector（或使用 pgvector/pgvector 镜像）")
        has_table = conn.execute(text(
            "SELECT to_regclass('kb_vectors') IS NOT NULL")).scalar()
        if not has_table:
            raise RuntimeError(
                "kb_vectors 表缺失：请先执行 alembic upgrade head"
                "（见 README「向量后端切换 runbook」）")
        typmod = conn.execute(text(
            "SELECT atttypmod FROM pg_attribute "
            "WHERE attrelid = 'kb_vectors'::regclass AND attname = 'embedding' "
            "AND NOT attisdropped")).scalar()
        if typmod != dim:
            raise RuntimeError(
                f"kb_vectors.embedding 列维度({typmod})与配置 embedding_dim({dim})不一致；"
                "请 ALTER 列维度并全库 rebuild 后再切换后端")
