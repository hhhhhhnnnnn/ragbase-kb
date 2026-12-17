"""pgvector 后端集成测试（P2 计划 Task 2）——连本机真实 PG（vector 扩展 + kb_vectors 表）。

前置：alembic upgrade head 已建表（Task 6 统一执行）；缺失时 skip，不阻塞 CI。
BIG_KB 隔离段：测试专用 kb_id（9_000_001+），真实数据不会占用；kb 行随测试建/删。
维度：kb_vectors 列为 vector(1024)（生产维度）——测试向量一律 1024 维（维度化辅助函数）。
"""
import pytest
from sqlalchemy import create_engine, text

PG = "postgresql+psycopg://admin:admin@127.0.0.1:5432/ragbase"
BIG_KB = 9_000_001

_engine = None


def vec_a() -> list[float]:
    return [0.1] * 1023 + [0.9]


def vec_b() -> list[float]:
    return [0.9] * 1023 + [0.1]


def _pg_ready() -> bool:
    global _engine
    try:
        if _engine is None:
            _engine = create_engine(PG)
        with _engine.connect() as c:
            has_ext = c.execute(text(
                "SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector')")).scalar()
            has_table = c.execute(text("SELECT to_regclass('kb_vectors') IS NOT NULL")).scalar()
            return bool(has_ext and has_table)
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _pg_ready(), reason="pgvector/kb_vectors 表不可用（先 alembic upgrade head）")


@pytest.fixture()
def pg_kb():
    """测试专用 KB 行（FK 需要）；结束清理（kb_vectors 行随 CASCADE 清）。"""
    with _engine.begin() as c:
        c.execute(text(
            "INSERT INTO kb (id, name, description, embed_model, user_id, create_time) "
            "VALUES (:id, 'pgv-test', '', 'bge', 0, CURRENT_TIMESTAMP) "
            "ON CONFLICT (id) DO NOTHING"), {"id": BIG_KB})
    yield BIG_KB
    with _engine.begin() as c:
        c.execute(text("DELETE FROM kb WHERE id = :id"), {"id": BIG_KB})


def _store(kb_id: int):
    from app.rag.vectorstore_pg import PgVectorStore

    return PgVectorStore(kb_id, _engine)


def test_add_search_remove_roundtrip(pg_kb):
    s = _store(BIG_KB)
    s.reset()
    s.add([(1, vec_a()), (2, vec_b())])
    hits = s.search(vec_a(), top_k=2)
    assert hits[0][0] == 1 and hits[0][1] == 0.0, "自查询平方 L2 距离为 0"
    assert [i for i, _ in hits] == [1, 2], "按距离升序"
    s.remove_ids([1])
    assert [i for i, _ in s.search(vec_a(), top_k=2)] == [2]
    s.reset()
    assert s.search(vec_a()) == []


def test_search_squared_l2_known_value(pg_kb):
    """终审 I7：非自查询的已知平方 L2 值——漏 POWER(dist,2) 会得线性 L2（0.4 ≠ 0.16）。"""
    s = _store(BIG_KB)
    s.reset()
    s.add([(1, vec_a()), (2, vec_b())])
    q = [0.1] * 1023 + [0.5]  # 与 vec_a 仅末维差 0.4 → 平方 L2 = 0.16
    hits = s.search(q, top_k=2)
    assert hits[0][0] == 1
    assert hits[0][1] == pytest.approx(0.4 ** 2), "分数必须是平方 L2（POWER 缺失即失败）"
    assert hits[1][1] > hits[0][1], "vec_b（整体差异）更远"
    assert s.search(q, top_k=2, score_threshold=0.1) == [], "阈值过滤：0.16 > 0.1 全部滤除"
    s.reset()


def test_startup_guard_ready(pg_kb):
    """终审 I2：启动守卫——扩展/表/维度齐备时不抛。"""
    from app.rag.vectorstore_pg import ensure_ready

    ensure_ready(_engine, 1024)


def test_startup_guard_dim_mismatch(pg_kb):
    from app.rag.vectorstore_pg import ensure_ready

    with pytest.raises(RuntimeError, match="不一致"):
        ensure_ready(_engine, 999)


def test_kb_isolation(pg_kb):
    s1 = _store(BIG_KB)
    s_other = _store(BIG_KB + 1)  # 无 kb 行——软关联允许；行为：查不到任何向量
    s1.reset()
    s_other.reset()
    s1.add([(1, vec_a())])
    assert s_other.search(vec_a()) == [], "库间隔离（kb_id 过滤）"
    s1.reset()


def test_dimension_mismatch_readable(pg_kb):
    s = _store(BIG_KB)
    with pytest.raises(Exception, match="维度"):
        s.add([(1, [0.1] * 3)])  # embedding_dim=1024 ≠ 3
    with pytest.raises(Exception, match="维度"):
        s.search([0.1] * 3)
    s.reset()


def test_upsert_same_id_overwrites(pg_kb):
    s = _store(BIG_KB)
    s.reset()
    s.add([(1, vec_a())])
    s.add([(1, vec_b())])  # 同 chunk_id 重写（reingest 场景）
    hits = s.search(vec_b(), top_k=1)
    assert hits[0][0] == 1 and hits[0][1] == 0.0, "upsert 覆盖旧向量"
    s.reset()


def test_save_is_noop(pg_kb):
    s = _store(BIG_KB)
    s.save()  # 协议占位：不抛异常即可
