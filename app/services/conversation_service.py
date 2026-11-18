"""会话服务：闲聊/挂库两种会话的 CRUD，消息随会话级联删除。"""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import Conversation, Message
from app.services import kb_service as kbs
from app.services.errors import KbNotFoundError


def create_conversation(session: Session, kb_name: str | None, title: str) -> Conversation:
    kb_name = kb_name or None  # 空串归一化为闲聊（None = 不挂知识库）
    kb = None
    if kb_name is not None:
        kb = kbs.get_kb(session, kb_name)
        if kb is None:
            raise KbNotFoundError(f"知识库不存在: {kb_name}")
    conv = Conversation(kb_id=kb.id if kb else None, title=title)
    session.add(conv)
    session.commit()
    return conv


def list_conversations(session: Session) -> list[Conversation]:
    return list(session.scalars(
        select(Conversation).order_by(Conversation.id.desc())  # 新的在前
    ).all())


def get_conversation(session: Session, cid: int) -> Conversation | None:
    return session.get(Conversation, cid)  # 主键快捷查询，无递归


def get_messages(session: Session, cid: int) -> list[Message] | None:
    if get_conversation(session, cid) is None:
        return None  # 会话不存在（区别于 [] = 存在但还没聊过）
    return list(session.scalars(
        select(Message).where(Message.conversation_id == cid).order_by(Message.id.asc())
    ).all())


def delete_conversation(session: Session, cid: int) -> bool:
    conv = get_conversation(session, cid)
    if conv is None:
        return False
    session.execute(delete(Message).where(Message.conversation_id == cid))  # 先删子（消息）
    session.delete(conv)  # 再删父（会话）
    session.commit()      # 单事务单提交
    return True
