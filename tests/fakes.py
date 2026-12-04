"""测试公共替身：FakeChat 继承 BaseChatModel（V2 图合同），LangGraph 事件链对其与真模型一致。

FakeEmbedder / make_store 随 V2-3 恢复（master 原样移植，依赖 app.rag.vectorstore）。
"""
import json

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from app.llm import ChatError
from app.rag.vectorstore import FaissVectorStore


class FakeEmbedder:
    """确定性嵌入：向量 = [文本长度, 1.0]——同长度文本距离 0（命中），异长度必 >0。"""

    model = "fake-embed"

    def embed_texts(self, texts):
        return [[float(len(t)), 1.0] for t in texts]

    def embed_query(self, text):
        return [float(len(text)), 1.0]


def make_store(settings):
    """工厂：任意键（kb_id）→ FaissVectorStore（目录锚定测试 settings，键统一 str 化）。"""
    return lambda key: FaissVectorStore(settings.vectorstores_dir / str(key))


class FakeChat(BaseChatModel):
    model: str = "fake-chat"
    tokens: list[str] = ["知识库", "回答"]
    error_after: int | None = None
    tool_script: list[dict] = []
    captured: list = []
    captured_tools: list = []
    captured_configs: list = []
    _bound_tools: list | None = None

    @property
    def _llm_type(self) -> str:
        return "fake-chat"

    def bind_tools(self, tools):
        # 真模型 bind_tools 返回"带工具的新 runnable"，原模型保持无工具——
        # rag/finish 直答节点用原模型，物理上不可能触发工具循环（测试据此区分路径）
        bound = self.model_copy()
        bound._bound_tools = tools
        return bound

    def invoke(self, messages, config=None, **kwargs):
        self.captured_configs.append(config)  # 透传回归断言用
        return super().invoke(messages, config=config, **kwargs)

    def _capture(self, messages, tools=None):
        self.captured.append([dict(m) for m in messages])
        if tools is not None:
            self.captured_tools.append([getattr(t, "name", str(t)) for t in tools])

    def _script_chunk(self):
        """脚本条目 → 事件块：可选先导文本 + 完整 tool_call_chunk；脚本耗尽 → tokens。"""
        if self.tool_script:
            script = self.tool_script.pop(0)
            text = script.get("text") or ""
            if text:
                yield AIMessageChunk(content=text)
            yield AIMessageChunk(content="", tool_call_chunks=[{
                "name": script["name"],
                "args": json.dumps(script.get("arguments", {})),
                "id": f"call_{len(self.captured)}",
                "index": 0,
                "type": "tool_call_chunk",
            }])
            return
        for t in self._token_stream():
            yield AIMessageChunk(content=t)

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        self._capture(messages, tools=self._bound_tools)
        for c in self._script_chunk():
            yield ChatGenerationChunk(message=c)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self._capture(messages, tools=self._bound_tools)
        chunks = list(self._script_chunk())
        # langchain 1.x：AIMessage+AIMessageChunk 的 `+` 语义已变（返回 PromptTemplate）——
        # 合并必须以 chunk 为起点（chunk+chunk），不能从裸 AIMessage 起加
        if not chunks:
            final = AIMessage(content="")
        else:
            final = chunks[0]
            for c in chunks[1:]:
                final = final + c
        return ChatResult(generations=[ChatGeneration(message=final)])

    def _token_stream(self):
        for i, t in enumerate(self.tokens):
            if self.error_after is not None and i >= self.error_after:
                raise ChatError("llm down")
            yield t
