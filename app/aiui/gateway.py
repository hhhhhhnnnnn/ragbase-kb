"""POST /run 网关（计划 Task 5 核心）：调既有 chat() 路由函数 + v1→aiui 帧翻译。

依赖物化（Task 0 Step 2 结论）：
- get_session 由路由层 Depends 正常注入（生成器依赖的关闭由 FastAPI 托管）；
- get_embedder/get_store_factory/get_llm 均普通函数直调（get_llm 未配 llm_model
  抛 503 HTTPException → 网关捕获转 run_error 帧）；
- 身份恒 DEV_PRINCIPAL（/run 非 /api 前缀，全局守卫豁免；chat 内部
  ensure_conv_owner 对 admin 恒过）。

翻译映射表（计划 Task 5，逐条被测试钉住）：
  流开始 → run_started{run_id} 首帧
  delta{text} → token{token}（累计全文）
  refs{refs:[…]} → references{references:[{name,title,score}]}（refs 帧先于 delta，
      name=title||filename；ragbase 无 url 来源 → 不造 url，前端降级非链接 chip；
      同 filename+title 去重）
  no_hit / mcp_warning → 忽略
  tool_call{name,args} → tool_call_started{name,args,tool_call_id:name_seq}
  tool_result{name,result} → tool_call_completed{name,result,tool_call_id:同上}
  error{detail} → run_error{error} 且截断后续帧（v1 error 后还有 done）
  approval_required{calls} → token 可见提示（列出待审批工具名；P0 无审批闭环）
  done{message_id,pending_approval?} → 无 pending → run_completed{run_id,content:全文}；
      pending → 追加"⏸ 待审批"提示 token + run_completed（content=含提示全文）
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections import deque
from typing import AsyncIterator, Literal

from pydantic import BaseModel, Field

from app.aiui.manifests import AGENTS
from app.aiui.session_map import DEV_PRINCIPAL, resolve_for_session
from app.api.schemas import ChatIn

PENDING_HINT = "⏸ 该轮包含待审批的工具调用，请在 P1 审批通道中处理。"

# refs 可点击（P1 Task 7）：(file_id)->ticket 注入点；None = 懒加载真实签发
_source_ticket_for = None


def _default_source_ticket_for(file_id: int) -> str:
    from app.aiui.ui_routes import create_source_ticket

    return create_source_ticket(int(file_id))


class RunIn(BaseModel):
    """PraisonAIUI POST /run 请求体（README-EXTRACT 契约：{message, session_id, agent, attachment_ids}）。"""

    message: str = Field(min_length=1)
    session_id: str = Field(min_length=1, max_length=64)  # 映射表列 String(64)，超长必炸库
    agent: str | None = None          # 前端智能体选择器的 name；None/未知 → 通用智能体
    attachment_ids: list[str] | None = None   # P0 不支持附件（P1）
    tool_mode: Literal["view", "ask", "allow"] | None = None
    """工具权限三档（tool-permission-mode）：None=沿用会话列；显式值经 chat() 持久化。
    WS chat 消息顶层 tool_mode 同样读入（_ws_chat 构造 RunIn 时带上）。"""


def _agent_mode(name: str | None) -> str:
    if name == "知识库+智能体":
        # P2 模式退役（设计 §5.5）：旧 agent 名显式映射 rag——AGENTS 已无此项，
        # 不做映射会落入"未知 → 通用智能体"回退（行为退化）
        return "rag"
    if name:
        for a in AGENTS:
            if a["name"] == name:
                return a["mode"]
    return "agent"  # 缺省/未知 → 通用智能体（不依赖 KB 绑定，恒可用）


def _static_mode(name: str | None) -> str:
    mode = _agent_mode(name)
    return "rag" if mode == "agent_with_kb" else mode  # P2 模式退役映射收编一处


def resolve_agent(session, user, conv, requested_name: str | None):
    """P4 智能体解析（design「名称与引用解析」节）：会话绑定优先，own > 共享池 > 静态。

    返回 (active_def, mode, bound_name)：
    - conv.agent_id 已绑且 def 存在且 enabled → (def, def.mode, def.name)——绑定优先
      不漂移（requested_name 仅在未绑定时生效，裁定 Review Focus #5）；
    - 未绑定且 requested_name 命中 own>共享池 的 enabled def → 写 conv.agent_id（commit
      随调用方首条 user 消息事务落库）→ (def, def.mode, def.name)；
    - 其余（未命中/悬空/停用）→ (None, 静态映射, None)——悬空回落通用对话
      （Review Focus #1），conv.agent_id 列值保留供 sessions 行 agent_missing 渲染。
    """
    from app.db.models import AgentDefinition
    from sqlalchemy import select as _select

    user = user or DEV_PRINCIPAL  # user=None（SSE 豁免语义/旧直调）与 _deps 同款兜底

    if conv is not None and conv.agent_id is not None:
        row = session.get(AgentDefinition, conv.agent_id)
        if row is not None and row.enabled:
            return row, row.mode, row.name
        return None, _static_mode(requested_name), None
    if requested_name:
        rows = session.scalars(
            _select(AgentDefinition).where(
                AgentDefinition.name == requested_name,
                AgentDefinition.enabled.is_(True),
                AgentDefinition.user_id.in_([user.id, 0]),
            )
        ).all()
        own = next((r for r in rows if r.user_id == user.id), None)
        row = own or next((r for r in rows if r.user_id == 0), None)
        if row is not None:
            if conv is not None:
                conv.agent_id = row.id
                # spec「KB 解析」：def.kb_id 只在绑定时写会话列作初始值（此后每轮读会话列，
                # 会话内改绑/解锁照旧）；仅 rag 模式且会话未绑库时初始化
                if row.mode == "rag" and row.kb_id is not None and conv.kb_id is None:
                    conv.kb_id = row.kb_id
            return row, row.mode, row.name
    return None, _static_mode(requested_name), None


def _deps(session, user=None):
    """手动物化 chat() 的四个依赖 + 身份（测试 monkeypatch 此函数绕过真实物化）。

    user=None → DEV_PRINCIPAL（SSE 豁免语义 / 旧测试）；WS 传连接身份（终审 C3）。"""
    from app.api.deps import get_embedder, get_llm, get_store_factory

    return {"user": user or DEV_PRINCIPAL, "session": session,
            "embedder": get_embedder(), "store_factory": get_store_factory(),
            "llm": get_llm()}


def _chat_response(*, body, user, session, embedder, store_factory, llm,
                   run_id=None, session_id=None, agent_name=None, tool_mode=None):
    """直接调用既有 chat 路由函数（同步 def——直接调用，无 await；测试 monkeypatch 点）。
    run-ledger：run 上下文三参贯穿（run_id/session_id/agent_name → chat 登记）；
    tool-permission-mode：tool_mode kwarg 透传（None → chat 沿用会话列值）。"""
    from app.api.chat import chat

    return chat(body=body, user=user, session=session,
                embedder=embedder, store_factory=store_factory, llm=llm,
                run_id=run_id, session_id=session_id, agent_name=agent_name,
                tool_mode=tool_mode)


def _frame(ev: dict) -> dict:
    return {"data": json.dumps(ev, ensure_ascii=False)}


def _translate_refs(data_refs: list, source_ticket_for) -> list:
    out, seen = [], set()
    for r in data_refs or []:
        if not isinstance(r, dict):
            continue
        fid = r.get("file_id")
        name = r.get("title") or r.get("filename") or ""
        key = fid if fid else (name, r.get("filename"))
        if key in seen:
            continue
        seen.add(key)
        entry: dict = {"name": name, "title": r.get("filename"), "score": r.get("score")}
        if r.get("kb_name"):
            entry["kb_name"] = r["kb_name"]  # P2 融合检索：跨库来源区分（旧 refs 无此字段）
        if fid and source_ticket_for is not None:
            try:
                entry["url"] = f"/api/aiui/source/{int(fid)}?ticket={source_ticket_for(int(fid))}"
            except Exception:
                pass
        out.append(entry)
    return out


async def translate_events(resp, run_id: str, *, approval_mode: str = "hint",
                           client_turn_id: str | None = None,
                           on_approval=None,
                           source_ticket_for=None) -> AsyncIterator[dict]:
    """v1 EventSourceResponse 替身 → aiui wire 事件流（通道无关核心，P1 Task 2 抽取）。

    SSE（run_stream 薄壳）与 WS（ws.handle_chat）共用；行为契约与 P0 一致：
    refs 先于 token、error 截断 done、pending 提示可见、无 done 兜底收口。
    approval_mode="hint" = P0 SSE 行为（可见提示后照常收尾）；
    approval_mode="pause" = P1 WS 行为（yield run_paused 后立即返回，run 挂起等决策，
    on_approval(approval_id, calls) 由调用方登记 pending）。
    每个事件补 run_id（client_turn_id 提供时一并回显）。
    source_ticket_for：refs → 可点击 url 的票据签发器（None=懒加载真实签发，Task 7）。
    """
    full: list[str] = []
    tool_seq = 0
    tool_queues: dict = {}       # name → FIFO deque of tool_call_id（Task 7 收编：同名多次调用按序配对）
    approval_hint = False        # 终审 F0：approval_required 已提示时 done 不再补第二条
    errored = False
    done_seen = False
    stf = source_ticket_for or _source_ticket_for or _default_source_ticket_for

    def _ev(ev: dict) -> dict:
        ev.setdefault("run_id", run_id)
        if client_turn_id:
            ev.setdefault("client_turn_id", client_turn_id)
        return ev

    try:
        # 终审 I1：aclosing 保证 error 截断/消费异常时也关闭内层流——chat._gen 的
        # finally（部分回答落库、MCP bundle/LoopRunner 关闭）不能赌 GC
        async with contextlib.aclosing(resp.body_iterator) as it:
            async for frame in it:
                if errored:
                    break  # 截断：run_error 后不得再有任何帧（v1 error 后还有 done）
                kind = frame.get("event")
                try:
                    data = json.loads(frame.get("data") or "{}")
                except ValueError:
                    continue
                if kind == "delta":
                    text = data.get("text") or ""
                    full.append(text)
                    yield _ev({"type": "token", "token": text})
                elif kind == "refs":
                    refs = _translate_refs(data.get("refs"), stf)
                    if refs:
                        yield _ev({"type": "references", "references": refs})
                elif kind in ("no_hit", "mcp_warning"):
                    continue
                elif kind in ("step_start", "step_end"):
                    # run-ledger：步骤树直通（字段透传，None 字段不落 wire）
                    payload = {k: v for k, v in data.items() if v is not None}
                    payload["type"] = kind
                    yield _ev(payload)
                elif kind == "tool_call":
                    tool_seq += 1
                    tcid = f"{data.get('name')}_{tool_seq}"
                    tool_queues.setdefault(data.get("name"), deque()).append(tcid)
                    yield _ev({"type": "tool_call_started", "name": data.get("name"),
                               "args": data.get("args") or {}, "tool_call_id": tcid})
                elif kind == "tool_result":
                    q = tool_queues.get(data.get("name"))
                    tcid = q.popleft() if q else f"{data.get('name')}_{tool_seq}"
                    yield _ev({"type": "tool_call_completed", "name": data.get("name"),
                               "result": data.get("result"), "tool_call_id": tcid})
                elif kind == "approval_required":
                    calls = [c for c in (data.get("calls") or []) if isinstance(c, dict)]
                    names = "、".join(dict.fromkeys(
                        c.get("name") for c in calls if c.get("name")))
                    if approval_mode == "pause":
                        # P1 WS：前端 approvalGate 消费单工具字段（protocol.ts:286-334）；
                        # 多项时取首项展示、描述注明总数；id 服务端签发供 REST 决策回传
                        approval_id = uuid.uuid4().hex
                        first = calls[0] if calls else {}
                        if on_approval is not None:
                            on_approval(approval_id, data)
                        yield _ev({
                            "type": "run_paused", "pause_type": "approval_required",
                            "extra_data": {
                                "type": "approval_required", "id": approval_id,
                                "tool_name": first.get("name") or "tool",
                                "arguments": first.get("args") or {},
                                "description": (f"批准执行 {names or '未知'}"
                                                + (f"（共 {len(calls)} 项）" if len(calls) > 1 else "")
                                                + "？"),
                            },
                        })
                        return  # run 挂起等决策；续跑由 REST approvals 决策端点另起
                    hint = (f"⏸ 本轮调用了待审批工具（{names or '未知'}）。"
                            "当前通道暂不支持审批，该轮已暂停。")
                    full.append(hint)
                    yield _ev({"type": "token", "token": hint})
                    approval_hint = True
                elif kind == "error":
                    errored = True
                    yield _ev({"type": "run_error", "error": data.get("detail") or "unknown"})
                elif kind == "done":
                    done_seen = True
                    if data.get("pending_approval") and not approval_hint:
                        full.append(PENDING_HINT)
                        yield _ev({"type": "token", "token": PENDING_HINT})
                    yield _ev({"type": "run_completed", "run_id": run_id,
                               "content": "".join(full)})
                    return
    except asyncio.CancelledError:
        # P1 Task 4 真取消：向消费者发 run_cancelled 后保持取消语义（重新抛出，
        # aclosing 的内层关闭已在此前的 finally 语义中完成）
        yield _ev({"type": "run_cancelled", "run_id": run_id})
        raise
    except Exception as exc:
        if not done_seen:
            yield _ev({"type": "run_error", "error": f"gateway: {exc}"[:500]})
            return
    if not done_seen and not errored:
        # v1 恒以 done 末帧收尾；到这里说明流异常中断——尽力收口
        yield _ev({"type": "run_completed", "run_id": run_id, "content": "".join(full)})


def _persist_events_snapshot(run_id: str, session) -> None:
    """终态时把 registry 缓冲的非 token 事件写 run.events_json（评审 Important 2）。

    超 64KB 按**事件**丢最旧直到可解析——字符串硬截断会产生非法 JSON，
    详情时间线整条丢失而非保留可容纳前缀。失败不掩盖流结果。"""
    from app.services.run_registry import run_registry
    from app.services.run_ledger import set_events_json

    events = [e for e in run_registry.snapshot_for_run(run_id) if e.get("type") != "token"]
    try:
        while events and len(json.dumps(events, ensure_ascii=False)) > 65_536:
            events = events[1:]
        set_events_json(run_id, json.dumps(events, ensure_ascii=False), session=session)
    except Exception:
        pass


async def ledger_wrap(events, *, run_id: str, session_id: str | None,
                      session=None) -> AsyncIterator[dict]:
    """台账包装（run-ledger 设计 D6 + 账本裁定）：逐帧分配 seq → registry 缓冲 → 原样透传。

    状态迁移的唯一写者是 chat._gen（账本裁定）——本层只负责：
    - 终态（run_completed/run_error）→ events_json 持久化 + registry 出栈；
    - run_paused → **保持登记**（待审轮可被 WS run_attach 认领）；
    - 取消/断连（CancelledError/GeneratorExit）→ 尽力持久化 + 出栈 + 保持取消语义。
    """
    from app.services.run_registry import run_registry

    if not run_registry.is_alive(run_id):
        run_registry.register(run_id, session_id or "")
    try:
        # aclosing 嵌套（评审 Important 3）：不仅本 wrapper 要确定性关闭，其**内层
        # source 流（translate_events）**也必须随本 wrapper 的任何退出路径关闭——
        # 否则内层生成器靠 GC finalize，asyncio.run 收尾时报 ignored GeneratorExit
        async with contextlib.aclosing(events) as source:
            async for ev in source:
                seq = run_registry.append(run_id, ev)
                # live 帧注入 per-run seq（transports.ts「Run events carry a per-run seq」）；
                # 连续 token 合并 → 同 seq 重复出现，属预期（前端按 run_id 分组、seq 仅用于快照续接）
                yield {**ev, "seq": seq}
                if ev.get("type") in ("run_completed", "run_error"):
                    _persist_events_snapshot(run_id, session)
                    run_registry.pop(run_id)
    except (asyncio.CancelledError, GeneratorExit):
        try:
            _persist_events_snapshot(run_id, session)
        except Exception:
            pass
        run_registry.pop(run_id)
        raise


async def run_stream(payload: RunIn, session, user=None) -> AsyncIterator[dict]:
    """P0 SSE 端点薄壳：run_started + translate_events 逐帧包 data:（行为不变）。

    终审 #1（登录适配 plan）：user 由 /run 端点以 contract_user 解析贯穿——
    JWT 用户按本人身份执行（resolve_for_session 归属校验/新建归属、附件过滤、
    chat 身份），api_token/anon 回退维持既有 admin 语义。"""
    run_id = uuid.uuid4().hex
    from app.aiui.attachments import apply as attachments_apply, backfill
    from app.services.run_registry import run_registry

    # run-ledger：先注册认领元数据（question 供 run_attach 快照；ledger_wrap 的
    # fallback register 不带元数据）
    run_registry.register(run_id, payload.session_id or "", question=payload.message)

    try:
        conv = resolve_for_session(session, payload.session_id,
                                   payload.message.strip()[:60] or "新对话", user=user)
    except PermissionError as exc:  # 归属校验（WS 通道 P1 C3 同源；JWT 用户可达本通道后真实触发）
        yield _frame({"type": "run_error", "error": str(exc)})
        return
    mode = _static_mode(payload.agent)
    agent_def, mode, bound_name = resolve_agent(session, user, conv, payload.agent)
    query, att_meta = attachments_apply(session, payload.attachment_ids,
                                        payload.message, user=user)
    body = ChatIn(conversation_id=conv.id, query=query, mode=mode, with_steps=True)
    # run_started 回显：active def 回显绑定名；静态/未知回显请求原名（现状契约）
    yield _frame({"type": "run_started", "run_id": run_id,
                  "agent_name": bound_name if agent_def is not None else payload.agent})

    try:
        resp = _chat_response(body=body, **_deps(session, user=user),
                              run_id=run_id, session_id=payload.session_id,
                              agent_name=payload.agent, tool_mode=payload.tool_mode)
    except Exception as exc:  # 依赖物化失败（如 LLM 未配置 503）→ run_error，无 run_completed
        yield _frame({"type": "run_error", "error": str(exc)[:500]})
        return

    if att_meta:
        backfill(session, conv.id, att_meta)  # chat() 已落 user 行 → 回填附件元数据
    async for ev in ledger_wrap(translate_events(resp, run_id, approval_mode="hint"),
                                run_id=run_id, session_id=payload.session_id,
                                session=session):
        yield _frame(ev)
