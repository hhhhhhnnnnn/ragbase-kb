"""AIUI WebSocket 通道（P1）：握手身份 + subscribe/ping/chat/abort + 会话扇出。

握手鉴权顺序（transports.ts 原生行为）：`?ticket=`（/api/auth/ws-ticket 签发，单次
60s，**携带签发者身份**——终审 C3）优先，`?token=`（api_token → admin）兜底；
api_token 为空 = 鉴权关闭（本地开发 → anon admin）。

会话归属（终审 C3/C4 口径）：admin 可订阅/续聊任意会话；普通用户仅限自己
（user_id == principal.id）的会话——subscribe 时剔除不归属的 sid，chat 时拒绝。
消息协议：subscribe/ping/ask_response(一律 ack)/chat/chat_abort；chat 事件统一经
Manager.send_to_session 扇出并注入 session_id（前端 transports.ts:633 丢弃无
session_id 事件——终审 C1）。
"""
from __future__ import annotations

import asyncio
import contextlib
import time
import uuid

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.core.config import get_settings
from app.db.base import get_session
from app.services.run_registry import run_registry

ws_router = APIRouter(tags=["aiui-ws"])

_TICKET_TTL = 60.0
_tickets: dict[str, dict] = {}  # ticket -> {exp, user_id, username, is_admin}
_pending: dict[str, dict] = {}  # approval_id -> pending 上下文（1h 过期）
_runs: dict[str, asyncio.Task] = {}  # run_id -> 承载 task（chat_abort 取消用）


def create_ticket(user) -> str:
    """签发单次票据（60s），携带签发者身份（终审 C3：握手后按其身份执行）。"""
    ticket = uuid.uuid4().hex
    now = time.time()
    _tickets[ticket] = {"exp": now + _TICKET_TTL, "user_id": user.id,
                        "username": user.username, "is_admin": user.is_admin}
    for k in [k for k, v in _tickets.items() if v["exp"] < now]:
        _tickets.pop(k, None)
    return ticket


def consume_ticket(ticket: str):
    """单次消费 → Principal | None（过期/不存在 → None）。"""
    from app.security import Principal

    info = _tickets.pop(ticket, None)
    if info is None or info["exp"] < time.time():
        return None
    return Principal(id=info["user_id"], username=info["username"],
                     is_admin=info["is_admin"])


class Conn:
    __slots__ = ("ws", "session_ids", "principal", "tasks", "loop")

    def __init__(self, ws, principal, session_ids: set[str] | None = None):
        self.ws = ws
        self.principal = principal
        self.session_ids: set[str] = set(session_ids or ())
        self.tasks: set[asyncio.Task] = set()
        # P4（T9 fanout 回归裁定）：连接所属的事件循环——chat_ws 协程运行的 portal
        # 循环。跨连接扇出必须调度到本循环上执行（anyio 流非线程安全：foreign-loop
        # 直发会竞态丢失唤醒，订阅者无限等待）。握手后由 chat_ws 填充。
        self.loop: asyncio.AbstractEventLoop | None = None


class Manager:
    """按会话订阅扇出。事件统一注入 session_id（终审 C1：前端按其路由）。"""

    def __init__(self) -> None:
        self._conns: list[Conn] = []

    def register(self, ws, principal, session_ids: set[str] | None = None,
                 loop: asyncio.AbstractEventLoop | None = None) -> Conn:
        # P4 终审 Minor 1：loop 与注册原子发布——先 register 后赋值会让其他循环
        # 观察到 loop=None 而走 foreign-loop 直发路径（同类挂死的小窗口竞态）
        conn = Conn(ws, principal, session_ids)
        conn.loop = loop
        self._conns.append(conn)
        return conn

    def unregister(self, conn: Conn) -> None:
        if conn in self._conns:
            self._conns.remove(conn)

    async def send_to_session(self, session_id: str, event: dict) -> bool:
        """向订阅了该会话的全部连接投递；事件注入 session_id；无人订阅返回 False。

        P4 跨循环投递（T9 fanout 回归裁定）：每个连接的 ASGI 任务跑在**自己的**
        portal 循环上（TestClient 每连接一线程；生产单循环时退化为直发）。anyio 的
        send/receive 流不是线程安全的——从发送者所在循环直接 await 另一连接的
        send_json 会竞态丢失唤醒（Event.set 跨线程 no-op/异常）→ 订阅者无限等待。
        因此：同循环直发；跨循环经 `call_soon_threadsafe` 调度到目标连接自己的循环
        上执行，异常在该循环内留痕并摘除死连接。"""
        event.setdefault("session_id", session_id)
        delivered = False
        from loguru import logger

        current = asyncio.get_running_loop()
        for conn in list(self._conns):
            if session_id not in conn.session_ids:
                continue
            try:
                conn_loop = getattr(conn, "loop", None)
                if conn_loop is current or conn_loop is None:
                    await conn.ws.send_json(event)
                else:
                    payload = dict(event)

                    def _deliver(c=conn, ev=payload):
                        c.loop.create_task(_deliver_on_loop(c, ev))

                    conn_loop.call_soon_threadsafe(_deliver)
                delivered = True
            except Exception as exc:
                logger.warning(f"[ws-fanout] send to session={session_id} conn failed: {exc!r}")
                self.unregister(conn)  # 死连接顺手摘除
        if not delivered:
            logger.warning(f"[ws-fanout] no subscriber for session={session_id} "
                           f"type={event.get('type')}")
        return delivered


