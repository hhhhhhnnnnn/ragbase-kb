"""V2-3 KB 能力：rag 检索节点（refs/no_hit 自定义事件直发）、agent_with_kb 的 kb_search
工具（refs 只落库不占事件流）、SSE 帧名与 v1 逐字段对齐（前端零改动，Review Focus #2）。
"""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage

from app.api.deps import get_embedder, get_llm, get_store_factory
from app.db.base import get_session
from app.db.models import Conversation, KBChunk, Message, User
from app.main import create_app
from app.security import hash_password
from app.services.retrieval_service import RetrievedChunk
from tests.fakes import FakeChat, FakeEmbedder, make_store

MD = "# 指南\n\n" + "知识库正文内容。" * 20


@pytest.fixture()
def sse_client(session, settings):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_llm] = lambda: FakeChat(tokens=["知识库", "回答"])
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    app.dependency_overrides[get_store_factory] = lambda: make_store(settings)
    with TestClient(app) as c:
        yield c


def _user(session, name, *, admin=True):
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=admin)
    session.add(u)
    session.commit()
    return u


def _login(client, name, pw):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": pw})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _collect_sse(client, headers, payload):
    with client.stream("POST", "/api/v1/chat", headers=headers, json=payload) as resp:
        assert resp.status_code == 200
        events: list = []
        for line in resp.iter_lines():
            if line.startswith("event:"):
                events.append([line.split(":", 1)[1].strip(), None])
            elif line.startswith("data:") and events:
                events[-1][1] = json.loads(line.split(":", 1)[1].strip())
    return [(name, data) for name, data in events]


def _seed_kb_with_file(session, settings, name="samples"):
    from app.services import ingest_service as ing
    from app.services import kb_service as kbs

    kb = kbs.create_kb(session, name=name, description="d", embed_model="e")
    f = ing.create_file_record(session, kb, "guide.md", MD.encode())
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(),
                    store=make_store(settings)(kb.id))
    return kb


# ── rag 模式：检索前置节点 + refs/no_hit 事件 ────────────────────────────


def test_rag_mode_streams_refs_then_deltas(sse_client, session, settings):
    kb = _seed_kb_with_file(session, settings)
    u = _user(session, "alice")
    chunk = session.query(KBChunk).filter_by(kb_id=kb.id).first()
    conv = Conversation(title="c", user_id=u.id, kb_id=kb.id)
    session.add(conv)
    session.commit()
    headers = _login(sse_client, "alice", "pw-alice")

    events = _collect_sse(sse_client, headers, {
        "conversation_id": conv.id, "query": chunk.content, "mode": "rag"})

    assert [name for name, _ in events] == ["refs", "delta", "delta", "done"]
    refs = events[0][1]["refs"]  # v1 帧字段：refs
    assert refs and refs[0]["filename"] == "guide.md"
    assert events[-1][1]["message_id"] is not None
    row = session.query(Message).filter_by(conversation_id=conv.id).order_by(Message.id).all()[-1]
    assert row.role == "assistant" and row.content == "知识库回答"
    assert row.refs_json == refs  # 引用溯源落库


def test_rag_mode_chat_without_kb_emits_no_hit(sse_client, session):
    u = _user(session, "bob")
    conv = Conversation(title="闲聊", user_id=u.id)  # 未绑定知识库
    session.add(conv)
    session.commit()
    headers = _login(sse_client, "bob", "pw-bob")

    events = _collect_sse(sse_client, headers, {
        "conversation_id": conv.id, "query": "随便聊聊", "mode": "rag"})

    names = [name for name, _ in events]
    assert names[0] == "no_hit" and "refs" not in names
    assert names[-1] == "done"
    assert "delta" in names  # 未命中仍走通识直答


# ── agent_with_kb 退役（P2）：mode 归一 rag —— 开场全库检索 + refs 事件 ──────


