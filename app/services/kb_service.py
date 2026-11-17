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


def create_kb(session: Session, *, name: str, description: str, embed_model: str) -> KB:
    if not NAME_RE.match(name):
        raise ValueError(f"非法知识库名称: {name!r}")
    if get_kb(session, name) is not None:
        raise KbExistsError(f"知识库已存在: {name}")
    if name.lower() in _RESERVED or len(name)>50:
        raise ValueError(f"保留知识库名：{name}")
    kb = KB(name=name, description=description, embed_model=embed_model)
    session.add(kb)
    try:
        session.commit()
    except IntegrityError as exc:
        # 并发窗口：预查通过后提交撞 kb.name 唯一约束 → 与预查同样映射为 KbExistsError
        session.rollback()
        raise KbExistsError(f"知识库已存在: {name}") from exc
    return kb


def get_kb(session: Session, name: str) -> Optional[KB]:
    return session.scalar(select(KB).where(KB.name == name))


def list_kbs(session: Session) -> list[KB]:
    return list(session.scalars(select(KB)).all())


def update_kb(session: Session, name: str, *, description: str) -> Optional[KB]:
    kb = get_kb(session, name)
    if kb is None:
        return None
    kb.description = description
    session.commit()
    return kb


def delete_kb(session: Session, name: str) -> bool:
    kb = get_kb(session, name)
    if kb is None:
        return False
    # 同一事务内子表 → detach 对话 → 库行，单次 commit（全有或全无，失败整体回滚）
    session.execute(delete(KBChunk).where(KBChunk.kb_id == kb.id))
    session.execute(delete(KBFile).where(KBFile.kb_id == kb.id))
    session.execute(update(Conversation).where(Conversation.kb_id == kb.id).values(kb_id=None))
    session.execute(delete(KB).where(KB.id == kb.id))
    session.commit()
    vdir = get_settings().vectorstores_dir / name
    if vdir.exists():
        shutil.rmtree(vdir, ignore_errors=True)
    return True
