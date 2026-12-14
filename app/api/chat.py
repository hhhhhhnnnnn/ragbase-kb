"""V2 SSE 对话端点：astream_events → v1 协议帧（delta/refs/no_hit/tool_call/tool_result/error/done）。

三模式矩阵（设计文档 Builder 裁定 1）：
- rag：图内检索前置节点直发 refs/no_hit（on_custom_event 透传）；
- agent_with_kb：开场不检索，kb_search 为模型自主工具；引用只进落库 refs_json；
- agent：仅内置工具，无 KB 语义。
帧字段与 v1 逐字段对齐（前端零改动）：tool_call={name,args}、tool_result={name,result}、
done={message_id}；落库形状：refs_json=list[ref]、tool_calls_json=list[{name,arguments}]。

M10b-3/4：agent 系命中 approval_tools → approve 节点 interrupt 暂停 → approval_required
+ done{pending_approval:true}（待审轮不落 assistant 行）；POST /chat/resume 以
Command(resume=) 续跑同一 thread_id，done 时从最终图状态重建 content/tool_calls
（跨请求单行合并），refs = resume 侧 hits_out 优先、否则发起侧 payload 快照。
"""
import json

from fastapi import APIRouter, Depends, HTTPException
from langchain_core.messages import RemoveMessage
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.types import Command
from sqlalchemy.orm import Session
from sse_starlette import EventSourceResponse

from app.agent.graph import BUILTIN_TOOLS, build_graph, build_rag_graph, get_checkpointer
from app.agent.tools.kb_search_tool import make_kb_search_tool
from app.api.deps import get_embedder, get_llm, get_store_factory
from app.api.schemas import ChatIn, ResumeIn
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import KB, Message
from app.mcp.client import open_bundle
from app.mcp.runner import LoopRunner
from app.security import Principal, get_current_user
from app.services import conversation_service, retrieval_service, scope
from app.services.agent_v2 import assemble

chat_router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


def _make_retriever(session: Session, kb, embedder, store_factory,
                    top_k, score_threshold):
    """rag 模式的检索闭包：kb 为 None（闲聊）或已被删除 → 返回空（图内判 no_hit）。"""
    s = get_settings()

    def retrieve(query: str):
        if kb is None:
            return []
        return retrieval_service.search(
            session, kb, query, embedder=embedder, store=store_factory(kb.id),
            top_k=top_k if top_k is not None else s.chat_top_k,
            score_threshold=(score_threshold if score_threshold is not None
                             else s.chat_score_threshold),
        )

    return retrieve


def _persist_resume(*, st_final, conv, session, hits_out, payload_refs, extra_content=""):
    """resume 落库：从最终图状态重建，跨请求单行合并（spec §6）。

    content = 全部 AIMessage.content 拼接——与流式 delta 累计逐字等价（delta 本就是
    这些 AIMessage 的流式 token）；extra_content = 未完成节点的流式残段（error/断连时
    该节点输出未入 checkpoint 状态，只能从请求内累计补上）；
    tool_calls = 全部 AIMessage 的 tool_calls 顺序展平（覆盖发起轮 + resume 轮）；
    refs = resume 侧 hits_out 优先（最后一次胜出），否则发起侧 payload 快照
    （数据源头是 chat 建图时接的 approval_snapshot 闭包）。"""
    msgs = st_final.values["messages"]
    content = ("".join(str(m.content) for m in msgs
                       if getattr(m, "type", "") == "ai") + extra_content)
    calls = [{"name": tc["name"], "arguments": tc.get("args") or {}}
             for m in msgs if getattr(m, "type", "") == "ai"
             for tc in (getattr(m, "tool_calls", None) or [])]
    refs = (retrieval_service.to_refs(hits_out) if hits_out
            else list(payload_refs or []))
    m = Message(conversation_id=conv.id, role="assistant", content=content,
                refs_json=refs, tool_calls_json=calls or None)
    session.add(m)
    session.commit()
    return m.id


