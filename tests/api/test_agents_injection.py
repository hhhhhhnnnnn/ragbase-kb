"""P4 chat 接线注入测试（p4-agents 计划 Task 4）：persona 拼接、技能子集、
顺序契约、悬空回落、台账 agent_name。

契约（design「chat 接线」节）：
- agent 模式顺序 = [system(persona+通用纪律[+摘要]), 技能清单, …]——清单紧跟首个
  SystemMessage（终审 deferred minor「system 共存顺序」本批钉死）；
- rag 模式顺序 = [RAG/NO_HIT system, persona 帧, (摘要帧), …]；
- persona 拼接不替换（通用工具纪律保留）；技能池 = def 勾选 ∩ own+enabled；
- chat() 以 conv.agent_id 重解析（不重信请求参数），悬空/停用 → 通用对话现状。
"""
import json
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.aiui.gateway as g
from app.aiui.gateway import RunIn
from app.aiui.ui_routes import aiui_router
from app.db.base import get_session
from app.db.models import AgentDefinition, Run, Skill


@pytest.fixture()
def inj(session, monkeypatch):
    """gateway 环境 + FakeChat（照 test_chat_skills.sk 模式；身份 admin id=0）。"""
    from app.security import Principal, get_current_user
    from tests.fakes import FakeChat

    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="aiui", is_admin=True)
    client = TestClient(app)

    chat = FakeChat()

    def real_deps(s, user=None):
        from app.aiui.session_map import DEV_PRINCIPAL

        from app.api.deps import get_store_factory
        from tests.fakes import FakeEmbedder

        return {"user": user or DEV_PRINCIPAL, "session": s, "llm": chat,
                "embedder": FakeEmbedder(), "store_factory": get_store_factory()}

    monkeypatch.setattr(g, "_deps", lambda s, user=None: real_deps(s, user))
    yield {"client": client, "session": session, "chat": chat}
    client.close()


def _run(env, agent, session_id=None, message="讲个故事"):
    import asyncio

    async def drain():
        return [f async for f in g.run_stream(
            RunIn(message=message, session_id=session_id or uuid.uuid4().hex, agent=agent),
            env["session"])]

    return asyncio.run(drain())


def _systems(messages):
    return [m.get("content", "") for m in messages
            if m.get("type") == "system" or m.get("role") == "system"]


def _last(env):
    assert env["chat"].captured, "FakeChat 必须被调用"
    return env["chat"].captured[-1]


def _setup_two_skills(session):
    s1 = Skill(user_id=0, name="sql-check", description="SQL 审查", content="清单")
    s2 = Skill(user_id=0, name="doc-style", description="文档规范", content="规范")
    session.add_all([s1, s2])
    session.commit()
    return s1, s2


def test_persona_concat_and_skill_subset_order(inj, session):
    s1, s2 = _setup_two_skills(session)
    session.add(AgentDefinition(user_id=0, name="叙述家", mode="agent",
                                description="叙事专家", system_prompt="你是叙事领域的专家。",
                                skill_ids=[s2.id]))
    session.commit()
    _run(inj, "叙述家")
    messages = _last(inj)
    systems = _systems(messages)
    assert len(systems) >= 2, f"应有两个 system 帧：{systems}"
    # 帧一：persona 拼接通用纪律（不替换）——persona 在前、工具纪律在后、同一帧
    assert systems[0].startswith("你是叙事领域的专家。"), systems[0]
    assert "可调用工具的中文助手" in systems[0], "通用工具纪律必须保留（拼接不替换）"
    # 帧二：技能清单紧跟首个 SystemMessage，且只含勾选子集
    assert "doc-style" in systems[1] and "文档规范" in systems[1]
    assert "sql-check" not in systems[1], "未勾选技能不得进清单"
    assert inj["chat"].captured_tools and "load_skill" in inj["chat"].captured_tools[-1], \
        f"load_skill 应挂载：{inj['chat'].captured_tools}"


def test_agent_def_empty_skills_no_tool(inj, session):
    session.add(AgentDefinition(user_id=0, name="纯人设", mode="agent", system_prompt="你是诗人。"))
    session.commit()
    _run(inj, "纯人设")
    messages = _last(inj)
    systems = _systems(messages)
    assert systems and systems[0].startswith("你是诗人。")
    assert not any("技能清单" in s for s in systems), "空勾选不注清单"
    assert not inj["chat"].captured_tools or not any(
        t and "load_skill" in t for t in inj["chat"].captured_tools), "空勾选不挂工具"


