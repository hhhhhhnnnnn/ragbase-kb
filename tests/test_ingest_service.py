import io
from pathlib import Path

import pytest
from pypdf import PdfWriter
from sqlalchemy import select

from app.db.models import KBChunk, KBFile
from app.rag.embedder import EmbeddingError
from app.rag.loaders import UnsupportedFormatError
from app.services import ingest_service as ing
from app.services import kb_service as kbs
from app.services.errors import KbNotFoundError
from tests.fakes import FakeEmbedder, make_store

MD = "# 标题\n\n" + "正文内容一。正文内容二。" * 10


def _kb_and_file(session, settings, filename="a.md", data=MD.encode()):
    kb = kbs.create_kb(session, name="samples", description="d", embed_model="old-model")
    f = ing.create_file_record(session, kb, filename, data)
    return kb, f


def test_create_file_record_states(session, settings):
    kb, _ = _kb_and_file(session, settings)
    with pytest.raises(ValueError):
        ing.create_file_record(session, kb, "empty.md", b"")
    with pytest.raises(UnsupportedFormatError):
        ing.create_file_record(session, kb, "v.exe", b"MZ")
    f = session.execute(select(KBFile)).scalars().first()
    assert f.status == "pending" and f.path  # 已落盘


def test_ingest_success(session, settings):
    kb, f = _kb_and_file(session, settings)
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)(kb.id))
    assert f.status == "success" and f.chunk_count >= 1 and f.error_msg is None
    rows = session.execute(select(KBChunk).where(KBChunk.file_id == f.id)).scalars().all()
    assert rows and rows[0].meta_json.get("title") == "标题"
    hits = make_store(settings)(kb.id).search(
        [float(len(rows[0].content)), 1.0], top_k=3
    )
    assert rows[0].id in [i for i, _ in hits]


def test_ingest_embed_failure_marks_failed(session, settings):
    class Boom:
        model = "x"

        def embed_texts(self, texts):
            raise EmbeddingError("api down")

    kb, f = _kb_and_file(session, settings)
    with pytest.raises(EmbeddingError):
        ing.ingest_file(session, kb, f, embedder=Boom(), store=make_store(settings)(kb.id))
    assert f.status == "failed" and f.error_msg
    assert session.execute(select(KBChunk)).scalar_one_or_none() is None  # 零残留
    assert make_store(settings)(kb.id).search([1.0, 1.0], top_k=5) == []


def test_ingest_empty_text_fails(session, settings):
    # Review Focus #4：空白文档必须失败并写明原因，不得零向量假成功
    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(width=72, height=72)
    w.write(buf)
    kb, f = _kb_and_file(session, settings, filename="blank.pdf", data=buf.getvalue())
    with pytest.raises(ing.IngestError, match="未提取到文本"):
        ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)(kb.id))
    assert f.status == "failed" and "未提取到文本" in f.error_msg


def test_reingest_replaces_old_chunks(session, settings):
    kb, f = _kb_and_file(session, settings)
    store = make_store(settings)(kb.id)
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=store)
    ing.reingest_file(session, kb, f.id, embedder=FakeEmbedder(), store=store,
                      chunk_size=100, chunk_overlap=10)
    rows = session.execute(select(KBChunk).where(KBChunk.file_id == f.id)).scalars().all()
    assert len(rows) == f.chunk_count  # 行数 = 最新一次，不叠加
    assert f.status == "success"


def test_delete_file_removes_rows_vectors_and_disk(session, settings):
    kb, f = _kb_and_file(session, settings)
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)(kb.id))
    stored_path = Path(f.path)
    assert stored_path.exists()
    assert ing.delete_file(session, kb, f.id, store_factory=make_store(settings)) is True
    assert session.execute(select(KBChunk)).scalar_one_or_none() is None
    # 持久化层面验证：重新实例化 store，被删文件的向量不再出现
    assert make_store(settings)(kb.id).search([1.0, 1.0], top_k=5) == []
    assert not stored_path.exists()
    assert ing.delete_file(session, kb, f.id, store_factory=make_store(settings)) is False


