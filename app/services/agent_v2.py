"""V2 上下文装配：message 表为唯一真相源 + 会话记忆压缩（V2-5）。

压缩语义（设计文档裁定 3/4）：历史 token 估算（langchain-core
count_tokens_approximately）超阈值 → 把更早轮次摘要写 conversation.summary（**永不
删 message 行**），摘要注入 system；图输入装配时裁剪。摘要生成走 llm 本体；
llm 缺位时退化为确定性截断拼接（保底可测）。

框架优先说明：langchain 官方 SummarizationMiddleware 面向 create_agent 中间件栈，
与本项目（设计已裁定自建 StateGraph）不兼容——故压缩自建，但 token 估算采用
规范建议的 langchain-core count_tokens_approximately。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.messages.utils import count_tokens_approximately

from app.core.config import get_settings
from app.db.models import Conversation, Message
from app.rag.prompts import AGENT_SYSTEM_PROMPT

SUMMARY_TAG = "【先前对话摘要】"

SYSTEM_PROMPTS = {
    # rag 模式不在此列：system 由检索节点按命中与否注入 prompts.py 的
    # RAG_SYSTEM_PROMPT（含编号引用块）/ NO_HIT_SYSTEM_PROMPT（v1 语义）
    "agent": AGENT_SYSTEM_PROMPT,
    "agent_with_kb": AGENT_SYSTEM_PROMPT,
}

_SUMMARIZE_PROMPT = (
    "你是会话记忆压缩器。请把下面的先前对话（可含更早的旧摘要）压缩成一份不超过 300 字的"
    "中文要点摘要，保留：用户的目标与关键结论、重要事实与数字、未决事项。"
    "只输出摘要正文，不要评论。\n\n"
)


def _row_message(role: str, content: str):
    return HumanMessage(content=content) if role == "user" else AIMessage(content=content)


def _transcript(rows) -> str:
    return "\n".join(
        f"{'用户' if r.role == 'user' else '助手'}：{r.content[:500]}" for r in rows
    )


def _summarize(llm, prior_summary: str, older) -> str:
    transcript = _transcript(older)
    if prior_summary:
        transcript = f"{SUMMARY_TAG}\n{prior_summary}\n\n" + transcript
    if llm is None:  # 保底：确定性截断拼接（无模型时压缩仍可用、可测）
        merged = f"{prior_summary}\n{older[0].content[:200]}".strip() if older else prior_summary
        return merged[:600]
    # 规则进 system、内容进 user——单 SystemMessage 的对话会被部分 OpenAI 兼容实现
    # 400 拒绝（M10b-6 实机验收发现：压缩首次真实触发即暴露）
    return str(
        llm.invoke([
            SystemMessage(content=_SUMMARIZE_PROMPT),
            HumanMessage(content=transcript),
        ]).content
    ).strip()


def _with_summary(system: str | None, summary: str) -> str | None:
    """摘要并入 system 文本（agent 模式并入模式提示；rag 模式独立成帧）。"""
    if not summary:
        return system
    block = f"{SUMMARY_TAG}\n{summary}"
    return f"{system}\n\n{block}" if system else block


def assemble(session: Session, conv: Conversation, query: str, mode: str, *,
             with_system: bool = True, llm=None, persona: str | None = None) -> list:
    """图输入：[System(+摘要)] + 记忆窗口（BaseMessage 对象）+ 本轮 HumanMessage。

    langchain 1.x 不再接受 dict/元组形式——必须传消息对象，否则下游全部劣化为
    PromptTemplate 包装（导致流式内容丢失）。rag 模式传 with_system=False：
    RAG/NO_HIT system 由图内检索节点按检索结果生成；本函数只负责摘要帧。

    persona（P4）：agent 模式 → 拼接在模式提示之前（通用工具纪律保留，spec 裁定
    「拼接不替换」），与摘要同帧；rag 模式 → 独立 SystemMessage 帧插在摘要帧之前
    （检索节点仍把 RAG/NO_HIT system 前插到最前——最终顺序 [RAG system, persona, 摘要, …]）。
    """
    s = get_settings()
    rows = list(session.scalars(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.id.asc())
    ).all())
    summary = conv.summary or ""

    if rows:
        estimate = count_tokens_approximately(
            [SystemMessage(content=summary)] + [_row_message(r.role, r.content) for r in rows]
        )
        keep = max(1, s.memory_keep_messages)
        if estimate > s.memory_compress_threshold and len(rows) > keep:
            older, rows = rows[:-keep], rows[-keep:]  # 裁剪：更早轮次只进摘要
            summary = _summarize(llm, summary, older)
            conv.summary = summary  # 裁定 3：压缩永不删除 message 行——只写 summary 列
            session.commit()

    system = None
    if with_system and mode in SYSTEM_PROMPTS:
        base = SYSTEM_PROMPTS[mode]
        if persona:
            base = f"{persona}\n\n{base}"
        system = _with_summary(base, summary)
    msgs: list = []
    if system:
        msgs.append(SystemMessage(content=system))
    else:
        if persona:
            msgs.append(SystemMessage(content=persona))
        if summary:  # rag：检索节点稍后把 RAG system 前插，persona 帧与摘要帧紧随其后
            msgs.append(SystemMessage(content=_with_summary(None, summary)))
    for r in rows:
        msgs.append(_row_message(r.role, r.content))
    msgs.append(HumanMessage(content=query))
    return msgs
