"""Run 台账 REST（run-ledger 设计 D8）：列表 / 详情 / KPI / agents 四端点。

形状逐字段对齐前端 sdk/layoutTypes.ts（RunSummary/RunDetail/RunKpis/AgentStatus，
camelCase + epoch 毫秒）；前端 5s 轮询、404 → status 'off' 静默停（runsFeed.ts）。
scope：非 admin 只见 user_id==principal.id；跨用户 detail 404 不暴露存在性。
时间列 naive UTC（照 ui_routes._ms 惯例）；"today" 窗口按 UTC 零点切（账本裁定：
DB 列无时区，本地化日历窗留给后续）。"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import get_session
from app.db.models import Run
from app.security import Principal, get_current_user
from app.services import run_ledger
from app.services.run_registry import run_registry

runs_router = APIRouter(tags=["run-ledger"])

_WINDOWS = ("today", "24h", "7d")


def _ms(dt: datetime | None) -> int | None:
    """naive UTC（SQLite CURRENT_TIMESTAMP 惯例）→ UTC 纪元毫秒。"""
    if dt is None:
        return None
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


def _scoped(session: Session, user: Principal):
    q = select(Run)
    if not user.is_admin:
        q = q.where(Run.user_id == user.id)
    return q


def _events_of(row: Run) -> list[dict]:
    """活 run 取 registry 缓冲（含步骤树），终态取 events_json 快照。"""
    if row.status in ("running", "waiting"):
        live = run_registry.snapshot_for_run(row.id)
        if live:
            return live
    if row.events_json:
        try:
            return json.loads(row.events_json)
        except ValueError:
            return []
    return []


def _summary(row: Run) -> dict:
    return {
        "id": row.id,
        "sessionId": row.session_id or None,
        "agent": row.agent_name or None,
        "startedAt": _ms(row.create_time),
        "endedAt": _ms(row.end_time),
        "status": row.status,
        "stepCount": len(run_ledger.build_steps(_events_of(row))),
        "tokens": (row.tokens_in or 0) + (row.tokens_out or 0),
    }


@runs_router.get("/api/runs")
def list_runs(after: str | None = None, agent: str | None = None,
              limit: int = Query(default=20, ge=1, le=100),
              user: Principal = Depends(get_current_user),
              session: Session = Depends(get_session)) -> dict:
    """RunSummary 列表（新→旧）。after = run id 游标：只返回比它更新的 run
    （RunQuery.after「Only runs started after this run id」，增量轮询用）。"""
    q = _scoped(session, user).order_by(Run.create_time.desc(), Run.id.desc())
    if agent:
        q = q.where(Run.agent_name == agent)
    if after:
        anchor = session.get(Run, after)
        if anchor is not None:
            q = q.where((Run.create_time > anchor.create_time)
                        | ((Run.create_time == anchor.create_time) & (Run.id > anchor.id)))
    rows = session.scalars(q.limit(limit)).all()
    return {"runs": [_summary(r) for r in rows]}


@runs_router.get("/api/runs/kpis")
def run_kpis(window: str = "today",
             user: Principal = Depends(get_current_user),
             session: Session = Depends(get_session)) -> dict:
    if window not in _WINDOWS:
        raise HTTPException(status_code=422, detail=f"window 必须为 {'|'.join(_WINDOWS)}")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if window == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif window == "24h":
        start = now - timedelta(hours=24)
    else:
        start = now - timedelta(days=7)
    prev_start = start - (now - start)  # 前一同长窗口（runsDelta 对照）

    rows = session.scalars(_scoped(session, user).where(Run.create_time >= start)).all()
    prev_rows = session.scalars(
        _scoped(session, user).where(Run.create_time >= prev_start,
                                     Run.create_time < start)).all()

    completed = sum(1 for r in rows if r.status == "completed")
    failed = sum(1 for r in rows if r.status == "failed")
    settled = completed + failed
    durations = sorted(
        (r.end_time - r.create_time).total_seconds() * 1000
        for r in rows if r.status in ("completed", "failed") and r.end_time is not None)

    def _pct(p: float) -> int | None:
        if not durations:
            return None
        idx = max(0, min(len(durations) - 1, math.ceil(p * len(durations)) - 1))
        return int(durations[idx])

    out: dict = {"window": window, "runs": len(rows),
                 "runsDelta": len(rows) - len(prev_rows)}
    if settled:
        out["successRate"] = round(completed / settled, 4)
    if durations:
        out["p50Ms"] = _pct(0.5)
        out["p95Ms"] = _pct(0.95)
    return out


@runs_router.get("/api/runs/agents")
def run_agents(user: Principal = Depends(get_current_user),
               session: Session = Depends(get_session)) -> dict:
    """活 run（registry）按 agent 分组 running/waiting；今日仅历史 → idle。"""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    model = get_current_model()

    groups: dict[str, dict] = {}
    live_ids = run_registry.live_run_ids()
    live_rows: dict[str, Run] = {}
    if live_ids:
        # scope 过滤（评审 Critical 1）：普通用户不得经活 run 看到他人 agent/状态；
        # 查不到行的 registry 幽灵项（越权被滤/行已删）一律跳过，不冒充本人 agent
        live_rows = {r.id: r for r in
                     session.scalars(_scoped(session, user)
                                     .where(Run.id.in_(live_ids))).all()}
    for rid in live_ids:
        row = live_rows.get(rid)
        if row is None:
            continue
        name = row.agent_name or run_ledger.DEFAULT_AGENT_NAME
        g = groups.setdefault(name, {"name": name, "states": [], "started": []})
        g["states"].append("waiting" if (row is not None and row.status == "waiting")
                           else "running")
        if row is not None and row.create_time is not None:
            g["started"].append(row.create_time)

    today_rows = session.scalars(
        _scoped(session, user).where(Run.create_time >= today_start)).all()
    by_name_today: dict[str, list[Run]] = {}
    for r in today_rows:
        by_name_today.setdefault(r.agent_name or run_ledger.DEFAULT_AGENT_NAME, []).append(r)

    out: list[dict] = []
    for name, g in groups.items():
        started = min(g["started"]) if g["started"] else None
        out.append({
            "name": name,
            "state": "waiting" if "waiting" in g["states"] else "running",
            "elapsedMs": int((now - started).total_seconds() * 1000) if started else None,
            "model": model,
        })
    for name, rows in by_name_today.items():
        if name in groups:
            continue  # 活 run 已上报 running/waiting
        last = max(rows, key=lambda r: r.create_time or now)
        out.append({
            "name": name,
            "state": "idle",
            "lastRunAt": _ms(last.create_time),
            "tokensToday": sum((r.tokens_in or 0) + (r.tokens_out or 0) for r in rows),
            "model": model,
        })
    return {"agents": out}


def get_current_model() -> str | None:
    from app.core.config import get_settings

    return get_settings().llm_model or None


@runs_router.get("/api/runs/{run_id}")
def run_detail(run_id: str,
               user: Principal = Depends(get_current_user),
               session: Session = Depends(get_session)) -> dict:
    row = session.get(Run, run_id)
    if row is None or (not user.is_admin and row.user_id != user.id):
        raise HTTPException(status_code=404, detail="not found")  # 跨用户不暴露存在性
    out = _summary(row)
    out.update({
        "steps": run_ledger.build_steps(_events_of(row)),
        "model": row.model or None,
        "tokensIn": row.tokens_in or 0,
        "tokensOut": row.tokens_out or 0,
    })
    return out