def test_agent_with_kb_mode_maps_to_rag_flow(sse_client, session, settings):
    """P2（设计 §5.5）：mode=agent_with_kb 归一 rag——旧客户端获得融合检索行为。"""
    kb = _seed_kb_with_file(session, settings)
    u = _user(session, "carol")
    conv = Conversation(title="c", user_id=u.id, kb_id=kb.id)
    session.add(conv)
    session.commit()
    llm = FakeChat(tokens=["根据", "资料回答"])
    sse_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(sse_client, "carol", "pw-carol")

    events = _collect_sse(sse_client, headers, {
        "conversation_id": conv.id, "query": "资料里怎么说？", "mode": "agent_with_kb"})

    names = [name for name, _ in events]
    # 归一 rag：开场检索（refs）→ 直答（delta）→ done；无 tool_call（不再 agent 图）
    assert names == ["refs", "delta", "delta", "done"]
    refs = events[0][1]["refs"]
    assert refs and refs[0]["filename"] == "guide.md"
    assert refs[0]["kb_name"] == "samples"  # P2：引用带库名

    row = session.query(Message).filter_by(conversation_id=conv.id).order_by(Message.id).all()[-1]
    assert row.role == "assistant" and row.content == "根据资料回答"
    assert row.refs_json and row.refs_json[0]["filename"] == "guide.md"


def test_agent_mode_has_no_refs_events(sse_client, session):
    u = _user(session, "dave")
    conv = Conversation(title="c", user_id=u.id)
    session.add(conv)
    session.commit()
    headers = _login(sse_client, "dave", "pw-dave")

    events = _collect_sse(sse_client, headers, {
        "conversation_id": conv.id, "query": "你好", "mode": "agent"})

    names = [name for name, _ in events]
    assert "refs" not in names and "no_hit" not in names and names[-1] == "done"
    row = session.query(Message).filter_by(conversation_id=conv.id).order_by(Message.id).all()[-1]
    assert row.refs_json == []  # agent 模式无 KB 工具 → refs 恒空


# ── kb_search 工具单元 ────────────────────────────────────────────────


def test_kb_search_tool_without_bound_kb(session, settings):
    """P2：kb_search 升级多库版——kbs 空列表 → 如实告知不可检索。"""
    from app.agent.tools.kb_search_tool import make_kb_search_tool

    t = make_kb_search_tool([], session, FakeEmbedder(), make_store(settings), [],
                            top_k=None, score_threshold=None)
    assert "没有可用的知识库" in t.invoke({"query": "x"})


# ── 图层：检索节点自定义事件 + system 注入 + max_rounds 强制收尾 ────────────


def test_rag_graph_dispatches_refs_and_injects_system():
    from app.agent.graph import build_rag_graph

    llm = FakeChat(tokens=["ok"])
    hit = RetrievedChunk(chunk_id=1, file_id=2, filename="g.md", content="内容",
                         meta={"title": "t"}, score=0.1, kb_id=9, kb_name="部署库")
    g = build_rag_graph(llm, lambda q: [hit])

    async def run():
        names = []
        async for ev in g.astream_events(
                {"messages": [HumanMessage("q")]}, version="v2"):
            if ev["event"] == "on_custom_event":
                names.append((ev["name"], ev["data"]))
            elif ev["event"] == "on_chat_model_stream":
                names.append(("stream", None))
        return names

    names = asyncio.run(run())
    assert ("refs", {"refs": [{"chunk_id": 1, "file_id": 2, "filename": "g.md",
                               "title": "t", "score": 0.1, "kb_name": "部署库"}]}) in names
    assert any(n == "stream" for n, _ in names)
    # 检索节点把 RAG system（含编号引用块）置于消息首位
    first = llm.captured[0][0]
    assert first["type"] == "system" and "[1] g.md" in first["content"]


def test_max_rounds_forces_unbounded_finish():
    # v1 契约（终审 M-4 后语义）：轮数记账统一在 route——模型在预算耗尽后仍要调
    # 工具时，route 拦截改走 finish（未 bind 的原模型强制直答，不再执行工具）
    from app.agent.graph import BUILTIN_TOOLS, build_graph

    llm = FakeChat(tokens=["总结", "回答"],
                   tool_script=[{"name": "web_search", "arguments": {"query": "a"}},
                                {"name": "web_search", "arguments": {"query": "b"}}])
    g = build_graph(llm, tools=BUILTIN_TOOLS, max_rounds=1)
    r = g.invoke({"messages": [HumanMessage(content="查一下")]},
                 {"configurable": {"thread_id": "t"}})
    assert r["messages"][-1].content == "总结回答"
    assert len(llm.captured_tools) == 2  # 两轮 agent 均带工具；finish 轮未绑定 → 不记录
    tool_msgs = [m for m in r["messages"] if getattr(m, "type", "") == "tool"]
    assert len(tool_msgs) == 1  # max_rounds=1：第二次工具请求被拦截，只执行了一轮
