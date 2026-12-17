"""AIUI 网关契约测试（docs/superpowers/plans/2026-12-10-praisonai-ui-gateway.md）。

Task 1 阶段：独立 app 仅挂 aiui_router（main.py 接线属 Task 2——账本 Ruling）；
Task 2 起追加 create_app 集成级断言（/chat 注入、鉴权双向）。
"""
import json
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.aiui import aiui_router
from app.core.config import get_settings


@pytest.fixture()
def aiui_client():
    app = FastAPI()
    app.include_router(aiui_router)
    with TestClient(app) as c:
        yield c


def test_manifest_shape_requires_auth(aiui_client):
    """登录适配终审后补：manifest 是外壳启动闸门，必须 401 才能把外壳踢到登录页。
    独立 app（无守卫、api_token 默认空）下无凭据 → get_current_user → 401（M9 语义）。"""
    r = aiui_client.get("/api/shell/manifest")
    assert r.status_code == 401


def test_manifest_shape(aiui_client, monkeypatch):
    """带有效身份读 manifest（形状断言不变；身份经 override 注入）。"""
    from app.db.base import get_session
    from app.security import Principal, get_current_user

    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="api-token", is_admin=True)
    with TestClient(app) as c:
        r = c.get("/api/shell/manifest")
    assert r.status_code == 200
    m = r.json()
    assert m["sdk"] == 1
    assert m["style"] == "app"
    assert m["pages"][0]["id"] == "chat"
    assert m["pages"][0]["title"] == "对话"
    # 布局声明：缺它 shell 落 classic 帧，inLayoutOnly 页面回落 LegacyViewHost
    # （frontend-kb-users-pages Task 12 实测教训：knowledge 页变 BlockPage 兜底）
    assert m["layouts"]["default"] == "workbench"
    assert {"workbench", "chat", "chat-canvas"} <= {l["id"] for l in m["layouts"]["available"]}
    assert m["legacy"]["viewsBase"] == "/plugins/views/"


def test_manifest_gate_integration(app_client):
    """Review Focus（登录适配）：api_token 模式不回归 + 空 token/无凭据 → 401 踢登录页。"""
    r = app_client.get("/api/shell/manifest")
    assert r.status_code == 401
    r = app_client.get("/api/shell/manifest", headers={"Authorization": "Bearer test-main-token"})
    assert r.status_code == 200
    assert r.json()["pages"][0]["id"] == "chat"


def test_pages_registry_matches_manifest(aiui_client):
    """registry 与 manifest 同源（Task 6 起 /api/pages 需凭据，override admin 身份）。"""
    from app.security import Principal, get_current_user

    aiui_client.app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="api-token", is_admin=True)
    r = aiui_client.get("/api/pages")
    assert r.status_code == 200
    pages = r.json()
    assert isinstance(pages, list)
    assert pages and pages[0]["id"] == "chat"


# ── manifest 两页 + adminOnly 服务端过滤（frontend-kb-users-pages Task 6）──
def _client_with(user):
    from app.security import Principal, get_current_user

    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def test_manifest_admin_sees_knowledge_and_users():
    from app.security import Principal

    c = _client_with(Principal(id=0, username="admin", is_admin=True))
    pages = {p["id"] for p in c.get("/api/shell/manifest").json()["pages"]}
    assert {"chat", "knowledge", "users", "mcp", "skills"} <= pages


def test_manifest_non_admin_has_no_users_page():
    """adminOnly 服务端过滤：非 admin 的 manifest 里根本没有该页（前端零改动即隐藏），
    且 adminOnly 字段本身不下发；/api/pages 同规则。MCP/技能页非 adminOnly（普通用户可用）。"""
    from app.security import Principal

    c = _client_with(Principal(id=1, username="bob", is_admin=False))
    m = c.get("/api/shell/manifest")
    assert m.status_code == 200
    pages = {p["id"]: p for p in m.json()["pages"]}
    assert "users" not in pages and {"knowledge", "mcp", "skills"} <= set(pages)
    assert all("adminOnly" not in p for p in pages.values())
    pr = c.get("/api/pages")
    assert pr.status_code == 200
    assert "users" not in {p["id"] for p in pr.json()}


def test_pages_registry_requires_auth(aiui_client):
    # adminOnly 过滤的前提：/api/pages 也过身份闸门（原为公开）
    assert aiui_client.get("/api/pages").status_code == 401