def test_delete_file_uses_store_factory(session, settings):
    """P2 终审 C1：删除必须经工厂构造 store——pgvector 后端下硬编码 FaissVectorStore
    会把 kb_vectors 留成幽灵向量（kb_chunk 已删但向量残留，挤占逐库 top_k）。"""
    kb, f = _kb_and_file(session, settings)
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)(kb.id))

    calls: list[list[int]] = []

    class SpyStore:
        def remove_ids(self, ids):
            calls.append(list(ids))

        def save(self):
            pass

    ing.delete_file(session, kb, f.id, store_factory=lambda kb_id: SpyStore())
    assert calls and calls[0], "remove_ids 必须发生在工厂构造的 store 上（而非硬编码 FAISS）"


def test_rebuild_pgvector_dim_guard_blocks_reset(session, settings, monkeypatch):
    """P2 终审 C2：pgvector 列维度固定——维度探测不匹配必须在 reset 前失败。
    否则旧向量已清空 + 新向量零写入 + embed_model 被错误回写。"""
    from app.core.config import get_settings
    from app.rag.vectorstore import DimensionMismatch

    monkeypatch.setattr(get_settings(), "vector_backend", "pgvector", raising=False)
    kb, f = _kb_and_file(session, settings)
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)(kb.id))
    n_before = len(make_store(settings)(kb.id).search([1.0, 1.0], top_k=50))
    assert n_before > 0

    with pytest.raises(DimensionMismatch, match="维度"):
        ing.rebuild_kb(session, kb, embedder=FakeEmbedder(),
                       store_factory=make_store(settings))
    assert len(make_store(settings)(kb.id).search([1.0, 1.0], top_k=50)) == n_before, \
        "维度不匹配时 store.reset() 不得已执行（旧向量必须原样保留）"
    assert kb.embed_model == "old-model", "失败重建不得改标 embed_model"


def test_rebuild_updates_embed_model(session, settings):
    kb, f = _kb_and_file(session, settings)
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)(kb.id))
    n = ing.rebuild_kb(session, kb, embedder=FakeEmbedder(),
                       store_factory=make_store(settings))
    assert n == 1 and kb.embed_model == "fake-embed"


def test_rebuild_across_dimension_resets_index(session, settings):
    # 换嵌入模型 rebuild 实测缺陷（embedding-3→embedding-2）：rebuild 复用旧维度索引，
    # 新维度向量写入被拒 → 全部 failed（reingested=0）。rebuild 必须先重置索引，维度由新模型决定。
    from app.services import retrieval_service as ret

    class DimEmbedder:
        def __init__(self, dim, model):
            self.dim, self.model = dim, model
        def embed_texts(self, texts):
            return [[float(len(t) % 7 + 1)] * self.dim for t in texts]
        def embed_query(self, text):
            return self.embed_texts([text])[0]

    kb = kbs.create_kb(session, name="dimkb", description="d", embed_model="d3")
    f = ing.create_file_record(session, kb, "a.md", "部署手册正文内容。".encode())
    ing.ingest_file(session, kb, f, embedder=DimEmbedder(3, "d3"), store=make_store(settings)(kb.id))

    n = ing.rebuild_kb(session, kb, embedder=DimEmbedder(2, "d2"), store_factory=make_store(settings))
    assert n == 1, "换维度 rebuild 必须成功（旧索引已重置）"
    assert kb.embed_model == "d2"
    got = ing.get_file(session, kb, f.id)
    assert got.status == "success" and got.chunk_count >= 1
    content = session.execute(select(KBChunk)).scalars().first().content
    hits = ret.search(session, kb, content, embedder=DimEmbedder(2, "d2"), store=make_store(settings)(kb.id))
    assert hits and hits[0].filename == "a.md"


def test_rebuild_missing_kb_is_route_level_404(session, settings):
    # M9b：服务层不再按名查 KB；"不存在"上移为路由层 resolve_kb 的 404（含跨用户不暴露语义）
    from fastapi import HTTPException

    from app.security import Principal
    from app.services.scope import resolve_kb

    with pytest.raises(HTTPException) as ei:
        resolve_kb(session, "ghost", Principal(id=9, username="u", is_admin=False))
    assert ei.value.status_code == 404