async def _deliver_on_loop(conn, event: dict) -> None:
    """目标连接自己循环上的投递任务：异常留痕并摘除死连接（不再静默）。"""
    from loguru import logger

    try:
        await conn.ws.send_json(event)
    except Exception as exc:
        logger.warning(f"[ws-fanout] scheduled delivery failed (conn removed): {exc!r}")
        manager.unregister(conn)


manager = Manager()

_pending: dict[str, dict] = {}


def register_pending(approval_id: str, *, run_id: str, conversation_id: int,
                     session_id: str, client_turn_id: str | None = None,
                     user_id: int = 0) -> None:
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v.get("ts", 0) > 3600]:
        _pending.pop(k, None)
    _pending[approval_id] = {"run_id": run_id, "conversation_id": conversation_id,
                             "session_id": session_id, "client_turn_id": client_turn_id,
                             "user_id": user_id, "ts": now}


def pop_pending(approval_id: str) -> dict | None:
    """弹出 pending（终审 I2：过期项不可决策）。"""
    p = _pending.get(approval_id)
    if p is not None and time.time() - p.get("ts", 0) > 3600:
        _pending.pop(approval_id, None)
        return None
    return _pending.pop(approval_id, None)


runs: dict[str, asyncio.Task] = {}


async def send_stream_coalesced(session_id: str, events, send, *,
                                max_chars: int = 512, window_s: float = 0.05) -> int:
    """消费事件流并转发，连续 token 帧攒批发送（WinError 10055 防线）。

    根因（2026-12-14 实测）：LLM 长回答产生数千个逐 token 小帧，每帧一次
    WebSocket 写；客户端消费（渲染）慢于生产时 Windows 套接字发送队列耗尽，
    报 OSError 10055。攒批（默认 512 字符或 50ms 时间窗）把帧数降两个数量级。
    非 token 事件（refs/tool_call/approval/run_*）即时发送，顺序保持；
    合并帧携带当前 run_id / client_turn_id；session_id 仍由扇出层注入。
    返回实际 send 次数。
    """
    sent = 0
    buf: list[str] = []
    ident: dict = {}
    last = time.monotonic()

    async def _flush():
        nonlocal sent, last
        if not buf:
            return
        ev = {"type": "token", "token": "".join(buf), **ident}
        buf.clear()
        await send(ev)
        sent += 1
        last = time.monotonic()

    async for ev in events:
        if ev.get("type") == "token":
            ident = {k: ev[k] for k in ("run_id", "client_turn_id") if k in ev}
            if not buf and sent == 0:
                # 首响零延迟：第一个 token 直发（攒批只针对长流的高频小帧）
                await send({"type": "token", "token": ev.get("token") or "", **ident})
                sent += 1
                last = time.monotonic()
                continue
            buf.append(ev.get("token") or "")
            if sum(map(len, buf)) >= max_chars or time.monotonic() - last >= window_s:
                await _flush()
        else:
            await _flush()
            await send(ev)
            sent += 1
    await _flush()
    return sent


def _handshake_principal(token: str, ticket: str):
    """握手 → Principal | None（None=拒绝）。"""
    from app.security import Principal

    if ticket:
        p = consume_ticket(ticket)
        if p is not None:
            return p
    expected = get_settings().api_token
    if expected and token == expected:
        return Principal(id=0, username="api-token", is_admin=True)
    if not expected:
        return Principal(id=0, username="anon", is_admin=True)  # 鉴权关闭（本地开发）
    return None


