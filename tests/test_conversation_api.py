from sqlalchemy import select

from app.db.models import Message

CREATE_KB = {"name": "samples", "description": "d", "embed_model": "e"}


def test_create_conversation_without_kb(client):
    r = client.post("/api/v1/conversations", json={"title": "闲聊"})
    assert r.status_code == 200 and r.json()["kb_id"] is None


def test_create_conversation_with_missing_kb_404(client):
    assert client.post("/api/v1/conversations",
                       json={"kb_name": "ghost"}).status_code == 404


# ── M6 扩展：会话绑定知识库变更（PUT） ──────────────────────


def _new_conv(client, json=None):
    r = client.post("/api/v1/conversations", json=json or {"title": "t"})
    assert r.status_code == 200
    return r.json()["id"]


def test_put_rebind_and_change_kb(client, session):
    from app.services import kb_service as kbs
    kbs.create_kb(session, name="rb", description="d", embed_model="e")
    kbs.create_kb(session, name="rb2", description="d", embed_model="e")
    cid = _new_conv(client, {"title": "t"})

    r = client.put(f"/api/v1/conversations/{cid}", json={"kb_name": "rb"})
    assert r.status_code == 200
    assert r.json()["kb_id"] == kbs.get_kb(session, "rb").id

    r2 = client.put(f"/api/v1/conversations/{cid}", json={"kb_name": "rb2"})
    assert r2.json()["kb_id"] == kbs.get_kb(session, "rb2").id


def test_put_unbind_with_null(session, client):
    from app.services import kb_service as kbs
    kbs.create_kb(session, name="rb", description="d", embed_model="e")
    cid = _new_conv(client, {"kb_name": "rb", "title": "t"})
    assert client.get(f"/api/v1/conversations").json()[0]["kb_id"] is not None

    r = client.put(f"/api/v1/conversations/{cid}", json={"kb_name": None})
    assert r.status_code == 200 and r.json()["kb_id"] is None   # 显式 null = 解绑


def test_put_without_kb_name_keeps_binding(client, session):
    from app.services import kb_service as kbs
    kbs.create_kb(session, name="rb", description="d", embed_model="e")
    cid = _new_conv(client, {"kb_name": "rb", "title": "t"})
    r = client.put(f"/api/v1/conversations/{cid}", json={})
    assert r.status_code == 200 and r.json()["kb_id"] == kbs.get_kb(session, "rb").id


def test_put_unknown_kb_404(client):
    cid = _new_conv(client)
    assert client.put(f"/api/v1/conversations/{cid}",
                      json={"kb_name": "ghost"}).status_code == 404


def test_put_missing_conversation_404(client):
    assert client.put("/api/v1/conversations/999999",
                      json={"kb_name": None}).status_code == 404


def test_put_forbidden_extra_field_422(client):
    cid = _new_conv(client)
    assert client.put(f"/api/v1/conversations/{cid}",
                      json={"name": "hack"}).status_code == 422


def test_messages_roundtrip_and_delete_cascade(client, session):
    client.post("/api/v1/kb", json=CREATE_KB)
    cid = client.post("/api/v1/conversations",
                      json={"kb_name": "samples", "title": "问答"}).json()["id"]
    session.add(Message(conversation_id=cid, role="user", content="q"))
    session.add(Message(conversation_id=cid, role="assistant", content="a"))
    session.commit()
    msgs = client.get(f"/api/v1/conversations/{cid}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert client.delete(f"/api/v1/conversations/{cid}").json() == {"ok": True}
    assert client.get(f"/api/v1/conversations/{cid}/messages").status_code == 404
    assert client.get("/api/v1/conversations").json() == []


def test_list_conversations_newest_first(client):
    client.post("/api/v1/kb", json=CREATE_KB)
    client.post("/api/v1/conversations", json={"title": "第一"})
    client.post("/api/v1/conversations", json={"title": "第二"})
    titles = [c["title"] for c in client.get("/api/v1/conversations").json()]
    assert titles == ["第二", "第一"]
