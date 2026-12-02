"""Task 4 测试：Agent 执行循环（三模式 + 工具循环 + 落库）。"""
import pytest
from sqlalchemy import select

from app.agent.tool_registry import ToolRegistry
from app.core.config import get_settings
from app.db.models import KBChunk, Message
from app.services import agent_service as agent
from app.services import conversation_service as convs
from app.services import ingest_service as ing
from app.services import kb_service as kbs
from tests.fakes import FakeChat, FakeEmbedder, make_store

_SHORT = "abc"          # len 3 → 向量 [3,1]
_LONG = "x" * 30        # len 30 → 向量 [30,1]


def _seed_kb_conversation(session, settings):
    kb = kbs.create_kb(session, name="samples", description="d", embed_model="e")
    f1 = ing.create_file_record(session, kb, "short.md", _SHORT.encode())
    ing.ingest_file(session, kb, f1, embedder=FakeEmbedder(),
                    store=make_store(settings)(kb.id))
    f2 = ing.create_file_record(session, kb, "long.md", _LONG.encode())
    ing.ingest_file(session, kb, f2, embedder=FakeEmbedder(),
                    store=make_store(settings)(kb.id))
    conv = convs.create_conversation(session, kb, "问答")
    return kb, conv


def _messages(session, conv_id):
    return session.execute(
        select(Message).where(Message.conversation_id == conv_id)
        .order_by(Message.id)).scalars().all()


def test_agent_full_event_sequence_and_persistence(session):
    # agent 模式（无 kb）：calculator + web_search 两轮工具 → 最终回答
    conv = convs.create_conversation(session, None, "闲聊")
    fake = FakeChat(
        tool_script=[
            {"name": "calculator", "arguments": {"expression": "1+1"}},
            {"name": "web_search", "arguments": {"query": "今天天气"}},
        ],
        tokens=("最终", "回答"),
    )
    events = list(agent.stream_agent_events(
        session, conv, "算一下1+1再查天气", mode="agent",
        embedder=FakeEmbedder(), store_factory=lambda kb_name: None, llm=fake))

    types = [e["type"] for e in events]
    assert types == ["tool_call", "tool_result", "tool_call", "tool_result",
                     "delta", "delta", "done"]
    # 工具失败永远是文本，不打断流程：calculator 正常、web_search 未配置
    assert events[1]["result"] == "1+1 = 2"
    assert events[3]["result"].startswith("联网搜索未配置")
    assert events[-1]["message_id"] is not None
    # agent 模式不产生 refs/no_hit（模式隔离）
    assert all(t not in ("refs", "no_hit") for t in types)

    msgs = _messages(session, conv.id)
    assert [m.role for m in msgs] == ["user", "assistant"]
    assert msgs[1].content == "最终回答"
    assert msgs[1].tool_calls_json == [
        {"name": "calculator", "arguments": {"expression": "1+1"}},
        {"name": "web_search", "arguments": {"query": "今天天气"}},
    ]
    assert msgs[1].refs_json == []
    # 工具名单传给了 bind_tools；无 kb 时不含 search_knowledge_base
    assert "calculator" in fake.captured_tools[0]
    assert "search_knowledge_base" not in fake.captured_tools[0]


def test_agent_with_kb_refs_uses_last_search(session, settings):
    kb, conv = _seed_kb_conversation(session, settings)
    fake = FakeChat(
        tool_script=[
            {"name": "search_knowledge_base", "arguments": {"query": "ab"}},
            {"name": "search_knowledge_base", "arguments": {"query": "a" * 20}},
        ],
        tokens=("回答",),
    )
    events = list(agent.stream_agent_events(
        session, conv, "查两次资料", mode="agent_with_kb",
        embedder=FakeEmbedder(), store_factory=make_store(settings), llm=fake))

    types = [e["type"] for e in events]
    assert types == ["tool_call", "tool_result", "tool_call", "tool_result",
                     "delta", "done"]
    assert "search_knowledge_base" in fake.captured_tools[0]
    # 第一次检索 short.md 最相似，最后一次 long.md 最相似 → refs_json 取最后一次
    assert events[1]["result"].startswith("[1] short.md")
    assert events[3]["result"].startswith("[1] long.md")
    msgs = _messages(session, conv.id)
    refs = msgs[1].refs_json
    assert refs[0]["filename"] == "long.md"


