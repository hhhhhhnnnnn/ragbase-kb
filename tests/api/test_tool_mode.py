"""工具权限三档模式（view/ask/allow）——plan 2026-12-17 逐任务追加。

模式真源 = conversation.tool_mode（默认 'ask' = 现状行为）；请求显式传入即持久化会话列。
"""
from pathlib import Path

import sqlalchemy as sa


def test_new_conversation_defaults_to_ask(session):
    from app.db.models import Conversation

    conv = Conversation(title="t")
    session.add(conv)
    session.commit()
    assert conv.tool_mode == "ask"


def _alembic_config():
    from alembic.config import Config

    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    return cfg


def _db_path():
    from app.db.base import _resolve_database_url

    url = _resolve_database_url()
    assert url.startswith("sqlite:///")
    return Path(url.removeprefix("sqlite:///"))


def _conv_columns(db: Path) -> dict[str, dict]:
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    insp = sa.inspect(engine)
    cols = {c["name"]: c for c in insp.get_columns("conversation")}
    engine.dispose()
    return cols


def _conv_ddl(db: Path) -> str:
    engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
    with engine.connect() as conn:
        ddl = conn.execute(
            sa.text("SELECT sql FROM sqlite_master WHERE name = 'conversation'")
        ).scalar()
    engine.dispose()
    return ddl or ""


def test_migration_up_adds_tool_mode_with_server_default(tmp_path, monkeypatch):
    """迁移接在 run-ledger（e6f7a8b9c0d1）之后：up 出列带 server_default='ask'，down 列消失。"""
    from alembic import command

    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = _alembic_config()
    command.upgrade(cfg, "e6f7a8b9c0d1")  # run-ledger 后、本迁移前的基线
    assert "tool_mode" not in _conv_columns(_db_path())

    command.upgrade(cfg, "head")
    col = _conv_columns(_db_path())["tool_mode"]
    assert col["nullable"] is False
    # server_default 用 sqlite_master 的 DDL 校验（sqlite inspector 不稳定暴露 dflt_value）
    ddl = _conv_ddl(_db_path())
    assert "DEFAULT 'ask'" in ddl and "tool_mode" in ddl

    # P4：迁移链已延长（a1b2c3d4e5f6 接在本迁移后）——相对 "-1" 只回退最新层，
    # 必须用绝对目标 e6f7a8b9c0d1（本迁移前一版）才能卸下 tool_mode 列
    command.downgrade(cfg, "e6f7a8b9c0d1")
    assert "tool_mode" not in _conv_columns(_db_path())
    command.upgrade(cfg, "head")  # 再升回来，为后续用例留 head 态


# ── Task 4：chat() 生效逻辑 + 请求字段 + 持久化 ──────────────────────

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api.chat as chat_mod
from app.api.deps import get_embedder, get_llm, get_store_factory
from app.core.config import get_settings
from app.db.base import get_session
from app.main import create_app
from app.security import Principal, get_current_user
from tests.fakes import FakeChat, FakeEmbedder, make_store


def _admin():
    return Principal(id=0, username="api-token", is_admin=True)


@pytest.fixture()
def agent_client_factory(session, settings):
    """造一个覆盖了会话/身份/LLM/嵌入/向量库的 TestClient（进入 lifespan，退出时收尾）。"""
    made: list = []

    def _make(llm):
        app = create_app()
        app.dependency_overrides[get_session] = lambda: session
        app.dependency_overrides[get_current_user] = _admin
        app.dependency_overrides[get_llm] = lambda: llm
        app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
        app.dependency_overrides[get_store_factory] = lambda: make_store(settings)
        client = TestClient(app)
        client.__enter__()
        made.append(client)
        return client

    yield _make
    for c in made:
        c.__exit__(None, None, None)


def _conv(session, title="tool-mode"):
    from app.db.models import Conversation

    conv = Conversation(title=title, user_id=0)
    session.add(conv)
    session.commit()
    return conv


def _capture_build_graph(monkeypatch):
    """包一层记录 build_graph 实参再透传真实现（view/allow 装配断言用）。"""
    real = chat_mod.build_graph
    calls: list = []

    def rec(*args, **kwargs):
        calls.append({"args": args, "kw": kwargs})
        return real(*args, **kwargs)

    monkeypatch.setattr(chat_mod, "build_graph", rec)
    return calls


