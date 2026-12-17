"""FAISS 向量库封装：IndexIDMap2(IndexFlatL2)，向量 id = kb_chunk 主键 id。

P2 计划 Task 1：`VectorStore` 协议（FAISS/pgvector 双后端共用契约）——
FAISS 为默认后端（本地/测试），pgvector 后端见 app/rag/vectorstore_pg.py。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol, runtime_checkable

import faiss
import numpy as np


@runtime_checkable
class VectorStore(Protocol):
    """向量存储统一契约（设计 §5.1）：分数语义 = 平方 L2 距离（越小越好）。"""

    def add(self, items: list[tuple[int, list[float]]]) -> None:
        """批量写入向量（id = kb_chunk 主键）。"""
        ...

    def search(
        self,
        query: list[float],
        top_k: int = 5,
        score_threshold: float | None = None,
    ) -> list[tuple[int, float]]:
        """按距离升序返回 (chunk_id, score)。"""
        ...

    def remove_ids(self, ids: list[int]) -> None:
        """移除指定 id 的向量（删除文件/重新索引时调用）。"""
        ...

    def reset(self) -> None:
        """丢弃该库全部向量（换嵌入模型 rebuild / KB 删除）。"""
        ...

    def save(self) -> None:
        """持久化（pgvector 后端 no-op：自动持久化）。"""
        ...


class DimensionMismatch(ValueError):
    """向量/查询维度与既有 FAISS 索引不一致（换嵌入模型后未重建的典型症状）。"""


class FaissVectorStore(VectorStore):
    INDEX_FILE = "index.faiss"

    def __init__(self, kb_dir: Path):
        self.kb_dir = Path(kb_dir)
        self.kb_dir.mkdir(parents=True, exist_ok=True)  # 目录不存在则创建（计划合同）
        self.index_path = self.kb_dir / self.INDEX_FILE
        self.index: faiss.Index | None = None
        if self.index_path.exists():
            self.index = faiss.read_index(str(self.index_path))  # str() 兼容 C 绑定

    @property
    def dim(self) -> int | None:
        return self.index.d if self.index is not None else None

    def add(self, items: list[tuple[int, list[float]]]) -> None:
        if not items:
            return
        ids = np.asarray([i for i, _ in items], dtype="int64")      # faiss 硬性要求 int64
        vecs = np.asarray([v for _, v in items], dtype="float32")   # faiss 硬性要求 float32
        if self.index is None:
            self.index = faiss.IndexIDMap2(faiss.IndexFlatL2(vecs.shape[1]))
        if vecs.shape[1] != self.index.d:
            raise DimensionMismatch(f"向量维度({vecs.shape[1]})与索引维度({self.index.d})不一致")
        self.index.add_with_ids(vecs, ids)

    def search(
        self,
        query: list[float],
        top_k: int = 5,
        score_threshold: float | None = None,
    ) -> list[tuple[int, float]]:
        if self.index is None or self.index.ntotal == 0:
            return []
        q = np.asarray(query, dtype="float32").reshape(1, -1)
        if q.shape[1] != self.index.d:
            raise DimensionMismatch(f"查询维度({q.shape[1]})与索引维度({self.index.d})不一致")
        k = min(top_k, int(self.index.ntotal))
        scores, ids = self.index.search(q, k)
        results: list[tuple[int, float]] = []
        for score, i in zip(scores[0], ids[0]):
            if int(i) == -1:  # 结果不足 k 时 faiss 用 -1 填充
                continue
            score = float(score)
            if score_threshold is not None and score > score_threshold:
                continue  # score=L2 距离，越小越相关；超阈值即不相关，丢弃
            results.append((int(i), score))
        return results

    def remove_ids(self, ids: list[int]) -> None:
        if self.index is None or not ids:
            return
        self.index.remove_ids(np.asarray(ids, dtype="int64"))

    def reset(self) -> None:
        """清空索引（换嵌入模型 rebuild 用）：丢弃持久化文件与内存索引，
        维度由下一次 add 的新模型向量决定。"""
        self.index = None
        self.index_path.unlink(missing_ok=True)

    def save(self) -> None:
        if self.index is None:
            return  # 从未 add 过，磁盘上也本无文件
        tmp = self.index_path.with_suffix(".faiss.tmp")
        faiss.write_index(self.index, str(tmp))  # 先写临时文件
        os.replace(tmp, self.index_path)         # 同卷原子替换，防半写文件
