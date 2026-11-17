from app.core.config import get_settings
from app.rag.embedder import OpenAIEmbeddingClient
from app.rag.vectorstore import FaissVectorStore


def get_embedder()->OpenAIEmbeddingClient:
    s=get_settings()
    return OpenAIEmbeddingClient(
        base_url=s.embedding_base_url,api_key=s.embedding_api_key,
        model=s.embedding_model,batch_size=s.embedding_batch_size,
        timeout=s.embedding_timeout
    )

def get_store_factory():
    def make(kb_name:str)->FaissVectorStore:
        return FaissVectorStore(get_settings().vectorstores_dir/kb_name)
    return make

