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
from app.rag.vectorstore import FaissVectorStore
from app.services import kb_service as kbs
from app.services.errors import IngestError, KbNotFoundError


def create_file_record(session: Session, kb_name: str, filename: str, data: bytes) -> KBFile:
    kb = kbs.get_kb(session, kb_name)
    if kb is None:
        raise KbNotFoundError(f"知识库不存在: {kb_name}")
    if Path(filename).suffix.lower() not in SUPPORTED_EXTS:
        raise UnsupportedFormatError(f"不支持的文件格式: {filename}")
    if not data:
        raise ValueError("空文件")

    safe = re.sub(r'[\\/:*?"<>|\s]+', "_", Path(filename).name)  # 路径穿越防御
    f = KBFile(kb_id=kb.id, filename=filename, path="", status="pending", chunk_count=0)
    session.add(f)
    session.commit()  # 先提交拿自增 id
    dest = get_settings().uploads_dir / kb_name / f"{f.id}_{safe}"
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
    file.status = "running"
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


def delete_file(session: Session, kb_name: str, file_id: int) -> bool:
    kb = kbs.get_kb(session, kb_name)
    if kb is None:
        return False
    f = session.scalar(select(KBFile).where(KBFile.id == file_id, KBFile.kb_id == kb.id))
    if f is None:
        return False

    store = FaissVectorStore(get_settings().vectorstores_dir / kb_name)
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
    kb_name: str,
    file_id: int,
    *,
    embedder,
    store,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> KBFile:
    kb = kbs.get_kb(session, kb_name)
    if kb is None:
        raise KbNotFoundError(f"知识库不存在: {kb_name}")
    f = get_file(session, kb_name, file_id)
    if f is None:
        raise KbNotFoundError(f"文件不存在: {file_id}")
    return ingest_file(session, kb, f, embedder=embedder, store=store,
                       chunk_size=chunk_size, chunk_overlap=chunk_overlap)


def rebuild_kb(session: Session, kb_name: str, *, embedder, store_factory) -> int:
    kb = kbs.get_kb(session, kb_name)
    if kb is None:
        raise KbNotFoundError(f"知识库不存在: {kb_name}")
    store = store_factory(kb_name)
    ok = 0
    for f in list_files(session, kb_name):
        try:
            reingest_file(session, kb_name, f.id, embedder=embedder, store=store)
            ok += 1
        except Exception:
            continue  # 单文件失败不阻断全库：状态已落 failed，可单独重试
    kb.embed_model = embedder.model  # 设计 §10-3：重建 = 换模型的唯一合法途径
    session.commit()
    return ok


def list_files(session: Session, kb_name: str) -> list[KBFile]:
    kb = kbs.get_kb(session, kb_name)
    if kb is None:
        return []
    return list(session.scalars(select(KBFile).where(KBFile.kb_id == kb.id)).all())


def get_file(session: Session, kb_name: str, file_id: int) -> KBFile | None:
    kb = kbs.get_kb(session, kb_name)
    if kb is None:
        return None
    return session.scalar(select(KBFile).where(KBFile.id == file_id, KBFile.kb_id == kb.id))
