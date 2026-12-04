"""LLM 流式对话客户端：langchain-openai 薄包装。"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Generator

from langchain_core.messages import (
    HumanMessage, SystemMessage, AIMessage, AIMessageChunk, ToolMessage,
)
from langchain_openai import ChatOpenAI


class ChatError(Exception):
    """LLM 上游失败，chat 端点映射为 502。"""


def _to_lc_messages(messages: list[dict]) -> list:
    """dict 消息 → langchain 消息（OpenAI 协议 role 全覆盖，M3 分支不动）。"""
    out = []
    for m in messages:
        role = m["role"]
        if role == "system":
            out.append(SystemMessage(m["content"]))
        elif role == "tool":
            out.append(ToolMessage(m["content"], tool_call_id=m["tool_call_id"]))
        elif role == "assistant" and m.get("tool_calls"):
            out.append(AIMessage(content=m.get("content") or "",
                                 tool_calls=m["tool_calls"]))
        else:
            out.append(HumanMessage(m["content"]))
    return out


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
        try:
            for chunk in self._lc.stream(_to_lc_messages(messages)):
                # 真实 ChatOpenAI 产出 AIMessageChunk：str(chunk) 是 repr 不是文本！
                # （M3 潜伏 bug，接真实端点才现形；.text 才是 content）。替身纯字符串直用。
                text = chunk if isinstance(chunk, str) else chunk.text
                if text:
                    yield text
        except Exception as exc:  # langchain/openai 底层异常统一收敛
            raise ChatError(f"llm 流式失败: {exc}") from exc

    def stream_with_tools(
        self, messages: list[dict], tools: list
    ) -> Generator[str, None, AIMessage]:
        """流式产出文本增量；生成器**返回值**是合并后的最终 AIMessage（含 tool_calls）。

        Agent 循环用 `final = yield from llm.stream_with_tools(...)` 接收返回值。
        每次 bind_tools 生成新 Runnable，不修改原 client（每轮工具集可能变化）。
        """
        lc_msgs = _to_lc_messages(messages)
        try:
            chunks = list(self._lc.bind_tools(tools).stream(lc_msgs))
        except Exception as exc:  # langchain/openai 底层异常统一收敛
            raise ChatError(f"llm 流式失败: {exc}") from exc

        final = AIMessageChunk(content="")  # 空流防御：无 chunk → content=""、tool_calls=[]
        for c in chunks:
            text = c.text  # 本 chunk 增量文本（非累积）
            if text:
                yield text
            final = final + c  # langchain chunk 相加，自动按 index 拼 tool_call_chunks
        return AIMessage(content=final.content, tool_calls=final.tool_calls)

