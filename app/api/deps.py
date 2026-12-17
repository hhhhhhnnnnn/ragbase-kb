"""API 层依赖：V2 图模型 + 摄取/检索的 embedder 与向量库工厂。"""
from fastapi import HTTPException

from app.agent.graph import make_llm
from app.core.config import get_settings
from app.rag.embedder import OpenAIEmbeddingClient
from app.rag.vectorstore import FaissVectorStore


def get_embedder() -> OpenAIEmbeddingClient:
    s = get_settings()
    return OpenAIEmbeddingClient(
        base_url=s.embedding_base_url, api_key=s.embedding_api_key,
        model=s.embedding_model, batch_size=s.embedding_batch_size,
        timeout=s.embedding_timeout,
    )


def get_store_factory():
    """P2 计划 Task 1/2：按 settings.vector_backend 分发向量存储工厂。"""
    backend = get_settings().vector_backend
    if backend == "faiss":
        def make(kb_id: int) -> FaissVectorStore:
            return FaissVectorStore(get_settings().vectorstores_dir / str(kb_id))  # 目录按 kb.id
        return make
    if backend == "pgvector":
        from app.db.base import get_engine  # 延迟导入：避免 config 循环
        from app.rag.vectorstore_pg import PgVectorStore

        def make_pg(kb_id: int) -> PgVectorStore:
            return PgVectorStore(kb_id, get_engine())
        return make_pg
    raise HTTPException(status_code=500, detail=f"未知向量后端: {backend}")


def get_llm():
    if not get_settings().llm_model:
        raise HTTPException(status_code=503, detail="LLM 未配置（llm_model 为空）")
    return make_llm()
