"""RAG 流式问答编排：检索 → 拼提示 → LLM 流式 → 落库，产出事件字典流。"""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import KB, Conversation, Message
from app.llm import ChatError
from app.rag.prompts import NO_HIT_SYSTEM_PROMPT, RAG_SYSTEM_PROMPT, build_refs_block
from app.services import retrieval_service


def stream_chat(
    session: Session,
    conversation: Conversation,
    query: str,
    *,
    embedder,
    store_factory,
    llm,
    top_k: int | None = None,
    score_threshold: float | None = None,
) -> Iterator[dict]:
    s = get_settings()
    # ① user 消息即时落库：即使 LLM 挂了，用户的问题也已在历史里
    session.add(Message(conversation_id=conversation.id, content=query, role="user"))
    session.commit()

    # ② 检索分支：kb_id 为 None（闲聊）或库被删 → 无检索；否则检索并判定命中
    refs: list[dict] = []
    hits = []
    kb = session.get(KB, conversation.kb_id) if conversation.kb_id else None
    if kb is not None:
        store = store_factory(kb.name)  # 工厂合同：make(kb_name: str)
        hits = retrieval_service.search(
            session, kb, query, embedder=embedder, store=store,
            top_k=top_k if top_k is not None else s.chat_top_k,
            score_threshold=(score_threshold if score_threshold is not None
                             else s.chat_score_threshold),
        )
        if hits:
            refs = [{"chunk_id": h.chunk_id, "file_id": h.file_id,
                     "filename": h.filename, "title": h.meta.get("title"),
                     "score": h.score} for h in hits]

    saved = False
    answer = ""
    try:
        # ③ 事件 1：refs（命中）或 no_hit（未命中/闲聊/库被删）
        if hits:
            yield {"type": "refs", "refs": refs}
            system = RAG_SYSTEM_PROMPT.format(refs_block=build_refs_block(hits))
        else:
            refs = []
            yield {"type": "no_hit"}
            system = NO_HIT_SYSTEM_PROMPT

        # ④ 事件 2..n：delta——LLM 逐 token 产出，answer 累积全文
        try:
            for token in llm.stream([{"role": "system", "content": system},
                                     {"role": "user", "content": query}]):
                answer += token
                yield {"type": "delta", "text": token}
        except ChatError as exc:  # 只收 LLM 上游失败；意外异常让它裸抛（不掩盖）
            yield {"type": "error", "detail": str(exc)[:200]}

        # ⑤ 落库 assistant + 事件末帧 done（error 之后也走这里 → done 恒为末帧）
        if answer:
            msg = Message(
                conversation_id=conversation.id,
                content=answer,
                role="assistant",
                refs_json=refs,
            )
            session.add(msg)
            session.commit()
            saved = True
            yield {"type": "done", "message_id": msg.id}
        else:
            yield {"type": "done", "message_id": None}
    finally:
        # ⑥ 断连兜底（Review Focus #1）：客户端断开时 GeneratorExit 在 yield 点注入，
        # except Exception 捕不到它——只有 finally 能执行。纪律：finally 内绝不 yield。
        if not saved and answer:
            session.add(Message(
                conversation_id=conversation.id,
                content=answer,
                role="assistant",
                refs_json=refs,
            ))
            session.commit()
