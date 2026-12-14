from langchain_core.messages import HumanMessage
"""V2-2 图行为测试：三模式矩阵 + config 透传回归（Review Focus #1/#3）。"""
import pytest

from app.agent.graph import build_graph
from tests.fakes import FakeChat


def test_agent_mode_routes_tool_calls():
    # v1 契约：script 条目 = 工具调用；脚本耗尽后 tokens 即最终回答
    llm = FakeChat(tokens=["现在是…"], tool_script=[{"name": "get_current_time", "arguments": {}}])
    g = build_graph(llm, tools=__import__("app.agent.graph", fromlist=["BUILTIN_TOOLS"]).BUILTIN_TOOLS)
    r = g.invoke({"messages": [HumanMessage(content="现在几点")]}, {"configurable": {"thread_id": "t"}})
    assert "现在是" in str(r["messages"][-1].content)


def test_rag_mode_has_no_tool_edge():
    # Review Focus #1：rag 无工具边——即便模型幻觉出 tool_calls 也无从执行
    llm = FakeChat(tool_script=[{"name": "web_search", "arguments": {"query": "x"}},
                               {"text": "不应发生"}])
    g = build_graph(llm, tools=None)  # rag：不绑工具
    assert "tools" not in set(g.get_graph().nodes)  # 物理上不存在工具执行节点/边
    r = g.invoke({"messages": [HumanMessage(content="任意问题")]}, {"configurable": {"thread_id": "t"}})
    assert not any(getattr(m, "type", "") == "tool" for m in r["messages"])  # 无 ToolMessage


def test_approval_tools_interrupt_before_execution(monkeypatch):
    # M10b-3 真审批：命中 approval_tools → approve 节点 interrupt（图暂停、工具不执行）；
    # resume 批准 → 工具真正执行 → 回 agent 出最终回答
    from langgraph.types import Command

    from app.core.config import get_settings

    from langgraph.checkpoint.memory import MemorySaver

    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    llm = FakeChat(tokens=["直接回答"],
                   tool_script=[{"name": "web_search", "arguments": {"query": "x"}}])
    g = build_graph(llm, tools=__import__("app.agent.graph", fromlist=["BUILTIN_TOOLS"]).BUILTIN_TOOLS,
                    max_rounds=8, checkpointer=MemorySaver())  # interrupt/resume 必须有 checkpointer
    cfg = {"configurable": {"thread_id": "t"}}
    r = g.invoke({"messages": [HumanMessage(content="查一下")]}, cfg)
    assert "__interrupt__" in r                          # 图暂停待审
    assert not any(getattr(m, "type", "") == "tool" for m in r["messages"])  # 未执行不记账
    r2 = g.invoke(Command(resume={"action": "approve"}), cfg)
    assert any(getattr(m, "type", "") == "tool" for m in r2["messages"])     # 批准后真执行
    assert r2["messages"][-1].content == "直接回答"                            # 回 agent 出最终回答


def test_config_propagation_regression():
    # Spike 坑 #1 回归钉：节点把 config 透传给模型（LangGraph 合并后 configurable 原样带 thread_id）
    llm = FakeChat(tokens=["ok"])
    g = build_graph(llm, tools=None)
    cfg = {"configurable": {"thread_id": "cfg-t"}}
    g.invoke({"messages": [HumanMessage(content="hi")]}, cfg)
    assert llm.captured_configs and llm.captured_configs[0]["configurable"]["thread_id"] == "cfg-t"
