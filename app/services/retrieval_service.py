"""检索服务：embed query → FAISS top-k → 回表（含 filename），幽灵 id 跳过。"""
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


def search(
    session,
    kb: KB,
    query: str,
    *,
    embedder,
    store,
    top_k: int | None = None,
    score_threshold: float | None = None,
) -> list[RetrievedChunk]:
    s = get_settings()
    top_k = top_k if top_k is not None else s.chat_top_k
    score_threshold = score_threshold if score_threshold is not None else s.chat_score_threshold

    vec = embedder.embed_query(query)
    hits = store.search(vec, top_k=top_k, score_threshold=score_threshold)
    if not hits:
        return []

    rows = session.execute(
        select(KBChunk, KBFile.filename)
        .join(KBFile, KBChunk.file_id == KBFile.id)
        .where(KBChunk.id.in_([i for i, _ in hits]))
    ).all()
    by_id = {c.id: (c, fn) for c, fn in rows}

    out = []
    for chunk_id, score in hits:  # 保持 store 的距离升序
        if chunk_id not in by_id:  # 幽灵 id（行已删除的竞态残留）→ 跳过
            continue
        chunk, filename = by_id[chunk_id]
        out.append(RetrievedChunk(
            chunk_id=chunk.id,
            file_id=chunk.file_id,
            filename=filename,
            content=chunk.content,
            meta=chunk.meta_json or {},
            score=score,
        ))
    return out


def to_refs(hits: list[RetrievedChunk]) -> list[dict]:
    """hits → refs 落库结构（chat_service 与 agent_service 共用一份定义）。"""
    return [{"chunk_id": h.chunk_id, "file_id": h.file_id,
             "filename": h.filename, "title": h.meta.get("title"),
             "score": h.score} for h in hits]
