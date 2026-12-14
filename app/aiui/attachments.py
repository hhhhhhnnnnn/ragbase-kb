"""聊天附件：上传存储 / 内容抽取 / 上下文注入（P1 Task 5）。

存储：data/attachments/{attachment_id}{原扩展名}（load_file 按后缀解析）+ aiui_attachments
元数据行。注入：`[附件N: 文件名]\n<内容>` 块 + `---附件内容结束---` 分隔后接用户输入；
全局截断 attachment_max_chars（注入面收敛，Global Constraint）。图片不解析 → 占位提示。
"""
from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from app.aiui.session_map import DEV_PRINCIPAL
from app.core.config import get_settings
from app.db.models import AiuiAttachment, Message


def _suffix(filename: str) -> str:
    return Path(filename).suffix.lower() or ".bin"


def attach_path(attachment_id: str, filename: str) -> Path:
    return get_settings().data_dir / "attachments" / f"{attachment_id}{_suffix(filename)}"


def store(session: Session, data: bytes, filename: str, content_type: str,
          user_id: int = 0) -> dict:
    aid = uuid.uuid4().hex
    path = attach_path(aid, filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    row = AiuiAttachment(id=aid, filename=filename, content_type=content_type,
                         size=len(data), path=str(path), user_id=user_id)
    session.add(row)
    session.commit()
    return {"attachment_id": aid, "filename": filename,
            "content_type": content_type, "size": len(data)}


def meta_of(rows: list[AiuiAttachment]) -> list[dict]:
    """持久化元数据（回填 message.attachments_json；history 翻译成前端 {id,name,content_type}）。"""
    return [{"attachment_id": r.id, "name": r.filename,
             "content_type": r.content_type} for r in rows]


def apply(session: Session, attachment_ids: list[str] | None, message: str,
          user=None) -> tuple[str, list[dict]]:
    """附件块注入：返回 (合成 query, 元数据)。无 ids/无可解析行 → 原文直返。

    归属（终审 C3）：admin 见全部；普通用户仅本人上传（user_id == principal.id），
    他人附件跳过。user=None → DEV_PRINCIPAL（admin）。"""
    from app.security import Principal

    user = user or DEV_PRINCIPAL
    if not attachment_ids:
        return message, []
    rows = [r for r in (session.get(AiuiAttachment, i) for i in attachment_ids) if r]
    rows = [r for r in rows if user.is_admin or r.user_id == user.id]
    if not rows:
        return message, []
    max_chars = get_settings().attachment_max_chars
    blocks: list[str] = []
    for i, r in enumerate(rows, 1):
        if (r.content_type or "").startswith("image/"):
            text = "（图片暂不支持识别，已存档）"
        else:
            try:
                from app.rag.loaders import load_file

                text = load_file(attach_path(r.id, r.filename)).text
            except Exception:
                text = "（附件内容无法解析）"
        blocks.append(f"[附件{i}: {r.filename}]\n{text}")
    joined = "\n\n".join(blocks)
    truncated = ""
    if len(joined) > max_chars:
        joined = joined[:max_chars]
        truncated = "\n…（附件内容超长已截断）"
    query = f"{joined}{truncated}\n---附件内容结束---\n{message}"
    return query, meta_of(rows)


def backfill(session: Session, conversation_id: int, meta: list[dict]) -> None:
    """回填该会话最新 user 行的 attachments_json（chat() 落行在前、网关回填在后；
    纯增量——不改 chat.py）。无 user 行（测试替身路径）静默跳过。"""
    if not meta:
        return
    from sqlalchemy import select

    row = session.scalars(
        select(Message).where(Message.conversation_id == conversation_id,
                              Message.role == "user")
        .order_by(Message.id.desc())
    ).first()
    if row is not None and row.attachments_json is None:
        row.attachments_json = meta
        session.commit()
