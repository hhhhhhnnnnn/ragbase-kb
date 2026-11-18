from tests.fakes import FakeEmbedder, make_store

MD = "# 指南\n\n" + "知识库正文内容。" * 20


def _seed(client, session, settings):
    from app.services import ingest_service as ing
    from app.services import kb_service as kbs

    kbs.create_kb(session, name="samples", description="d", embed_model="e")
    f = ing.create_file_record(session, "samples", "guide.md", MD.encode())
    ing.ingest_file(session, kbs.get_kb(session, "samples"), f,
                    embedder=FakeEmbedder(), store=make_store(settings)("samples"))
    cid = client.post("/api/v1/conversations",
                      json={"kb_name": "samples", "title": "问答"}).json()["id"]
    return cid


def test_chat_sse_event_stream(client, session, settings):
    cid = _seed(client, session, settings)
    r = client.post("/api/v1/chat",
                    json={"conversation_id": cid, "query": "知识库正文内容是什么？"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "event: refs" in r.text and "event: delta" in r.text
    assert "event: done" in r.text
    assert "guide.md" in r.text  # refs 的引用信息随流下发


def test_chat_missing_conversation_404(client):
    # Review Focus #5：HTTP 层拒绝，不开 SSE 流
    r = client.post("/api/v1/chat", json={"conversation_id": 999999, "query": "q"})
    assert r.status_code == 404
    assert "event:" not in r.text


def test_chat_messages_persisted_via_api(client, session, settings):
    cid = _seed(client, session, settings)
    client.post("/api/v1/chat",
                json={"conversation_id": cid, "query": "知识库正文内容是什么？"})
    msgs = client.get(f"/api/v1/conversations/{cid}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["content"] == "知识库正文内容是什么？"
    assert msgs[1]["refs_json"] and msgs[1]["refs_json"][0]["filename"] == "guide.md"
