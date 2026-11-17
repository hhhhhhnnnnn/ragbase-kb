import pytest
from sqlalchemy import select

from app.db.models import KB
from app.services import kb_service as kbs
from app.services.errors import KbExistsError


def _mk(session, name="samples"):
    return kbs.create_kb(session, name=name, description="d",
                         embed_model="bge-large-zh-v1.5")


def test_create_and_get_roundtrip(session):
    kb = _mk(session)
    assert kb.id is not None
    assert kbs.get_kb(session, "samples") is kb
    assert kbs.get_kb(session, "nope") is None


def test_create_duplicate_raises(session):
    _mk(session)
    with pytest.raises(KbExistsError):
        _mk(session)


def test_create_duplicate_race_maps_to_kb_exists_error(session, monkeypatch):
    # Review Focus #4 并发窗口：预查通过、提交撞唯一约束 → 必须映射为
    # KbExistsError（API 层 409），而不是裸 IntegrityError（500）
    session.add(KB(name="race", description="", embed_model="e"))
    session.commit()
    monkeypatch.setattr(kbs, "get_kb", lambda s, name: None)  # 模拟预查盲区
    with pytest.raises(KbExistsError):
        kbs.create_kb(session, name="race", description="d", embed_model="e")


def test_create_kb_rejects_path_unsafe_name(session):
    # Review Focus #1：路径不安全名必须在 pydantic 层被拦（API 层 422），
    # service 层对 `/`、`..` 仍做二次防御并抛 ValueError
    for bad in ("a/b", "..", "a b"):
        with pytest.raises(ValueError):
            kbs.create_kb(session, name=bad, description="", embed_model="e")


def test_list_and_update(session):
    _mk(session); _mk(session, "kb2")
    assert {k.name for k in kbs.list_kbs(session)} == {"samples", "kb2"}
    updated = kbs.update_kb(session, "samples", description="new")
    assert updated.description == "new"
    assert kbs.update_kb(session, "ghost", description="x") is None


def test_delete_removes_row_and_vector_dir(session, settings):
    kb = _mk(session)
    vdir = settings.vectorstores_dir / kb.name
    vdir.mkdir(parents=True)
    (vdir / "idx.faiss").write_text("x", encoding="utf-8")
    assert kbs.delete_kb(session, kb.name) is True
    assert kbs.get_kb(session, kb.name) is None
    assert not vdir.exists()
    assert kbs.delete_kb(session, kb.name) is False

@pytest.mark.parametrize("bad",["con","CON","nul","aux","com1","lpt2","x"*51])
def test_create_kb_rejects_reserved_or_overlong(session,bad):
    with pytest.raises(ValueError):
        kbs.create_kb(session, name=bad, description="",embed_model="e")

def test_delete_kb_cascades_files_and_chunks(session,settings):
    from app.db.models import KBChunk , KBFile
    from sqlalchemy import select

    kb=_mk(session)
    f=KBFile(kb_id=kb.id,filename="a.md",path="x",status="success",chunk_count=1)
    session.add(f)
    session.commit()
    session.add(KBChunk(file_id=f.id,kb_id=kb.id,chunk_index=0,content="c",meta_json={}))
    session.commit()
    assert kbs.delete_kb(session, kb.name) is True
    assert session.execute(select(KBFile)).scalar_one_or_none() is None
    assert session.execute(select(KBChunk)).scalar_one_or_none() is None

def test_kb_file_error_msg_column(session):
    from app.db.models import KBFile

    session.add(KB(name="k1",description="k1",embed_model="e"))
    session.commit()
    session.add(KBFile(kb_id=1,filename="a",path="p",status="failed",chunk_count=0,error_msg="boom"))
    session.commit()

    got=session.execute(select(KBFile)).scalar_one()
    assert got.error_msg == "boom"