"""M10b-4 resume 端点：裁决续跑 + 跨请求单行合并 + 守门三件套 + 二次审批。

跨 loop 纪律：对生产 saver（AsyncSqliteSaver）的协程断言一律不在测试进程直读——
本文件的检查点证据走端点行为与落库行断言（安装/清理级断言见 test_checkpoint_persistence）。
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_embedder, get_llm, get_store_factory
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import Conversation, Message, User
from app.main import create_app
from app.security import Principal, get_current_user, hash_password
from tests.fakes import FakeChat, FakeEmbedder, make_store

MD = "# 指南\n\n" + "知识库正文内容。" * 20


def _admin():
    from app.security import Principal

    return Principal(id=0, username="api-token", is_admin=True)


@pytest.fixture()
def sse_client(session, settings):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = _admin
    app.dependency_overrides[get_llm] = lambda: FakeChat(tokens=["回答"])
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    app.dependency_overrides[get_store_factory] = lambda: make_store(settings)
    with TestClient(app) as c:
        yield c


def _seed_kb_with_file(session, settings, name="samples"):
    from app.services import ingest_service as ing
    from app.services import kb_service as kbs

    kb = kbs.create_kb(session, name=name, description="d", embed_model="e")
    f = ing.create_file_record(session, kb, "guide.md", MD.encode())
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(),
                    store=make_store(settings)(kb.id))
    return kb


def _user_and_conv(session, name="hal", kb=None):
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=True)
    session.add(u)
    session.commit()
    conv = Conversation(title="resume 测试", user_id=u.id, kb_id=kb.id if kb else None)
    session.add(conv)
    session.commit()
    return u, conv


def _login(client, name, pw):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": pw})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _collect(client, headers, payload):
    with client.stream("POST", "/api/v1/chat", headers=headers, json=payload) as resp:
        assert resp.status_code == 200
        return _parse_lines(resp)


def _collect_resume(client, headers, cid, decision):
    with client.stream("POST", "/api/v1/chat/resume", headers=headers,
                       json={"conversation_id": cid, "decision": decision}) as resp:
        assert resp.status_code == 200
        return _parse_lines(resp)


def _parse_lines(resp):
    events = []
    for line in resp.iter_lines():
        if line.startswith("event:"):
            events.append([line.split(":", 1)[1].strip(), None])
        elif line.startswith("data:") and events:
            events[-1][1] = json.loads(line.split(":", 1)[1].strip())
    return [(n, d) for n, d in events]


def _assistant_rows(session, cid):
    rows = session.query(Message).filter_by(conversation_id=cid).order_by(Message.id).all()
    return [r for r in rows if r.role == "assistant"]


# ── 核心场景：单行合并 ────────────────────────────────────────────


def test_resume_merges_full_turn_into_one_row(sse_client, session, settings, monkeypatch):
    """P2：agent_with_kb 退役——resume 机制验证改用通用 agent + web_search 审批流。"""
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    u, conv = _user_and_conv(session, "hal")
    llm = FakeChat(tokens=["最终", "回答"], tool_script=[
        {"name": "web_search", "arguments": {"query": "x"}}])
    sse_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(sse_client, "hal", "pw-hal")

    ev1 = _collect(sse_client, headers, {
        "conversation_id": conv.id, "query": "资料里怎么说？", "mode": "agent"})
    names1 = [n for n, _ in ev1]
    # P2：web_search 在 approval_tools → 第一轮直接审批暂停（无 tool_call 帧）
    assert names1 == ["approval_required", "done"]
    assert ev1[-1][1]["pending_approval"] is True
    assert _assistant_rows(session, conv.id) == []  # 待审轮不落 assistant 行

    ev2 = _collect_resume(sse_client, headers, conv.id, "approve")
    names2 = [n for n, _ in ev2]
    assert names2 == ["tool_call", "tool_result", "delta", "delta", "done"]

    rows = _assistant_rows(session, conv.id)
    assert len(rows) == 1  # 跨请求单行合并
    row = rows[0]
    assert row.content == "最终回答"                      # 两段 delta 之和（状态重建等价）
    assert [c["name"] for c in row.tool_calls_json] == ["web_search"]
    assert row.refs_json == []  # P2：agent 模式无 kb 检索工具 → refs 恒空
    assert ev2[-1][1]["message_id"] == row.id


def test_reject_path_model_sees_refusal(sse_client, session, settings, monkeypatch):
    """P2：拒绝路径（通用 agent + web_search 审批）——模型看见拒绝后直答。"""
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    u, conv = _user_and_conv(session, "hal2")
    llm = FakeChat(tokens=["好的，不用联网"], tool_script=[
        {"name": "web_search", "arguments": {"query": "x"}}])
    sse_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(sse_client, "hal2", "pw-hal2")
    _collect(sse_client, headers, {
        "conversation_id": conv.id, "query": "查一下", "mode": "agent"})

    ev2 = _collect_resume(sse_client, headers, conv.id, "reject")
    names2 = [n for n, _ in ev2]
    assert names2[-1] == "done"
    assert "tool_call" not in names2 and "tool_result" not in names2  # 拒绝的不执行
    captured = llm.captured[-1]
    assert any("用户拒绝" in str(m.get("content", "")) for m in captured)  # 模型看见拒绝
    row = _assistant_rows(session, conv.id)[0]
    assert row.content == "好的，不用联网"


# ── 守门三件套（开流前）─────────────────────────────────────────


def test_resume_guards(session, settings):
    # 真实鉴权客户端（不覆盖 get_current_user）——sse_client 的 admin 覆盖会让跨用户
    # 404 变成 admin 全通过（实测踩坑：mallory 拿到 409 而非 404）
    from app.api.deps import get_llm

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_llm] = lambda: FakeChat(tokens=["回答"])
    with TestClient(app) as client:
        u, conv = _user_and_conv(session, "gina")
        _user(session, "mallory", admin=False)
        headers = _login(client, "gina", "pw-gina")
        mallory = _login(client, "mallory", "pw-mallory")

        # 非法 decision → 422（pydantic Literal）
        r = client.post("/api/v1/chat/resume", headers=headers,
                        json={"conversation_id": conv.id, "decision": "maybe"})
        assert r.status_code == 422
        # 无 pending → 409（JSON 错误而非 SSE）
        r = client.post("/api/v1/chat/resume", headers=headers,
                        json={"conversation_id": conv.id, "decision": "approve"})
        assert r.status_code == 409
        # 跨用户 → 404（不暴露存在性）
        r = client.post("/api/v1/chat/resume", headers=mallory,
                        json={"conversation_id": conv.id, "decision": "approve"})
        assert r.status_code == 404


def _user(session, name, admin=True):
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=admin)
    session.add(u)
    session.commit()
    return u


# ── 放弃轮 / 二次审批 / 失败兜底 ─────────────────────────────────


def test_new_turn_discards_pending_approval(sse_client, session, settings, monkeypatch):
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    u, conv = _user_and_conv(session, "hank")
    llm = FakeChat(tokens=["新轮回答"], tool_script=[
        {"name": "web_search", "arguments": {"query": "x"}}])
    sse_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(sse_client, "hank", "pw-hank")
    _collect(sse_client, headers, {
        "conversation_id": conv.id, "query": "第一轮", "mode": "agent"})
    assert _assistant_rows(session, conv.id) == []  # 第一轮停在待审

    # 不 resume，直接发起新一轮 → RemoveMessage 重置自动作废 pending，正常完成
    llm2 = FakeChat(tokens=["第二轮", "回答"])
    sse_client.app.dependency_overrides[get_llm] = lambda: llm2
    ev2 = _collect(sse_client, headers, {
        "conversation_id": conv.id, "query": "第二轮", "mode": "agent"})
    assert ev2[-1][1].get("pending_approval") is not True
    assert ev2[-1][1]["message_id"] is not None
    rows = session.query(Message).filter_by(conversation_id=conv.id).order_by(Message.id).all()
    # 放弃轮：中断轮只留 user 行（无 assistant），新一轮完整落两行
    assert [r.role for r in rows] == ["user", "user", "assistant"]
    assert "approval_required" not in [n for n, _ in ev2]


def test_second_approval_round_in_same_turn(sse_client, session, settings, monkeypatch):
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    u, conv = _user_and_conv(session, "ivy")
    llm = FakeChat(tokens=["完成"], tool_script=[
        {"name": "web_search", "arguments": {"query": "a"}},
        {"name": "web_search", "arguments": {"query": "b"}}])
    sse_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(sse_client, "ivy", "pw-ivy")

    ev1 = _collect(sse_client, headers, {
        "conversation_id": conv.id, "query": "连查两次", "mode": "agent"})
    assert [n for n, _ in ev1] == ["approval_required", "done"]  # 第一轮即暂停

    ev2 = _collect_resume(sse_client, headers, conv.id, "approve")
    names2 = [n for n, _ in ev2]
    # 批准 → 执行 web_search#1 → 模型再次请求 → 第二次暂停（ws#2 待第二次 resume）
    assert names2 == ["tool_call", "tool_result", "approval_required", "done"]
    assert ev2[-1][1]["pending_approval"] is True

    ev3 = _collect_resume(sse_client, headers, conv.id, "approve")
    names3 = [n for n, _ in ev3]
    assert names3 == ["tool_call", "tool_result", "delta", "done"]  # 第二次批准 → 完成

    rows = _assistant_rows(session, conv.id)
    assert len(rows) == 1 and rows[0].content == "完成"
    assert [c["name"] for c in rows[0].tool_calls_json] == ["web_search", "web_search"]


def test_resume_uses_bound_agent_subsets(sse_client, session, settings, monkeypatch):
    """P4（p4-agents 计划 Task 5）：绑定会话 resume——MCP 连接子集与技能子集按
    conv.agent_id 驱动（Review Focus #5：resume 不重信请求）。"""
    import app.api.chat as chatmod
    from app.db.models import AgentDefinition, MCPConnection, Skill
    from app.mcp import client as mcp_client
    from tests.test_mcp_client import _FakeSession, _tool

    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])

    async def fake_open(st, ctx):
        return _FakeSession([_tool("echo")])

    monkeypatch.setattr(mcp_client, "_open_session", fake_open)

    u, conv = _user_and_conv(session, "kate")
    session.add_all([
        MCPConnection(id=1, server_name="one", transport="sse", url="http://1/sse"),
        MCPConnection(id=2, server_name="two", transport="sse", url="http://2/sse"),
    ])
    s1 = Skill(user_id=0, name="r-skill-a", content="x")
    s2 = Skill(user_id=0, name="r-skill-b", content="y")
    session.add_all([s1, s2])
    session.commit()
    d = AgentDefinition(user_id=0, name="审批家", mode="agent",
                        system_prompt="你是审批家。", skill_ids=[s1.id], mcp_ids=[2])
    session.add(d)
    session.commit()
    conv.agent_id = d.id
    session.commit()

    llm = FakeChat(tokens=["最终", "回答"], tool_script=[
        {"name": "web_search", "arguments": {"query": "x"}}])
    sse_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(sse_client, "kate", "pw-kate")
    ev1 = _collect(sse_client, headers, {
        "conversation_id": conv.id, "query": "查一下", "mode": "agent"})
    assert [n for n, _ in ev1] == ["approval_required", "done"]  # 第一轮即暂停

    captured: dict = {}
    real_open, real_attach = chatmod.open_bundle, chatmod._attach_skills

    def spy_open(db_session, runner, existing_names=None, transport_factories=None,
                 conn_ids=None):
        captured["conn_ids"] = conn_ids
        return real_open(db_session, runner, existing_names=existing_names,
                         transport_factories=transport_factories, conn_ids=conn_ids)

    def spy_attach(session_, user_, tools, messages=None, always_tool=False, skill_ids=None):
        captured["skill_ids"] = skill_ids
        return real_attach(session_, user_, tools, messages=messages,
                           always_tool=always_tool, skill_ids=skill_ids)

    monkeypatch.setattr(chatmod, "open_bundle", spy_open)
    monkeypatch.setattr(chatmod, "_attach_skills", spy_attach)
    ev2 = _collect_resume(sse_client, headers, conv.id, "approve")
    names2 = [n for n, _ in ev2]
    assert names2[:2] == ["tool_call", "tool_result"], names2
    assert captured["conn_ids"] == {2}, f"resume MCP 子集按 def：{captured['conn_ids']}"
    assert captured["skill_ids"] == [s1.id], f"resume 技能子集按 def：{captured['skill_ids']}"
    tools = llm.captured_tools[-1] or []
    assert "mcp_two_echo" in tools and "mcp_one_echo" not in tools, f"resume 工具面：{tools}"
    assert "load_skill" in tools, "resume 恒挂 load_skill（P3 语义不变）"


def test_resume_error_path_saves_partial(sse_client, session, settings, monkeypatch):
    monkeypatch.setattr(get_settings(), "approval_tools", ["web_search"])
    u, conv = _user_and_conv(session, "jack")
    llm = FakeChat(tokens=["最终"], tool_script=[
        {"name": "web_search", "arguments": {"query": "x"}}])
    sse_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(sse_client, "jack", "pw-jack")
    _collect(sse_client, headers, {
        "conversation_id": conv.id, "query": "查一下", "mode": "agent"})

    # resume 侧 LLM 中途失败（第 1 个 token 后抛 ChatError）
    llm2 = FakeChat(tokens=["部分", "回答"], error_after=1)
    sse_client.app.dependency_overrides[get_llm] = lambda: llm2
    ev = _collect_resume(sse_client, headers, conv.id, "approve")
    names = [n for n, _ in ev]
    assert names[-2] == "error" and names[-1] == "done"  # done 恒末帧
    rows = _assistant_rows(session, conv.id)
    assert len(rows) == 1 and rows[0].content == "部分"   # 部分回答落库且恰一行
