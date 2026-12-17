"""Run 台账服务（run-ledger 设计 2026-12-16）：run 行登记/状态迁移 + RunDetail 步骤配对。

状态词表 = 前端 RunStatus 五值（running/waiting/completed/failed/cancelled，
审批暂停 = waiting）。**终态行再 bump 一律 no-op**——resume 复用 waiting 行
重开（waiting 非终态可迁移），终态不可复活。

DB 写路径：`abump_run` 为 async（请求/流路径调用）——`asyncio.to_thread` +
短会话；`session_factory` 模块级（测试 monkeypatch 点，照
app/api/ingest_tasks.py 模式）。`build_steps` 为纯函数：registry 缓冲事件
（或终态 events_json 事件）→ RunDetail.steps 形状（layoutTypes.ts RunStep）。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import get_engine
from app.db.models import Run

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
_UNSET = object()  # error 哨兵：缺省 = 不改 error 列

DEFAULT_AGENT_NAME = "通用智能体"


def session_factory() -> Session:
    return Session(get_engine())


def ensure_run(run_id: str, conversation_id: int, session_id: str | None,
               user_id: int, agent_name: str | None, mode: str,
               session: Session | None = None, model: str | None = None) -> None:
    """登记 run（幂等）：同 id 已存在时不重建、不覆盖任何列（resume 复用行）。

    session 注入（调用方 DI 会话）→ 同步直写——与 chat._gen 既有的 mid-stream
    commit 行为一致，测试环境天然落 DI 会话库；缺省走 session_factory（后台/独立路径）。"""
    def _ensure(s: Session) -> None:
        if s.get(Run, run_id) is not None:
            return
        s.add(Run(id=run_id, conversation_id=conversation_id,
                  session_id=session_id, user_id=user_id,
                  agent_name=agent_name or DEFAULT_AGENT_NAME, mode=mode,
                  model=model))
        s.commit()

    if session is not None:
        _ensure(session)
        return
    with session_factory() as s:
        _ensure(s)


def bump_run(run_id: str, *, session: Session | None = None, status: str | None = None,
             error: Any = _UNSET, tokens_in: int = 0, tokens_out: int = 0,
             llm_calls: int = 0, tool_calls: int = 0, end: bool = False) -> None:
    """增量更新 run 行（计数累加；status/error 覆写；end=True 写 end_time）。

    终态行（completed/failed/cancelled）整体 no-op。session 注入 → 同步直写：
    cancellation 传播中 `await to_thread` 可能立即再抛 CancelledError 丢写，
    本函数是单行索引 UPDATE，同步阻塞 ~ms 可接受（账本裁定）。"""
    own = session is None
    s = session if session is not None else session_factory()
    try:
        row = s.get(Run, run_id)
        if row is None or row.status in TERMINAL_STATUSES:
            return
        if status is not None:
            row.status = status
        if error is not _UNSET:
            row.error = error
        row.tokens_in += tokens_in
        row.tokens_out += tokens_out
        row.llm_calls += llm_calls
        row.tool_calls += tool_calls
        if end:
            # naive UTC（照 ui_routes._ms 惯例：DB 时间列均为 naive UTC）
            row.end_time = datetime.now(timezone.utc).replace(tzinfo=None)
        s.commit()
    finally:
        if own:
            s.close()


async def abump_run(run_id: str, *, session: Session | None = None,
                    status: str | None = None, error: Any = _UNSET,
                    tokens_in: int = 0, tokens_out: int = 0, llm_calls: int = 0,
                    tool_calls: int = 0, end: bool = False) -> None:
    """bump_run 的 async 门面：session 注入时同步执行，否则 to_thread。"""
    if session is not None:
        bump_run(run_id, session=session, status=status, error=error,
                 tokens_in=tokens_in, tokens_out=tokens_out, llm_calls=llm_calls,
                 tool_calls=tool_calls, end=end)
        return
    await asyncio.to_thread(bump_run, run_id, status=status, error=error,
                            tokens_in=tokens_in, tokens_out=tokens_out,
                            llm_calls=llm_calls, tool_calls=tool_calls, end=end)


def set_events_json(run_id: str, events_json: str, session: Session | None = None) -> None:
    """终态事件快照落库（供 RunDetail.steps 时间线）。

    **绕过终态 no-op 守卫**——调用时机是 wrapper 见到终态 wire 帧之后
    （此时 _gen 已把 status 置终态），只写 events_json 一列。"""
    own = session is None
    s = session if session is not None else session_factory()
    try:
        row = s.get(Run, run_id)
        if row is None:
            return
        row.events_json = events_json
        s.commit()
    finally:
        if own:
            s.close()


def build_steps(events: list[dict] | None) -> list[dict]:
    """wire 事件 → RunDetail.steps（layoutTypes.ts RunStep 形状，camelCase）。

    配对规则（设计 D8）：
    - step_start{step_id,label,kind,start} + step_end{step_id,end,status} → 闭合
    - tool_call_started{name,tool_call_id} + tool_call_completed → kind=tool
    - run_paused.extra_data → kind=approval、status=waiting
    - 未闭合 → status=running；只认首次出现顺序，未知事件忽略。
    """
    steps: dict[str, dict] = {}
    order: list[str] = []

    def _open(sid: str | None, kind: str, label: str, started_at: Any = None,
              tool_name: str | None = None) -> None:
        if not sid or sid in steps:
            return
        row: dict[str, Any] = {"id": sid, "kind": kind, "label": label, "status": "running"}
        if started_at is not None:
            row["startedAt"] = started_at
        if tool_name:
            row["toolName"] = tool_name
        steps[sid] = row
        order.append(sid)

    for ev in events or []:
        t = ev.get("type")
        if t == "step_start":
            _open(ev.get("step_id"), ev.get("kind") or "text",
                  ev.get("label") or ev.get("name") or "", ev.get("start"))
        elif t == "step_end":
            st = steps.get(ev.get("step_id"))
            if st is not None:
                st["status"] = ev.get("status") or "done"
                if ev.get("end") is not None:
                    st["endedAt"] = ev.get("end")
        elif t == "tool_call_started":
            _open(ev.get("tool_call_id"), "tool", ev.get("name") or "",
                  tool_name=ev.get("name"))
        elif t == "tool_call_completed":
            st = steps.get(ev.get("tool_call_id"))
            if st is not None:
                st["status"] = "done"
        elif t == "run_paused":
            extra = ev.get("extra_data") or {}
            sid = extra.get("id") or "approval"
            _open(sid, "approval", extra.get("description") or "等待审批")
            steps[sid]["status"] = "waiting"
    return [steps[k] for k in order]
