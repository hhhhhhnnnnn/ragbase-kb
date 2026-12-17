"""run-ledger Task 6 测试：/api/runs* REST 形状（逐字段对齐 sdk/layoutTypes.ts）、scope、KPI、agents。

- 时间列 naive UTC；REST 出口 epoch 毫秒（_ms 惯例）
- scope：非 admin 只见 user_id==principal.id；跨用户 detail 404 不暴露存在性
- KPI：successRate = completed/(completed+failed)（cancelled 排除）；p50/p95 对 completed+failed 时长
"""
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import Run, User
from app.main import create_app
from app.security import hash_password
from app.services.run_registry import run_registry

NOW = datetime.now(timezone.utc).replace(tzinfo=None)


def _mk(session, name, admin=False):
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=admin)
    session.add(u)
    session.commit()
    return u


def _login(client, name):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": f"pw-{name}"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _mk_run(session, rid, *, user_id=0, agent="通用智能体", mode="agent", status="running",
            tokens=(0, 0), created=None, ended=None, events=None, model="m1"):
    row = Run(id=rid, conversation_id=1, session_id=None, user_id=user_id,
              agent_name=agent, mode=mode, status=status,
              tokens_in=tokens[0], tokens_out=tokens[1], model=model,
              create_time=created or NOW, end_time=ended)
    if events:
        row.events_json = json.dumps(events, ensure_ascii=False)
    session.add(row)
    session.commit()
    return row


@pytest.fixture()
def runs_client(session):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as c:
        yield c


def test_list_shape_matches_layout_types(runs_client, session):
    _mk(session, "root", admin=True)
    _mk_run(session, "r" * 32, status="completed", tokens=(11, 7),
            created=NOW - timedelta(minutes=5), ended=NOW - timedelta(minutes=4))
    _mk_run(session, "s" * 32, status="running", tokens=(3, 1))
    headers = _login(runs_client, "root")
    body = runs_client.get("/api/runs", headers=headers).json()
    runs = body["runs"]
    assert len(runs) == 2
    s0 = runs[0]
    assert set(s0) >= {"id", "sessionId", "agent", "startedAt", "endedAt", "status",
                       "stepCount", "tokens"}
    assert s0["id"] == "s" * 32  # 新的在前
    assert isinstance(s0["startedAt"], int) and s0["startedAt"] > 1e12
    assert s0["status"] == "running"
    done = next(r for r in runs if r["status"] == "completed")
    assert done["tokens"] == 18 and done["endedAt"] is not None


def test_list_scoped_by_user(runs_client, session):
    a = _mk(session, "alice")
    _mk(session, "bob")
    _mk_run(session, "a" * 32, user_id=a.id, status="completed")
    h_bob = _login(runs_client, "bob")
    assert runs_client.get("/api/runs", headers=h_bob).json()["runs"] == []
    h_alice = _login(runs_client, "alice")
    runs = runs_client.get("/api/runs", headers=h_alice).json()["runs"]
    assert [r["id"] for r in runs] == ["a" * 32]


def test_detail_scoped_404(runs_client, session):
    a = _mk(session, "alice2")
    _mk(session, "bob2")
    events = [
        {"seq": 1, "type": "step_start", "step_id": "n1", "label": "生成回答",
         "kind": "reasoning", "start": 1000},
        {"seq": 2, "type": "step_end", "step_id": "n1", "end": 2000, "status": "done"},
    ]
    _mk_run(session, "d" * 32, user_id=a.id, status="completed", tokens=(11, 7),
            ended=NOW - timedelta(seconds=30), events=events)
    h_bob = _login(runs_client, "bob2")
    assert runs_client.get(f"/api/runs/{'d' * 32}", headers=h_bob).status_code == 404
    h_alice = _login(runs_client, "alice2")
    d = runs_client.get(f"/api/runs/{'d' * 32}", headers=h_alice).json()
    assert d["id"] == "d" * 32 and d["status"] == "completed"
    assert d["model"] == "m1" and d["tokensIn"] == 11 and d["tokensOut"] == 7
    assert d["steps"] == [{"id": "n1", "kind": "reasoning", "label": "生成回答",
                           "status": "done", "startedAt": 1000, "endedAt": 2000}]
    assert runs_client.get("/api/runs/ghost", headers=h_alice).status_code == 404


