from sqlalchemy import select

from app.db.models import KBChunk
from app.services import ingest_service as ing
from app.services import kb_service as kbs
from app.services import retrieval_service as ret
from tests.fakes import FakeEmbedder, make_store

MD = "# 指南\n\n" + "知识库正文内容。" * 20


def _seed(session, settings):
    kb = kbs.create_kb(session, name="samples", description="d", embed_model="e")
    f = ing.create_file_record(session, "samples", "guide.md", MD.encode())
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)("samples"))
    return kb, f


def test_search_returns_chunks_with_meta(session, settings):
    kb, _ = _seed(session, settings)
    rows = session.execute(select(KBChunk)).scalars().all()
    first = rows[0]
    hits = ret.search(session, kb, first.content, embedder=FakeEmbedder(),
                      store=make_store(settings)("samples"))
    assert hits and hits[0].chunk_id == first.id
    assert hits[0].filename == "guide.md"
    assert hits[0].meta.get("title") == "指南"


def test_search_skips_stale_ids(session, settings):
    # Review Focus #2：索引里的 id 对应行已删除 → 跳过不崩
    kb, f = _seed(session, settings)
    store = make_store(settings)("samples")
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=store)
    rows = session.execute(select(KBChunk)).scalars().all()
    store.add([(99999, [float(len(rows[0].content)), 1.0])])  # 幽灵 id 入索引
    hits = ret.search(session, kb, rows[0].content, embedder=FakeEmbedder(), store=store)
    assert all(h.chunk_id != 99999 for h in hits)


def test_search_threshold_zero(session, settings):
    # Review Focus #3：0.0 是合法阈值（is not None 判断，不用真值判断）
    kb, f = _seed(session, settings)
    store = make_store(settings)("samples")
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=store)
    hits = ret.search(session, kb, "完全无关的查询文本", embedder=FakeEmbedder(),
                      store=store, top_k=5, score_threshold=0.0)
    assert hits == []  # FakeEmbedder 向量长度不同 → 距离必 >0 → 全被过滤


def test_search_no_hit_returns_empty(session, settings):
    # 未摄取的库 → 空索引（index None）→ 检索返回空
    kbs.create_kb(session, name="empty", description="d", embed_model="e")
    kb = kbs.get_kb(session, "empty")
    hits = ret.search(session, kb, "任何查询", embedder=FakeEmbedder(),
                      store=make_store(settings)("empty"))
    assert hits == []