# ── config 只读面（10055 批次：composer 模型名链路的 404 消缺）──
def test_config_runtime_and_defaults(aiui_client, monkeypatch):
    from app.security import Principal, get_current_user

    aiui_client.app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="api-token", is_admin=True)
    s = get_settings()
    monkeypatch.setattr(s, "llm_model", "glm-5.3", raising=False)
    r = aiui_client.get("/api/config/runtime")
    assert r.status_code == 200
    assert r.json()["config"]["model"]["name"] == "glm-5.3"
    r = aiui_client.get("/api/config/defaults")
    assert r.status_code == 200
    assert r.json()["defaults"]["model"]["name"] == "glm-5.3"


def test_status_and_health(aiui_client):
    assert aiui_client.get("/api/status").status_code == 200
    assert aiui_client.get("/api/health").status_code == 200


def test_agents_two_modes(aiui_client):
    """P2 模式退役：两模式（知识库问答融合检索 / 通用智能体），mode 供 /run 用。"""
    r = aiui_client.get("/agents")
    assert r.status_code == 200
    agents = r.json()
    assert isinstance(agents, list) and len(agents) == 2
    assert [a["mode"] for a in agents] == ["rag", "agent"]
    assert all(a.get("name") and a.get("description") for a in agents)


def test_agent_definitions_matches(aiui_client):
    r = aiui_client.get("/api/agents/definitions")
    assert r.status_code == 200
    data = r.json()
    agents = data["agents"] if isinstance(data, dict) else data
    assert [a["mode"] for a in agents] == ["rag", "agent"]


def test_starters(aiui_client):
    r = aiui_client.get("/starters")
    assert r.status_code == 200
    data = r.json()
    starters = data["starters"] if isinstance(data, dict) else data
    assert isinstance(starters, list) and starters
    assert all("prompt" in s for s in starters)


# ── Task 2：create_app 集成级（鉴权桥接 + 静态伺服 + main 接线）──────────────

@pytest.fixture()
def aiui_bundle(tmp_path):
    """最小前端产物替身：index.html + assets chunk（真实产物 Task 7 sync）。"""
    d = tmp_path / "aiui_static"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text(
        "<!doctype html><html><head><title>t</title></head><body><div id=root></div></body></html>",
        encoding="utf-8",
    )
    (d / "assets" / "index.js").write_text("console.log(1)", encoding="utf-8")
    return d


@pytest.fixture()
def app_client(aiui_bundle, settings, monkeypatch):
    """create_app 集成视图：AIUI_STATIC_DIR 指向替身 bundle + api_token 注入。"""
    monkeypatch.setenv("AIUI_STATIC_DIR", str(aiui_bundle))
    s = get_settings()
    monkeypatch.setattr(s, "api_token", "test-main-token", raising=False)
    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


def test_chat_serves_injected_shell(app_client):
    """Review Focus #1：aiui 兜底先于 web mount，/chat 返回注入 HTML（非旧前端）。"""
    r = app_client.get("/chat")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert 'data-aiui-shell="react"' in r.text
    import json as _json
    import re as _re

    boot = _re.search(r'<script id="aiui-boot" type="application/json">(.*?)</script>', r.text)
    assert boot, "缺 #aiui-boot 启动 JSON"
    data = _json.loads(boot.group(1))
    assert data["sdk"] == 1 and data["style"] == "app" and data["version"]
    assert "sessionStorage.setItem" in r.text and "test-main-token" in r.text  # token 注入
    assert "aiui_gateway_token" in r.text  # 前端既有存储 key（Task 0 Step 4）


def test_root_serves_shell(app_client):
    """GET / 恒为 aiui 注入 HTML（P3 起 legacy web/ 前端已删除，无回滚通道）。"""
    r = app_client.get("/")
    assert r.status_code == 200
    assert 'data-aiui-shell="react"' in r.text


def test_conversations_401_without_token(app_client):
    """Review Focus #2：/api/* 全局鉴权不回归（无 Authorization → 401）。"""
    r = app_client.get("/api/v1/conversations")
    assert r.status_code == 401


def test_non_api_contract_exempt(app_client):
    """/agents 等非 /api 契约路径豁免鉴权（浏览器导航无 Authorization 头）。"""
    assert app_client.get("/agents").status_code == 200
    assert app_client.get("/starters").status_code == 200


