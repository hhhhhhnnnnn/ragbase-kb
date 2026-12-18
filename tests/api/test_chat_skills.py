"""chat 接线的技能注入测试（P3 计划 Task 8，design §5.2 两段式）。

gateway run_stream 真跑 agent 图（FakeChat 捕获 bind_tools 与 messages）：
- agent 模式 + 启用技能 → tools 含 load_skill、system 首条含技能清单；
- 无技能 / 已停用 → 行为与基线一致；rag 模式永不注入（无工具执行面）；
- api_token 合成 admin（id=0）→ user_id=0 系统托管池。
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
from app.db.models import Skill


@pytest.fixture()
def sk(session, monkeypatch):
    """gateway 环境 + 可捕获的 FakeChat（经 _deps 注入）。"""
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
    yield {"client": client, "session": session, "chat": chat, "real_deps": real_deps}


def _agent_frames(env, message="按部署手册排查问题"):
    import asyncio

    async def drain():
        return [f async for f in g.run_stream(
            RunIn(message=message, session_id=uuid.uuid4().hex, agent="通用智能体"),
            env["session"])]

    return asyncio.run(drain())


def _last_capture(chat):
    assert chat.captured, "FakeChat 必须被调用"
    return chat.captured[-1], (chat.captured_tools[-1] if chat.captured_tools else None)


def _system_texts(messages):
    return [m.get("content", "") for m in messages if m.get("type") == "system" or m.get("role") == "system"]


def test_agent_mode_mounts_load_skill_and_list(sk):
    sk["session"].add(Skill(user_id=0, name="deploy-runbook", description="部署排障", content="## 排查顺序"))
    sk["session"].commit()
    _agent_frames(sk)
    messages, tools = _last_capture(sk["chat"])
    assert tools is not None and "load_skill" in tools, f"agent 应挂载 load_skill：{tools}"
    systems = "\n".join(_system_texts(messages))
    assert "deploy-runbook" in systems and "部署排障" in systems, "system 应含技能清单（名称+描述）"
    assert "load_skill" in systems, "system 应说明如何加载全文"


def test_agent_mode_no_skills_unchanged(sk):
    _agent_frames(sk)
    messages, tools = _last_capture(sk["chat"])
    assert tools is not None and "load_skill" not in tools, "无技能不得挂载工具"
    assert not any("技能清单" in s or "deploy-runbook" in s for s in _system_texts(messages))


def test_disabled_skill_not_mounted(sk):
    sk["session"].add(Skill(user_id=0, name="off-skill", description="已停用", content="x", enabled=False))
    sk["session"].commit()
    _agent_frames(sk)
    _, tools = _last_capture(sk["chat"])
    assert tools is None or "load_skill" not in tools, "停用技能不挂载"


def test_rag_mode_has_no_skills(sk):
    sk["session"].add(Skill(user_id=0, name="deploy-runbook", description="部署排障", content="x"))
    sk["session"].commit()
    import asyncio

    async def drain():
        return [f async for f in g.run_stream(
            RunIn(message="部署排障怎么查", session_id=uuid.uuid4().hex, agent="知识库问答"),
            sk["session"])]

    asyncio.run(drain())
    chat = sk["chat"]
    assert chat.captured_tools == [] or all(
        "load_skill" not in (t or []) for t in chat.captured_tools
    ), "rag 模式无工具执行面，不得挂载 load_skill"
    joined = "\n".join(s for m in chat.captured for s in _system_texts(m))
    assert "deploy-runbook：部署排障" not in joined, "rag 不得注入技能清单"


def test_api_token_agent_uses_system_pool(sk):
    """conftest 语义同源：DEV principal id=0 → user_id=0 系统托管池技能对 agent 可见。"""
    sk["session"].add(Skill(user_id=0, name="pool-skill", description="共享池技能", content="x"))
    sk["session"].commit()
    _agent_frames(sk)
    _, tools = _last_capture(sk["chat"])
    assert tools is not None and "load_skill" in tools, "id=0 principal 命中系统托管池"


def test_attach_skills_resume_always_tool_even_empty_pool(sk):
    """终审 I3：resume 侧恒挂 load_skill——checkpoint 可能仍带旧技能清单，
    启用集为空时模型调旧名必须遇到空池引导文本（自愈）而非"未知工具"。"""
    from app.api.chat import _attach_skills
    from app.aiui.session_map import DEV_PRINCIPAL

    tools: list = []
    out = _attach_skills(sk["session"], DEV_PRINCIPAL, tools, None, always_tool=True)
    assert out is None, "resume 不注入清单（checkpoint 原样）"
    assert any(getattr(t, "name", "") == "load_skill" for t in tools), "空池也挂 load_skill（引导自愈）"

    # 对照：新轮次（messages 非 None）无技能时全不动
    tools2: list = []
    out2 = _attach_skills(sk["session"], DEV_PRINCIPAL, tools2, [{"role": "user", "content": "hi"}])
    assert tools2 == [] and len(out2) == 1, "新轮次无技能：不挂工具不注清单"


def test_attach_skills_subset_param(sk):
    """P4：skill_ids 勾选子集——own+enabled ∩ 勾选，勾选顺序保持；空勾选 = 不挂不注。"""
    from app.api.chat import _attach_skills
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.aiui.session_map import DEV_PRINCIPAL

    sk["session"].add_all([
        Skill(user_id=0, name="a-skill", description="甲", content="x"),
        Skill(user_id=0, name="b-skill", description="乙", content="y"),
    ])
    sk["session"].commit()
    a = sk["session"].scalar(select(Skill).where(Skill.name == "a-skill"))
    b = sk["session"].scalar(select(Skill).where(Skill.name == "b-skill"))

    base = [SystemMessage(content="人设帧"), HumanMessage(content="hi")]
    tools: list = []
    out = _attach_skills(sk["session"], DEV_PRINCIPAL, tools, list(base), skill_ids=[b.id, a.id])
    assert any(getattr(t, "name", "") == "load_skill" for t in tools)
    # 顺序契约：清单紧跟首个 SystemMessage（人设在前）
    assert out[0].content == "人设帧" and "b-skill" in out[1].content and "a-skill" in out[1].content

    tools2: list = []
    out2 = _attach_skills(sk["session"], DEV_PRINCIPAL, tools2, list(base), skill_ids=[])
    assert tools2 == [] and out2 == base, "空勾选：不挂工具不注清单"

    tools3: list = []
    out3 = _attach_skills(sk["session"], DEV_PRINCIPAL, tools3, list(base),
                          skill_ids=[999999])  # 悬空勾选 → 交集空 → 一切不动
    assert tools3 == [] and out3 == base, "悬空勾选：不挂工具不注清单（引用自愈兜底在 miss 引导）"
