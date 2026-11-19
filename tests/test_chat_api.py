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
                    json={"conversation_id": cid, "query": "知识库正文内容是什么？",
                          "mode": "rag"})   # M3 行为显式声明；断言一字未改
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
                json={"conversation_id": cid, "query": "知识库正文内容是什么？",
                      "mode": "rag"})
    msgs = client.get(f"/api/v1/conversations/{cid}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["content"] == "知识库正文内容是什么？"
    assert msgs[1]["refs_json"] and msgs[1]["refs_json"][0]["filename"] == "guide.md"


# ── M4：mode 分发 ──────────────────────────────────────────


def _override_llm(client, fake):
    """替换 conftest 的 get_llm override 为指定替身（TestClient 暴露 .app）。"""
    from app.api.deps import get_llm
    client.app.dependency_overrides[get_llm] = lambda: fake


def test_chat_agent_mode_tool_events(client, session, settings):
    from tests.fakes import FakeChat

    cid = _seed(client, session, settings)
    _override_llm(client, FakeChat(
        tool_script=[{"name": "calculator", "arguments": {"expression": "1+1"}}],
        tokens=("答案是", "2。")))

    r = client.post("/api/v1/chat",
                    json={"conversation_id": cid, "query": "算下 1+1",
                          "mode": "agent"})
    assert r.status_code == 200
    assert "event: tool_call" in r.text and "event: tool_result" in r.text
    assert "1+1 = 2" in r.text                      # 工具结果随流下发
    assert "event: delta" in r.text and "event: done" in r.text
    # 事件顺序：tool_call < tool_result < delta < done（done 恒末帧）
    order = [r.text.find(f"event: {n}") for n in
             ("tool_call", "tool_result", "delta", "done")]
    assert order == sorted(order) and -1 not in order
    assert "event: refs" not in r.text              # agent 模式无开场检索事件

    # 落库回读：MessageOut 暴露 tool_calls_json（Task 5 交付）
    msgs = client.get(f"/api/v1/conversations/{cid}/messages").json()
    assert msgs[1]["tool_calls_json"] == [
        {"name": "calculator", "arguments": {"expression": "1+1"}}]
    assert msgs[1]["refs_json"] == []   # agent 模式无检索 → 空列表（与 chat_service 一致）


def test_chat_default_mode_is_agent_with_kb(client, session, settings):
    # 不传 mode → 默认 agent_with_kb：无开场 refs（若默认是 rag 会有 refs 事件）
    cid = _seed(client, session, settings)
    r = client.post("/api/v1/chat",
                    json={"conversation_id": cid, "query": "知识库正文内容是什么？"})
    assert r.status_code == 200
    assert "event: refs" not in r.text
    assert "event: delta" in r.text and "event: done" in r.text


def test_chat_invalid_mode_422(client):
    # Literal 校验在 schema 层拦截：422、不开流
    r = client.post("/api/v1/chat",
                    json={"conversation_id": 1, "query": "q", "mode": "bogus"})
    assert r.status_code == 422
    assert "event:" not in r.text