def test_assets_immutable_only_for_hashed_chunks(app_client, aiui_bundle):
    """P1 E2E 发现：immutable 只归带内容 hash 的 chunk；入口 index.js/index.css
    （无 hash 文件名）必须显式 no-cache（终审 I6：无头会被启发式缓存）——
    否则部署后浏览器永久缓存旧入口，用户拉旧 bundle，不硬刷新永远看不到新版本。"""
    (aiui_bundle / "assets" / "index.css").write_text("body{}", encoding="utf-8")
    (aiui_bundle / "assets" / "chunk-BG1_WlBC.js").write_text("console.log(2)", encoding="utf-8")
    entry = app_client.get("/assets/index.js")
    css = app_client.get("/assets/index.css")
    hashed = app_client.get("/assets/chunk-BG1_WlBC.js")
    assert entry.status_code == 200 and css.status_code == 200 and hashed.status_code == 200
    assert entry.headers.get("cache-control") == "no-cache", "入口 loader 必须 no-cache（可缓存但每次 revalidate）"
    assert css.headers.get("cache-control") == "no-cache", "无 hash 的入口 css 必须 no-cache"
    assert "immutable" in (hashed.headers.get("cache-control") or ""), "内容 hash chunk 保持 immutable"


def test_api_missing_json_404(app_client):
    """Review Focus #1/#2 交叉：未知 /api/* JSON 404（带 token 才到得了兜底）。"""
    r = app_client.get("/api/missing", headers={"Authorization": "Bearer test-main-token"})
    assert r.status_code == 404
    body = r.json()
    assert "error" in body  # JSON，不是 SPA HTML


def test_api_missing_401_without_token(app_client):
    assert app_client.get("/api/missing").status_code == 401


def test_no_token_no_injection(aiui_bundle, settings, monkeypatch):
    """api_token 未配置：不注入 token 脚本（register 时 warning），/api/* 保持 401。"""
    monkeypatch.setenv("AIUI_STATIC_DIR", str(aiui_bundle))
    s = get_settings()
    monkeypatch.setattr(s, "api_token", "", raising=False)
    from app.main import create_app

    with TestClient(create_app()) as c:
        r = c.get("/chat")
        assert r.status_code == 200
        assert "sessionStorage.setItem" not in r.text
        assert c.get("/api/v1/conversations").status_code == 401


def test_injection_preserves_signed_in_identity(app_client):
    """登录适配（plan Task 3）：注入脚本仅在 sessionStorage 无令牌时写入——
    用户显式登录（JWT）后刷新页面，身份不被 api_token 覆盖回主密钥。"""
    r = app_client.get("/chat")
    assert r.status_code == 200
    m = re.search(r"<script>try\{([^<]*)\}catch\(e\)\{\}</script>", r.text)
    assert m, "缺 api_token 注入脚本"
    body = m.group(1)
    assert body.startswith('if(!sessionStorage.getItem("aiui_gateway_token"))'), "缺判空守卫"
    assert body.count("sessionStorage.setItem") == 1


# ── Task 3：会话桥接 + uuid→int 映射 ─────────────────────────────────────────

@pytest.fixture()
def bridge_client(session):
    """aiui_router + 真库 session + admin 身份覆盖（业务桥接测试）。"""
    from app.security import Principal, get_current_user
    from app.db.base import get_session

    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="aiui", is_admin=True)
    with TestClient(app) as c:
        yield c


def test_sessions_list_shape_and_order(bridge_client, session):
    from datetime import datetime, timezone

    from app.db.models import Message
    from app.services.conversation_service import create_conversation

    conv = create_conversation(session, None, "部署问答", user_id=0)
    session.add(Message(conversation_id=conv.id, role="user", content="q"))
    session.add(Message(conversation_id=conv.id, role="assistant", content="a"))
    session.commit()

    r = bridge_client.get("/api/sessions")
    assert r.status_code == 200
    sessions = r.json()["sessions"]
    assert isinstance(sessions, list) and len(sessions) == 1
    s0 = sessions[0]
    assert s0["id"] == str(conv.id)  # int 主键 → 字符串（前端 normalizeSession 要求）
    assert s0["title"] == "部署问答"
    assert s0["untitled"] is False
    # 打样教训：naive UTC → UTC 毫秒；取最后一条消息时间，距 now < 2 分钟
    now_ms = datetime.now(timezone.utc).timestamp() * 1000
    assert abs(s0["updated_at"] - now_ms) < 120_000


