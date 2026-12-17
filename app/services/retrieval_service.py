"""检索服务：embed query → 多库 FAISS/pgvector 检索 → 统一合并 → 回表（含 filename/库名）。

P2 计划 Task 3：`search_multi` 全库融合检索（嵌入一次、逐库 top_k 候选、
平方 L2 统一升序、全局阈值/截断、一次回表带 kb.name）；单库 `search` 为薄包装。
幽灵 id（向量在、chunk 行已删的竞态残留）一律跳过。
"""
from dataclasses import dataclass

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import KB, KBChunk, KBFile


@dataclass
class RetrievedChunk:
    chunk_id: int
    file_id: int
    filename: str
    content: str
    meta: dict
    score: float
    kb_id: int
    kb_name: str


def search_multi(
    session,
    kbs: list[KB],
    query: str,
    *,
    embedder,
    store_factory,
    top_k: int | None = None,
    score_threshold: float | None = None,
) -> list[RetrievedChunk]:
    """全库融合检索：嵌入一次，逐库检索候选，跨库统一排序。

    每库候选数 = top_k（召回优先）；合并后按 score（平方 L2）升序，
    全局 score_threshold 过滤，截断全局 top_k。空库列表 → 空结果。
    """
    s = get_settings()
    top_k = top_k if top_k is not None else s.chat_top_k
    score_threshold = score_threshold if score_threshold is not None else s.chat_score_threshold
    if not kbs:
        return []

    vec = embedder.embed_query(query)
    # 逐库候选（库内不过滤阈值——融合后全局统一裁决）
    merged: list[tuple[int, float, KB]] = []
    for kb in kbs:
        store = store_factory(kb.id)
        for chunk_id, score in store.search(vec, top_k=top_k):
            merged.append((chunk_id, score, kb))

    merged.sort(key=lambda t: t[1])  # 跨库统一升序（平方 L2，越小越相关）
    if score_threshold is not None:
        merged = [m for m in merged if m[1] <= score_threshold]
    merged = merged[:top_k]
    if not merged:
        return []

    rows = session.execute(
        select(KBChunk, KBFile.filename, KB.name)
        .join(KBFile, KBChunk.file_id == KBFile.id)
        .join(KB, KBChunk.kb_id == KB.id)
        .where(KBChunk.id.in_([cid for cid, _, _ in merged]))
    ).all()
    by_id = {c.id: (c, fn, kbn) for c, fn, kbn in rows}

    out = []
    for chunk_id, score, kb in merged:  # 保持合并后的距离升序
        if chunk_id not in by_id:  # 幽灵 id（行已删除的竞态残留）→ 跳过
            continue
        chunk, filename, kb_name = by_id[chunk_id]
        out.append(RetrievedChunk(
            chunk_id=chunk.id,
            file_id=chunk.file_id,
            filename=filename,
            content=chunk.content,
            meta=chunk.meta_json or {},
            score=score,
            kb_id=kb.id,
            kb_name=kb_name,
        ))
    return out


def search(
    session,
    kb: KB,
    query: str,
    *,
    embedder,
    store=None,
    store_factory=None,
    top_k: int | None = None,
    score_threshold: float | None = None,
) -> list[RetrievedChunk]:
    """单库薄包装（P2 Task 3）：兼容 store 实例（kb_search_tool 旧调用）与 factory 两式。"""
    if store is None:
        if store_factory is None:
            raise ValueError("store 或 store_factory 必须提供一个")
        store = store_factory(kb.id)
    return search_multi(
        session, [kb], query, embedder=embedder,
        store_factory=lambda _kb_id: store,
        top_k=top_k, score_threshold=score_threshold,
    )


def to_refs(hits: list[RetrievedChunk]) -> list[dict]:
    """hits → refs 落库结构（chat_service 与 agent_service 共用一份定义）。

    P2：`kb_name` 新增（跨库引用来源），旧数据无此字段——前端容错显示文件名。
    """
    return [{"chunk_id": h.chunk_id, "file_id": h.file_id,
             "filename": h.filename, "title": h.meta.get("title"),
             "score": h.score, "kb_name": h.kb_name} for h in hits]