def _collect(client, payload):
    with client.stream("POST", "/api/v1/chat", json=payload) as resp:
        assert resp.status_code == 200
        events = []
        for line in resp.iter_lines():
            if line.startswith("event:"):
                events.append([line.split(":", 1)[1].strip(), None])
            elif line.startswith("data:") and events:
                events[-1][1] = json.loads(line.split(":", 1)[1].strip())
    return [(n, d) for n, d in events]


def test_view_mode_agent_has_no_tools(session, settings, monkeypatch, agent_client_factory):
    """view 档 agent 请求：build_graph 收到 tools=None（无工具直答图），且不走 MCP 合流。"""
    from app.db.models import Conversation

    calls = _capture_build_graph(monkeypatch)
    monkeypatch.setattr(chat_mod, "open_bundle",
                        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("view 档不得合流 MCP")))
    llm = FakeChat(tokens=["直接", "回答"])
    client = agent_client_factory(llm)
    conv = _conv(session)
    events = _collect(client, {"conversation_id": conv.id, "query": "查一下",
                               "mode": "agent", "tool_mode": "view"})
    assert events[-1][0] == "done"
    assert len(calls) == 1
    assert calls[0]["args"][1] is None  # tools=None → 单节点直答图
    row = session.get(Conversation, conv.id)
    assert row.tool_mode == "view"  # 显式传入即持久化


def test_allow_mode_passes_empty_approval_set(session, settings, monkeypatch, agent_client_factory):
    """allow 档：approval_tools=set() 传参——即便 settings 配了名单也不打断。"""
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    calls = _capture_build_graph(monkeypatch)
    llm = FakeChat(tokens=["已执行", "完成"],
                   tool_script=[{"name": "web_search", "arguments": {"query": "x"}}])
    client = agent_client_factory(llm)
    conv = _conv(session)
    events = _collect(client, {"conversation_id": conv.id, "query": "查一下",
                               "mode": "agent", "tool_mode": "allow"})
    names = [n for n, _ in events]
    assert "approval_required" not in names  # 名单内工具不打断
    assert names[-1] == "done"
    assert calls[-1]["kw"]["approval_tools"] == set()


def test_none_tool_mode_uses_conv_value(session, settings, monkeypatch, agent_client_factory):
    """请求不带 tool_mode → 沿用会话列值（allow 列 → set() 传参）。"""
    from app.db.models import Conversation

    calls = _capture_build_graph(monkeypatch)
    llm = FakeChat(tokens=["完成"])
    client = agent_client_factory(llm)
    conv = _conv(session)
    conv.tool_mode = "allow"
    session.commit()
    _collect(client, {"conversation_id": conv.id, "query": "查一下", "mode": "agent"})
    assert calls[-1]["kw"]["approval_tools"] == set()


def test_chatin_tool_mode_literal_422(session):
    """非法档位值 → 422（Literal 门）。"""
    from app.api.deps import get_llm

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = _admin
    app.dependency_overrides[get_llm] = lambda: FakeChat(tokens=["x"])
    conv = _conv(session)
    with TestClient(app) as client:
        r = client.post("/api/v1/chat", json={"conversation_id": conv.id,
                                              "query": "q", "tool_mode": "off"})
        assert r.status_code == 422


def test_view_mode_rag_unaffected(session, settings, agent_client_factory):
    """rag × view 正交：rag 分支零改动——no_hit/refs 帧照常，直答完成。"""
    llm = FakeChat(tokens=["知识库", "回答"])
    client = agent_client_factory(llm)
    conv = _conv(session)  # 不绑 KB → no_hit
    events = _collect(client, {"conversation_id": conv.id, "query": "问题",
                               "mode": "rag", "tool_mode": "view"})
    assert [n for n, _ in events] == ["no_hit", "delta", "delta", "done"]