def test_sessions_untitled_fallback(bridge_client, session):
    from app.services.conversation_service import create_conversation

    create_conversation(session, None, "", user_id=0)
    s0 = bridge_client.get("/api/sessions").json()["sessions"][0]
    assert s0["untitled"] is True and s0["title"] == "新对话"


def test_history_splits_roles(bridge_client, session):
    import json as _json

    from app.db.models import Message
    from app.services.conversation_service import create_conversation

    conv = create_conversation(session, None, "h", user_id=0)
    session.add(Message(conversation_id=conv.id, role="user", content="问题"))
    session.add(Message(
        conversation_id=conv.id, role="assistant", content="回答",
        refs_json=[{"chunk_id": 1, "file_id": 2, "filename": "g.md", "title": "t", "score": 0.1}],
        tool_calls_json=[{"name": "web_search", "arguments": {"query": "x"}}],
    ))
    session.commit()

    r = bridge_client.get(f"/api/chat/history/{conv.id}")
    assert r.status_code == 200
    body = r.json()
    assert body["has_more"] is False and body["start"] == 0  # P0 全量返回
    msgs = body["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["content"] == "问题" and msgs[1]["content"] == "回答"
    tc = _json.loads(_json.dumps(msgs[1]["toolCalls"]))
    assert tc[0]["name"] == "web_search" and tc[0]["args"] == {"query": "x"}  # arguments→args（wire 名）
    assert msgs[1]["references"][0]["score"] == 0.1  # Task 7 收编：历史引用带 score（与流式一致）


def test_history_404_unknown(bridge_client):
    assert bridge_client.get("/api/chat/history/99999").status_code == 404


def test_rename_updates_title(bridge_client, session):
    """P1 Task 8 推翻 P0 no-op 裁定：title 是普通字段——改名直接生效。"""
    from app.services.conversation_service import create_conversation

    conv = create_conversation(session, None, "原标题", user_id=0)
    r = bridge_client.patch(f"/sessions/{conv.id}", json={"title": "新名"})
    assert r.status_code == 200
    titles = [s["title"] for s in bridge_client.get("/api/sessions").json()["sessions"]]
    assert titles == ["新名"]


def test_delete_session(bridge_client, session):
    """删除生效 + 悬空映射复活语义：同 uuid 再次 resolve → 新会话（映射行重绑）。"""
    import asyncio

    from app.aiui.session_map import resolve_or_create
    from app.services.conversation_service import delete_conversation

    conv = resolve_or_create(session, "uuid-del", "删我")
    assert len(bridge_client.get("/api/sessions").json()["sessions"]) == 1
    assert asyncio.run(delete_conversation(session, conv.id)) is True
    assert bridge_client.get("/api/sessions").json()["sessions"] == []
    c2 = resolve_or_create(session, "uuid-del", "删我")
    # SQLite 会复用 rowid，断言语义而非 id：复活 = 全新空会话（旧消息不再现）
    from app.services.conversation_service import get_messages

    assert get_messages(session, c2.id) == []
    assert len(bridge_client.get("/api/sessions").json()["sessions"]) == 1


def test_same_uuid_maps_to_one_conversation(bridge_client, session):
    """Review Focus #5：同 UUID 多次 /run 前置——resolve_or_create 命中同一会话，列表不重复。"""
    from app.aiui.session_map import resolve_or_create
    from app.services.conversation_service import get_messages

    c1 = resolve_or_create(session, "uuid-same", "会话A")
    c2 = resolve_or_create(session, "uuid-same", "会话A")
    assert c1.id == c2.id
    assert len(bridge_client.get("/api/sessions").json()["sessions"]) == 1


def test_sessions_auth_both_ways(aiui_bundle, settings, monkeypatch):
    """Review Focus #2（Task 3 落地）：/api/sessions 无 token 401 / 带 api_token 200。"""
    monkeypatch.setenv("AIUI_STATIC_DIR", str(aiui_bundle))
    s = get_settings()
    monkeypatch.setattr(s, "api_token", "test-main-token", raising=False)
    from app.main import create_app

    with TestClient(create_app()) as c:
        assert c.get("/api/sessions").status_code == 401
        r = c.get("/api/sessions", headers={"Authorization": "Bearer test-main-token"})
        assert r.status_code == 200
        assert c.get("/api/v1/conversations").status_code == 401  # 既有行为不回归


# ── Task 5：POST /run 网关（v1→aiui 翻译层；_chat_response 替身绕过真实 LLM）──

def _agen(frames):
    async def gen():
        for f in frames:
            yield f
    return gen()


def _fake_response(frames):
    """EventSourceResponse 替身：body_iterator 为 async 生成器（真实 chat() 同构）。"""
    from types import SimpleNamespace

    return SimpleNamespace(body_iterator=_agen(frames))


@pytest.fixture()
def run_client(bridge_client, monkeypatch):
    """bridge_client + /run 依赖替身（翻译层纯单测：不触真实 LLM/依赖物化）。"""
    from app.aiui import gateway

    holder: dict = {"frames": []}

    def fake_chat_response(**kwargs):
        return _fake_response(holder["frames"])

    monkeypatch.setattr(gateway, "_chat_response", fake_chat_response)
    monkeypatch.setattr(gateway, "_deps", lambda session, user=None: {"user": user})
    holder["client"] = bridge_client
    return holder


def _post_run(holder, message="你好", session_id="uuid-run-1", agent=None):
    r = holder["client"].post("/run", json={"message": message, "session_id": session_id, "agent": agent})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[len("data:"):].strip()) for line in r.text.splitlines()
              if line.startswith("data:")]
    return events


