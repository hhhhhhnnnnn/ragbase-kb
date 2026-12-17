"""search_multi 全库融合检索测试（P2 计划 Task 3）：跨库合并/排序/截断/幽灵跳过/库名带出。

FakeEmbedder 长度向量：query 取 chunk 原文保证等长命中（distance 0）。
直插 KB/KBFile/KBChunk 行 + 真实 FaissVectorStore（tmp settings）——纯 service 层测试。
"""
import pytest
from sqlalchemy import select

from app.db.models import KB, KBChunk, KBFile
from app.rag.vectorstore import FaissVectorStore
from app.services import retrieval_service


def _make_kb(session, name):
    kb = KB(name=name, description="", embed_model="bge")
    session.add(kb)
    session.commit()
    return kb


def _make_file_chunk(session, kb, filename, content):
    f = KBFile(kb_id=kb.id, filename=filename, path=f"{kb.id}/{filename}", status="success", chunk_count=1)
    session.add(f)
    session.flush()
    c = KBChunk(kb_id=kb.id, file_id=f.id, chunk_index=0, content=content, meta_json={"title": filename})
    session.add(c)
    session.commit()
    store = FaissVectorStore(get_store_dir(kb.id))
    store.add([(c.id, [float(len(content)), 1.0])])
    store.save()
    return c


def get_store_dir(kb_id):
    from app.core.config import get_settings

    return get_settings().vectorstores_dir / str(kb_id)


@pytest.fixture()
def two_kbs(session, settings):
    """两库：MySQL部署库（chunk 长度 A）、Redis部署库（chunk 长度 B）。"""
    kb1 = _make_kb(session, "mysql-deploy")
    kb2 = _make_kb(session, "redis-deploy")
    _make_file_chunk(session, kb1, "deploy.md", "MySQL 主从复制与备份恢复的完整部署流程说明")
    _make_file_chunk(session, kb2, "redis.md", "Redis 哨兵模式部署要点与持久化策略")
    return kb1, kb2


def _factory(settings):
    return lambda kb_id: FaissVectorStore(get_store_dir(kb_id))


def test_search_multi_merges_across_kbs(session, two_kbs, settings):
    kb1, kb2 = two_kbs
    hits = retrieval_service.search_multi(
        session, [kb1, kb2], "MySQL 主从复制与备份恢复的完整部署流程说明",
        embedder=_fake(), store_factory=_factory(settings), top_k=5)
    assert hits and hits[0].kb_name == "mysql-deploy", "精确命中排第一（distance 0）"
    assert all(h.kb_name in ("mysql-deploy", "redis-deploy") for h in hits)
    assert [h.score for h in hits] == sorted(h.score for h in hits), "跨库统一升序"


def _fake():
    from tests.fakes import FakeEmbedder

    return FakeEmbedder()


def test_search_multi_same_filename_across_kbs(session, two_kbs, settings):
    # Review Focus #1：跨库同名文件 → 引用必须区分到库
    kb1, kb2 = two_kbs
    _make_file_chunk(session, kb1, "deploy.md", "同名文件在第一个知识库里的独特内容甲甲甲甲")
    _make_file_chunk(session, kb2, "deploy.md", "同名文件在第二个知识库里的独特内容乙乙乙乙")
    hits = retrieval_service.search_multi(
        session, [kb1, kb2], "同名文件在第一个知识库里的独特内容甲甲甲甲",
        embedder=_fake(), store_factory=_factory(settings), top_k=5)
    names = {(h.filename, h.kb_name) for h in hits}
    assert ("deploy.md", "mysql-deploy") in names
    assert ("deploy.md", "redis-deploy") in names, "两库同名文件都必须可区分（kb_name 带出）"


def test_search_multi_threshold_and_topk(session, two_kbs, settings):
    kb1, kb2 = two_kbs
    hits = retrieval_service.search_multi(
        session, [kb1, kb2], "Redis 哨兵模式部署要点与持久化策略",
        embedder=_fake(), store_factory=_factory(settings), top_k=1)
    assert len(hits) == 1 and hits[0].kb_name == "redis-deploy", "top_k=1 全局截断"


def test_search_multi_global_threshold_filters_other_kbs(session, two_kbs, settings):
    """终审 I7：全局阈值语义真断言——精确命中 0 分，其余库非精确命中 > 0，
    score_threshold 卡在中间时只留精确命中（不是 top_k 截断的效果）。"""
    kb1, kb2 = two_kbs
    q = "MySQL 主从复制与备份恢复的完整部署流程说明"
    full = retrieval_service.search_multi(
        session, [kb1, kb2], q, embedder=_fake(), store_factory=_factory(settings), top_k=5)
    assert full[0].score == 0 and full[0].kb_name == "mysql-deploy", "精确命中 0 分排首"
    assert len(full) >= 2, "另一库的非精确命中应保留（无阈值时）"
    d = min(h.score for h in full[1:])
    assert d > 0, "非精确命中必须为正距离"
    thr = retrieval_service.search_multi(
        session, [kb1, kb2], q, embedder=_fake(), store_factory=_factory(settings),
        top_k=5, score_threshold=d / 2)
    assert [h.kb_name for h in thr] == ["mysql-deploy"], \
        "全局阈值过滤后只剩精确命中（阈值在合并后统一应用，而非逐库）"


def test_search_multi_ghost_ids_skipped(session, two_kbs, settings):
    kb1, _ = two_kbs
    store = FaissVectorStore(get_store_dir(kb1.id))
    store.add([(999_999, [float(len("MySQL 主从复制与备份恢复的完整部署流程说明")), 1.0])])
    store.save()  # 幽灵 id：FAISS 有向量、DB 无 chunk 行
    hits = retrieval_service.search_multi(
        session, [kb1], "MySQL 主从复制与备份恢复的完整部署流程说明",
        embedder=_fake(), store_factory=_factory(settings), top_k=5)
    assert all(h.chunk_id != 999_999 for h in hits), "幽灵 id 必须被回表过滤"


def test_search_multi_empty_kbs(session, settings):
    assert retrieval_service.search_multi(session, [], "任意", embedder=_fake(),
                                          store_factory=_factory(settings)) == []


def test_single_search_is_thin_wrapper(session, two_kbs, settings):
    kb1, _ = two_kbs
    hits = retrieval_service.search(
        session, kb1, "MySQL 主从复制与备份恢复的完整部署流程说明",
        embedder=_fake(), store_factory=_factory(settings), top_k=5)
    assert hits and hits[0].kb_name == "mysql-deploy" and hits[0].kb_id == kb1.id


def test_to_refs_carries_kb_name(session, two_kbs, settings):
    kb1, _ = two_kbs
    hits = retrieval_service.search(
        session, kb1, "MySQL 主从复制与备份恢复的完整部署流程说明",
        embedder=_fake(), store_factory=_factory(settings), top_k=5)
    refs = retrieval_service.to_refs(hits)
    assert refs[0]["kb_name"] == "mysql-deploy"
