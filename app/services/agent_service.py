"""Agent 执行循环：三模式分发 + 工具循环 + 落库，产出事件字典流。

事件契约（done 恒末帧）：rag → refs/no_hit/delta/error/done（M3 原样）；
agent/agent_with_kb → delta/tool_call/tool_result/error/done（开场不检索，
无 refs/no_hit；引用只进落库的 refs_json）。
"""
from __future__ import annotations

from collections.abc import Iterator

from langchain_core.tools import tool
from sqlalchemy.orm import Session

from app.agent.tool_registry import ToolRegistry
from app.agent.tools import register_builtin_tools
from app.core.config import get_settings
from app.db.models import KB, Conversation, Message
from app.llm import ChatError
from app.rag.prompts import (
    AGENT_FINISH_PROMPT, AGENT_SYSTEM_PROMPT, build_refs_block,
)
from app.services import chat_service, retrieval_service
from app.mcp.client import open_bundle
from app.mcp.runner import LoopRunner

_VALID_MODES = ("rag", "agent", "agent_with_kb")


def _pump(llm, messages, tools):
    """stream_with_tools 的手动泵：裸 str 增量 → delta 事件（SSE 契约要求 dict，
    不能直接 yield from 转发 str）。生成器返回值 = (最终 AIMessage, 本轮全文)。"""
    gen = llm.stream_with_tools(messages, tools)
    text = ""
    while True:
        try:
            token = next(gen)
        except StopIteration as stop:
            return stop.value, text
        text += token
        yield {"type": "delta", "text": token}


def _safe_execute(reg, name: str, args: dict | None) -> str:
    """工具执行永不抛：未注册/异常都返回文本，进 ToolMessage 让模型看见原因。"""
    tool_obj = reg.get(name)
    if tool_obj is None:
        return f"未注册工具: {name}"
    try:
        return tool_obj.invoke(dict(args or {}))
    except Exception as exc:
        return f"工具执行失败: {exc}"


def _make_kb_search_tool(kb, session, embedder, store_factory, hits_out,
                         top_k=None, score_threshold=None):
    """包装 retrieval_service.search 为工具；hits 写入外层容器（最后一次胜出）。"""

    @tool
    def search_knowledge_base(query: str) -> str:
        """在当前会话绑定的知识库中检索相关资料，返回带编号的引用文本。"""
        if kb is None:
            return "当前会话未绑定知识库，无法检索。"
        hits = retrieval_service.search(
            session, kb, query, embedder=embedder, store=store_factory(kb.id),
            top_k=top_k, score_threshold=score_threshold,
        )
        hits_out.clear()  # 闭包写外层容器（不可重赋值——重赋值改的是闭包局部名）
        hits_out.extend(hits)
        return build_refs_block(hits) or "知识库未命中任何资料。"

    return search_knowledge_base


def stream_agent_events(
    session: Session,
    conversation: Conversation,
    query: str,
    *,
    mode: str,
    embedder,
    store_factory,
    llm,
    top_k: int | None = None,
    score_threshold: float | None = None,
) -> Iterator[dict]:
    if mode not in _VALID_MODES:
        raise ValueError(f"非法聊天模式: {mode}")
    if mode == "rag":  # M3 行为原样复用：无工具、开场检索、refs/no_hit 事件
        yield from chat_service.stream_chat(
            session, conversation, query, embedder=embedder,
            store_factory=store_factory, llm=llm,
            top_k=top_k, score_threshold=score_threshold,
        )
        return

    s = get_settings()
    # M3 纪律①：user 即时落库——即使后续全部失败，问题也已在历史里
    session.add(Message(conversation_id=conversation.id, content=query, role="user"))
    session.commit()

    kb = session.get(KB, conversation.kb_id) if conversation.kb_id else None
    reg = ToolRegistry()  # 每次请求新建注册表，不污染全局单例
    register_builtin_tools(reg)
    hits_out: list = []  # search_knowledge_base 最近一次检索的 hits
    if mode == "agent_with_kb":
        reg.register(_make_kb_search_tool(
            kb, session, embedder, store_factory, hits_out,
            top_k=top_k, score_threshold=score_threshold))
    tool_calls_log: list[dict] = []
    answer = ""
    saved = False
    bundle = None                 # open_bundle 失败时 finally 也要能安全跳过
    try:
        # M5 Task 3：MCP 工具合流（必须在 try 内——生成器可能挂起在下面的 yield 上，
        # 断连时 GeneratorExit 只能被 try 对应的 finally 捕获，否则连接泄漏）
        runner = LoopRunner()
        bundle = open_bundle(
            session, runner,
            existing_names={t.name for t in reg.all()}
        )
        for t in bundle.tools:
            reg.register(t)
        for w in bundle.warnings:
            yield {"type": "mcp_warning", "server": w["server"], "detail": w["detail"]}
        tools = reg.all()

        messages: list[dict] = [
            {"role": "system", "content": AGENT_SYSTEM_PROMPT},
            {"role": "user", "content": query},
        ]
        try:
            for _ in range(s.agent_max_rounds):
                final, round_text = yield from _pump(llm, messages, tools)
                answer += round_text  # 断连兜底要累计每一轮已流出的文本
                if final.tool_calls:
                    # 中间轮回灌：tool_calls 透传 langchain 已拼格式，别手工重拼字段
                    messages.append({"role": "assistant",
                                     "content": final.text or "",
                                     "tool_calls": final.tool_calls})
                    for tc in final.tool_calls:
                        yield {"type": "tool_call", "name": tc["name"],
                               "args": tc["args"]}
                        result = _safe_execute(reg, tc["name"], tc.get("args"))
                        yield {"type": "tool_result", "name": tc["name"],
                               "result": result[:500]}  # 事件截断；模型吃全文
                        # id 必须与 assistant.tool_calls 的 id 对齐（OpenAI 协议）
                        messages.append({"role": "tool", "content": result,
                                         "tool_call_id": tc["id"]})
                        tool_calls_log.append({"name": tc["name"],
                                               "arguments": tc["args"]})
                    continue
                break  # 无工具调用 → 最终回答，出循环
            else:
                # max_rounds 耗尽强制收尾：不 bind 工具再流一轮（物理上杜绝再调工具）
                messages.append({"role": "system", "content": AGENT_FINISH_PROMPT})
                for token in llm.stream(messages):
                    answer += token
                    yield {"type": "delta", "text": token}
        except ChatError as exc:  # 只收 LLM 上游失败；意外异常裸抛（不掩盖）
            yield {"type": "error", "detail": str(exc)[:200]}

        # M3 纪律②：assistant 落库 + done 恒末帧（normal 与 error 路径共用）
        if answer:
            msg = Message(conversation_id=conversation.id, content=answer,
                          role="assistant", tool_calls_json=tool_calls_log,
                          refs_json=retrieval_service.to_refs(hits_out))
            session.add(msg)
            session.commit()
            saved = True
            yield {"type": "done", "message_id": msg.id}
        else:
            yield {"type": "done", "message_id": None}
    finally:
        # M3 纪律③：断连兜底——GeneratorExit 在 yield 点注入，只能靠 finally；
        # finally 内绝不 yield。保存已生成的部分。
        if not saved and answer:
            session.add(Message(
                conversation_id=conversation.id, content=answer, role="assistant",
                tool_calls_json=tool_calls_log,
                refs_json=retrieval_service.to_refs(hits_out),
            ))
            session.commit()
        if bundle is not None:
            bundle.close()   # 断开 MCP 会话 + 停 runner（幂等；正常完成同样经此关闭）
