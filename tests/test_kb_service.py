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


def test_delete_kb_resets_agent_binding(session):
    """P4（p4-agents 计划 Task 6）：删库联动——agent 的 kb_id 置 null（回落全库融合），
    照会话先例（delete_kb_obj 内 Conversation.kb_id 置 None）。"""
    from app.db.models import AgentDefinition

    kb = _mk(session, "bindme")
    d = AgentDefinition(user_id=0, name="绑库家", mode="rag", kb_id=kb.id)
    session.add(d)
    session.commit()
    kbs.delete_kb_obj(session, session.get(KB, kb.id))
    session.refresh(d)
    assert d.kb_id is None


def test_create_duplicate_race_maps_to_kb_exists_error(session, monkeypatch):
    # Review Focus #4 并发窗口：预查通过、提交撞 (name, user_id) 唯一约束 → 必须映射为
    # KbExistsError（API 层 409），而不是裸 IntegrityError（500）。monkeypatch commit 模拟撞约束。
    from sqlalchemy.exc import IntegrityError

    def boom():
        session.rollback()
        raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))

    monkeypatch.setattr(session, "commit", boom)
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
    kb = kbs.get_kb(session, "samples")
    updated = kbs.update_kb_obj(session, kb, description="new")
    assert updated.description == "new"


def test_delete_removes_row_and_vector_dir(session, settings):
    kb = _mk(session)
    vdir = settings.vectorstores_dir / str(kb.id)  # M9b：目录按 kb.id
    vdir.mkdir(parents=True)
    (vdir / "idx.faiss").write_text("x", encoding="utf-8")
    kbs.delete_kb_obj(session, kb)
    assert kbs.get_kb(session, kb.name) is None
    assert not vdir.exists()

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
    kbs.delete_kb_obj(session, kb)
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


def test_list_kbs_admin_sees_own_and_hosted_only(session):
    # 设计 §4.1-6（用户裁定 a）：admin 列表与 resolve_kb 同规则 = 自己的 + 0 托管；
    # 消除"列表可见、按名操作 404"与同名歧义
    from app.security import Principal

    session.add(KB(name="hosted", description="", embed_model="e", user_id=0))
    session.add(KB(name="mine", description="", embed_model="e", user_id=2))
    session.add(KB(name="bobs", description="", embed_model="e", user_id=1))
    session.commit()
    admin = [k.name for k in kbs.list_kbs(session, Principal(id=2, username="a", is_admin=True))]
    assert sorted(admin) == ["hosted", "mine"]
    bob = [k.name for k in kbs.list_kbs(session, Principal(id=1, username="b", is_admin=False))]
    assert bob == ["bobs"]


def test_list_kbs_admin_same_name_own_shadows_hosted(session):
    # 终审 I1：同名"自有+托管"并存时，按名操作固定命中自有库——列表必须去重
    # （隐藏被遮蔽的托管行），否则出现可见但永远打不开的重复行。
    from app.security import Principal

    session.add(KB(name="shared", description="hosted", embed_model="e", user_id=0))
    session.add(KB(name="shared", description="own", embed_model="e", user_id=2))
    session.commit()
    admin = kbs.list_kbs(session, Principal(id=2, username="a", is_admin=True))
    assert [k.description for k in admin] == ["own"], "被自有库遮蔽的托管行不得出现在列表"


def test_create_kb_admin_cannot_shadow_hosted_same_name(session):
    # 终审 I1：admin 建库若与既有托管库同名 → 拒绝（409 语义），防静默遮蔽
    import pytest as _pytest

    from app.security import Principal

    session.add(KB(name="shared", description="", embed_model="e", user_id=0))
    session.commit()
    with _pytest.raises(KbExistsError):
        kbs.create_kb(session, name="shared", description="d", embed_model="e", user_id=2)
    # 托管者自己（user_id=0）重名仍走常规重名路径
    with _pytest.raises(KbExistsError):
        kbs.create_kb(session, name="shared", description="d", embed_model="e", user_id=0)