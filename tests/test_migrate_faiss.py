"""FAISS→pgvector 迁移脚本核心函数测试（P2 计划 Task 6 + 终审 I4/I5/I9）。

终审 I9 修复史：pg_ready_engine 曾漏 import text → NameError 被 except 吞掉 →
两个 PG 用例被静默 skip；向量一律 1024 维（PgVectorStore._check_dim 按
embedding_dim=1024 校验，2 维向量在 PG 可用环境下无法合法执行）。
"""
import pytest
from sqlalchemy import create_engine, text

from app.rag.vectorstore import FaissVectorStore
from scripts.migrate_faiss_to_pgvector import collect_vectors, migrate_one


def _v(base: float) -> list[float]:
    """1024 维测试向量（kb_vectors 列固定 vector(1024)）。"""
    return [base] * 1024


@pytest.fixture()
def kb_dir(tmp_path):
    return tmp_path / "777001"


def test_collect_empty_or_missing(kb_dir):
    assert collect_vectors(kb_dir) == [], "目录缺失 → 空列表（跳过不炸）"
    kb_dir.mkdir(exist_ok=True)
    assert collect_vectors(kb_dir) == [], "空索引 → 空列表"


def test_collect_corrupt_index(kb_dir):
    """终审 I5：FaissVectorStore 构造即 read_index——损坏文件必须被异常保护捕获（skip 不炸）。"""
    kb_dir.mkdir(parents=True, exist_ok=True)
    (kb_dir / "index.faiss").write_bytes(b"definitely-not-a-faiss-index")
    assert collect_vectors(kb_dir) == [], "损坏索引 → 空列表（warn + skip）"


def test_collect_all_vectors(tmp_path, kb_dir):
    store = FaissVectorStore(kb_dir)
    store.add([(11, _v(0.1)), (22, _v(0.3))])
    store.save()
    vecs = collect_vectors(kb_dir)
    assert {i for i, _ in vecs} == {11, 22}
    assert all(len(v) == 1024 for _, v in vecs)


def test_migrate_one_idempotent(pg_ready_engine, pg_kb_row):
    """重复运行幂等：两次迁移后计数一致（Review Focus #4；整库替换语义下天然幂等）。"""
    vecs = [(1, _v(0.1)), (2, _v(0.3))]
    migrate_one(pg_ready_engine, pg_kb_row, vecs, dry_run=False)
    migrate_one(pg_ready_engine, pg_kb_row, vecs, dry_run=False)
    with pg_ready_engine.connect() as c:
        n = c.execute(text("SELECT COUNT(*) FROM kb_vectors WHERE kb_id = :k"),
                      {"k": pg_kb_row}).scalar()
    assert n == 2, "重复迁移不翻倍"


def test_migrate_one_replaces_stale_rows(pg_ready_engine, pg_kb_row):
    """终审 I4：以 FAISS 为准——目标库残留旧行必须被清掉。

    场景：上次迁移中断只迁了一部分 → 重跑全量后目标库恰好等于 FAISS 全集；
    源库变空（[]）→ 目标库清空。纯 upsert 语义无法保证这一点。
    """
    vecs = [(1, _v(0.1)), (2, _v(0.3))]

    def count():
        with pg_ready_engine.connect() as c:
            return c.execute(text("SELECT COUNT(*) FROM kb_vectors WHERE kb_id = :k"),
                             {"k": pg_kb_row}).scalar()

    migrate_one(pg_ready_engine, pg_kb_row, vecs[:1], dry_run=False)  # 模拟中断：只迁一半
    assert count() == 1
    migrate_one(pg_ready_engine, pg_kb_row, vecs, dry_run=False)      # 重跑全量
    assert count() == 2, "整库替换：残留旧行被清掉，计数 = FAISS 全集"
    migrate_one(pg_ready_engine, pg_kb_row, [], dry_run=False)        # 源库变空
    assert count() == 0, "空 FAISS → 目标库清空（不留幽灵）"


def test_migrate_one_dry_run_no_write(pg_ready_engine, pg_kb_row):
    n = migrate_one(pg_ready_engine, pg_kb_row, [(1, _v(0.1))], dry_run=True)
    assert n == 1
    with pg_ready_engine.connect() as c:
        n_db = c.execute(text("SELECT COUNT(*) FROM kb_vectors WHERE kb_id = :k"),
                         {"k": pg_kb_row}).scalar()
    assert n_db == 0, "dry-run 不写库"


@pytest.fixture()
def pg_ready_engine():
    """本机 PG + vector 扩展 + kb_vectors 表（Task 6 alembic 后可用）；缺失 skip。"""
    engine = create_engine("postgresql+psycopg://admin:admin@127.0.0.1:5432/ragbase")
    try:
        with engine.connect() as c:
            ok = c.execute(text(
                "SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector') "
                "AND to_regclass('kb_vectors') IS NOT NULL")).scalar()
    except Exception:
        ok = False
    if not ok:
        pytest.skip("pgvector/kb_vectors 不可用")
    return engine


@pytest.fixture()
def pg_kb_row(pg_ready_engine):
    kb_id = 9_000_002
    with pg_ready_engine.begin() as c:
        c.execute(text(
            "INSERT INTO kb (id, name, description, embed_model, user_id, create_time) "
            "VALUES (:id, 'migr-test', '', 'bge', 0, CURRENT_TIMESTAMP) "
            "ON CONFLICT (id) DO NOTHING"), {"id": kb_id})
    yield kb_id
    with pg_ready_engine.begin() as c:
        c.execute(text("DELETE FROM kb WHERE id = :id"), {"id": kb_id})