def test_run_event_order_and_full_content(run_client):
    from app.aiui import gateway

    gateway_holder = run_client
    run_client["frames"] = [
        {"event": "delta", "data": json.dumps({"text": "你好"}, ensure_ascii=False)},
        {"event": "delta", "data": json.dumps({"text": "！"}, ensure_ascii=False)},
        {"event": "done", "data": json.dumps({"message_id": 7})},
    ]
    ev = _post_run(run_client)
    assert [e["type"] for e in ev] == ["run_started", "token", "token", "run_completed"]
    assert ev[0]["run_id"]
    assert ev[-1]["content"] == "你好！"  # run_completed content 必须为全文
    assert ev[1]["token"] == "你好" and ev[2]["token"] == "！"


def test_refs_translation(run_client, monkeypatch):
    from app.aiui import gateway

    monkeypatch.setattr(gateway, "_source_ticket_for", lambda fid: f"tk-{fid}")
    refs = [{"chunk_id": 1, "file_id": 2, "filename": "g.md", "title": "部署指南", "score": 0.9},
            {"chunk_id": 3, "file_id": 2, "filename": "g.md", "title": "部署指南", "score": 0.8}]
    run_client["frames"] = [
        {"event": "refs", "data": json.dumps({"refs": refs})},
        {"event": "delta", "data": json.dumps({"text": "答"}, ensure_ascii=False)},
        {"event": "done", "data": json.dumps({"message_id": 1})},
    ]
    ev = _post_run(run_client)
    types = [e["type"] for e in ev]
    assert types.index("references") < types.index("token")  # references 在 token 前
    rr = ev[types.index("references")]["references"]
    assert rr[0]["name"] == "部署指南" and rr[0]["name"]
    # Task 7：refs 可点击——url 指向票据预览端点（同 file_id 去重）
    assert rr[0]["url"].startswith("/api/aiui/source/2?ticket=tk-2")
    assert len(rr) == 1  # 同 file_id 去重


def test_tool_fifo_pairing(run_client):
    """终审 deferred minor 收编：同名工具多次调用按 FIFO 配对 tool_call_id。"""
    run_client["frames"] = [
        {"event": "tool_call", "data": json.dumps({"name": "kb_search", "args": {"q": "1"}})},
        {"event": "tool_call", "data": json.dumps({"name": "kb_search", "args": {"q": "2"}})},
        {"event": "tool_result", "data": json.dumps({"name": "kb_search", "result": "r1"})},
        {"event": "tool_result", "data": json.dumps({"name": "kb_search", "result": "r2"})},
        {"event": "done", "data": json.dumps({"message_id": 2})},
    ]
    ev = _post_run(run_client)
    started = [e for e in ev if e["type"] == "tool_call_started"]
    completed = [e for e in ev if e["type"] == "tool_call_completed"]
    assert started[0]["tool_call_id"] == "kb_search_1"
    assert started[1]["tool_call_id"] == "kb_search_2"
    assert completed[0]["tool_call_id"] == "kb_search_1"  # FIFO：先启动先完成
    assert completed[1]["tool_call_id"] == "kb_search_2"
    assert completed[0]["result"] == "r1" and completed[1]["result"] == "r2"


