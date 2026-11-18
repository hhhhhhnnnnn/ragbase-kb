"""会话与消息 API：闲聊/挂库两种会话的 CRUD，消息随会话级联删除。"""
from fastapi import APIRouter, Depends, HTTPException

from app.api.schemas import ConversationCreate, ConversationOut, MessageOut
from app.db.base import get_session
from app.services import conversation_service as conv_service  # conv_service = 模块别名
from app.services.errors import KbNotFoundError

conversations_router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


@conversations_router.post("", response_model=ConversationOut)
def create_conversation(
    body: ConversationCreate,
    session=Depends(get_session),
) -> ConversationOut:
    try:
        conv = conv_service.create_conversation(session, body.kb_name, body.title)
    except KbNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return ConversationOut.model_validate(conv)


@conversations_router.get("", response_model=list[ConversationOut])
def list_conversations(session=Depends(get_session)) -> list[ConversationOut]:
    return [ConversationOut.model_validate(c)
            for c in conv_service.list_conversations(session)]


@conversations_router.get("/{cid:int}/messages", response_model=list[MessageOut])
def get_messages(
    cid: int,
    session=Depends(get_session),
) -> list[MessageOut]:
    msgs = conv_service.get_messages(session, cid)
    if msgs is None:  # None → 404；[] → 200 空数组（会话存在但还没聊过）
        raise HTTPException(status_code=404, detail=f"会话不存在: {cid}")
    return [MessageOut.model_validate(m) for m in msgs]


@conversations_router.delete("/{cid:int}")
def delete_conversation(cid: int, session=Depends(get_session)) -> dict:
    if not conv_service.delete_conversation(session, cid):
        raise HTTPException(status_code=404, detail=f"会话不存在: {cid}")
    return {"ok": True}