def test_rag_persona_frame_order(inj, session):
    session.add(AgentDefinition(user_id=0, name="库答", mode="rag", system_prompt="你是资料解读员。"))
    session.commit()
    _run(inj, "库答", message="库里有什么")
    messages = _last(inj)
    systems = _systems(messages)
    # 无库 → NO_HIT system 最前；persona 帧紧随其后（检索节点前置 RAG system）
    assert "未命中" in systems[0] or "知识库" in systems[0], systems[0]
    assert any("你是资料解读员。" == s.strip() for s in systems[1:2]), f"persona 帧应紧跟：{systems}"
    assert not any("load_skill" in (t or []) for t in inj["chat"].captured_tools), "rag 无工具面"


def test_dangling_agent_falls_back_generic(inj, session):
    from app.services.conversation_service import create_conversation

    _setup_two_skills(inj["session"])
    conv = create_conversation(inj["session"], None, "旧会话", user_id=0)
    conv.agent_id = 99999  # 悬空绑定
    inj["session"].commit()
    _run(inj, None, session_id=str(conv.id))
    messages = _last(inj)
    systems = _systems(messages)
    assert not any("叙事" in s for s in systems), "悬空不得泄露 persona"
    joined = "\n".join(systems)
    assert "sql-check" in joined and "doc-style" in joined, "悬空回落 = 通用对话现状（全量技能）"


def test_shared_agent_skills_distribute_to_other_users(inj, session, monkeypatch):
    """P4 终审 Important 1：共享 agent 的技能按「引用即授权」分发给任意调用者——
    admin(id=1 视角) 创建的共享 agent 勾选其自有技能，普通用户(id=2)对话同样加载。
    运行时解析不按调用者归属重查（spec「引用分发语义」）。"""
    from app.api.chat import _attach_skills
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.aiui.session_map import DEV_PRINCIPAL
    from app.security import Principal

    s = Skill(user_id=1, name="admin-owned", description="管理员技能", content="正文")
    session.add(s)
    session.commit()
    # 创建者 = 池 agent（user_id=0，admin 落池惯例）；技能归属创建者(id=1)
    session.add(AgentDefinition(user_id=0, name="分发家", mode="agent", skill_ids=[s.id]))
    session.commit()

    base = [SystemMessage(content="人设帧"), HumanMessage(content="hi")]
    tools: list = []
    # 调用者 id=2（普通用户）：id.in_ + enabled 解析，不按调用者归属重查
    out = _attach_skills(session, Principal(id=2, username="u2", is_admin=False),
                         tools, list(base), skill_ids=[s.id])
    assert any(getattr(t, "name", "") == "load_skill" for t in tools), \
        "共享 agent 的技能必须对普通用户生效（引用即授权）"
    assert "admin-owned" in out[1].content


def test_run_ledger_agent_name_is_bound_def(inj, session):
    session.add(AgentDefinition(user_id=0, name="台账家", mode="agent", system_prompt="x"))
    session.commit()
    _run(inj, "台账家")
    rows = list(session.scalars(select(Run)).all())
    assert rows and rows[-1].agent_name == "台账家", f"台账应记绑定名：{[r.agent_name for r in rows]}"


# ── P4 Task 5：MCP 连接子集（chat 新轮接线）────────────────────────────────

def _fake_mcp_open(monkeypatch):
    from app.mcp import client as mcp_client

    async def fake_open(st, ctx):
        from tests.test_mcp_client import _FakeSession, _tool

        return _FakeSession([_tool("echo")])

    monkeypatch.setattr(mcp_client, "_open_session", fake_open)


def _seed_conns(session):
    from app.db.models import MCPConnection

    session.add_all([
        MCPConnection(id=1, server_name="one", transport="sse", url="http://1/sse"),
        MCPConnection(id=2, server_name="two", transport="sse", url="http://2/sse"),
    ])
    session.commit()


def test_agent_mcp_subset_wiring(inj, session, monkeypatch):
    _fake_mcp_open(monkeypatch)
    _seed_conns(session)
    session.add(AgentDefinition(user_id=0, name="工具家", mode="agent", mcp_ids=[2]))
    session.commit()
    _run(inj, "工具家")
    tools = inj["chat"].captured_tools[-1]
    assert "mcp_two_echo" in tools and "mcp_one_echo" not in tools, f"连接子集生效：{tools}"


def test_agent_mcp_none_means_all_empty_means_zero(inj, session, monkeypatch):
    _fake_mcp_open(monkeypatch)
    _seed_conns(session)
    session.add(AgentDefinition(user_id=0, name="全量家", mode="agent", mcp_ids=None))
    session.add(AgentDefinition(user_id=0, name="零挂家", mode="agent", mcp_ids=[]))
    session.commit()
    _run(inj, "全量家", message="一")
    tools_all = inj["chat"].captured_tools[-1]
    assert {"mcp_one_echo", "mcp_two_echo"} <= set(tools_all), "mcp_ids=None = 全部连接（现状）"
    _run(inj, "零挂家", message="二")
    tools_zero = inj["chat"].captured_tools[-1]
    assert not any(t.startswith("mcp_") for t in tools_zero), "mcp_ids=[] = 明确不挂任何 MCP"
