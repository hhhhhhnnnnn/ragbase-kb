"""M9b 磁盘资产按 kb.id 布局：存量 {name} 目录启动时幂等改名（同名库互不覆盖）。"""
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.core.config import get_settings
from app.db.base import init_db
from app.db.models import KB
from app.services.storage_service import migrate_storage_dirs


@pytest.fixture()
def kb_session(tmp_path, monkeypatch):
    from sqlalchemy.orm import Session
    from sqlalchemy import create_engine

    from app.db.base import _resolve_database_url

    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    init_db()
    engine = create_engine(_resolve_database_url())
    with Session(engine) as s:
        s.add(KB(name="debugkb", embed_model="bge-large-zh-v1.5"))
        s.commit()
        kb_id = s.scalars(sa.select(KB.id)).one()
        yield s, kb_id, Path(tmp_path)
    get_settings.cache_clear()


def test_legacy_dirs_renamed_to_id_and_idempotent(kb_session):
    session, kb_id, root = kb_session
    s = get_settings()
    old_vs, old_up = s.vectorstores_dir / "debugkb", s.uploads_dir / "debugkb"
    old_vs.mkdir(parents=True); (old_vs / "index.faiss").write_text("idx")
    old_up.mkdir(parents=True); (old_up / "a.md").write_text("doc")

    migrate_storage_dirs(session)

    assert (s.vectorstores_dir / str(kb_id) / "index.faiss").read_text() == "idx"
    assert (s.uploads_dir / str(kb_id) / "a.md").read_text() == "doc"
    assert not old_vs.exists() and not old_up.exists()

    migrate_storage_dirs(session)  # 幂等：再跑不动新目录
    assert (s.vectorstores_dir / str(kb_id) / "index.faiss").exists()


def test_new_layout_untouched_when_old_dir_absent(kb_session):
    session, kb_id, root = kb_session
    s = get_settings()
    migrate_storage_dirs(session)
    assert not (s.vectorstores_dir / str(kb_id)).exists() or (s.vectorstores_dir / str(kb_id)).is_dir()
    assert not (s.uploads_dir / "debugkb").exists()
