"""Task 6 测试公共替身：确定性 FakeEmbedder + tmp 目录的 store 工厂。"""
from app.llm import ChatError
from app.rag.vectorstore import FaissVectorStore


class FakeEmbedder:
    model = "fake-embed"

    def embed_texts(self, texts):
        return [[float(len(t)), 1.0] for t in texts]

    def embed_query(self, text):
        return [float(len(text)), 1.0]


def make_store(settings):
    """工厂：kb_name -> FaissVectorStore（目录锚定在测试 settings 的 vectorstores 下）。"""
    return lambda kb_name: FaissVectorStore(settings.vectorstores_dir / kb_name)


class FakeChat:
    """Task 4 测试替身：脚本化流式 LLM，可注入失败时机并捕获收到的消息。"""

    model = "fake-chat"

    def __init__(self, tokens=("知识库", "回答"), error_after=None):
        self.tokens = list(tokens)
        self.error_after = error_after  # 第 n 个 token 后抛 ChatError（None = 不失败）
        self.captured = []              # 每次收到的 messages 快照

    def stream(self, messages):
        self.captured.append([dict(m) for m in messages])
        for i, t in enumerate(self.tokens):
            if self.error_after is not None and i >= self.error_after:
                raise ChatError("llm down")
            yield t
