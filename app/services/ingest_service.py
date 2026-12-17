"""文档摄取编排：登记 → 解析 → 分割 → 嵌入 → 入索引，含状态机与失败清理。"""
from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import KB, KBChunk, KBFile
from app.rag.loaders import SUPPORTED_EXTS, UnsupportedFormatError, load_file
from app.rag.splitter import split_text
from app.rag.vectorstore import DimensionMismatch
from app.services import kb_service as kbs
from app.services.errors import IngestError, KbNotFoundError


def create_file_record(session: Session, kb: KB, filename: str, data: bytes) -> KBFile:
    if Path(filename).suffix.lower() not in SUPPORTED_EXTS:
        raise UnsupportedFormatError(f"不支持的文件格式: {filename}")
    if not data:
        raise ValueError("空文件")

    safe = re.sub(r'[\\/:*?"<>|\s]+', "_", Path(filename).name)  # 路径穿越防御
    f = KBFile(kb_id=kb.id, filename=filename, path="", status="pending", chunk_count=0)
    session.add(f)
    session.commit()  # 先提交拿自增 id
    dest = get_settings().uploads_dir / str(kb.id) / f"{f.id}_{safe}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    f.path = str(dest)
    session.commit()
    return f


def ingest_file(
    session: Session,
    kb: KB,
    file: KBFile,
    *,
    embedder,
    store,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> KBFile:
    s = get_settings()
    file.status = "processing"  # P1：与前端 FILE_STATUS 词表对齐（原 "running"）
    session.commit()  # 状态流转即时提交
    ids: list[int] = []  # flush 后捕获的向量 id 副本（rollback 后 ORM 对象不可靠）
    try:
        doc = load_file(Path(file.path))
        if not doc.text.strip():
            raise IngestError("未提取到文本")

        chunks = split_text(
            doc.text,
            chunk_size=chunk_size if chunk_size is not None else s.chunk_size,
            chunk_overlap=chunk_overlap if chunk_overlap is not None else s.chunk_overlap,
            title_enhance=doc.is_markdown and s.title_enhance,
        )
        if not chunks:
            raise IngestError("未提取到文本")

        _drop_old_chunks(session, file, store)  # 清理先于写入

        vectors = embedder.embed_texts([c.content for c in chunks])  # 嵌入在插行前：失败零写入

        rows = [
            KBChunk(file_id=file.id, kb_id=kb.id, chunk_index=i,
                    content=c.content, meta_json=c.meta)
            for i, c in enumerate(chunks)
        ]
        session.add_all(rows)
        session.flush()  # 分配主键（作向量 id），行仅在事务内
        ids = [r.id for r in rows]

        store.add(list(zip(ids, vectors)))
        store.save()

        file.status = "success"
        file.chunk_count = len(rows)
        file.error_msg = None
        session.commit()
        return file
    except Exception as exc:
        session.rollback()  # 撤销未提交的 chunk 行
        store.remove_ids(ids)  # 移除已入索引的向量（用捕获副本）
        file.status = "failed"
        file.error_msg = f"{type(exc).__name__}: {exc}"[:500]
        session.commit()
        raise


def _drop_old_chunks(session: Session, file: KBFile, store) -> None:
    ids = list(session.scalars(select(KBChunk.id).where(KBChunk.file_id == file.id)))
    if not ids:
        return
    store.remove_ids(ids)  # 摘向量（必须在删行前收集 id）
    session.execute(delete(KBChunk).where(KBChunk.file_id == file.id))
    session.commit()
    store.save()  # P1 终审 I2：磁盘索引同步持久化移除——否则后续嵌入失败时，
    #                旧向量成幽灵 id（内存已删未落盘），重启后复活占用 top_k


def delete_file(session: Session, kb: KB, file_id: int, *, store_factory) -> bool:
    """删除文件 + 摘向量。P2 终审 C1：store 必须经工厂构造——pgvector 后端下
    硬编码 FaissVectorStore 会让 kb_vectors 留下幽灵向量，挤占逐库 top_k 候选。"""
    f = session.scalar(select(KBFile).where(KBFile.id == file_id, KBFile.kb_id == kb.id))
    if f is None:
        return False

    store = store_factory(kb.id)
    ids = list(session.scalars(select(KBChunk.id).where(KBChunk.file_id == f.id)))
    store.remove_ids(ids)

    stored_path = Path(f.path)  # ★ commit 前捕获（删除提交后属性过期，访问会 ObjectDeletedError）
    session.execute(delete(KBChunk).where(KBChunk.file_id == f.id))
    session.delete(f)
    session.commit()

    stored_path.unlink(missing_ok=True)
    store.save()  # 持久化移除（漏了磁盘旧向量会复活）
    return True


def reingest_file(
    session: Session,
    kb: KB,
    file_id: int,
    *,
    embedder,
    store,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> KBFile:
    f = get_file(session, kb, file_id)
    if f is None:
        raise KbNotFoundError(f"文件不存在: {file_id}")
    return ingest_file(session, kb, f, embedder=embedder, store=store,
                       chunk_size=chunk_size, chunk_overlap=chunk_overlap)


def rebuild_kb(session: Session, kb: KB, *, embedder, store_factory) -> int:
    s = get_settings()
    if s.vector_backend == "pgvector":
        # P2 终审 C2：pgvector 列维度固定（vector(N) typmod）——reset 后才发现不匹配 =
        # 旧向量已清空 + 新向量零写入 + embed_model 被错误回写。reset 前探测最便宜。
        probe = embedder.embed_texts(["维度探测"])
        if len(probe[0]) != s.embedding_dim:
            raise DimensionMismatch(
                f"pgvector 列维度固定为 {s.embedding_dim}，新模型维度 {len(probe[0])} 不一致；"
                "请先 ALTER kb_vectors.embedding 列维度（并同步 embedding_dim 配置）再重建")
    store = store_factory(kb.id)
    # 换嵌入模型 rebuild = 唯一合法途径（设计 §10-3）：旧维度索引必须丢弃，
    # 维度由新模型向量决定（否则写入维度不一致全量 failed）
    store.reset()
    files = list_files(session, kb)
    ok = 0
    for f in files:
        try:
            reingest_file(session, kb, f.id, embedder=embedder, store=store)
            ok += 1
        except Exception:
            continue  # 单文件失败不阻断全库：状态已落 failed，可单独重试
    if ok > 0 or not files:
        # P2 终审 C2：全文件失败（如嵌入服务中断）时不得改标 embed_model——
        # 此时库内向量已被清空，标记新模型会掩盖"重建未完成"的事实
        kb.embed_model = embedder.model  # 设计 §10-3：重建 = 换模型的唯一合法途径
    session.commit()
    return ok


def list_files(session: Session, kb: KB) -> list[KBFile]:
    return list(session.scalars(select(KBFile).where(KBFile.kb_id == kb.id)).all())


def get_file(session: Session, kb: KB, file_id: int) -> KBFile | None:
    return session.scalar(select(KBFile).where(KBFile.id == file_id, KBFile.kb_id == kb.id))