def _gen(*, graph, graph_input, config, conv, body_mode, hits_out, warnings,
         session, is_resume=False, payload_refs=None, bundle=None):
    """两个端点共用的事件翻译生成器工厂。

    is_resume=False（POST /chat）：graph_input 为装配消息；先 RemoveMessage 全量重置
    线程状态（裁定 4）；done 按请求内累计落库。
    is_resume=True（POST /resume）：graph_input 为 Command(resume=...)；**绝不重置**——
    待审 checkpoint 靠它续跑；done 时从最终图状态重建 content/tool_calls 跨请求单行
    合并（refs = resume 侧 hits_out 优先，否则发起侧 payload 快照）。"""
    async def gen():
        content_parts: list[str] = []
        tool_calls: list[dict] = []
        stream_refs: list = []  # rag：refs 事件捕获
        saved = False
        pending = False  # M10b-3：待审批轮——不落 assistant 行（M10b-4 单行合并），finally 兜底保存须跳过

        def _assistant_row(content: str, refs: list) -> Message:
            m = Message(conversation_id=conv.id, role="assistant", content=content,
                        refs_json=refs)
            if tool_calls:
                m.tool_calls_json = tool_calls  # 落库形状：list[{name, arguments}]（前端合同）
            return m

        def _persist(refs: list):
            """chat 路径落库：请求内累计（已生成的部分/完整回答），返回 message id。"""
            assistant = _assistant_row("".join(content_parts), refs)
            session.add(assistant)
            session.commit()
            return assistant.id

        # v1 顺序：mcp_warning 在一切流内容之前（连接阶段即已产生）
        for w in warnings:
            yield {"event": "mcp_warning", "data": json.dumps(w, ensure_ascii=False)}

        try:
            if is_resume:
                # Command(resume=...) 是 astream_events 的**顶层输入**（resume 信号）——
                # 绝不能包进 {"messages": ...}（langchain 消息强转不认 Command → 崩）；
                # 也绝不做 RemoveMessage——待审 checkpoint 靠它续跑（M10b-4）。
                ev_input = graph_input
            else:
                # checkpointer 复用 thread_id=conversation.id——先清旧轮状态再写入本轮装配
                # （裁定 4：不信任陈旧 checkpoint；RemoveMessage 全量重置是官方推荐模式，
                # 否则 add_messages 会把历史叠加进线程状态导致上下文重复）。
                ev_input = {"messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES)] + list(graph_input)}
            async for ev in graph.astream_events(ev_input, config, version="v2"):
                kind = ev["event"]
                if kind == "on_chat_model_stream":
                    chunk = ev["data"]["chunk"]
                    text = getattr(chunk, "text", "") or ""
                    if text:
                        content_parts.append(text)
                        yield {"event": "delta", "data": json.dumps({"text": text}, ensure_ascii=False)}
                elif kind == "on_tool_start":
                    name = ev["name"]
                    args = ev["data"].get("input", {})
                    if not isinstance(args, dict):
                        args = {}
                    tool_calls.append({"name": name, "arguments": args})
                    yield {"event": "tool_call", "data": json.dumps({"name": name, "args": args}, ensure_ascii=False, default=str)}
                elif kind == "on_tool_end":
                    output = ev["data"].get("output")
                    yield {"event": "tool_result", "data": json.dumps({"name": ev["name"], "result": str(output)[:500]}, ensure_ascii=False, default=str)}
                elif kind == "on_custom_event" and ev["name"] == "refs":
                    stream_refs = list(ev["data"].get("refs", []))
                    yield {"event": "refs", "data": json.dumps({"refs": stream_refs}, ensure_ascii=False)}
                elif kind == "on_custom_event" and ev["name"] == "no_hit":
                    yield {"event": "no_hit", "data": "{}"}
            # M10b-3：流末检测 pending interrupt（approve 节点暂停 → 图未到 END）
            st = await graph.aget_state(config)
            pending = bool(st.next) and any(t.interrupts for t in st.tasks)
            if pending:
                calls = st.tasks[0].interrupts[0].value.get("calls", [])
                yield {"event": "approval_required", "data": json.dumps(
                    {"calls": calls, "conversation_id": conv.id}, ensure_ascii=False)}
                yield {"event": "done", "data": json.dumps(
                    {"message_id": None, "pending_approval": True}, ensure_ascii=False)}
                return  # 待审轮不落 assistant 行（done 恒末帧纪律不破）
            if is_resume:
                # M10b-4：resume 完成 → 从最终图状态重建，跨请求单行合并
                mid = _persist_resume(st_final=st, conv=conv, session=session,
                                      hits_out=hits_out, payload_refs=payload_refs)
                saved = True
            else:
                # v1 纪律②：assistant 落库 + done 恒末帧（空回答不落库 → message_id=null）
                refs = stream_refs if body_mode == "rag" else retrieval_service.to_refs(hits_out)
                answer = "".join(content_parts)
                if answer:
                    mid = _persist(refs)
                    saved = True
                else:
                    mid = None
            yield {"event": "done", "data": json.dumps({"message_id": mid}, ensure_ascii=False)}
        except Exception as exc:
            session.rollback()
            yield {"event": "error", "data": json.dumps({"detail": f"{type(exc).__name__}: {exc}"[:200]}, ensure_ascii=False)}
            # v1 纪律②（终审 M-1）：error 之后仍落库已生成部分并补 done——done 恒为末帧
            try:
                if is_resume:
                    st_now = await graph.aget_state(config)
                    # 终审 M-1：resume 侧已执行的工具有真实副作用——账本行落库条件
                    # 放宽为 content_parts or tool_calls（calls 仅在 resume 被消费时
                    # 才非空，不会误记未消费轮）
                    mid = (_persist_resume(st_final=st_now, conv=conv, session=session,
                                           hits_out=hits_out, payload_refs=payload_refs,
                                           extra_content="".join(content_parts))
                           if (content_parts or tool_calls) else None)
                    saved = bool(content_parts or tool_calls)
                else:
                    refs = stream_refs if body_mode == "rag" else retrieval_service.to_refs(hits_out)
                    mid = _persist(refs) if content_parts else None
                    saved = bool(content_parts)
            except Exception:
                session.rollback()
                mid = None
            yield {"event": "done", "data": json.dumps({"message_id": mid}, ensure_ascii=False)}
        finally:
            # v1 纪律③：断连兜底——GeneratorExit/CancelledError 不是 Exception，
            # 只有 finally 能接住；finally 内不 yield，保存已生成的部分回答。
            # 待审轮（pending）不兜底保存：部分内容并入 M10b-4 的单行合并。
            if pending:
                pass
            elif not saved and content_parts:
                try:
                    refs = stream_refs if body_mode == "rag" else retrieval_service.to_refs(hits_out)
                    session.add(_assistant_row("".join(content_parts), refs))
                    session.commit()
                except Exception:
                    session.rollback()
            if bundle is not None:
                bundle.close()  # 断开 MCP 会话 + 停 runner（幂等；正常完成同样经此关闭）
    return gen


@chat_router.post("")
def chat(
    body: ChatIn,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
    llm=Depends(get_llm),
):
    conv = conversation_service.get_conversation(session, body.conversation_id)
    if conv is None:
        # 必须在开流之前拒绝（SSE 状态码锁死 200 后回不了头）
        raise HTTPException(status_code=404, detail=f"会话不存在: {body.conversation_id}")
    scope.ensure_conv_owner(conv, user)

    # v1 纪律①：user 消息即时落库——即使后续失败，问题也已在历史里
    session.add(Message(conversation_id=conv.id, role="user", content=body.query))
    session.commit()

    kb = session.get(KB, conv.kb_id) if conv.kb_id else None
    s = get_settings()
    hits_out: list = []  # kb_search 最近一次检索的 hits（最后一次胜出）
    bundle = None        # MCP 请求级句柄（gen finally 关闭；rag 模式不合流）
    warnings: list[dict] = []
    checkpointer = get_checkpointer()  # M10b-2：持久 AsyncSqliteSaver（interrupt/resume 硬前置）
    if body.mode == "rag":
        graph = build_rag_graph(
            llm, _make_retriever(session, kb, embedder, store_factory,
                                 body.top_k, body.score_threshold),
            checkpointer=checkpointer)
        messages = assemble(session, conv, body.query, body.mode, with_system=False, llm=llm)
    else:
        tools = list(BUILTIN_TOOLS)
        if body.mode == "agent_with_kb":
            tools.append(make_kb_search_tool(
                kb, session, embedder, store_factory, hits_out,
                top_k=body.top_k, score_threshold=body.score_threshold))
        # M5：MCP 工具合流（admin 托管共享连接；单 server 失败 → 警告累积并跳过）。
        # 终审 I-1：bundle 建立后到 return 前的任何抛点（build_graph/assemble，如
        # 压缩路径 LLM 网络故障）都必须先关 bundle——否则 LoopRunner 线程、MCP 会话
        # 与 stdio 子进程逐请求滞留。
        runner = LoopRunner()
        try:
            bundle = open_bundle(session, runner, existing_names={t.name for t in tools})
            warnings = list(bundle.warnings)
            tools.extend(bundle.tools)
            graph = build_graph(llm, tools, max_rounds=s.agent_max_rounds,
                                checkpointer=checkpointer,
                                approval_snapshot=lambda: retrieval_service.to_refs(hits_out))
            messages = assemble(session, conv, body.query, body.mode, llm=llm)
        except Exception:
            if bundle is not None:
                bundle.close()  # 幂等；内部会停 runner
            else:
                runner.close()
            raise

    return EventSourceResponse(_gen(
        graph=graph,
        graph_input=messages,  # RemoveMessage 全量重置由 _gen 非简历路径统一注入（终审 M-3：只留一处）
        config={"configurable": {"thread_id": str(conv.id)}},
        conv=conv, body_mode=body.mode, hits_out=hits_out,
        warnings=warnings, session=session, is_resume=False, bundle=bundle,
    )(), media_type="text/event-stream")


@chat_router.post("/resume")
async def chat_resume(
    body: ResumeIn,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
    llm=Depends(get_llm),
):
    conv = conversation_service.get_conversation(session, body.conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail=f"会话不存在: {body.conversation_id}")
    scope.ensure_conv_owner(conv, user)

    kb = session.get(KB, conv.kb_id) if conv.kb_id else None
    s = get_settings()
    hits_out: list = []
    # resume 轮必来自 agent 系（rag 无工具永不 interrupt）：工具集 = 内置 + kb_search
    # ——批准后模型可能继续调用任何工具；bundle 重开 = 请求级生命周期（请求 1 的已关）
    tools = list(BUILTIN_TOOLS)
    tools.append(make_kb_search_tool(kb, session, embedder, store_factory, hits_out))
    bundle = None
    runner = LoopRunner()
    try:
        bundle = open_bundle(session, runner, existing_names={t.name for t in tools})
        tools.extend(bundle.tools)
        graph = build_graph(llm, tools, max_rounds=s.agent_max_rounds,
                            checkpointer=get_checkpointer(),
                            approval_snapshot=lambda: retrieval_service.to_refs(hits_out))
        # ★ 时序关键：必须在 resume 执行【前】读 pending payload——resume 完成后
        #   interrupt 被消费，st.tasks[].interrupts 清空，refs 快照再也拿不到。
        #   async 形态读（AsyncSqliteSaver 绑 loop，sync 便捷层未验证——M10b-2 教训）
        config = {"configurable": {"thread_id": str(conv.id)}}
        st = await graph.aget_state(config)
        pending = bool(st.next) and any(t.interrupts for t in st.tasks)
        if not pending:
            # 在 try 内 raise：except 统一关 bundle/runner 后重抛（防泄漏）
            raise HTTPException(status_code=409, detail="该会话没有待审批的轮次")
        payload_refs: list = []
        for t in st.tasks:
            for it in t.interrupts:
                payload_refs = list(it.value.get("refs", []))
        warnings = list(bundle.warnings)
    except Exception:
        if bundle is not None:
            bundle.close()
        else:
            runner.close()
        raise

    # resume 不落 user 行：发起请求已落过（纪律① 只作用于新轮）；不做 RemoveMessage——
    # 待审 checkpoint 靠 Command(resume=) + 同 thread_id 续跑
    return EventSourceResponse(_gen(
        graph=graph,
        graph_input=Command(resume={"action": body.decision}),
        config=config, conv=conv, body_mode="agent_with_kb", hits_out=hits_out,
        warnings=warnings, session=session, is_resume=True,
        payload_refs=payload_refs, bundle=bundle,
    )(), media_type="text/event-stream")