def _owned_session(session, principal, sid: str) -> bool:
    """终审 C3：会话归属校验。admin True；digits/uuid 解析到 conv 后按 user_id；
    解析不到（将新建）True。"""
    if principal.is_admin:
        return True
    from app.db.models import AiuiSessionMap, Conversation

    if sid.isdigit():
        conv = session.get(Conversation, int(sid))
        return conv is None or conv.user_id == principal.id
    row = session.get(AiuiSessionMap, sid)
    if row is None:
        return True  # 未映射 uuid 将由本人新建
    conv = session.get(Conversation, row.conversation_id or 0)
    return conv is None or conv.user_id == principal.id


async def _ws_chat(conn: Conn, msg: dict, session, run_id: str) -> None:
    """WS chat 全流（身份随连接；附件按身份过滤；事件经 manager 扇出）。"""
    from app.aiui.attachments import apply as attachments_apply, backfill
    from app.aiui.gateway import (RunIn, _chat_response, _deps, ledger_wrap,
                                  resolve_agent, translate_events)
    from app.aiui.session_map import resolve_for_session
    from app.api.schemas import ChatIn

    client_turn_id = msg.get("client_turn_id")
    session_id = str(msg.get("session_id") or "")
    message = str(msg.get("content") or "")
    user = conn.principal
    try:
        payload = RunIn(message=message, session_id=session_id,
                        agent=msg.get("agent_name"),
                        attachment_ids=msg.get("attachment_ids"),
                        tool_mode=msg.get("tool_mode"))
    except Exception as exc:
        await conn.ws.send_json({"type": "run_error", "run_id": run_id,
                                 "error": f"参数错误: {exc}"[:300],
                                 **({"client_turn_id": client_turn_id} if client_turn_id else {})})
        return

    if not _owned_session(session, user, session_id):
        await manager.send_to_session(session_id, {
            "type": "run_error", "run_id": run_id, "session_id": session_id,
            "error": "无权访问该会话"})
        return

    runs[run_id] = asyncio.current_task()
    # run-ledger：登记认领元数据（question/client_turn_id 供 run_attach 快照；
    # ledger_wrap 的 fallback register 不带元数据——必须在这里先注册）
    run_registry.register(run_id, payload.session_id or "",
                          question=payload.message, client_turn_id=client_turn_id)
    try:
        conv = resolve_for_session(session, payload.session_id,
                                   payload.message.strip()[:60] or "新对话",
                                   user=user)
        # P4：绑定/解析先于首帧——run_started 回显绑定的名字（不漂移语义的可见面）
        agent_def, mode, bound_name = resolve_agent(session, user, conv, payload.agent)
        # 终审 I1：首帧同样经会话扇出（多订阅者可见）
        await manager.send_to_session(session_id, {
            "type": "run_started", "run_id": run_id,
            "agent_name": bound_name if agent_def is not None else payload.agent,
            **({"client_turn_id": client_turn_id} if client_turn_id else {})})
        # P2 全库融合：未绑库 rag 不再报错，交给 _chat_response 走 kb_service.list_kbs 全库检索
        query, att_meta = attachments_apply(session, payload.attachment_ids,
                                            payload.message, user=user)
        body = ChatIn(conversation_id=conv.id, query=query, mode=mode, with_steps=True)
        try:
            resp = _chat_response(body=body, **_deps(session, user=user),
                                  run_id=run_id, session_id=payload.session_id,
                                  agent_name=payload.agent, tool_mode=payload.tool_mode)
        except Exception as exc:
            await manager.send_to_session(session_id, {
                "type": "run_error", "run_id": run_id, "session_id": session_id,
                "error": str(exc)[:500],
                **({"client_turn_id": client_turn_id} if client_turn_id else {})})
            return
        if att_meta:
            backfill(session, conv.id, att_meta)

        def on_approval(aid, _data):
            register_pending(aid, run_id=run_id, conversation_id=conv.id,
                             session_id=payload.session_id,
                             client_turn_id=client_turn_id, user_id=user.id)

        # WinError 10055 防线：token 攒批发送（512 字符/50ms），非 token 事件即时
        async def _send(ev: dict) -> None:
            await manager.send_to_session(session_id, ev)

        # aclosing（评审 Important 3）：发送路径异常/取消时确定性关闭 wrapper——
        # registry 出栈与内层流清理不赌 GC
        async with contextlib.aclosing(ledger_wrap(translate_events(
                resp, run_id, approval_mode="pause",
                client_turn_id=client_turn_id,
                on_approval=on_approval),
                run_id=run_id,
                session_id=payload.session_id, session=session)) as events:
            await send_stream_coalesced(session_id, events, _send)
    except PermissionError as exc:
        await manager.send_to_session(session_id, {
            "type": "run_error", "run_id": run_id, "session_id": session_id,
            "error": str(exc)})
        return
    except Exception as exc:  # 运行时错误：run_error 尽力收口，不再外泄
        # P4：吞异常前必须留痕——错误回送自身失败时若无日志，下游订阅者只会
        # 看到无限等待（T9 fanout 回归实测：run_error 发送失败 → ws 挂死无任何线索）
        from loguru import logger as _lg

        _lg.warning(f"[ws-chat] run_id={run_id} session={session_id} failed: {exc!r}")
        try:
            await manager.send_to_session(session_id, {
                "type": "run_error", "run_id": run_id, "session_id": session_id,
                "error": f"gateway: {exc}"[:500]})
        except Exception as _send_exc:
            _lg.warning(f"[ws-chat] run_id={run_id} error-frame send also failed: {_send_exc!r}")
    finally:
        runs.pop(run_id, None)


