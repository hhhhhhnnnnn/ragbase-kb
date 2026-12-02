"""知识库 CRUD 业务逻辑：重名防御 + 路径不安全名二次防御。"""
from __future__ import annotations

import re
import shutil
from typing import Optional

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import KB, Conversation, KBChunk, KBFile
from app.services.errors import KbExistsError

NAME_RE = re.compile(r"^[\w-]+$")
_RESERVED={"con","prn","aux","nul",*[f"com{i}" for i in range(1,10)],*[f"lpt{i}" for i in range(1,10)]}


def create_kb(session: Session, *, name: str, description: str, embed_model: str, user_id: int = 0) -> KB:
    if not NAME_RE.match(name):
        raise ValueError(f"非法知识库名称: {name!r}")
    if session.scalar(select(KB).where(KB.name == name, KB.user_id == user_id)) is not None:
        raise KbExistsError(f"知识库已存在: {name}")
    if name.lower() in _RESERVED or len(name)>50:
        raise ValueError(f"保留知识库名：{name}")
    kb = KB(name=name, description=description, embed_model=embed_model, user_id=user_id)
    session.add(kb)
    try:
        session.commit()
    except IntegrityError as exc:
        # 并发窗口：预查通过后提交撞 (name, user_id) 复合唯一约束 → 同样映射为 KbExistsError
        session.rollback()
        raise KbExistsError(f"知识库已存在: {name}") from exc
    return kb


def get_kb(session: Session, name: str) -> Optional[KB]:
    return session.scalar(select(KB).where(KB.name == name))


def list_kbs(session: Session, principal=None) -> list[KB]:
    rows = list(session.scalars(select(KB)).all())
    if principal is None or principal.is_admin:
        return rows
    return [r for r in rows if r.user_id == principal.id]


def update_kb_obj(session: Session, kb: KB, *, description: str) -> KB:
    kb.description = description
    session.commit()
    return kb


def delete_kb_obj(session: Session, kb: KB) -> None:
    """按对象删除：行级联清理 + 新旧两种布局的磁盘目录一并清除。"""
    session.execute(delete(KBChunk).where(KBChunk.kb_id == kb.id))
    session.execute(delete(KBFile).where(KBFile.kb_id == kb.id))
    session.execute(update(Conversation).where(Conversation.kb_id == kb.id).values(kb_id=None))
    session.execute(delete(KB).where(KB.id == kb.id))
    session.commit()
    import shutil

    from app.core.config import get_settings as _gs
    for d in (_gs().vectorstores_dir / str(kb.id), _gs().vectorstores_dir / kb.name):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
