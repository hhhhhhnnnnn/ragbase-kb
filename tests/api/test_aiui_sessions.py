"""P1 Task 6：会话绑知识库 + rag 模式可用 + /api/knowledge REST。"""
import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.aiui.ui_routes import aiui_router
from app.db.base import get_session


@pytest.fixture()
def s6(session):
    from app.security import Principal, get_current_user

    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="aiui", is_admin=True)
    client = TestClient(app)
    yield {"client": client, "session": session}
    client.close()


def _kb(session, name="部署库"):
    from app.db.models import KB

    kb = KB(name=name, description="", embed_model="bge")
    session.add(kb)
    session.commit()
    return kb


def _conv(session, title="会话"):
    from app.services.conversation_service import create_conversation

    return create_conversation(session, None, title, user_id=0)


def _agen(frames):
    async def gen():
        for f in frames:
            yield f
    return gen()


async def _drain(gen):
    return [f async for f in gen]


def test_patch_bind_kb(s6):
    kb = _kb(s6["session"])
    conv = _conv(s6["session"])
    r = s6["client"].patch(f"/sessions/{conv.id}", json={"kb": "部署库"})
    assert r.status_code == 200
    s6["session"].refresh(conv)
    assert conv.kb_id == kb.id


def test_sessions_rows_carry_agent_identity(s6):
    """P4（p4-agents 计划 Task 6）：行带 agent_id/agent_name/agent_missing——
    悬空/停用 → agent_missing=True（前端「原智能体已删除」灰字），未绑定全空。"""
    from app.db.models import AgentDefinition

    d = AgentDefinition(user_id=0, name="身份家", mode="agent")
    gone = AgentDefinition(user_id=0, name="已删家", mode="agent")
    off = AgentDefinition(user_id=0, name="停用家", mode="agent", enabled=False)
    s6["session"].add_all([d, gone, off])
    s6["session"].commit()
    c_ok = _conv(s6["session"], "绑定的")
    c_ok.agent_id = d.id
    c_gone = _conv(s6["session"], "悬空的")
    c_gone.agent_id = 99999
    c_off = _conv(s6["session"], "停用的")
    c_off.agent_id = off.id
    _conv(s6["session"], "通用的")  # agent_id=None
    s6["session"].commit()

    rows = {r["title"]: r for r in s6["client"].get("/api/sessions").json()["sessions"]}
    ok = rows["绑定的"]
    assert ok["agent_id"] == d.id and ok["agent_name"] == "身份家" and ok["agent_missing"] is False
    g = rows["悬空的"]
    assert g["agent_id"] == 99999 and g["agent_name"] is None and g["agent_missing"] is True
    o = rows["停用的"]
    assert o["agent_name"] == "停用家" and o["agent_missing"] is True
    p = rows["通用的"]
    assert p["agent_id"] is None and p["agent_name"] is None and p["agent_missing"] is False


def test_patch_unbind(s6):
    from app.db.models import KB

    kb = _kb(s6["session"])
    conv = _conv(s6["session"])
    conv.kb_id = kb.id
    s6["session"].commit()
    r = s6["client"].patch(f"/sessions/{conv.id}", json={"kb": None})
    assert r.status_code == 200
    s6["session"].refresh(conv)
    assert conv.kb_id is None


def test_patch_unknown_kb_404(s6):
    conv = _conv(s6["session"])
    r = s6["client"].patch(f"/sessions/{conv.id}", json={"kb": "不存在"})
    assert r.status_code == 404


def test_knowledge_crud(s6):
    c = s6["client"]
    r = c.post("/api/knowledge", json={"name": "新库", "description": "d"})
    assert r.status_code == 200
    lst = c.get("/api/knowledge").json()["kbs"]
    assert any(k["name"] == "新库" for k in lst)
    assert c.delete("/api/knowledge/新库").status_code == 200
    lst = c.get("/api/knowledge").json()["kbs"]
    assert all(k["name"] != "新库" for k in lst)