def test_pending_approval_survives_mode_switch(session, settings, monkeypatch, agent_client_factory):
    """切 allow 前已冻结的审批轮：resume 决策通道照常（放行 → 执行 → 收尾）。"""
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    llm = FakeChat(tokens=["最终", "回答"],
                   tool_script=[{"name": "web_search", "arguments": {"query": "x"}}])
    client = agent_client_factory(llm)
    conv = _conv(session)
    ev1 = _collect(client, {"conversation_id": conv.id, "query": "查一下", "mode": "agent"})
    assert [n for n, _ in ev1] == ["approval_required", "done"]  # ask 档冻结待审

    from app.db.models import Conversation

    conv.tool_mode = "allow"  # 中途切档（直接改列模拟选择器）
    session.commit()
    with client.stream("POST", "/api/v1/chat/resume",
                       json={"conversation_id": conv.id, "decision": "approve"}) as resp:
        assert resp.status_code == 200
        events = []
        for line in resp.iter_lines():
            if line.startswith("event:"):
                events.append(line.split(":", 1)[1].strip())
    assert events == ["tool_call", "tool_result", "delta", "delta", "done"]


def test_no_tool_mode_is_baseline_identical(session, settings, agent_client_factory):
    """不带 tool_mode 的请求与显式 ask 档逐帧一致（additive 契约回归钉）。"""
    llm = FakeChat(tokens=["直接", "回答"])
    client = agent_client_factory(llm)
    conv_a = _conv(session, "baseline")     # 不带字段
    conv_b = _conv(session, "explicit")     # 显式 ask
    seq_a = [n for n, _ in _collect(client, {"conversation_id": conv_a.id,
                                             "query": "查一下", "mode": "agent"})]
    seq_b = [n for n, _ in _collect(client, {"conversation_id": conv_b.id,
                                             "query": "查一下", "mode": "agent",
                                             "tool_mode": "ask"})]
    assert seq_a == seq_b
    assert "approval_required" not in seq_a


# ── Task 5：gateway 通道（RunIn/WS/sessions）透传 ───────────────────

@pytest.fixture()
def s7(session):
    from app.aiui.ui_routes import aiui_router

    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = _admin
    client = TestClient(app)
    yield {"client": client, "session": session}
    client.close()


def _drain(gen):
    async def run():
        return [f async for f in gen]
    import asyncio
    return asyncio.run(run())


def test_runin_tool_mode_passthrough(session, s7, monkeypatch):
    """POST /run（gateway RunIn）携带 tool_mode → _chat_response 收到 kwarg。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g
    from app.aiui.gateway import RunIn

    calls = []

    def spy(**kw):
        calls.append(kw)
        return SimpleNamespace(body_iterator=_drain([]) and iter([]))

    async def empty():
        return
        yield

    def spy2(**kw):
        calls.append(kw)
        return SimpleNamespace(body_iterator=empty())

    monkeypatch.setattr(g, "_chat_response", spy2)
    monkeypatch.setattr(g, "_deps", lambda s, user=None: {"user": user})

    frames = _drain(g.run_stream(RunIn(message="查部署", session_id="tm-run-1",
                                       tool_mode="view"), s7["session"]))
    assert calls and calls[0]["tool_mode"] == "view"

    calls.clear()
    frames = _drain(g.run_stream(RunIn(message="查部署", session_id="tm-run-2"), s7["session"]))
    assert calls and calls[0]["tool_mode"] is None  # 旧客户端不带字段 → None


def test_sessions_list_exposes_tool_mode(s7):
    """GET /api/sessions 每行回显 tool_mode（前端刷新恢复显示的唯一来源）。"""
    from app.db.models import Conversation

    conv = Conversation(title="回读会话", user_id=0)
    s7["session"].add(conv)
    s7["session"].commit()
    rows = {r["title"]: r for r in s7["client"].get("/api/sessions").json()["sessions"]}
    assert rows["回读会话"]["tool_mode"] == "ask"
    conv.tool_mode = "view"
    s7["session"].commit()
    rows = {r["title"]: r for r in s7["client"].get("/api/sessions").json()["sessions"]}
    assert rows["回读会话"]["tool_mode"] == "view"


def test_patch_session_tool_mode(s7):
    """PATCH tool_mode 合法值写列；非法值 422。"""
    from app.db.models import Conversation

    conv = Conversation(title="改档会话", user_id=0)
    s7["session"].add(conv)
    s7["session"].commit()
    r = s7["client"].patch(f"/sessions/{conv.id}", json={"tool_mode": "view"})
    assert r.status_code == 200
    s7["session"].refresh(conv)
    assert conv.tool_mode == "view"
    r = s7["client"].patch(f"/sessions/{conv.id}", json={"tool_mode": "bogus"})
    assert r.status_code == 422