def test_tool_frames_translation(run_client):
    run_client["frames"] = [
        {"event": "tool_call", "data": json.dumps({"name": "web_search", "args": {"query": "x"}})},
        {"event": "tool_result", "data": json.dumps({"name": "web_search", "result": "找到 3 条"})},
        {"event": "delta", "data": json.dumps({"text": "好的"}, ensure_ascii=False)},
        {"event": "done", "data": json.dumps({"message_id": 2})},
    ]
    ev = _post_run(run_client)
    types = [e["type"] for e in ev]
    assert types == ["run_started", "tool_call_started", "tool_call_completed", "token", "run_completed"]
    started = ev[1]
    assert started["name"] == "web_search" and started["args"] == {"query": "x"}
    assert ev[2]["tool_call_id"] == started["tool_call_id"] == "web_search_1"  # 成对同 id
    assert ev[2]["result"] == "找到 3 条"


def test_error_truncates_done(run_client):
    """v1 error 后还有 done——翻译层必须截断：仅 run_error，无 run_completed。"""
    run_client["frames"] = [
        {"event": "delta", "data": json.dumps({"text": "部分"}, ensure_ascii=False)},
        {"event": "error", "data": json.dumps({"detail": "llm down"})},
        {"event": "done", "data": json.dumps({"message_id": 3})},
    ]
    ev = _post_run(run_client)
    types = [e["type"] for e in ev]
    assert types == ["run_started", "token", "run_error"]
    assert ev[-1]["error"] == "llm down"
    assert "run_completed" not in types


def test_pending_approval_visible(run_client):
    """approval_required + done(pending) → 恰一条含"审批"的可见提示 + run_completed 有内容。"""
    run_client["frames"] = [
        {"event": "approval_required",
         "data": json.dumps({"calls": [{"name": "web_search", "args": {}}], "conversation_id": 1})},
        {"event": "done", "data": json.dumps({"message_id": None, "pending_approval": True})},
    ]
    ev = _post_run(run_client)
    types = [e["type"] for e in ev]
    hints = [e for e in ev if e["type"] == "token" and "审批" in e.get("token", "")]
    assert hints  # 存在含"审批"的 assistant 可见帧
    assert len(hints) == 1  # 用户实机反馈：两条提示语义重复 → 合并为一条
    completed = ev[-1]
    assert completed["type"] == "run_completed" and completed["content"]
    assert completed["content"] == hints[0]["token"]  # 全文 = 该条提示（无重复段落）
    assert "web_search" in hints[0]["token"]  # 提示列出待审批工具名


def test_pending_hint_alone_when_no_approval_frame(run_client):
    """无 approval_required 帧（理论路径）→ done(pending) 仍补可见提示，契约不空转。"""
    run_client["frames"] = [
        {"event": "done", "data": json.dumps({"message_id": None, "pending_approval": True})},
    ]
    ev = _post_run(run_client)
    hints = [e for e in ev if e["type"] == "token" and "审批" in e.get("token", "")]
    assert len(hints) == 1 and ev[-1]["content"] == hints[0]["token"]


def test_run_same_session_one_conversation(run_client):
    """Review Focus #5 集成：同 session_id 两次 /run → 同一会话，列表无重复。"""
    run_client["frames"] = [{"event": "done", "data": json.dumps({"message_id": 5})}]
    _post_run(run_client, session_id="uuid-dup")
    _post_run(run_client, session_id="uuid-dup")
    sessions = run_client["client"].get("/api/sessions").json()["sessions"]
    assert len(sessions) == 1


def test_run_agent_name_maps_mode(run_client, session):
    """agent 名 → ChatIn.mode 三模式映射；未知/缺省 → agent（通用，不依赖 KB 绑定）。

    P1 Task 6 后 rag 模式要求会话绑库：uuid-mode 预置绑定会话（映射表 + KB）。"""
    import app.aiui.gateway as g
    from app.aiui.session_map import AiuiSessionMap
    from app.db.models import Conversation, KB

    kb = KB(name="mode测试库", embed_model="bge")
    session.add(kb)
    session.flush()
    conv = Conversation(title="mode会话", kb_id=kb.id)
    session.add(conv)
    session.flush()
    session.add(AiuiSessionMap(uuid="uuid-mode", conversation_id=conv.id))
    session.commit()

    cids, modes = [], []

    def spy(**kwargs):
        modes.append(kwargs["body"].mode)
        cids.append(kwargs["body"].conversation_id)
        return _fake_response([{"event": "done", "data": json.dumps({"message_id": 1})}])

    g._chat_response = spy
    _post_run(run_client, message="m1", session_id="uuid-mode", agent="知识库问答")
    _post_run(run_client, message="m2", session_id="uuid-mode", agent="通用智能体")
    _post_run(run_client, message="m3", session_id="uuid-mode", agent="不存在")
    assert modes == ["rag", "agent", "agent"]
    assert len(set(cids)) == 1  # 同 session_id 三次 /run → 同一会话


