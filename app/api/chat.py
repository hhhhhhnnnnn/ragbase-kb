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
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from langchain_core.messages import RemoveMessage, SystemMessage
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session
from sse_starlette import EventSourceResponse

from app.agent.graph import BUILTIN_TOOLS, build_graph, build_rag_graph, get_checkpointer
from app.agent.tools.kb_search_tool import make_kb_search_tool
from app.agent.tools.skill_tool import make_load_skill_tool
from app.api.deps import get_embedder, get_llm, get_store_factory
from app.api.schemas import ChatIn, ResumeIn
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import AgentDefinition, KB, Message, Run, Skill
from app.mcp.client import open_bundle
from app.mcp.runner import LoopRunner
from app.security import Principal, get_current_user
from app.services import conversation_service, kb_service, retrieval_service, run_ledger, scope
from app.services.agent_v2 import assemble

chat_router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


def _make_retriever(session: Session, kb, user, embedder, store_factory,
                    top_k, score_threshold):
    """rag 模式的检索闭包（P2 融合检索）：绑定库 → 单库锁定；未绑定 →
    用户名下全部知识库融合检索（设计 §5.4）；无库 → 返回空（图内判 no_hit）。"""
    s = get_settings()
    if kb is not None:
        kbs = [kb]
    else:
        kbs = kb_service.list_kbs(session, user)

    def retrieve(query: str):
        if not kbs:
            return []
        return retrieval_service.search_multi(
            session, kbs, query, embedder=embedder, store_factory=store_factory,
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


# run-ledger：图节点 → (前端 label, RunStep.kind)。tools 节点不发 step（工具已有
# tool_call/tool_result 帧，避免同一步骤双渲染）；step_id = astream 事件 run_id。
_NODE_STEPS = {
    "retrieve": ("检索知识库", "tool"),
    "agent": ("生成回答", "reasoning"),
    "approve": ("等待审批", "approval"),
    "finish": ("收尾", "reasoning"),
}


def _usage_from_output(out) -> tuple[int, int]:
    """on_chat_model_end 的 output（ChatResult 或 AIMessage）→ (input, output) tokens。

    模型不回 usage_metadata → (0, 0)，不阻塞（兼容 OpenAI 兼容端点的劣化形态）。"""
    msg = out
    gens = getattr(out, "generations", None)
    if gens:
        msg = getattr(gens[0], "message", None) or msg
    um = getattr(msg, "usage_metadata", None)
    if not um:
        return 0, 0
    return int(um.get("input_tokens") or 0), int(um.get("output_tokens") or 0)


def _gen(*, graph, graph_input, config, conv, body_mode, hits_out, warnings,
         session, is_resume=False, payload_refs=None, bundle=None,
         run_id=None, with_steps=False):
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
        tokens_in = tokens_out = llm_calls = 0  # run-ledger 用量采集（on_chat_model_end / on_tool_start）
        terminal = False  # run 状态终局已落（completed/failed/waiting）——finally 只兜 cancelled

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
                elif kind == "on_chat_model_end":
                    llm_calls += 1
                    ti, to = _usage_from_output(ev["data"].get("output"))
                    tokens_in += ti
                    tokens_out += to
                elif kind == "on_chain_start" and with_steps and ev.get("name") in _NODE_STEPS:
                    label, step_kind = _NODE_STEPS[ev["name"]]
                    parents = ev.get("parent_ids") or []
                    yield {"event": "step_start", "data": json.dumps(
                        {"step_id": ev.get("run_id"), "name": ev["name"],
                         "label": label, "kind": step_kind,
                         **({"parent_id": parents[-1]} if parents else {}),
                         "start": int(time.time() * 1000)}, ensure_ascii=False)}
                elif kind == "on_chain_end" and with_steps and ev.get("name") in _NODE_STEPS:
                    yield {"event": "step_end", "data": json.dumps(
                        {"step_id": ev.get("run_id"), "end": int(time.time() * 1000),
                         "status": "done"}, ensure_ascii=False)}
            # M10b-3：流末检测 pending interrupt（approve 节点暂停 → 图未到 END）
            st = await graph.aget_state(config)
            pending = bool(st.next) and any(t.interrupts for t in st.tasks)
            if pending:
                calls = st.tasks[0].interrupts[0].value.get("calls", [])
                if run_id:
                    # run-ledger：审批暂停 = waiting（非终态，不写 end_time）——resume 复用同 run 行
                    terminal = True
                    await run_ledger.abump_run(
                        run_id, session=session, status="waiting",
                        tokens_in=tokens_in, tokens_out=tokens_out,
                        llm_calls=llm_calls, tool_calls=len(tool_calls))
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
            if run_id:
                # run-ledger：正常完成 = completed（唯一状态写者=本 _gen，账本裁定）
                terminal = True
                await run_ledger.abump_run(
                    run_id, session=session, status="completed", end=True,
                    tokens_in=tokens_in, tokens_out=tokens_out,
                    llm_calls=llm_calls, tool_calls=len(tool_calls))
            yield {"event": "done", "data": json.dumps({"message_id": mid}, ensure_ascii=False)}
        except Exception as exc:
            session.rollback()
            if run_id:
                terminal = True
                try:
                    await run_ledger.abump_run(
                        run_id, session=session, status="failed",
                        error=f"{type(exc).__name__}: {exc}"[:200], end=True,
                        tokens_in=tokens_in, tokens_out=tokens_out,
                        llm_calls=llm_calls, tool_calls=len(tool_calls))
                except Exception:
                    pass  # 账本写失败不掩盖原异常（error 帧仍要出去）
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
            if run_id and not terminal:
                # run-ledger：取消（chat_abort/断连）= cancelled 而非 failed（Review Focus #3）；
                # 同步直写——cancellation 传播中 await to_thread 可能丢写（账本裁定）
                try:
                    run_ledger.bump_run(
                        run_id, session=session, status="cancelled", end=True,
                        tokens_in=tokens_in, tokens_out=tokens_out,
                        llm_calls=llm_calls, tool_calls=len(tool_calls))
                except Exception:
                    pass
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
    run_id: str | None = None,
    session_id: str | None = None,
    agent_name: str | None = None,
    tool_mode: str | None = None,
):
    conv = conversation_service.get_conversation(session, body.conversation_id)
    if conv is None:
        # 必须在开流之前拒绝（SSE 状态码锁死 200 后回不了头）
        raise HTTPException(status_code=404, detail=f"会话不存在: {body.conversation_id}")
    scope.ensure_conv_owner(conv, user)

    # 工具权限三档（tool-permission-mode）：真源=会话列；请求显式传入即更新并持久化。
    # v1 直连读 body.tool_mode；gateway/WS 通道经 kwarg 注入（RunIn.tool_mode）。
    requested_mode = body.tool_mode or tool_mode
    effective_tool_mode = (
        requested_mode if requested_mode in ("view", "ask", "allow")
        else (conv.tool_mode or "ask")
    )
    if requested_mode is not None and conv.tool_mode != effective_tool_mode:
        conv.tool_mode = effective_tool_mode
        session.commit()

    # P4：会话绑定的自定义智能体（真源 = conv.agent_id，不重信请求参数——Review Focus #5）。
    # active（存在且 enabled）→ mode/人设/技能子集/MCP 子集全按 def；悬空/停用 → 通用现状。
    agent_def = None
    if conv.agent_id is not None:
        _def_row = session.get(AgentDefinition, conv.agent_id)
        if _def_row is not None and _def_row.enabled:
            agent_def = _def_row
    persona = agent_def.system_prompt or None if agent_def is not None else None
    if agent_def is not None:
        body.mode = agent_def.mode  # 绑定优先（gateway 已同源解析，此处兜住 v1 直连）

    # v1 纪律①：user 消息即时落库——即使后续失败，问题也已在历史里
    session.add(Message(conversation_id=conv.id, role="user", content=body.query))
    session.commit()

    kb = session.get(KB, conv.kb_id) if conv.kb_id else None
    if body.mode == "agent_with_kb":
        # P2 模式退役（设计 §5.5）：旧客户端/历史会话平滑映射为 rag（200，不 422）；
        # 其"模型自主检索"语义由融合检索覆盖
        body.mode = "rag"
    s = get_settings()
    # run-ledger：三通道统一登记——v1 直连 run_id=None → 兜底 uuid（保证所有 run 进台账）；
    # session 注入 DI 会话（与 _gen mid-stream commit 同域，测试环境天然落测试库）
    run_id = run_id or uuid.uuid4().hex
    run_ledger.ensure_run(run_id, conv.id, session_id, user.id,
                          agent_name if agent_def is None else agent_def.name,
                          body.mode, session=session, model=s.llm_model or None)
    hits_out: list = []  # kb_search 最近一次检索的 hits（最后一次胜出）
    bundle = None        # MCP 请求级句柄（gen finally 关闭；rag 模式不合流）
    warnings: list[dict] = []
    checkpointer = get_checkpointer()  # M10b-2：持久 AsyncSqliteSaver（interrupt/resume 硬前置）
    if body.mode == "rag":
        try:
            graph = build_rag_graph(
                llm, _make_retriever(session, kb, user, embedder, store_factory,
                                     body.top_k, body.score_threshold),
                checkpointer=checkpointer)
            messages = assemble(session, conv, body.query, body.mode, with_system=False, llm=llm,
                                persona=persona)
        except Exception as exc:
            # run-ledger（评审 Important 1）：构建阶段（建图/装配）失败时 _gen 尚未存在，
            # finally 兜底不会跑——这里显式落 failed，行不得永挂 running
            session.rollback()
            run_ledger.bump_run(run_id, session=session, status="failed",
                                error=f"构建失败: {type(exc).__name__}: {exc}"[:200], end=True)
            raise
    else:
        if effective_tool_mode == "view":
            # 仅查看（tool-permission-mode）：不装配任何工具（内置/MCP/技能全不挂，
            # bundle 恒 None、runner 不启动）→ 无工具单节点直答图；rag 检索不在本分支。
            try:
                graph = build_graph(llm, None, checkpointer=checkpointer)
                messages = assemble(session, conv, body.query, body.mode, llm=llm, persona=persona)
            except Exception as exc:
                session.rollback()
                run_ledger.bump_run(run_id, session=session, status="failed",
                                    error=f"构建失败: {type(exc).__name__}: {exc}"[:200], end=True)
                raise
        else:
            tools = list(BUILTIN_TOOLS)
            # P2：agent_with_kb 模式退役——kb_search 不再挂载新轮次（resume 路径保留兼容旧 thread）
            # M5：MCP 工具合流（admin 托管共享连接；单 server 失败 → 警告累积并跳过）。
            # 终审 I-1：bundle 建立后到 return 前的任何抛点（build_graph/assemble，如
            # 压缩路径 LLM 网络故障）都必须先关 bundle——否则 LoopRunner 线程、MCP 会话
            # 与 stdio 子进程逐请求滞留。
            runner = LoopRunner()
            try:
                bundle = open_bundle(session, runner, existing_names={t.name for t in tools},
                                     conn_ids=(set(agent_def.mcp_ids)
                                               if agent_def is not None and agent_def.mcp_ids is not None
                                               else None))
                warnings = list(bundle.warnings)
                tools.extend(bundle.tools)
                messages = _attach_skills(
                    session, user, tools,
                    assemble(session, conv, body.query, body.mode, llm=llm, persona=persona),
                    skill_ids=(agent_def.skill_ids if agent_def is not None else None))
                graph = build_graph(llm, tools, max_rounds=s.agent_max_rounds,
                                    checkpointer=checkpointer,
                                    approval_snapshot=lambda: retrieval_service.to_refs(hits_out),
                                    approval_tools=(set() if effective_tool_mode == "allow" else None))
            except Exception as exc:
                if bundle is not None:
                    bundle.close()  # 幂等；内部会停 runner
                else:
                    runner.close()
                # run-ledger（评审 Important 1）：同上——构建阶段失败显式落 failed
                session.rollback()
                run_ledger.bump_run(run_id, session=session, status="failed",
                                    error=f"构建失败: {type(exc).__name__}: {exc}"[:200], end=True)
                raise

    return EventSourceResponse(_gen(
        graph=graph,
        graph_input=messages,  # RemoveMessage 全量重置由 _gen 非简历路径统一注入（终审 M-3：只留一处）
        config={"configurable": {"thread_id": str(conv.id)}},
        conv=conv, body_mode=body.mode, hits_out=hits_out,
        warnings=warnings, session=session, is_resume=False, bundle=bundle,
        run_id=run_id, with_steps=body.with_steps,
    )(), media_type="text/event-stream")


