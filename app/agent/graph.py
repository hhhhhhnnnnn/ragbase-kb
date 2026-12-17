"""V2 LangGraph 对话图：agent 节点（bind_tools）+ tools 节点（统一执行）+ 条件路由。

Spike 硬约束（spike/REPORT.md）：节点函数必须透传 config 给模型/工具调用，
否则 astream_events 收不到 on_chat_model_stream / on_tool_* 事件。

三模式矩阵（设计文档 Builder 裁定 1）：
- rag：检索前置节点（强制检索，refs/no_hit 自定义事件直发）→ 无工具直答；
- agent / agent_with_kb：agent/tools 工具循环，kb_search 作为 agent_with_kb 的绑定工具。
"""
from __future__ import annotations

from langchain_core.callbacks import adispatch_custom_event
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import interrupt

from app.agent.tools.calculator_tool import calculator
from app.agent.tools.time_tool import get_current_time
from app.agent.tools.web_search import web_search
from app.core.config import get_settings
from app.rag.prompts import (
    AGENT_FINISH_PROMPT,
    NO_HIT_SYSTEM_PROMPT,
    RAG_SYSTEM_PROMPT,
    build_refs_block,
)
from app.services.retrieval_service import to_refs

BUILTIN_TOOLS = [web_search, get_current_time, calculator]
# 审批名单来源 = get_settings().approval_tools（每次 build_graph 读取，配置即时生效）；
# 此处不设模块级副本，避免与配置脱节。

_CHECKPOINTERS: dict[str, object] = {}  # 按 data_dir 缓存（测试 tmp root 互不串扰）
_CHECKPOINT_CONNS: dict[str, object] = {}
_CHECKPOINT_CLOSERS: dict[str, object] = {}


def get_checkpointer():
    """轮内状态 checkpointer（thread_id=conversation.id），按 data_dir 进程内缓存。

    M10b 换回持久化：lifespan 在事件循环内构造 AsyncSqliteSaver 并 init_checkpointer
    安装（待审 interrupt 状态须跨请求/跨重启存活）；未安装（单元测试/脚本直调）时
    回落 InMemorySaver——既有测试的 tmp root 隔离语义不变。裁定 4 仍有效：checkpoint
    只承载轮内状态，跨轮历史一律由 message 表重建（chat 每轮 RemoveMessage 全量重置）。"""
    from langgraph.checkpoint.memory import MemorySaver

    key = str(get_settings().data_dir)
    ckpt = _CHECKPOINTERS.get(key)
    if ckpt is None:
        ckpt = MemorySaver()
        _CHECKPOINTERS[key] = ckpt
    return ckpt


def init_checkpointer(saver, closer=None) -> None:
    """注册 lifespan 构造好的持久 checkpointer（PG=AsyncPostgresSaver / sqlite=AsyncSqliteSaver）。

    closer（登录适配后 PG 切换 plan Task 2）：可变异步关闭回调——PG 时关闭
    from_conn_string 的 ctx/连接池；未传时回落 legacy `.conn` 关闭（aiosqlite）。"""
    key = str(get_settings().data_dir)
    _CHECKPOINTERS[key] = saver
    _CHECKPOINT_CONNS[key] = getattr(saver, "conn", None)
    _CHECKPOINT_CLOSERS[key] = closer


async def close_checkpointer() -> None:
    """lifespan 收尾：优先调 closer（PG ctx/池），否则关闭 legacy aiosqlite 连接；幂等防御。"""
    key = str(get_settings().data_dir)
    closer = _CHECKPOINT_CLOSERS.pop(key, None)
    conn = _CHECKPOINT_CONNS.pop(key, None)
    _CHECKPOINTERS.pop(key, None)
    if closer is not None:
        await closer()
    elif conn is not None:
        await conn.close()


def make_llm() -> ChatOpenAI:
    from app.core.config import get_settings

    s = get_settings()
    if not s.llm_model:
        from fastapi import HTTPException

        raise HTTPException(status_code=503, detail="LLM 未配置（llm_model 为空）")
    return ChatOpenAI(
        model=s.llm_model, api_key=s.llm_api_key, base_url=s.llm_base_url, timeout=120
    )


