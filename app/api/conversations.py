"""会话与消息 API：M9b 归属校验（ensure_conv_owner）+ 创建落 user_id。"""
from fastapi import APIRouter, Depends, HTTPException

from app.api.schemas import ConversationCreate, ConversationOut, ConversationUpdate, MessageOut
from app.db.base import get_session
from app.db.models import KB
from app.security import Principal, get_current_user
from app.services import conversation_service as conv_service  # conv_service = 模块别名
from app.services import scope

conversations_router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


@conversations_router.post("", response_model=ConversationOut)
def create_conversation(
    body: ConversationCreate,
    user: Principal = Depends(get_current_user),
    session=Depends(get_session),
) -> ConversationOut:
    kb = scope.resolve_kb(session, body.kb_name, user) if body.kb_name else None
    conv = conv_service.create_conversation(session, kb, body.title, user_id=user.id)
    return ConversationOut.model_validate(conv)


@conversations_router.get("", response_model=list[ConversationOut])
def list_conversations(
    user: Principal = Depends(get_current_user),
    session=Depends(get_session),
) -> list[ConversationOut]:
    return [ConversationOut.model_validate(c)
            for c in conv_service.list_conversations(session, user)]


def _own_conv(session, cid: int, user: Principal):
    conv = conv_service.get_conversation(session, cid)
    if conv is None:
        raise HTTPException(status_code=404, detail=f"会话不存在: {cid}")
    scope.ensure_conv_owner(conv, user)
    return conv


@conversations_router.put("/{cid:int}", response_model=ConversationOut)
def update_conversation(
    cid: int,
    body: ConversationUpdate,
    user: Principal = Depends(get_current_user),
    session=Depends(get_session),
) -> ConversationOut:
    conv = _own_conv(session, cid, user)
    if "kb_name" in body.model_fields_set:  # 显式提供才变更：null=解绑，名字=换绑
        kb = scope.resolve_kb(session, body.kb_name, user) if body.kb_name else None
        conv = conv_service.update_conversation_binding(session, conv, kb)
    return ConversationOut.model_validate(conv)


@conversations_router.get("/{cid:int}/messages", response_model=list[MessageOut])
def get_messages(
    cid: int,
    user: Principal = Depends(get_current_user),
    session=Depends(get_session),
) -> list[MessageOut]:
    _own_conv(session, cid, user)
    msgs = conv_service.get_messages(session, cid)  # 归属已校验，非 None
    return [MessageOut.model_validate(m) for m in msgs]


@conversations_router.delete("/{cid:int}")
async def delete_conversation(
    cid: int,
    user: Principal = Depends(get_current_user),
    session=Depends(get_session),
) -> dict:
    conv = _own_conv(session, cid, user)
    await conv_service.delete_conversation(session, conv.id)
    return {"ok": True}