def _attach_skills(session: Session, user: Principal, tools: list, messages: list | None = None,
                   always_tool: bool = False, skill_ids: list[int] | None = None):
    """P3 两段式技能注入（design §5.2）+ P4 勾选子集：agent/resume 分支挂 load_skill
    工具，并（仅新轮次）注入启用技能清单 SystemMessage。

    skill_ids（P4）：None = 全量 own+enabled（通用对话现状）；list[int] = 勾选引用
    ∩ enabled（**引用即授权**——候选在创建/更新时已校验为作者可选集合，运行时按
    引用行现状解析、不按调用者归属重查，spec「引用分发语义」；勾选顺序保持）；
    空交集且非 resume → 一切不动（引用悬空的自愈兜底在 load_skill 的 miss 引导文本）。

    顺序契约（P4 钉死终审 deferred minor「system 共存顺序未钉」）：清单紧跟首个
    SystemMessage（模式/人设 system 在前）；无 system 帧 → prepend（兼容不变）。

    resume 语义（§7.0 + 终审 I3 裁定）：resume 不 rerun assemble——这里只重挂工具
    （always_tool=True：空池也挂——checkpoint 可能仍带旧技能清单，模型调旧名必须
    遇到空池引导文本而非"未知工具"），system 清单保持 checkpoint 原样。"""
    q = select(Skill).where(Skill.enabled.is_(True))
    if skill_ids is None:
        rows = list(session.scalars(q.where(Skill.user_id == user.id)))
    else:
        picked = list(session.scalars(q.where(Skill.id.in_(skill_ids)))) if skill_ids else []
        order = {sid: i for i, sid in enumerate(skill_ids)}
        rows = sorted(picked, key=lambda r: order.get(r.id, len(order)))
    if not rows and not always_tool:
        return messages
    tools.append(make_load_skill_tool(rows))
    if messages is None:
        return None
    listing = "\n".join(f"- {r.name}：{r.description}" for r in rows) or "（当前没有可用的技能）"
    block = SystemMessage(content=(
        "你可以使用以下技能（每项是完成某类任务的标准做法）。任务匹配某项时，"
        f"先调用 load_skill 工具加载其全文，再严格照其步骤执行：\n{listing}"
    ))
    if messages and isinstance(messages[0], SystemMessage):
        return [messages[0], block, *messages[1:]]
    return [block, *messages]