# ── Task 6：welcome / cancel / feedback ────────────────────────────────────


def test_welcome_sse(bridge_client):
    r = bridge_client.post("/welcome", json={})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[len("data:"):].strip()) for line in r.text.splitlines()
              if line.startswith("data:")]
    assert len(events) == 2
    assert events[0]["type"] == "message" and "引用" in events[0]["content"]  # 不承诺点击（refs 裁定）
    assert events[1] == {"type": "end"}


def test_cancel_ok(bridge_client):
    r = bridge_client.post("/cancel", json={"session_id": "uuid-x"})
    assert r.status_code == 200
    assert r.json() == {"ok": True}  # P0：假应答；真取消 = P1 WS 通道（P1 Task 4 已实现 WS 版）
    # 反馈持久化测试在 test_aiui_sessions.py（P1 Task 8：/api/feedback 真落库）


# ── 终审修复通道（review b7deddf2：2 Critical + Important 逐项红→绿）────────


def test_destructive_nonapi_requires_token(app_client):
    """终审 C1：/run 与 /sessions* 非 /api 路由显式 Bearer 校验（无/错 token → 401）。

    破坏性（DELETE）与昂贵（/run 触发 LLM）路由不能吃 get_current_user 的非 /api
    豁免；只读启动端点（/agents /starters /welcome）保持豁免。"""
    assert app_client.post("/run", json={"message": "hi", "session_id": "u"}).status_code == 401
    assert app_client.delete("/sessions/1").status_code == 401
    assert app_client.patch("/sessions/1", json={"title": "x"}).status_code == 401
    assert app_client.get("/sessions").status_code == 401
    bad = {"Authorization": "Bearer wrong-token"}
    assert app_client.post("/run", headers=bad, json={"message": "hi", "session_id": "u"}).status_code == 401
    assert app_client.delete("/sessions/1", headers=bad).status_code == 401
    assert app_client.get("/agents").status_code == 200  # 豁免不回归
    # token 正确 → 进网关（隔离配置 llm 未配 → 依赖物化失败转 run_error 帧，仍 200 SSE）
    r = app_client.post("/run", headers={"Authorization": "Bearer test-main-token"},
                        json={"message": "hi", "session_id": "u-auth-ok"})
    assert r.status_code == 200
    assert "run_error" in r.text or "run_completed" in r.text


def test_uuid_closure_end_to_end(run_client, session):
    """终审 C2 正向：/run(uuid) → 列表 id=uuid → history/{uuid} 恢复 → 同 uuid 同会话。"""
    from app.aiui.session_map import AiuiSessionMap
    from app.db.models import Message

    _post_run(run_client, message="问题X", session_id="uuid-closure-1")
    sessions = run_client["client"].get("/api/sessions").json()["sessions"]
    assert [s["id"] for s in sessions] == ["uuid-closure-1"]  # 列表回 UUID（前端刷新可恢复）
    row = session.get(AiuiSessionMap, "uuid-closure-1")
    session.add(Message(conversation_id=row.conversation_id, role="user", content="问题X"))
    session.commit()
    hist = run_client["client"].get("/api/chat/history/uuid-closure-1")
    assert hist.status_code == 200  # history 接受 UUID
    assert [m["content"] for m in hist.json()["messages"]] == ["问题X"]
    run_client["frames"] = [{"event": "done", "data": json.dumps({"message_id": 2})}]
    _post_run(run_client, message="问题Y", session_id="uuid-closure-1")
    assert len(run_client["client"].get("/api/sessions").json()["sessions"]) == 1  # 无重复会话
    assert session.query(Message).filter_by(conversation_id=row.conversation_id).count() == 1