def test_rag_without_binding_searches_all_kbs(s6, monkeypatch):
    """P2 融合检索：未绑库 → 全库检索不再拒绝（设计 §5.4）；body.mode 归一 rag。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g
    from app.aiui.gateway import RunIn

    calls = []

    def spy(**kw):
        calls.append(kw["body"])
        return SimpleNamespace(body_iterator=_agen([]))

    monkeypatch.setattr(g, "_chat_response", spy)
    monkeypatch.setattr(g, "_deps", lambda s, user=None: {"user": user})
    frames = asyncio.run(_drain(g.run_stream(
        RunIn(message="查部署", session_id="rag-nb-1", agent="知识库问答"), s6["session"])))
    last = json.loads(frames[-1]["data"])
    assert last["type"] == "run_completed", "未绑库不再拒绝（全库融合检索）"
    assert calls and calls[0].mode == "rag"


def test_rag_with_binding_reaches_chat(s6, monkeypatch):
    from types import SimpleNamespace

    import app.aiui.gateway as g
    from app.aiui.gateway import RunIn

    kb = _kb(s6["session"])
    conv = _conv(s6["session"], "绑库后")
    conv.kb_id = kb.id
    s6["session"].commit()
    seen = {}

    def spy(**kw):
        seen["mode"] = kw["body"].mode
        seen["cid"] = kw["body"].conversation_id
        return SimpleNamespace(body_iterator=_agen(
            [{"event": "done", "data": json.dumps({"message_id": 1})}]))

    monkeypatch.setattr(g, "_chat_response", spy)
    monkeypatch.setattr(g, "_deps", lambda s, user=None: {"user": user})
    frames = asyncio.run(_drain(g.run_stream(
        RunIn(message="查部署", session_id=str(conv.id), agent="知识库问答"), s6["session"])))
    assert seen["mode"] == "rag" and seen["cid"] == conv.id
    last = json.loads(frames[-1]["data"])
    assert last["type"] == "run_completed"


# ── Task 7：引用可点击（source-ticket + 文件源码端点）───────────────────────


@pytest.fixture()
def kb_file(s6, tmp_path):
    kb = _kb(s6["session"], "源文件库")
    p = tmp_path / "g.md"
    p.write_text("# 文档", encoding="utf-8")
    from app.db.models import KBFile

    f = KBFile(kb_id=kb.id, filename="g.md", path=str(p), status="done")
    s6["session"].add(f)
    s6["session"].commit()
    return f


def test_source_ticket_flow(s6, kb_file):
    c = s6["client"]
    r = c.post("/api/auth/source-ticket", json={"file_id": kb_file.id})
    assert r.status_code == 200
    ticket = r.json()["ticket"]
    r = c.get(f"/api/aiui/source/{kb_file.id}?ticket={ticket}")
    assert r.status_code == 200 and "# 文档" in r.text
    assert c.get(f"/api/aiui/source/{kb_file.id}?ticket={ticket}").status_code == 401  # 单次重放拒绝


def test_source_ticket_wrong_file(s6, kb_file):
    from app.db.models import KBFile

    ticket = s6["client"].post("/api/auth/source-ticket",
                               json={"file_id": kb_file.id}).json()["ticket"]
    other_kb = _kb(s6["session"], "其他库")
    f2 = KBFile(kb_id=other_kb.id, filename="x.md", path="x", status="done")
    s6["session"].add(f2)
    s6["session"].commit()
    assert s6["client"].get(f"/api/aiui/source/{f2.id}?ticket={ticket}").status_code == 401


def test_source_ticket_unknown_file_404(s6):
    assert s6["client"].post("/api/auth/source-ticket",
                             json={"file_id": 99999}).status_code == 404


# ── Task 8：反馈持久化 + 会话改名 ──────────────────────────────────────────


def test_feedback_persisted(s6, session):
    from app.db.models import AiuiFeedback

    conv = _conv(s6["session"])
    r = s6["client"].post("/api/feedback", json={"session_id": str(conv.id),
                                                 "message_id": "m_abc", "value": 1})
    assert r.status_code == 200 and r.json() == {"ok": True}
    row = session.get(AiuiFeedback, (str(conv.id), "m_abc"))
    assert row is not None and row.value == 1


def test_feedback_invalid_value_422(s6):
    r = s6["client"].post("/api/feedback", json={"session_id": "1",
                                                 "message_id": "m", "value": 0})
    assert r.status_code == 422


def test_feedback_unknown_session_404(s6):
    r = s6["client"].post("/api/feedback", json={"session_id": "no-map-uuid",
                                                 "message_id": "m", "value": 1})
    assert r.status_code == 404


def test_feedback_upsert_overwrites(s6, session):
    from app.db.models import AiuiFeedback

    conv = _conv(s6["session"])
    s6["client"].post("/api/feedback", json={"session_id": str(conv.id),
                                             "message_id": "m_up", "value": 1})
    s6["client"].post("/api/feedback", json={"session_id": str(conv.id),
                                             "message_id": "m_up", "value": -1})
    assert session.get(AiuiFeedback, (str(conv.id), "m_up")).value == -1


def test_rename_updates_title(s6):
    """P1 Task 8 推翻 P0 no-op 裁定：title 是普通字段，改名直接生效。"""
    conv = _conv(s6["session"], "原标题")
    r = s6["client"].patch(f"/sessions/{conv.id}", json={"title": "新名"})
    assert r.status_code == 200
    titles = [x["title"] for x in s6["client"].get("/api/sessions").json()["sessions"]]
    assert titles == ["新名"]


def test_patch_without_title_keeps(s6):
    conv = _conv(s6["session"], "保留名")
    s6["client"].patch(f"/sessions/{conv.id}", json={"kb": None})
    titles = [x["title"] for x in s6["client"].get("/api/sessions").json()["sessions"]]
    assert titles == ["保留名"]


# ── P1（async-ingest plan Task 3）：/api/sessions 行补绑定字段 ──


def test_sessions_rows_carry_kb_fields(s6):
    c = s6["client"]
    kb = _kb(s6["session"], "字段库")
    bound = _conv(s6["session"], "已绑")
    bound.kb_id = kb.id
    _conv(s6["session"], "未绑")
    s6["session"].commit()
    rows = {r["title"]: r for r in c.get("/api/sessions").json()["sessions"]}
    assert rows["已绑"]["kb_id"] == kb.id and rows["已绑"]["kb_name"] == "字段库"
    assert rows["未绑"]["kb_id"] is None and rows["未绑"]["kb_name"] is None


def test_sessions_kb_fields_after_unbind(s6):
    c = s6["client"]
    kb = _kb(s6["session"], "解绑库")
    conv = _conv(s6["session"], "将解绑")
    conv.kb_id = kb.id
    s6["session"].commit()
    assert c.patch(f"/sessions/{conv.id}", json={"kb": None}).status_code == 200
    rows = {r["title"]: r for r in c.get("/api/sessions").json()["sessions"]}
    assert rows["将解绑"]["kb_id"] is None and rows["将解绑"]["kb_name"] is None
