"""Task 6 测试公共替身：确定性 FakeEmbedder + tmp 目录的 store 工厂。"""
from langchain_core.messages import AIMessage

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

    def __init__(self, tokens=("知识库", "回答"), error_after=None, tool_script=None):
        self.tokens = list(tokens)
        self.error_after = error_after  # 第 n 个 token 后抛 ChatError（None = 不失败）
        self.tool_script = list(tool_script or [])
        # 每项 {"name":..., "arguments": {...}}：按顺序描述每轮调用什么工具；
        # script 耗尽后 stream_with_tools 转为纯文本 token 流。
        self.captured = []        # 每次调用收到的 messages 快照
        self.captured_tools = []  # 每次调用收到的工具名单（名字）

    def _capture(self, messages, tools=None):
        self.captured.append([dict(m) for m in messages])
        if tools is not None:  # 仅 stream_with_tools 记录工具名单
            self.captured_tools.append([getattr(t, "name", str(t)) for t in tools])

    def stream(self, messages):
        self._capture(messages)
        yield from self._token_stream()

    def _token_stream(self):
        for i, t in enumerate(self.tokens):
            if self.error_after is not None and i >= self.error_after:
                raise ChatError("llm down")
            yield t

    def stream_with_tools(self, messages, tools):
        """鸭子兼容 OpenAIChatClient.stream_with_tools：
        按 script 顺序不产出增量直接返回带 tool_calls 的 AIMessage；
        script 耗尽后转纯文本 token 流，返回无工具 AIMessage。"""
        self._capture(messages, tools)
        if self.tool_script:
            script = self.tool_script.pop(0)
            text = script.get("text") or ""   # 可选：本轮先流出一段文本再调工具
            if text:
                yield text
            return AIMessage(content=text, tool_calls=[{
                "name": script["name"],
                "args": dict(script.get("arguments", {})),
                "id": f"call_{len(self.captured)}",
                "type": "tool_call",
            }])
        text = ""
        for t in self._token_stream():
            text += t
            yield t
        return AIMessage(content=text, tool_calls=[])
