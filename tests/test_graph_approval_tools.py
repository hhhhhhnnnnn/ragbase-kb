"""build_graph 的 approval_tools 覆盖参数（tool-permission-mode Task 3）。

approval_tools=None → 现状语义（读 get_settings().approval_tools）；
传入集合 → 覆盖名单（set() = 永不进 approve；{名} = 无视 settings 强制审批）。
"""
from langchain_core.messages import HumanMessage

from app.agent.graph import build_graph
from app.core.config import get_settings
from langgraph.checkpoint.memory import MemorySaver
from tests.fakes import FakeChat

TOOLS = __import__("app.agent.graph", fromlist=["BUILTIN_TOOLS"]).BUILTIN_TOOLS


def test_approval_tools_none_reads_settings(monkeypatch):
    # None = 现状：settings 名单命中 → approve interrupt
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    llm = FakeChat(tokens=["直接回答"],
                   tool_script=[{"name": "web_search", "arguments": {"query": "x"}}])
    g = build_graph(llm, tools=TOOLS, max_rounds=8, checkpointer=MemorySaver(),
                    approval_tools=None)
    r = g.invoke({"messages": [HumanMessage(content="查一下")]},
                 {"configurable": {"thread_id": "t1"}})
    assert "__interrupt__" in r


def test_approval_tools_empty_set_never_approves(monkeypatch):
    # set() = 名单整体放行：即便 settings 配了名单也直接进 tools 执行（allow 档语义）
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    llm = FakeChat(tokens=["已执行完成"],
                   tool_script=[{"name": "web_search", "arguments": {"query": "x"}}])
    g = build_graph(llm, tools=TOOLS, max_rounds=8, checkpointer=MemorySaver(),
                    approval_tools=set())
    r = g.invoke({"messages": [HumanMessage(content="查一下")]},
                 {"configurable": {"thread_id": "t2"}})
    assert "__interrupt__" not in r
    assert any(getattr(m, "type", "") == "tool" for m in r["messages"])  # 工具真执行了
    assert r["messages"][-1].content == "已执行完成"


def test_approval_tools_override_widens(monkeypatch):
    # 显式集合无视 settings：settings 未配名单也强制审批
    monkeypatch.setattr(get_settings(), "approval_tools", [])
    llm = FakeChat(tokens=["直接回答"],
                   tool_script=[{"name": "web_search", "arguments": {"query": "x"}}])
    g = build_graph(llm, tools=TOOLS, max_rounds=8, checkpointer=MemorySaver(),
                    approval_tools={"web_search"})
    r = g.invoke({"messages": [HumanMessage(content="查一下")]},
                 {"configurable": {"thread_id": "t3"}})
    assert "__interrupt__" in r
