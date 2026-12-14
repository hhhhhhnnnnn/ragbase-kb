"""M10c 会话桥接：前端 session_id（客户端 UUID）→ ragbase Conversation（int 主键）。

resolve_or_create(uuid, title) -> Conversation——存在即命中；否则 create_conversation
(user_id=0) + 写映射。悬空映射（会话已被删）复活为新会话并重绑同一 uuid 行。
resolve_for_session 为终审 C2 双轨入口：纯数字 session_id = 既有 conversation id
（会话列表点开的会话，含 M10b 遗产）直用；其余按 UUID 映射。
P0 语义：全部会话挂 admin 托管（user_id=0）、不绑 KB（kb=None，前端走 agent 模式；
绑 KB 属 P1 KB 管理页）。
"""
from __future__ import annotations

from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import AiuiSessionMap, Conversation, Message
from app.security import Principal
from app.services import conversation_service as convs

DEV_PRINCIPAL = Principal(id=0, username="aiui", is_admin=True)


def resolve_or_create(session: Session, uuid: str, title: str, user_id: int = 0) -> Conversation:
    conv_row = session.get(AiuiSessionMap, uuid)
    if conv_row is not None:
        conv = convs.get_conversation(session, conv_row.conversation_id or 0)
        if conv is not None:
            return conv
        conv = convs.create_conversation(session, None, title, user_id=user_id)
        conv_row.conversation_id = conv.id
        session.commit()
        return conv
    conv = convs.create_conversation(session, None, title, user_id=user_id)
    session.add(AiuiSessionMap(uuid=uuid, conversation_id=conv.id))
    try:
        session.commit()
    except IntegrityError:
        # 终审 I4：同 UUID 并发映射竞态——败者回滚重查，命中胜者映射；清掉自己刚
        # 落库的孤儿会话（防重复标题会话出现在列表）
        session.rollback()
        row = session.get(AiuiSessionMap, uuid)
        if row is not None:
            existing = convs.get_conversation(session, row.conversation_id or 0)
            if existing is not None:
                loser = convs.get_conversation(session, conv.id)
                if loser is not None:
                    session.execute(delete(Message).where(Message.conversation_id == loser.id))
                    session.delete(loser)
                    session.commit()
                return existing
        raise
    return conv


def resolve_for_session(session: Session, session_id: str, title: str, user=None) -> Conversation:
    """终审 C2 双轨入口 + C3 归属：纯数字 = 既有会话 id（admin 或本人；他人 →
    PermissionError）；不存在则新建（user_id 按身份）。其余（前端 UUID）走映射表
    （新建按身份归属；命中的他人会话同样拒绝）。user=None → DEV_PRINCIPAL。"""
    from app.security import Principal

    user = user or DEV_PRINCIPAL
    if session_id.isdigit():
        conv = convs.get_conversation(session, int(session_id))
        if conv is not None:
            if not user.is_admin and conv.user_id != user.id:
                raise PermissionError("无权访问该会话")
            return conv
        return convs.create_conversation(session, None, title,
                                         user_id=0 if user.is_admin else user.id)
    return resolve_or_create(session, session_id, title,
                             user_id=0 if user.is_admin else user.id)


def drop_for_conversation(session: Session, conversation_id: int) -> None:
    """删除会话时同步清映射行（防悬空；调用方负责 commit）。"""
    session.execute(delete(AiuiSessionMap).where(AiuiSessionMap.conversation_id == conversation_id))
