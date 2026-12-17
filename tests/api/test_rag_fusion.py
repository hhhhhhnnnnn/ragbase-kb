"""rag 全库融合检索集成测试（P2 计划 Task 4）——gateway run_stream 真跑 rag 图。

FakeEmbedder/FakeChat/真 store_factory：不绑库 → 两库命中且 refs 带 kb_name；
绑库 → 单库锁定；无库 → no_hit 不拒绝；旧 agent 名 → 归一 rag。
"""
import json
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.aiui.gateway as g
from app.aiui.gateway import RunIn
from app.aiui.ui_routes import aiui_router
from app.db.base import get_session
from app.db.models import KB, KBChunk, KBFile
from app.rag.vectorstore import FaissVectorStore


@pytest.fixture()
def fu(session, settings, tmp_path):
    """两库 + 各一 chunk（真向量）+ 真 deps 的 gateway 环境。"""
    from app.security import Principal, get_current_user
    from tests.fakes import FakeChat, FakeEmbedder
    from app.api.deps import get_store_factory

    def make_kb(name, content, filename):
        kb = KB(name=name, description="", embed_model="bge")
        session.add(kb)
        session.flush()
        f = KBFile(kb_id=kb.id, filename=filename, path=f"{kb.id}/{filename}", status="success", chunk_count=1)
        session.add(f)
        session.flush()
        c = KBChunk(kb_id=kb.id, file_id=f.id, chunk_index=0, content=content, meta_json={"title": filename})
        session.add(c)
        session.commit()
        store = FaissVectorStore(settings.vectorstores_dir / str(kb.id))
        store.add([(c.id, [float(len(content)), 1.0])])
        store.save()
        return kb

    kb_mysql = make_kb("mysql-deploy", "MySQL 主从复制与备份恢复的完整部署流程说明", "mysql.md")
    kb_redis = make_kb("redis-deploy", "Redis 哨兵模式部署要点与持久化策略", "redis.md")

    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="aiui", is_admin=True)
    client = TestClient(app)

    def real_deps(s, user=None):
        # 生产 _deps 语义：user=None → DEV_PRINCIPAL（admin 托管）
        from app.aiui.session_map import DEV_PRINCIPAL

        return {"user": user or DEV_PRINCIPAL, "session": s,
                "embedder": FakeEmbedder(),
                "store_factory": get_store_factory(),
                "llm": FakeChat()}

    yield {"client": client, "session": session, "real_deps": real_deps,
           "kb_mysql": kb_mysql, "kb_redis": kb_redis}
    client.close()


def _frames(env, agent="知识库问答", message="查一下部署相关内容"):
    import asyncio

    async def drain():
        return [f async for f in g.run_stream(
            RunIn(message=message, session_id=uuid.uuid4().hex, agent=agent),
            env["session"])]

    return asyncio.run(drain())


def _deps_patch(env, monkeypatch):
    user = None
    from app.security import Principal

    user = Principal(id=0, username="aiui", is_admin=True)
    monkeypatch.setattr(g, "_deps", lambda s, user=None: {**env["real_deps"](s, user)})
    return user


def _parse(frames):
    """run_stream 帧：data 为 JSON 字符串 → 解析为 dict 列表（带 event 名）。"""
    out = []
    for f in frames:
        data = f.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                data = None
        out.append({"event": f.get("event"), "data": data})
    return out


def DEV():
    from app.aiui.session_map import DEV_PRINCIPAL

    return DEV_PRINCIPAL


def _types(frames):
    return [d["data"].get("type") for d in _parse(frames)
            if isinstance(d["data"], dict)]


def test_rag_without_binding_searches_all_kbs(fu, monkeypatch):
    """Review Focus：未绑库 → 全库融合检索，refs 带两库 kb_name（绝不 run_error）。"""
    _deps_patch(fu, monkeypatch)
    parsed = _parse(_frames(fu))
    types = [d["data"].get("type") for d in parsed if isinstance(d["data"], dict)]
    errs = [d["data"].get("error") for d in parsed
            if isinstance(d["data"], dict) and d["data"].get("type") == "run_error"]
    assert "run_error" not in types, f"未绑库不得拒绝：{types[-3:]} error={errs}"
    assert "run_completed" in types
    refs_frames = [d["data"]["references"] for d in parsed
                   if isinstance(d["data"], dict) and d["data"].get("type") == "references"]
    assert refs_frames, "必须有 references 事件（gateway 帧词表）"
    kb_names = {r.get("kb_name") for r in refs_frames[-1]}
    assert {"mysql-deploy", "redis-deploy"} <= kb_names, f"跨库取材：{kb_names}"


def test_rag_with_binding_locks_single_kb(fu, monkeypatch):
    from app.services.conversation_service import create_conversation

    _deps_patch(fu, monkeypatch)
    conv = create_conversation(fu["session"], None, "锁定库会话", user_id=0)
    conv.kb_id = fu["kb_redis"].id
    fu["session"].commit()
    import asyncio

    async def drain():
        return [f async for f in g.run_stream(
            RunIn(message="查部署", session_id=str(conv.id), agent="知识库问答"),
            fu["session"])]

    parsed = _parse(asyncio.run(drain()))
    refs_frames = [d["data"]["references"] for d in parsed
                   if isinstance(d["data"], dict) and d["data"].get("type") == "references"]
    assert refs_frames, "绑定库会话应有 references 事件"
    kb_names = {r.get("kb_name") for r in refs_frames[-1]}
    assert kb_names == {"redis-deploy"}, f"锁定后只检索该库：{kb_names}"


def test_rag_no_kbs_no_hit(fu, monkeypatch):
    """Review Focus：零知识库用户 → no_hit 流完成，不 run_error。"""
    _deps_patch(fu, monkeypatch)
    # 清空两库 → 用户名下无库
    for kb in (fu["kb_mysql"], fu["kb_redis"]):
        fu["session"].delete(fu["session"].get(KB, kb.id))
    fu["session"].commit()
    frames = _frames(fu)
    types = _types(frames)
    assert "run_error" not in types, f"无库不得拒绝：{types[-3:]}"
    assert "run_completed" in types


def test_mode_agent_with_kb_maps_to_rag(fu, monkeypatch):
    """Review Focus：旧 agent 名「知识库+智能体」→ 归一 rag（200 行为）。"""
    calls = []
    from types import SimpleNamespace

    def spy(**kw):
        calls.append(kw["body"])
        return SimpleNamespace(body_iterator=_agen([{"event": "done", "data": json.dumps({"message_id": 1})}]))

    def _agen(frames):
        async def gen():
            for f in frames:
                yield f
        return gen()

    monkeypatch.setattr(g, "_chat_response", spy)
    monkeypatch.setattr(g, "_deps", lambda s, user=None: {"user": user})
    import asyncio

    frames = asyncio.run(_drain(g.run_stream(
        RunIn(message="旧模式请求", session_id=uuid.uuid4().hex, agent="知识库+智能体"),
        fu["session"], user=None)))
    assert calls and calls[0].mode == "rag", "旧 agent 名必须归一 rag"
    types = _types(frames)
    assert "run_completed" in types and "run_error" not in types


async def _drain(gen):
    return [f async for f in gen]