def test_kpis_math(runs_client, session):
    _mk(session, "root2", admin=True)
    base = NOW - timedelta(hours=1)
    _mk_run(session, "k1" * 16, status="completed", created=base, ended=base + timedelta(seconds=1))
    _mk_run(session, "k2" * 16, status="completed", created=base, ended=base + timedelta(seconds=3))
    _mk_run(session, "k3" * 16, status="failed", created=base, ended=base + timedelta(seconds=2))
    _mk_run(session, "k4" * 16, status="cancelled", created=base, ended=base + timedelta(seconds=9))
    headers = _login(runs_client, "root2")
    k = runs_client.get("/api/runs/kpis?window=24h", headers=headers).json()
    assert k["window"] == "24h" and k["runs"] == 4
    assert k["successRate"] == pytest.approx(2 / 3, abs=1e-4)  # cancelled 排除
    assert k["p50Ms"] == 2000 and k["p95Ms"] == 3000  # 最近邻秩：[1000,2000,3000]→p50=2000、p95=3000
    assert k["runsDelta"] == 4  # 前一同长窗口为空


def test_agents_grouping(runs_client, session):
    _mk(session, "root3", admin=True)
    live_id = "L" * 32
    _mk_run(session, live_id, status="running", tokens=(5, 5))
    _mk_run(session, "h" * 32, agent="知识库问答", status="completed", tokens=(9, 1),
            created=NOW - timedelta(minutes=2), ended=NOW - timedelta(minutes=1))
    run_registry.register(live_id, "s1")
    try:
        headers = _login(runs_client, "root3")
        agents = runs_client.get("/api/runs/agents", headers=headers).json()["agents"]
        by_name = {a["name"]: a for a in agents}
        assert by_name["通用智能体"]["state"] == "running"
        idle = by_name["知识库问答"]
        assert idle["state"] == "idle"
        assert idle["tokensToday"] == 10 and idle["lastRunAt"] > 1e12
    finally:
        run_registry.pop(live_id)


def test_agents_scoped_and_no_ghosts(runs_client, session):
    """普通用户看不到他人活 agent；registry 幽灵项（无行）不渲染（评审 Critical 1）。"""
    a = _mk(session, "alice3")
    _mk(session, "bob3")
    other_live = "X" * 32  # bob 的活 run
    _mk_run(session, other_live, user_id=0, agent="知识库问答", status="running")
    run_registry.register(other_live, "s-other")
    run_registry.register("G" * 32, "s-ghost")  # 幽灵：registry 有、DB 无行
    try:
        h_alice = _login(runs_client, "alice3")
        agents = runs_client.get("/api/runs/agents", headers=h_alice).json()["agents"]
        names = {x["name"] for x in agents}
        assert "知识库问答" not in names  # 他人活 agent 不暴露
        assert "通用智能体" not in names  # 幽灵项不冒充本人 agent
        assert agents == []  # alice 名下今日无 run、无本人活 run
        # bob（非 admin）同样看不到 user_id=0 的托管行
        h_bob = _login(runs_client, "bob3")
        assert runs_client.get("/api/runs/agents", headers=h_bob).json()["agents"] == []
    finally:
        run_registry.pop(other_live)
        run_registry.pop("G" * 32)


def test_manifest_mounts_run_ledger_record(runs_client, session):
    """run-inspector 的 hasRunLedger 需要 manifest.plugins 含 builtin.run-ledger（status ok）。"""
    _mk(session, "root4", admin=True)
    headers = _login(runs_client, "root4")
    plugins = runs_client.get("/api/shell/manifest", headers=headers).json()["plugins"]
    rec = next((p for p in plugins if p.get("name") == "builtin.run-ledger"), None)
    assert rec is not None and rec.get("status") == "ok"