def test_legacy_int_session_continues(run_client, session):
    """终审 C2 反向：列表点开的 int 会话（含 M10b 遗产）直接续聊，不产生新会话。"""
    from app.services.conversation_service import create_conversation

    conv = create_conversation(session, None, "旧会话", user_id=0)
    assert [s["id"] for s in
            run_client["client"].get("/api/sessions").json()["sessions"]] == [str(conv.id)]
    cids = []

    def spy(**kwargs):
        cids.append(kwargs["body"].conversation_id)
        return _fake_response([{"event": "done", "data": json.dumps({"message_id": 1})}])

    import app.aiui.gateway as g

    g._chat_response = spy
    _post_run(run_client, message="接着聊", session_id=str(conv.id))
    assert cids == [conv.id]  # 数字 session_id 直用既有会话
    assert [s["id"] for s in
            run_client["client"].get("/api/sessions").json()["sessions"]] == [str(conv.id)]


def test_inner_stream_closed_on_truncation(run_client):
    """终审 I1：error 截断路径必须 aclose 内层流（chat._gen finally 落库/bundle 依赖）。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g

    closed = {"v": False}

    class _It:
        def __init__(self, frames):
            self.frames = list(frames)

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self.frames:
                raise StopAsyncIteration
            f = self.frames.pop(0)
            if f == "RAISE":
                raise RuntimeError("boom")
            return f

        async def aclose(self):
            closed["v"] = True

    g._chat_response = lambda **kw: SimpleNamespace(body_iterator=_It([
        {"event": "delta", "data": json.dumps({"text": "部分"}, ensure_ascii=False)},
        {"event": "error", "data": json.dumps({"detail": "llm down"})},
        {"event": "done", "data": json.dumps({"message_id": 3})},
        "NEVER",
    ]))
    ev = _post_run(run_client)
    assert [e["type"] for e in ev] == ["run_started", "token", "run_error"]
    assert closed["v"]  # 截断也要关内层生成器


def test_inner_stream_closed_on_consumer_exception(run_client):
    """终审 I1b：内层流自身炸掉 → run_error 收口 + aclose 内层。"""
    from types import SimpleNamespace

    import app.aiui.gateway as g

    closed = {"v": False}

    class _It:
        def __init__(self):
            self.n = 0

        def __aiter__(self):
            return self

        async def __anext__(self):
            self.n += 1
            if self.n == 1:
                return {"event": "delta", "data": json.dumps({"text": "a"}, ensure_ascii=False)}
            if self.n == 2:
                raise RuntimeError("boom")
            raise StopAsyncIteration

        async def aclose(self):
            closed["v"] = True

    g._chat_response = lambda **kw: SimpleNamespace(body_iterator=_It())
    ev = _post_run(run_client)
    assert ev[-1]["type"] == "run_error"
    assert closed["v"]


def test_injection_hardening(aiui_bundle, settings, monkeypatch):
    """终审 I3：注入 HTML no-store；含 </script> 的 token 被转义不破坏文档结构。"""
    monkeypatch.setenv("AIUI_STATIC_DIR", str(aiui_bundle))
    s = get_settings()
    monkeypatch.setattr(s, "api_token", '</script><script>alert(1)</script>', raising=False)
    from app.main import create_app

    with TestClient(create_app()) as c:
        r = c.get("/chat")
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        assert "<script>alert(1)" not in r.text


def test_uuid_race_resolves_single(session, monkeypatch):
    """终审 I4：同 UUID 并发映射竞态 → 败者回滚重查，命中胜者会话（唯一会话）。"""
    import types

    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session as SASession

    from app.aiui.session_map import AiuiSessionMap, resolve_or_create
    from app.services.conversation_service import create_conversation

    other = SASession(session.get_bind())
    winner = create_conversation(other, None, "胜者", user_id=0)

    calls = {"n": 0}
    orig_commit = SASession.commit

    def sneaky(self, *a, **kw):
        calls["n"] += 1
        if calls["n"] != 2:
            return orig_commit(self, *a, **kw)  # 仅劫持第 2 次（映射行插入）
        # 并发请求抢先写入同 UUID → 本次提交唯一键冲突
        competitor = SASession(self.get_bind())
        try:
            competitor.add(AiuiSessionMap(uuid="uuid-race", conversation_id=winner.id))
            competitor.commit()
        finally:
            competitor.close()
        return orig_commit(self, *a, **kw)  # → IntegrityError

    session.commit = types.MethodType(sneaky, session)
    try:
        conv = resolve_or_create(session, "uuid-race", "竞速")
        assert conv.id == winner.id  # 败者回滚重查 → 命中胜者
    finally:
        del session.commit
        other.close()
    assert resolve_or_create(session, "uuid-race", "竞速").id == winner.id  # 此后稳定命中