@chat_router.post("/resume")
async def chat_resume(
    body: ResumeIn,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
    llm=Depends(get_llm),
    run_id: str | None = None,
):
    conv = conversation_service.get_conversation(session, body.conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail=f"会话不存在: {body.conversation_id}")
    scope.ensure_conv_owner(conv, user)

    kb = session.get(KB, conv.kb_id) if conv.kb_id else None
    s = get_settings()
    hits_out: list = []
    # resume 轮来自 agent 系（rag 无工具永不 interrupt）：工具集 = 内置 + kb_search。
    # P2（设计 §5.5）：kb_search 升级全库版并【保留挂载】——历史 agent_with_kb
    # thread 的 pending 审批必须能 resume（checkpoint 工具引用兼容）；
    # 新轮次入口已退役该模式（chat() 里 mode 归一为 rag）。
    kbs = [kb] if kb is not None else kb_service.list_kbs(session, user)
    tools = list(BUILTIN_TOOLS)
    tools.append(make_kb_search_tool(kbs, session, embedder, store_factory, hits_out))
    # P4：resume 技能子集按会话绑定的 def（恒挂语义不变——checkpoint 清单保持原样）
    _def_row = session.get(AgentDefinition, conv.agent_id) if conv.agent_id is not None else None
    _agent_def = _def_row if (_def_row is not None and _def_row.enabled) else None
    _attach_skills(session, user, tools, always_tool=True,
                   skill_ids=(_agent_def.skill_ids if _agent_def is not None else None))
    bundle = None
    runner = LoopRunner()
    try:
        bundle = open_bundle(session, runner, existing_names={t.name for t in tools},
                             conn_ids=(set(_agent_def.mcp_ids)
                                       if _agent_def is not None and _agent_def.mcp_ids is not None
                                       else None))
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
    # 待审 checkpoint 靠 Command(resume=) + 同 thread_id 续跑。
    # run-ledger（Review Focus #4）：复用发起轮的 waiting 行——resume 绝不出第二行。
    # v1 直连无 run_id → 查该会话最新 waiting 行复用其 id，无则兜底新建。
    if run_id is None:
        row = session.scalar(
            select(Run).where(Run.conversation_id == conv.id, Run.status == "waiting")
            .order_by(Run.create_time.desc()).limit(1))
        run_id = row.id if row is not None else uuid.uuid4().hex
    run_ledger.ensure_run(run_id, conv.id, None, user.id, None, "agent",
                          session=session, model=s.llm_model or None)
    return EventSourceResponse(_gen(
        graph=graph,
        graph_input=Command(resume={"action": body.decision}),
        config=config, conv=conv, body_mode="agent", hits_out=hits_out,
        warnings=warnings, session=session, is_resume=True,
        payload_refs=payload_refs, bundle=bundle, run_id=run_id,
    )(), media_type="text/event-stream")