def build_graph(llm, tools: list | None = None, max_rounds: int | None = None,
                checkpointer=None, approval_snapshot=None,
                approval_tools: set | None = None):
    """tools 为空 → 单节点直答图；非空 → agent/tools 工具循环。

    max_rounds（v1 agent_max_rounds 语义）：工具轮数耗尽 → finish 节点用未绑定
    工具的原模型强制收尾（物理上杜绝继续调工具），而非 GraphRecursionError。
    checkpointer：见 get_checkpointer（M10b-2 起为持久 AsyncSqliteSaver，未安装回落
    InMemory），仅承载轮内状态。
    工具执行用 langgraph.prebuilt.ToolNode（框架原生：分发 + 未知工具兜底 +
    异常转 ToolMessage + config 透传），不手搓（终审 M-3）。
    M10b-3：route 命中 approval_tools → approve 节点 interrupt 暂停待审（真审批，
    替换"拒绝即跳过"占位）；approval_snapshot 为发起请求的闭包（interrupt payload
    携带 refs 快照，供 M10b-4 resume 合并落库）。
    approval_tools（tool-permission-mode Task 3）：None = 现状（读 settings）；
    传入集合则覆盖名单——set() = 永不进 approve（allow 档），{名} = 无视 settings 强制审批。"""
    llm_with_tools = llm.bind_tools(tools) if tools else llm
    approval_tools = (
        set(get_settings().approval_tools or []) if approval_tools is None
        else set(approval_tools)
    )
    tool_map = {t.name: t for t in tools or []}

    def agent(state: MessagesState, config=None) -> dict:
        return {"messages": [llm_with_tools.invoke(state["messages"], config=config)]}

    def approve(state: MessagesState, config=None) -> dict:
        """命中 approval_tools 的轮在此暂停待审（M10b-3）。sync 节点：3.12 实测
        astream_events 与 invoke 双路径 interrupt/resume 全通；工具本身也是同步执行。

        interrupt 双重身份：首跑抛 GraphInterrupt（图冻结进 checkpoint，流结束）；
        resume 后节点从头重跑，本次调用返回裁决值——故其前不得有副作用。
        扣住整轮：名单外 calls 与名单内一起暂缓，裁决后一并处理。"""
        all_calls = state["messages"][-1].tool_calls or []
        decision = interrupt({
            "calls": [{"name": tc["name"], "arguments": tc.get("args") or {},
                       "id": tc["id"]} for tc in all_calls
                      if tc["name"] in approval_tools],
            "refs": approval_snapshot() if approval_snapshot else [],
        })
        out = []
        for tc in all_calls:
            if decision.get("action") == "reject" and tc["name"] in approval_tools:
                out.append(ToolMessage(content="用户拒绝了该工具调用", tool_call_id=tc["id"]))
                continue
            t = tool_map.get(tc["name"])
            try:
                result = t.invoke(tc["args"], config=config) if t else f"未知工具: {tc['name']}"
            except Exception as exc:
                result = f"工具执行失败: {exc}"   # v1 纪律：工具失败不抛，模型可见
            out.append(ToolMessage(content=str(result), tool_call_id=tc["id"]))
        return {"messages": out}

    def finish(state: MessagesState, config=None) -> dict:
        # v1 语义：AGENT_FINISH_PROMPT 明确要求直接总结、不再调用工具
        msgs = [SystemMessage(content=AGENT_FINISH_PROMPT)] + list(state["messages"])
        return {"messages": [llm.invoke(msgs, config=config)]}

    def route(state: MessagesState) -> str:
        calls = getattr(state["messages"][-1], "tool_calls", None) or []
        if not calls:
            return END
        if max_rounds is not None:
            # 终审 M-4：轮数记账统一在 route——approve 节点产出的 ToolMessage 一并
            # 计入，审批循环不再绕开 max_rounds；耗尽即无工具收尾
            rounds = sum(1 for m in state["messages"] if getattr(m, "type", "") == "tool")
            if rounds >= max_rounds:
                return "finish"
        if any(tc.get("name") in approval_tools for tc in calls):
            return "approve"    # 命中审批名单 → 暂停待审（M10b-3 真审批）
        return "tools"

    g = StateGraph(MessagesState)
    g.add_node("agent", agent)
    if tools:
        g.add_node("tools", ToolNode(list(tools)))
        g.add_node("approve", approve)
        targets = ["tools", "approve", END] + (["finish"] if max_rounds is not None else [])
        g.add_conditional_edges("agent", route, targets)
        if max_rounds is not None:
            g.add_node("finish", finish)
            g.add_edge("finish", END)
        g.add_edge("tools", "agent")
        g.add_edge("approve", "agent")
    else:
        g.add_edge("agent", END)
    g.add_edge(START, "agent")
    return g.compile(checkpointer=checkpointer)


class RagState(MessagesState):
    """rag 图状态：rag_system 为检索节点写入的 system 文本（LastValue 覆盖语义）。"""

    rag_system: str


def build_rag_graph(llm, retriever, checkpointer=None):
    """rag 模式：检索前置节点 → 无工具直答。

    检索节点经 dispatch_custom_event 直发 refs（命中）/no_hit（未命中/闲聊/库被删）——
    对应 v1 SSE 协议事件，由 chat 层的 astream_events on_custom_event 透传前端；
    检索到的资料拼入 RAG system 提示（v1 prompts.py 原文，含编号引用块）。
    rag 无工具 → 无审批语义（approval_tools 仅作用于 build_graph）。"""
    async def retrieve(state: RagState, config=None) -> dict:
        query = next(
            m.content for m in reversed(state["messages"]) if isinstance(m, HumanMessage)
        )
        hits = retriever(query)
        refs = to_refs(hits)
        if hits:
            system = RAG_SYSTEM_PROMPT.format(refs_block=build_refs_block(hits))
            await adispatch_custom_event("refs", {"refs": refs}, config=config)
        else:
            system = NO_HIT_SYSTEM_PROMPT
            await adispatch_custom_event("no_hit", {}, config=config)
        return {"rag_system": system}

    def agent(state: RagState, config=None) -> dict:
        msgs = state["messages"]
        if state.get("rag_system"):
            msgs = [SystemMessage(content=state["rag_system"])] + msgs
        return {"messages": [llm.invoke(msgs, config=config)]}

    g = StateGraph(RagState)
    g.add_node("retrieve", retrieve)
    g.add_node("agent", agent)
    g.add_edge(START, "retrieve")
    g.add_edge("retrieve", "agent")
    g.add_edge("agent", END)
    return g.compile(checkpointer=checkpointer)



