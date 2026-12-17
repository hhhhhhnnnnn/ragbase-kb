"""VectorStore 协议契约（P2 计划 Task 1）：FaissVectorStore 实现协议、settings 分发字段。"""
import typing

from app.rag.vectorstore import FaissVectorStore, VectorStore


def test_faiss_store_satisfies_vectorstore_protocol():
    """FaissVectorStore 显式实现 VectorStore 协议（runtime_checkable 结构检查）。"""
    assert typing.runtime_checkable(VectorStore), "VectorStore 必须 runtime_checkable 才能做结构检查"
    s = object.__new__(FaissVectorStore)
    assert isinstance(s, VectorStore), "FaissVectorStore 必须实现 VectorStore 协议"


def test_settings_vector_backend_defaults(settings):
    assert settings.vector_backend == "faiss"
    assert settings.embedding_dim == 1024


def test_store_factory_dispatch_faiss(settings):
    """faiss 后端（默认）的工厂行为与现状一致：目录锚定 settings.vectorstores_dir。"""
    from app.api.deps import get_store_factory

    make = get_store_factory()
    store = make(42)
    assert hasattr(store, "search") and hasattr(store, "add") and hasattr(store, "reset")
    assert store.kb_dir == settings.vectorstores_dir / "42"