def _handshake_principal_alias(token: str, ticket: str):  # 兼容旧名引用（测试/路由）
    return _handshake_principal(token, ticket)


@ws_router.websocket("/api/chat/ws")
async def chat_ws(websocket: WebSocket, token: str = "", ticket: str = "",
                  session=Depends(get_session)):
    principal = _handshake_principal(token, ticket)
    if principal is None:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    conn = manager.register(websocket, principal,
                            loop=asyncio.get_running_loop())
    try:
        while True:
            msg = await websocket.receive_json()
            if not isinstance(msg, dict):
                continue
            mtype = msg.get("type")
            if mtype == "ping":
                await websocket.send_json({"type": "pong"})
            elif mtype == "subscribe":
                wanted = {str(s) for s in (msg.get("session_ids") or [])}
                # 终审 C3：普通用户剔除不归属会话（事件收听面收敛）
                conn.session_ids |= {s for s in wanted
                                     if _owned_session(session, principal, s)}
                await websocket.send_json({"type": "subscribed"})
            elif mtype == "ask_response":
                # ragbase 无 ask（提问）语义；审批决策走 REST /api/approvals。
                await websocket.send_json({"type": "ask_response_ack"})
            elif mtype == "run_attach":
                # run-ledger（transports.ts:827）：刷新页面的标签页认领该会话的活 run——
                # 归属校验（终审 C3）不通过/无活运行 → 空 runs（不是错误帧）
                sid = str(msg.get("session_id") or "")
                snap = (run_registry.snapshot_for_session(sid)
                        if _owned_session(session, principal, sid) else [])
                await websocket.send_json({"type": "run_snapshot", "session_id": sid,
                                           "runs": snap})
            elif mtype == "run_status":
                # run-ledger（transports.ts:805）：流断后探测 run 是否仍活——未知/已死
                # run_id 立即回 active:false（前端 store 当场收尾 turn，不等 60s）
                rid = str(msg.get("run_id") or "")
                await websocket.send_json({"type": "run_status", "run_id": rid,
                                           "session_id": None,
                                           "active": run_registry.is_alive(rid)})
            elif mtype == "chat":
                rid = uuid.uuid4().hex
                task = asyncio.create_task(_ws_chat(conn, msg, session, rid))
                conn.tasks.add(task)
                task.add_done_callback(lambda t, c=conn: c.tasks.discard(t))
            elif mtype == "chat_abort":
                rid = str(msg.get("run_id") or "")
                task = runs.pop(rid, None)
                if task is None:
                    await websocket.send_json({"type": "chat_abort_result",
                                               "status": "not_found", "run_id": rid})
                else:
                    task.cancel()
                    await websocket.send_json({"type": "chat_abort_result",
                                               "status": "ok", "run_id": rid})
    except WebSocketDisconnect:
        pass
    finally:
        manager.unregister(conn)
        # 终审 C5：断连取消该连接仍在跑的 chat 任务（内层 aclosing 关闭 →
        # chat._gen finally 落库/bundle 清理），防 LoopRunner/子进程泄漏
        tasks = list(conn.tasks)
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