def test_max_rounds_force_finish(session, settings, monkeypatch):
    monkeypatch.setenv("RAGBASE_AGENT_MAX_ROUNDS", "2")
    get_settings.cache_clear()
    try:
        kb, conv = _seed_kb_conversation(session, settings)
        fake = FakeChat(
            tool_script=[
                {"name": "calculator", "arguments": {"expression": "2+2"}},
                {"name": "calculator", "arguments": {"expression": "3*3"}},
            ],
            tokens=("总结", "完毕"),
        )
        events = list(agent.stream_agent_events(
            session, conv, "一直调工具", mode="agent",
            embedder=FakeEmbedder(), store_factory=make_store(settings), llm=fake))
    finally:
        get_settings.cache_clear()

    types = [e["type"] for e in events]
    assert types == ["tool_call", "tool_result", "tool_call", "tool_result",
                     "delta", "delta", "done"]
    msgs = _messages(session, conv.id)
    assert msgs[1].content == "总结完毕"          # 强制收尾轮的文本
    assert len(msgs[1].tool_calls_json) == 2     # 两轮工具调用都有账
    assert len(fake.captured_tools) == 2         # 只有 2 轮带工具；收尾轮走 stream


def test_unregistered_tool_returns_text_and_continues(session):
    conv = convs.create_conversation(session, None, "闲聊")
    fake = FakeChat(tool_script=[{"name": "no_such_tool", "arguments": {}}],
                    tokens=("继续", "回答"))
    events = list(agent.stream_agent_events(
        session, conv, "调用不存在的工具", mode="agent",
        embedder=FakeEmbedder(), store_factory=lambda kb_name: None, llm=fake))

    tc_result = next(e for e in events if e["type"] == "tool_result")
    assert tc_result["result"] == "未注册工具: no_such_tool"
    assert events[-1]["type"] == "done" and events[-1]["message_id"] is not None
    assert events[-2]["text"] == "回答"          # 流程没有被打断


def test_safe_execute_wraps_exception():
    class Bomb:
        name = "bomb"

        def invoke(self, args):
            raise RuntimeError("boom")

    reg = ToolRegistry()
    reg.register(Bomb())
    assert agent._safe_execute(reg, "bomb", {}) == "工具执行失败: boom"
    assert agent._safe_execute(reg, "bomb", None) == "工具执行失败: boom"


def test_intermediate_text_precedes_tool_call(session):
    conv = convs.create_conversation(session, None, "闲聊")
    fake = FakeChat(tool_script=[{"name": "calculator",
                                  "arguments": {"expression": "1+1"},
                                  "text": "先算一下"}],
                    tokens=("完",))
    events = list(agent.stream_agent_events(
        session, conv, "q", mode="agent",
        embedder=FakeEmbedder(), store_factory=lambda kb_name: None, llm=fake))

    types = [e["type"] for e in events]
    assert types == ["delta", "tool_call", "tool_result", "delta", "done"]
    assert events[0]["text"] == "先算一下"        # 中间文本先于 tool_call


def test_invalid_mode_raises_valueerror(session):
    conv = convs.create_conversation(session, None, "闲聊")
    gen = agent.stream_agent_events(
        session, conv, "q", mode="bogus",
        embedder=FakeEmbedder(), store_factory=lambda kb_name: None,
        llm=FakeChat())
    with pytest.raises(ValueError, match="非法聊天模式"):
        list(gen)  # 生成器：异常在迭代时才抛


def test_rag_mode_delegates_no_tool_events(session, settings):
    kb, conv = _seed_kb_conversation(session, settings)
    fake = FakeChat(tokens=("答案",))
    events = list(agent.stream_agent_events(
        session, conv, "知识库正文内容是什么？", mode="rag",
        embedder=FakeEmbedder(), store_factory=make_store(settings), llm=fake))

    types = [e["type"] for e in events]
    assert types[0] == "refs"                    # rag 模式保留 M3 检索行为
    assert all(t not in ("tool_call", "tool_result") for t in types)
    assert fake.captured_tools == []             # rag 走 stream，不进 stream_with_tools


