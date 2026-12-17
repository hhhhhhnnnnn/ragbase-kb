"""Run 台账服务测试（run-ledger plan Task 1）：模型往返、ensure 幂等、abump 状态守卫、build_steps 配对。

abump_run / ensure_run 经 monkeypatch session_factory 指向测试引擎（照 ingest_tasks 模式），
不触碰真实 data/ragbase.db。
"""
import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import Run


@pytest.fixture()
def ledger_engine(settings):
    engine = create_engine(f"sqlite:///{settings.root}/ledger.db")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def ledger(settings, ledger_engine, monkeypatch):
    import app.services.run_ledger as rl

    monkeypatch.setattr(rl, "session_factory", lambda: Session(ledger_engine))
    return rl


RUN_ID = "a" * 32


def test_run_roundtrip(ledger, ledger_engine):
    ledger.ensure_run(RUN_ID, 1, "sess-1", 7, "知识库问答", "rag")
    with Session(ledger_engine) as s:
        row = s.get(Run, RUN_ID)
        assert row is not None
        assert row.conversation_id == 1
        assert row.session_id == "sess-1"
        assert row.user_id == 7
        assert row.agent_name == "知识库问答"
        assert row.mode == "rag"
        assert row.status == "running"
        assert row.tokens_in == 0 and row.tokens_out == 0
        assert row.llm_calls == 0 and row.tool_calls == 0
        assert row.model is None and row.events_json is None
        assert row.end_time is None


def test_ensure_run_idempotent(ledger, ledger_engine):
    ledger.ensure_run(RUN_ID, 1, None, 0, None, "agent")
    ledger.ensure_run(RUN_ID, 2, "other", 9, "另一个", "rag")  # 同 id 二次：不重建不改列
    with Session(ledger_engine) as s:
        rows = s.query(Run).all()
        assert len(rows) == 1
        assert rows[0].conversation_id == 1
        assert rows[0].agent_name == "通用智能体"  # None → 归一「通用智能体」
        assert rows[0].user_id == 0


def test_abump_accumulates_and_ends(ledger, ledger_engine):
    ledger.ensure_run(RUN_ID, 1, None, 0, "通用智能体", "agent")
    asyncio.run(ledger.abump_run(RUN_ID, tokens_in=10, tokens_out=3, llm_calls=1))
    asyncio.run(ledger.abump_run(RUN_ID, tokens_in=5, tokens_out=2, llm_calls=1,
                                 tool_calls=1, status="completed", end=True))
    with Session(ledger_engine) as s:
        row = s.get(Run, RUN_ID)
        assert row.tokens_in == 15 and row.tokens_out == 5
        assert row.llm_calls == 2 and row.tool_calls == 1
        assert row.status == "completed"
        assert row.end_time is not None


def test_abump_terminal_is_noop(ledger, ledger_engine):
    ledger.ensure_run(RUN_ID, 1, None, 0, "通用智能体", "agent")
    asyncio.run(ledger.abump_run(RUN_ID, status="completed", end=True))
    asyncio.run(ledger.abump_run(RUN_ID, status="failed", error="boom",
                                 tokens_in=99, end=True))
    with Session(ledger_engine) as s:
        row = s.get(Run, RUN_ID)
        assert row.status == "completed"
        assert row.error is None
        assert row.tokens_in == 0


def test_abump_error_sentinel_keeps_column(ledger, ledger_engine):
    """error 缺省 = 不改 error 列（终态迁移 failed 时才显式传）。"""
    ledger.ensure_run(RUN_ID, 1, None, 0, "通用智能体", "agent")
    asyncio.run(ledger.abump_run(RUN_ID, tokens_in=4))
    with Session(ledger_engine) as s:
        assert s.get(Run, RUN_ID).error is None


def test_build_steps_pairs_and_unclosed(ledger):
    events = [
        {"seq": 1, "type": "references", "references": [{"name": "x"}]},
        {"seq": 2, "type": "step_start", "step_id": "s1", "name": "retrieve",
         "label": "检索知识库", "kind": "tool", "start": 100},
        {"seq": 3, "type": "step_end", "step_id": "s1", "end": 150, "status": "done"},
        {"seq": 4, "type": "tool_call_started", "name": "web_search",
         "args": {"q": 1}, "tool_call_id": "tc1"},
        {"seq": 5, "type": "tool_call_completed", "name": "web_search",
         "result": "ok", "tool_call_id": "tc1"},
        {"seq": 6, "type": "step_start", "step_id": "s2", "name": "agent",
         "label": "生成回答", "kind": "reasoning", "start": 160},
        {"seq": 7, "type": "run_paused", "pause_type": "approval_required",
         "extra_data": {"type": "approval_required", "id": "ap1",
                        "tool_name": "web_search", "description": "批准执行 web_search？"}},
    ]
    steps = ledger.build_steps(events)
    assert [s["id"] for s in steps] == ["s1", "tc1", "s2", "ap1"]
    s1 = steps[0]
    assert s1["kind"] == "tool" and s1["label"] == "检索知识库"
    assert s1["startedAt"] == 100 and s1["endedAt"] == 150 and s1["status"] == "done"
    tc1 = steps[1]
    assert tc1["kind"] == "tool" and tc1["toolName"] == "web_search" and tc1["status"] == "done"
    assert steps[2]["status"] == "running"  # 未闭合
    ap1 = steps[3]
    assert ap1["kind"] == "approval" and ap1["status"] == "waiting"
