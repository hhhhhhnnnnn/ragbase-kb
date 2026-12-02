"""API 层依赖注入工厂：service 由此拿到真实 embedder/store/llm。"""
from fastapi import HTTPException

from app.core.config import get_settings
from app.llm import OpenAIChatClient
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
    def make(kb_id: int) -> FaissVectorStore:
        return FaissVectorStore(get_settings().vectorstores_dir / str(kb_id))  # M9b：目录按 kb.id
    return make


def get_llm() -> OpenAIChatClient:
    s = get_settings()
    if not s.llm_model:
        raise HTTPException(status_code=503, detail="LLM 未配置（config.yaml 的 llm_model 为空）")
    return OpenAIChatClient(
        base_url=s.llm_base_url, api_key=s.llm_api_key, model=s.llm_model,
        temperature=s.llm_temperature, max_tokens=s.llm_max_tokens,
    )
