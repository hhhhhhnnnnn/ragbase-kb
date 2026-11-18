import pytest

from app.rag.vectorstore import FaissVectorStore


def test_add_search_roundtrip(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    assert store.dim is None  # 未 add 前 dim 未知
    store.add([(1, [0.0, 0.0]), (2, [1.0, 1.0]), (3, [5.0, 5.0])])
    assert store.dim == 2
    hits = store.search([1.0, 1.0], top_k=2)
    assert hits[0][0] == 2 and hits[0][1] == pytest.approx(0.0)
    assert [i for i, _ in store.search([1.0, 1.0], top_k=3)] == [2, 1, 3]


def test_save_and_reload(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    store.add([(1, [0.0, 0.0]), (2, [1.0, 1.0])])
    store.save()
    reloaded = FaissVectorStore(tmp_path / "vs")
    assert reloaded.dim == 2
    assert reloaded.search([1.0, 1.0], top_k=1)[0][0] == 2


def test_remove_ids(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    store.add([(1, [0.0, 0.0]), (2, [1.0, 1.0]), (3, [2.0, 2.0])])
    store.remove_ids([2])
    assert [i for i, _ in store.search([1.0, 1.0], top_k=3)] == [1, 3]
    store.save()
    assert FaissVectorStore(tmp_path / "vs").search([1.0, 1.0], top_k=3)[0][0] == 1


def test_score_threshold_filters_by_distance(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    store.add([(1, [0.0, 0.0]), (2, [3.0, 4.0])])
    hits = store.search([0.0, 0.0], top_k=5, score_threshold=10.0)
    assert [i for i, _ in hits] == [1]  # id2 距离 25 > 10 被过滤


def test_dim_mismatch_rejected(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    store.add([(1, [0.0, 0.0])])
    with pytest.raises(ValueError):
        store.add([(2, [0.0, 0.0, 0.0])])


def test_empty_search(tmp_path):
    assert FaissVectorStore(tmp_path / "vs").search([1.0], top_k=3) == []
