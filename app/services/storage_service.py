"""M9b 磁盘资产收敛：存量 {kb_name} 目录 → {kb_id} 目录（同名库互不覆盖），幂等。"""
from __future__ import annotations

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import KB


def migrate_storage_dirs(session: Session) -> None:
    """启动收敛：把 vectorstores/uploads 下按旧名（M9 前全局唯一名）布局的目录改为按 kb.id。

    - 旧名目录存在且 id 目录不存在 → 改名（数据整体搬移）
    - 两者同时存在 → 告警跳过（人工裁决，绝不覆盖数据）
    - 幂等：新布局下无旧名目录即无操作
    """
    settings = get_settings()
    for base in (settings.vectorstores_dir, settings.uploads_dir):
        base.mkdir(parents=True, exist_ok=True)
    for (kb_id, kb_name) in session.execute(select(KB.id, KB.name)).all():
        for base in (settings.vectorstores_dir, settings.uploads_dir):
            old, new = base / kb_name, base / str(kb_id)
            if not old.exists():
                continue
            if new.exists():
                logger.warning(f"存储迁移跳过：{old} 与 {new} 并存，请人工裁决")
                continue
            old.rename(new)
            logger.info(f"存储目录已收敛：{old} → {new}")
