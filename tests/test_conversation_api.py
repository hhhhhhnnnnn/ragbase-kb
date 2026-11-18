from sqlalchemy import select

from app.db.models import Message

CREATE_KB = {"name": "samples", "description": "d", "embed_model": "e"}


def test_create_conversation_without_kb(client):
    r = client.post("/api/v1/conversations", json={"title": "闲聊"})
    assert r.status_code == 200 and r.json()["kb_id"] is None


def test_create_conversation_with_missing_kb_404(client):
    assert client.post("/api/v1/conversations",
                       json={"kb_name": "ghost"}).status_code == 404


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
