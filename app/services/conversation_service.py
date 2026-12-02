"""会话服务：闲聊/挂库两种会话的 CRUD，消息随会话级联删除。"""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import KB, Conversation, Message
from app.security import Principal


def create_conversation(
    session: Session, kb: Conversation | KB | None, title: str, user_id: int = 0
) -> Conversation:
    """kb 为已解析的 KB 对象（None = 闲聊会话）；user_id 由路由按当前身份写入。"""
    conv = Conversation(kb_id=kb.id if kb else None, title=title, user_id=user_id)
    session.add(conv)
    session.commit()
    return conv


def update_conversation_binding(
    session: Session, conv: Conversation, kb: KB | None
) -> Conversation:
    """换绑/绑定/解绑知识库：kb=None = 解绑（闲聊）；KB 对象由路由经 resolve_kb 校验归属。"""
    conv.kb_id = kb.id if kb else None
    session.commit()
    return conv


def list_conversations(session: Session, principal: Principal | None = None) -> list[Conversation]:
    rows = list(session.scalars(
        select(Conversation).order_by(Conversation.id.desc())  # 新的在前
    ).all())
    if principal is None or principal.is_admin:
        return rows
    return [c for c in rows if c.user_id == principal.id]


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
