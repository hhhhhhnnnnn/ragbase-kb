"""进程内 run 事件缓冲（run-ledger 设计 D4）：WS 重连回放 + agents 实时状态。

单进程假设（照 ingest_tasks）：不做跨进程/重启恢复——进程重启后前端凭
`run_status: active:false` 当场收尾该 turn（transports.ts:805 语义）。

token 帧合并：连续 `{"type":"token"}` 拼接为一条等价事件（文本累加、seq 沿用），
防长回答把 400 帧缓冲打穿丢头部；其余事件逐条入缓冲、seq 每 run 单调递增。
"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field

_MAX_EVENTS = 400


@dataclass
class _Run:
    session_id: str
    question: str = ""
    client_turn_id: str | None = None
    events: deque = field(default_factory=lambda: deque(maxlen=_MAX_EVENTS))
    task: asyncio.Task | None = None


class RunRegistry:
    """run_id → {session_id, 认领元数据, 事件缓冲, 承载 task}。append 返回分配的 seq。"""

    def __init__(self, max_events: int = _MAX_EVENTS):
        self._max = max_events
        self._runs: dict[str, _Run] = {}

    def register(self, run_id: str, session_id: str, question: str = "",
                 client_turn_id: str | None = None) -> None:
        self._runs[run_id] = _Run(session_id=session_id, question=question,
                                  client_turn_id=client_turn_id,
                                  events=deque(maxlen=self._max))

    def append(self, run_id: str, ev: dict) -> int:
        run = self._runs.get(run_id)
        if run is None:
            return 0  # 未注册（测试直调/竞态）：安全 no-op
        events = run.events
        if ev.get("type") == "token" and events and events[-1].get("type") == "token":
            events[-1]["token"] = (events[-1].get("token") or "") + (ev.get("token") or "")
            # 合并事件的 seq 必须更新为最新值：前端 inSnapshot 按 seq>lastSeq 过滤，
            # 复用旧 seq 会让续流 token 被丢弃（评审 Critical 2）
            seq = (int(events[-1].get("seq") or 0) if events else 0) + 1
            events[-1]["seq"] = seq
            return seq
        seq = (int(events[-1].get("seq") or 0) if events else 0) + 1
        stored = dict(ev)
        stored["seq"] = seq
        events.append(stored)
        return seq

    def snapshot_for_run(self, run_id: str) -> list[dict]:
        """该 run 的事件列表（每条带 seq）；未知 run → 空。"""
        run = self._runs.get(run_id)
        return [dict(e) for e in run.events] if run else []

    def snapshot_for_session(self, session_id: str) -> list[dict]:
        """会话的活 run 快照（run_attach 应答体）：字段对齐前端 parseRunSnapshot
        （transports.ts:115 AttachedRun）——run_id/session_id/last_seq/question/
        client_turn_id/adoptable/events（每条带 seq）。attach 只在归属过滤后到达，
        到此的 run 均为本人/管理员会话 → adoptable=true（原标签页已gone，本页接管）。"""
        out: list[dict] = []
        for rid, run in self._runs.items():
            if run.session_id != session_id:
                continue
            last_seq = int(run.events[-1].get("seq") or 0) if run.events else 0
            out.append({
                "run_id": rid,
                "session_id": session_id,
                "seq": last_seq,
                "last_seq": last_seq,
                "question": run.question,
                "client_turn_id": run.client_turn_id,
                "adoptable": True,
                "events": [dict(e) for e in run.events],
            })
        return out

    def is_alive(self, run_id: str) -> bool:
        """run_status 应答语义：已注册且未 pop = 活。未知 id False（前端据此收尾）。"""
        return run_id in self._runs

    def live_run_ids(self) -> list[str]:
        """全部活 run id（agents 分组等全量视角用）。"""
        return list(self._runs.keys())

    def pop(self, run_id: str) -> None:
        self._runs.pop(run_id, None)

    def set_task(self, run_id: str, task: asyncio.Task) -> None:
        run = self._runs.get(run_id)
        if run is not None:
            run.task = task


run_registry = RunRegistry()
