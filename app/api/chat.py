"""SSE 流式问答端点。"""
import json

from fastapi import APIRouter, Depends, HTTPException
from sse_starlette import EventSourceResponse

from app.api.deps import get_embedder, get_llm, get_store_factory
from app.api.schemas import ChatIn
from app.db.base import get_session
from app.security import Principal, get_current_user
from app.services import agent_service, chat_service, conversation_service, scope

chat_router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


@chat_router.post("")
def chat(
    body: ChatIn,
    user: Principal = Depends(get_current_user),
    session=Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
    llm=Depends(get_llm),
):
    conv = conversation_service.get_conversation(session, body.conversation_id)
    if conv is None:
        # Review Focus #5：必须在开流之前拒绝——一旦 return EventSourceResponse，
        # 状态码锁死 200，之后一切错误只能在流内发 error 事件，回不了头
        raise HTTPException(status_code=404, detail=f"会话不存在: {body.conversation_id}")
    scope.ensure_conv_owner(conv, user)  # M9b：跨用户会话一律 404（开流前）

    def gen():
        # 签名差异：stream_chat 无 mode 参数——分支调用，SSE 帧转换保持不变
        if body.mode == "rag":
            events = chat_service.stream_chat(
                session, conv, body.query,
                embedder=embedder, store_factory=store_factory, llm=llm,
                top_k=body.top_k, score_threshold=body.score_threshold,
            )
        else:
            events = agent_service.stream_agent_events(
                session, conv, body.query, mode=body.mode,
                embedder=embedder, store_factory=store_factory, llm=llm,
                top_k=body.top_k, score_threshold=body.score_threshold,
            )
        for e in events:
            payload = {k: v for k, v in e.items() if k != "type"}
            yield {"event": e["type"], "data": json.dumps(payload, ensure_ascii=False)}

    return EventSourceResponse(gen(), media_type="text/event-stream")