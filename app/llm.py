"""LLM 流式对话客户端：langchain-openai 薄包装。"""
from __future__ import annotations

from collections.abc import Iterator

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI


class ChatError(Exception):
    """LLM 上游失败，chat 端点映射为 502。"""


class OpenAIChatClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.3,
        max_tokens: int = 2048,
        lc_client=None,  # 测试注入替身（鸭子类型：有 .stream(消息列表) 即可）
    ) -> None:
        self._lc = lc_client or ChatOpenAI(
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            api_key=api_key,
            base_url=base_url,
            streaming=True,
        )

    def stream(self, messages: list[dict]) -> Iterator[str]:
        lc_msgs = [
            SystemMessage(m["content"]) if m["role"] == "system"
            else HumanMessage(m["content"])
            for m in messages
        ]
        try:
            for chunk in self._lc.stream(lc_msgs):
                text = str(chunk)  # AIMessageChunk → content 字符串；替身纯字符串同型
                if text:
                    yield text
        except Exception as exc:  # langchain/openai 底层异常统一收敛
            raise ChatError(f"llm 流式失败: {exc}") from exc