# ── M5 Task 3：MCP 工具合流 ─────────────────────────────────────


class _FakeTool:
    def __init__(self, name, result="echo: hi"):
        self.name = name
        self._result = result

    def invoke(self, args):
        return self._result


class _FakeBundle:
    def __init__(self, tools=(), warnings=()):
        self.tools = list(tools)
        self.warnings = list(warnings)
        self.closed = 0

    def close(self):
        self.closed += 1


def _patch_open_bundle(monkeypatch, bundle):
    calls = []

    def _open(session, runner, existing_names=None):
        calls.append(existing_names)
        return bundle

    monkeypatch.setattr(agent, "open_bundle", _open)
    return calls


def test_mcp_tools_merged_and_warning_first(session, monkeypatch):
    conv = convs.create_conversation(session, None, "闲聊")
    bundle = _FakeBundle(
        tools=[_FakeTool("mcp_demo_echo")],
        warnings=[{"server": "demo", "detail": "连接失败"}],
    )
    _patch_open_bundle(monkeypatch, bundle)
    fake = FakeChat(tool_script=[{"name": "mcp_demo_echo", "arguments": {"text": "hi"}}],
                    tokens=("好", "了"))
    events = list(agent.stream_agent_events(
        session, conv, "调 MCP 工具", mode="agent",
        embedder=FakeEmbedder(), store_factory=lambda kb_name: None, llm=fake))

    types = [e["type"] for e in events]
    assert types == ["mcp_warning", "tool_call", "tool_result", "delta", "delta", "done"]
    assert events[0]["server"] == "demo" and events[0]["detail"] == "连接失败"
    assert events[2]["result"] == "echo: hi"     # MCP 工具真的能执行（不是"未注册工具"）
    msgs = _messages(session, conv.id)
    assert msgs[1].tool_calls_json == [
        {"name": "mcp_demo_echo", "arguments": {"text": "hi"}}]
    assert bundle.closed == 1                    # 正常完成后 finally 关闭


def test_bundle_closed_on_generator_exit(session, monkeypatch):
    conv = convs.create_conversation(session, None, "闲聊")
    bundle = _FakeBundle(warnings=[{"server": "demo", "detail": "x"}])
    _patch_open_bundle(monkeypatch, bundle)
    gen = agent.stream_agent_events(
        session, conv, "q", mode="agent",
        embedder=FakeEmbedder(), store_factory=lambda kb_name: None, llm=FakeChat())
    first = next(gen)                            # 推进到首个 yield（mcp_warning）
    assert first["type"] == "mcp_warning"
    gen.close()                                  # 模拟客户端断连（RF#5）
    assert bundle.closed == 1


def test_rag_mode_never_opens_bundle(session, settings, monkeypatch):
    kb, conv = _seed_kb_conversation(session, settings)
    calls = _patch_open_bundle(monkeypatch, _FakeBundle())
    events = list(agent.stream_agent_events(
        session, conv, "知识库正文内容是什么？", mode="rag",
        embedder=FakeEmbedder(), store_factory=make_store(settings),
        llm=FakeChat(tokens=("答案",))))
    assert events[0]["type"] == "refs"           # rag 正常工作
    assert calls == []                           # 从未 open bundle


def test_mcp_warning_event_shape(session, monkeypatch):
    conv = convs.create_conversation(session, None, "闲聊")
    bundle = _FakeBundle(warnings=[{"server": "s1", "detail": "d1"}])
    _patch_open_bundle(monkeypatch, bundle)
    events = list(agent.stream_agent_events(
        session, conv, "q", mode="agent",
        embedder=FakeEmbedder(), store_factory=lambda kb_name: None,
        llm=FakeChat(tokens=())))
    w = events[0]
    assert w["type"] == "mcp_warning" and set(w) == {"type", "server", "detail"}
    assert events[-1] == {"type": "done", "message_id": None}   # done 恒末帧
