"""知识库 CRUD 业务逻辑：重名防御 + 路径不安全名二次防御。"""
from __future__ import annotations

import re
import shutil
from typing import Optional

from loguru import logger
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import AgentDefinition, KB, Conversation, KBChunk, KBFile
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
    # 终审 I1：admin 建与既有托管库同名的自有库会静默遮蔽它（按名操作优先自有）
    # → 拒绝（KbExistsError → 路由 409）。托管者自己（user_id=0）走上方常规重名。
    if user_id != 0 and session.scalar(select(KB).where(KB.name == name, KB.user_id == 0)) is not None:
        raise KbExistsError(f"知识库已存在（同名托管库）: {name}")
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
    if principal is None:
        return rows
    if principal.is_admin:
        # 与 resolve_kb 同规则（设计 §4.1-6，用户裁定 a）：admin = 自己的 + 0 托管；
        # 终审 I1：同名时自有库遮蔽托管库（按名操作优先自有）→ 列表剔除被遮蔽行
        own_names = {r.name for r in rows if r.user_id == principal.id}
        return [r for r in rows if r.user_id == principal.id
                or (r.user_id == 0 and r.name not in own_names)]
    return [r for r in rows if r.user_id == principal.id]


def file_counts(session: Session, kb_ids) -> dict[int, int]:
    """kb_id → 文档数（一条 group by；路由组装 KbOut.file_count 用，避免 N+1）。"""
    ids = list(dict.fromkeys(kb_ids))
    if not ids:
        return {}
    rows = session.execute(
        select(KBFile.kb_id, func.count(KBFile.id))
        .where(KBFile.kb_id.in_(ids))
        .group_by(KBFile.kb_id)
    ).all()
    return {kb_id: n for kb_id, n in rows}


def update_kb_obj(session: Session, kb: KB, *, description: str) -> KB:
    kb.description = description
    session.commit()
    return kb


def delete_kb_obj(session: Session, kb: KB) -> None:
    """按对象删除：行级联清理 + 向量层 reset + 新旧两种布局的磁盘目录一并清除。"""
    session.execute(delete(KBChunk).where(KBChunk.kb_id == kb.id))
    session.execute(delete(KBFile).where(KBFile.kb_id == kb.id))
    session.execute(update(Conversation).where(Conversation.kb_id == kb.id).values(kb_id=None))
    # P4 联动：agent 定义的绑库一并置 null（回落全库融合，照会话先例）
    session.execute(update(AgentDefinition).where(AgentDefinition.kb_id == kb.id).values(kb_id=None))
    session.execute(delete(KB).where(KB.id == kb.id))
    session.commit()
    import shutil

    from app.core.config import get_settings as _gs
    from app.api.deps import get_store_factory  # 延迟导入避免循环（P2 Task 2：pgvector 行清理）
    # P2：向量层统一 reset——faiss 后端删索引文件（目录删除兜底）；
    # pgvector 后端删 kb_vectors 行（目录删除对其无效，此调用是唯一清理路径）
    try:
        get_store_factory()(kb.id).reset()
    except Exception:
        logger.warning("向量层 reset 失败 kb_id={}（磁盘/表清理已尽力）", kb.id)
    # 新旧两种向量目录布局 + 上传目录一并清除（前端确认文案"文档与索引一并删除"由此成立）
    for d in (_gs().vectorstores_dir / str(kb.id), _gs().vectorstores_dir / kb.name,
              _gs().uploads_dir / str(kb.id)):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
