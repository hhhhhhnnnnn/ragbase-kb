"""PraisonAIUI 前端全量 mock 后端（无真实后端完整跑通前端）。

用法（先读 dev/mock-guide.md）：
    # ① 起 mock（8010，后台常驻）
    D:\\GithubDevelop\\ragbase\\.venv\\Scripts\\python.exe dev/mock_server.py
    # ② 起 vite dev（5199，后台常驻；AIUI_DEV_BACKEND 指向 mock）
    cd ui\\praisonai-ui-frontend
    $env:AIUI_DEV_BACKEND="http://127.0.0.1:8010"
    node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5199
    # ③ 打开完整外壳
    #    http://127.0.0.1:5199/dev/shell-dev.html?page=overview

实现要点（详见 dev/mock-guide.md §5）：
- 单进程 FastAPI+uvicorn：HTTP + SSE + WebSocket 全在 8010 一端口（vite ws 代理直指它）。
- SSE 统一 helper：text/event-stream + 心跳保持（notifications/approvals/knowledge 活流）。
- 聊天 WS：脚本化回复 run_started → token×N → run_completed；含「审批」触发
  run_paused 审批门（REST 放行后同一 run 续跑），含「工具/搜索」触发工具卡片 + 引用。
- 未实现的路由一律 200 {} / {"ok": true} 兜底，避免控制台报错。
- /plugins/dashboard.js 返回 dashboard_stub.js（legacy 视图占位运行时）。
- 全部请求落盘 dev/mock-requests.log（排障用）。
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, StreamingResponse

import mock_data as data

DEV_DIR = Path(__file__).resolve().parent
REQ_LOG = DEV_DIR / "mock-requests.log"

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

# ⚠️ 注意：本文件与 mock_data.py 含中文，必须用 write/edit 工具改（勿用 PowerShell 转写，见 guide §3）。


@app.middleware("http")
async def _log_requests(request: Request, call_next):
    try:
        with REQ_LOG.open("a", encoding="utf-8") as f:
            f.write(f"{request.method} {request.url.path}{'?' + request.url.query if request.url.query else ''}\n")
    except Exception:
        pass
    return await call_next(request)


def j(payload, code: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=code, media_type="application/json")


async def sse(events: list[dict] | None, hold_ping: dict | None = None, interval: float = 15.0) -> StreamingResponse:
    """SSE 统一出口。

    - events: 一次性帧（逐帧 20ms 发出后结束/转心跳）
    - hold_ping: 心跳帧内容（EventSource 活流必须保持连接不关）
    """
    async def gen() -> AsyncIterator[str]:
        for e in events or []:
            yield f"data: {json.dumps(e, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.02)
        while hold_ping is not None:
            yield f"data: {json.dumps(hold_ping, ensure_ascii=False)}\n\n: ping\n\n"
            await asyncio.sleep(interval)

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}
    return StreamingResponse(gen(), media_type="text/event-stream", headers=headers)


# ── 审批状态（静态 + 会话中动态产生的） ────────────────────────────────────

PENDING: dict[str, dict] = {a["id"]: dict(a) for a in data.APPROVALS}
PENDING_EVENTS: dict[str, asyncio.Event] = {}


def _pending_list() -> list[dict]:
    return [{k: v for k, v in p.items()} for p in PENDING.values()]


# ── 外壳 / 通用 ────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return j(data.HEALTH)


@app.get("/api/shell/manifest")
async def shell_manifest():
    raw = (DEV_DIR / "mock-manifest.json").read_bytes()
    return Response(raw, media_type="application/json")


@app.get("/api/pages")
async def pages():
    return j(data.PAGES)


@app.get("/api/features")
async def features():
    return j(data.FEATURES)


@app.get("/api/config/runtime")
async def config_runtime():
    return j(data.CONFIG_RUNTIME)


@app.get("/api/config/defaults")
async def config_defaults():
    return j(data.CONFIG_DEFAULTS)


@app.get("/api/config/schema")
async def config_schema():
    return j(data.CONFIG_SCHEMA)


@app.post("/api/config/validate")
async def config_validate():
    return j({"valid": True, "errors": []})


@app.post("/api/config/apply")
async def config_apply():
    return j({"applied": True, "errors": []})


@app.get("/api/provider/health")
async def provider_health():
    return j(data.PROVIDER)


@app.get("/api/notifications")
async def notifications():
    return j(data.NOTIFICATIONS)


@app.get("/api/notifications/stream")
async def notifications_stream():
    return await sse(None, hold_ping={"event": "ping"}, interval=15)


@app.get("/api/approvals/pending")
async def approvals_pending():
    return j({"approvals": _pending_list()})


@app.get("/api/approvals/stream")
async def approvals_stream():
    return await sse(None, hold_ping={"event": "ping", "pending": len(PENDING)}, interval=12)


@app.post("/api/approvals/{approval_id}/approve")
async def approval_approve(approval_id: str):
    PENDING.pop(approval_id, None)
    ev = PENDING_EVENTS.pop(approval_id, None)
    if ev:
        ev.set()
    return j({"ok": True, "id": approval_id})


@app.post("/api/approvals/{approval_id}/deny")
async def approval_deny(approval_id: str):
    PENDING.pop(approval_id, None)
    ev = PENDING_EVENTS.pop(approval_id, None)
    if ev:
        ev.set()
    return j({"ok": True, "id": approval_id})


@app.get("/starters")
async def starters():
    return j(data.STARTERS)


@app.get("/agents")
async def agents_registry():
    return j(data.AGENT_REGISTRY)


@app.get("/api/agents/definitions")
async def agent_definitions():
    return j(data.AGENT_DEFINITIONS)


@app.get("/api/agents/models")
async def agent_models():
    return j(data.AGENT_MODELS)


@app.post("/api/agents/definitions")
async def agent_create(request: Request):
    body = await _json(request)
    return j({"id": f"agent_{len(data.AGENT_DEFINITIONS['agents']) + 1}", **body})


@app.put("/api/agents/definitions/{agent_id}")
async def agent_update(agent_id: str):
    return j({"id": agent_id})


@app.post("/api/agents/duplicate/{agent_id}")
async def agent_duplicate(agent_id: str):
    return j({"id": f"{agent_id}_copy", "name": f"{agent_id} copy"})


@app.delete("/api/agents/definitions/{agent_id}")
async def agent_delete(agent_id: str):
    return j({"ok": True, "id": agent_id})


@app.get("/profiles")
async def profiles():
    return j({"profiles": [{"name": "default", "label": "默认"}], "current": "default"})


@app.post("/profiles/select")
async def profiles_select():
    return j({"ok": True})


@app.get("/api/i18n/strings/{locale}")
async def i18n_strings(locale: str):
    return j({})


@app.post("/api/i18n/locale")
async def i18n_locale():
    return j({"ok": True})


# ── Chat 引擎（REST 部分） ─────────────────────────────────────────────────

@app.get("/api/sessions")
@app.get("/sessions")
async def sessions():
    return j(data.SESSIONS)


@app.get("/api/sessions/history")
async def sessions_history_alias():
    return j(data.SESSIONS)


@app.get("/api/schedules/history")
async def schedules_history():
    return j(data.SCHEDULE_HISTORY)


@app.get("/api/sessions/{session_id}/preview")
async def session_preview(session_id: str):
    return j(data.SESSION_PREVIEWS.get(session_id, {"total_messages": 0, "estimated_tokens": 0}))


@app.post("/api/sessions/{session_id}/compact")
@app.post("/api/sessions/{session_id}/reset")
async def session_maint(session_id: str):
    return j({"ok": True, "id": session_id})


@app.patch("/sessions/{session_id}")
async def session_rename(session_id: str, request: Request):
    return j({"ok": True, "id": session_id})


@app.delete("/sessions/{session_id}")
async def session_delete(session_id: str):
    return j({"ok": True, "id": session_id})


@app.get("/api/chat/history/{session_id}")
async def chat_history(session_id: str):
    h = data.CHAT_HISTORY.get(session_id)
    if not h:
        return j({"messages": [], "start": 0, "has_more": False})
    return j(h)


@app.post("/api/chat/attachments")
async def chat_attachments():
    return j(data.ATTACHMENT)


@app.post("/api/feedback")
async def feedback():
    return j({"ok": True})


@app.post("/api/auth/ws-ticket")
async def ws_ticket():
    return j({"ticket": "mock-ticket"})


@app.get("/api/auth/status")
async def auth_status():
    return j({"authenticated": True})


@app.post("/cancel")
async def cancel():
    return j({"ok": True})


@app.post("/welcome")
async def welcome():
    """开场白：message 帧 + end，随即关流（前端 fetchWelcome 读全量文本）。"""
    return await sse(
        [{"type": "message", "content": data.WELCOME_TEXT}, {"type": "end"}],
        hold_ping=None,
    )


# ── 聊天脚本（WS 与 /run 共用） ────────────────────────────────────────────

def _frame(t: str, sid: str, run_id: str, ctid: str | None, **kw) -> dict:
    d = {"type": t, "session_id": sid, "run_id": run_id, **kw}
    if ctid:
        d["client_turn_id"] = ctid
    return d


def _chunks(text: str, size: int = 6) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)]


def _register_approval(sid: str, run_id: str, tc_id: str) -> dict:
    ap_id = f"ap_{run_id}"
    detail = {
        "id": ap_id, "approval_id": ap_id, "tool_call_id": tc_id,
        "tool_name": "shell", "agent_name": "Mock", "risk_level": "high",
        "session_id": sid, "description": "重启 ragbase 服务进程（mock 演示）",
        "arguments": {"cmd": "systemctl restart ragbase"},
    }
    PENDING[ap_id] = detail
    PENDING_EVENTS[ap_id] = asyncio.Event()
    return detail


async def scripted_run(message: str, sid: str, ctid: str | None) -> AsyncIterator[dict]:
    """按消息内容挑一个演示剧本，产出完整帧序列。"""
    run_id = f"run_{int(asyncio.get_event_loop().time() * 1000) % 10_000_000}"
    low = message.lower()
    yield _frame("run_started", sid, run_id, ctid, agent_name="Mock")
    await asyncio.sleep(0.15)

    if any(k in low for k in ("审批", "批准", "approval")):
        tc = f"tc_{run_id}"
        ap = _register_approval(sid, run_id, tc)
        yield _frame("tool_call_started", sid, run_id, ctid, name="shell", tool_call_id=tc,
                     args=ap["arguments"], icon="🖥️", description="🖥️ 准备执行 systemctl restart ragbase", step_number=1)
        yield _frame(
            "run_paused", sid, run_id, ctid,
            pause_type="approval_required", question="Mock 代理需要你的授权", options=[],
            id=ap["id"], approval_id=ap["id"], tool_name="shell", tool_call_id=tc,
            arguments=ap["arguments"], risk_level="high",
            extra_data={"type": "approval_required", **{k: ap[k] for k in ("id", "tool_name", "arguments", "risk_level", "tool_call_id")}},
        )
        ev = PENDING_EVENTS.get(ap["id"])
        resumed = False
        if ev:
            try:
                await asyncio.wait_for(ev.wait(), timeout=180)
                resumed = ap["id"] not in PENDING  # approve 续跑；deny 收尾
            except (asyncio.TimeoutError, asyncio.CancelledError):
                resumed = False
        if resumed:
            content = "已按你的授权继续：命令执行成功，`/health` 返回 ok，服务恢复正常。"
            yield _frame("tool_call_completed", sid, run_id, ctid, name="shell", tool_call_id=tc,
                         result={"exit": 0, "status": "active"}, formatted_result="✓ restart ok")
            await asyncio.sleep(0.15)
            for c in _chunks(content):
                yield _frame("run_content", sid, run_id, ctid, token=c, agent_name="Mock")
                await asyncio.sleep(0.03)
            yield _frame("run_completed", sid, run_id, ctid, content=content, suggestions=data.RUN_SUGGESTIONS)
        else:
            yield _frame("run_completed", sid, run_id, ctid, content="（未获授权，本次操作已取消。）")
        return

    if any(k in low for k in ("工具", "搜索", "检索", "search", "tool")):
        yield _frame("reasoning_started", sid, run_id, ctid)
        yield _frame("reasoning_step", sid, run_id, ctid, step="解析请求，决定检索知识库")
        yield _frame("reasoning_step", sid, run_id, ctid, step="选择 knowledge_search 工具")
        yield _frame("reasoning_completed", sid, run_id, ctid)
        tc = f"tc_{run_id}"
        yield _frame("tool_call_started", sid, run_id, ctid, name="knowledge_search", tool_call_id=tc,
                     args={"query": message}, icon="🔎", description=f"🔎 检索知识库：{message}", step_number=1)
        await asyncio.sleep(0.4)
        refs = [{"name": "部署说明.md", "content": "ragbase 服务默认监听 8900 端口…", "chunk": 0, "chunk_size": 5},
                {"name": "pg-ops.md", "content": "PostgreSQL 16 本机实例 127.0.0.1:5432…", "chunk": 1, "chunk_size": 5}]
        yield _frame("tool_call_completed", sid, run_id, ctid, name="knowledge_search", tool_call_id=tc,
                     result={"hits": 2}, refs=None, references=refs, formatted_result="✓ 命中 2 条")
        yield _frame("references", sid, run_id, ctid, query=message, references=refs)
        content = ("在知识库里找到 2 条相关记录：\n\n"
                   "**1. ragbase 部署说明** — 服务默认监听 8900 端口，配置在 `config.yaml`。\n\n"
                   "**2. PostgreSQL 运维手册** — 本机实例 `127.0.0.1:5432`，账号 admin。\n\n"
                   "以上为 mock 检索结果（向量模式）。")
        for c in _chunks(content):
            yield _frame("run_content", sid, run_id, ctid, token=c, agent_name="Mock")
            await asyncio.sleep(0.03)
        yield _frame("run_completed", sid, run_id, ctid, content=content, suggestions=data.RUN_SUGGESTIONS)
        return

    for c in _chunks(data.DEFAULT_REPLY):
        yield _frame("run_content", sid, run_id, ctid, token=c, agent_name="Mock")
        await asyncio.sleep(0.03)
    yield _frame("run_completed", sid, run_id, ctid, content=data.DEFAULT_REPLY, suggestions=data.RUN_SUGGESTIONS)


async def _run_turn_ws(ws: WebSocket, msg: dict) -> None:
    sid = msg.get("session_id") or "mock-session"
    ctid = msg.get("client_turn_id")
    text = msg.get("content") or ""
    try:
        async for frame in scripted_run(text, sid, ctid):
            await ws.send_json(frame)
    except Exception:
        pass  # 客户端已断开等；不影响服务


@app.websocket("/api/chat/ws")
async def chat_ws(ws: WebSocket):
    await ws.accept()
    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            t = msg.get("type")
            if t == "ping":
                await ws.send_json({"type": "pong"})
            elif t == "subscribe":
                await ws.send_json({"type": "subscribed"})
            elif t == "run_attach":
                await ws.send_json({"type": "run_snapshot", "session_id": msg.get("session_id"), "runs": []})
            elif t == "run_status":
                await ws.send_json({"type": "run_status", "run_id": msg.get("run_id"), "active": False})
            elif t == "chat_abort":
                await ws.send_json({"type": "chat_abort_result", "status": "ok", "run_id": msg.get("run_id")})
            elif t == "ask_response":
                await ws.send_json({"type": "ask_response_ack", "session_id": msg.get("session_id")})
            elif t == "chat":
                asyncio.create_task(_run_turn_ws(ws, msg))
    except WebSocketDisconnect:
        pass
    except Exception:
        pass


@app.post("/run")
async def run_sse(request: Request):
    """HTTP 兜底通道：与 WS 同一剧本，SSE 帧输出后关流。"""
    body = await _json(request)
    sid = body.get("session_id") or "mock-session"
    text = body.get("message") or ""

    async def gen() -> AsyncIterator[str]:
        yield f"data: {json.dumps({'type': 'session', 'session_id': sid})}\n\n"
        async for frame in scripted_run(text, sid, None):
            yield f"data: {json.dumps(frame, ensure_ascii=False)}\n\n"
        yield f"data: {json.dumps({'type': 'end'})}\n\n"

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(gen(), media_type="text/event-stream", headers=headers)


# ── knowledge ──────────────────────────────────────────────────────────────

@app.get("/knowledge")
async def knowledge_live():
    return await sse(None, hold_ping={"event": "ping"}, interval=10)


@app.get("/api/knowledge/status")
async def knowledge_status():
    return j(data.KNOWLEDGE_STATUS)


@app.post("/api/knowledge/search")
async def knowledge_search(request: Request):
    body = await _json(request)
    q = (body.get("query") or "").strip()
    words = q.split()
    hits = [
        {"id": e["id"], "text": e["text"], "score": round(0.9 - i * 0.13, 3), "metadata": e["metadata"]}
        for i, e in enumerate(data.KNOWLEDGE_ENTRIES)
        if not words or any(w in e["text"] for w in words)
    ] or [
        {"id": e["id"], "text": e["text"], "score": 0.42, "metadata": e["metadata"]}
        for e in data.KNOWLEDGE_ENTRIES[:2]
    ]
    return j({"results": hits, "search_mode": "vector", "warning": None})


@app.post("/api/knowledge")
async def knowledge_add(request: Request):
    body = await _json(request)
    entry = {
        "id": f"k{len(data.KNOWLEDGE_ENTRIES) + 1}",
        "text": body.get("text", ""),
        "metadata": body.get("metadata") or {"source": "manual"},
        "created_at": data.ago(0),
    }
    data.KNOWLEDGE_ENTRIES.insert(0, entry)
    data.KNOWLEDGE_STATUS["total"] = len(data.KNOWLEDGE_ENTRIES)
    return j(entry)


@app.delete("/api/knowledge/{entry_id}")
async def knowledge_delete(entry_id: str):
    data.KNOWLEDGE_ENTRIES[:] = [e for e in data.KNOWLEDGE_ENTRIES if e["id"] != entry_id]
    data.KNOWLEDGE_STATUS["total"] = len(data.KNOWLEDGE_ENTRIES)
    return j({"ok": True})


@app.delete("/api/knowledge")
async def knowledge_clear():
    data.KNOWLEDGE_ENTRIES.clear()
    data.KNOWLEDGE_STATUS["total"] = 0
    return j({"ok": True})


@app.get("/api/knowledge")
async def knowledge_list():
    return j({"entries": data.KNOWLEDGE_ENTRIES})


# ── logs ───────────────────────────────────────────────────────────────────

@app.get("/api/logs")
async def logs():
    return j(data.LOGS)


@app.post("/api/logs/clear")
async def logs_clear():
    data.LOGS["logs"] = []
    return j({"ok": True})


# ── cron / schedules ───────────────────────────────────────────────────────

@app.get("/api/schedules")
async def schedules():
    return j(data.SCHEDULES)


@app.post("/api/schedules")
async def schedule_create(request: Request):
    body = await _json(request)
    return j({"id": f"job_{int(data.NOW) % 100000}", **body})


@app.put("/api/schedules/{job_id}")
async def schedule_update(job_id: str):
    return j({"id": job_id})


@app.delete("/api/schedules/{job_id}")
async def schedule_delete(job_id: str):
    data.SCHEDULES["schedules"] = [s for s in data.SCHEDULES["schedules"] if s["id"] != job_id]
    return j({"ok": True})


@app.post("/api/schedules/{job_id}/toggle")
async def schedule_toggle(job_id: str):
    for s in data.SCHEDULES["schedules"]:
        if s["id"] == job_id:
            s["enabled"] = not s["enabled"]
    return j({"ok": True})


@app.post("/api/schedules/{job_id}/run")
async def schedule_run(job_id: str):
    return j({"status": "succeeded", "result": "mock 运行完成"})


# ── connect ────────────────────────────────────────────────────────────────

@app.get("/api/connect")
async def connect():
    return j(data.CONNECT)


@app.get("/api/connect/tools")
async def connect_tools():
    return j(data.CONNECT_TOOLS)


# ── usage / artifacts / openapi / actions ──────────────────────────────────

@app.get("/api/usage/summary")
async def usage_summary():
    return j(data.USAGE_SUMMARY)


@app.get("/api/usage/timeseries")
async def usage_timeseries():
    return j(data.USAGE_TIMESERIES)


@app.get("/api/usage")
async def usage():
    return j(data.USAGE)


@app.get("/api/artifacts")
async def artifacts():
    return j(data.ARTIFACTS)


@app.get("/api/artifacts/{session_id}")
async def artifacts_of(session_id: str):
    items = [a for a in data.ARTIFACTS["artifacts"] if a["session_id"] == session_id]
    return j({"artifacts": items})


@app.put("/api/artifacts/{session_id}/{key}")
async def artifact_put(session_id: str, key: str):
    return j({"artifact": {"session_id": session_id, "key": key, "title": key, "kind": "markdown", "updated_at": data.ago(0), "size": 1, "preview": ""}})


@app.delete("/api/artifacts/{session_id}/{key}")
async def artifact_delete(session_id: str, key: str):
    return j({"deleted": 1})


@app.get("/api/openapi.json")
async def openapi_doc():
    return j(data.OPENAPI)


@app.post("/api/actions/{name}/click")
async def action_click(name: str):
    return j({"ok": True, "action": name})


@app.post("/api/code/execute")
async def code_execute():
    return j({"status": "success", "output": "mock: code executed", "durationMs": 12})


@app.get("/api/code/languages")
async def code_languages():
    return j({"languages": [{"id": "python"}, {"id": "javascript"}, {"id": "bash"}]})


# ── blocks 页（hello-blocks）与插件杂项 ────────────────────────────────────

@app.get("/api/plugins/hello/pages/hello-blocks")
async def hello_blocks():
    return j(data.HELLO_BLOCKS)


@app.get("/dashboard-plugins")
async def dashboard_plugins():
    return j(data.DASHBOARD_PLUGINS)


@app.get("/plugins/dashboard.js")
async def dashboard_js():
    """legacy 视图占位运行时（initHostRuntime + mountView 最小实现）。"""
    raw = (DEV_DIR / "dashboard_stub.js").read_bytes()
    return Response(raw, media_type="text/javascript")


@app.get("/custom.js")
async def custom_js():
    return Response(b"// mock: no custom.js", media_type="text/javascript")


# ── ragbase 两级知识库（/api/v1/kb*，KnowledgePage 的真实数据源） ──────────

@app.get("/api/v1/kb")
async def kb_list():
    return j(data.KBS)


@app.post("/api/v1/kb")
async def kb_create(request: Request):
    body = await _json(request)
    row = {
        "id": data.KB_COUNTER["next_id"],
        "name": (body.get("name") or f"kb-{data.KB_COUNTER['next_id']}").strip(),
        "description": body.get("description") or "",
        "embed_model": "bge-m3",
        "file_count": 0,
        "create_time": data.ago(0),
    }
    data.KB_COUNTER["next_id"] += 1
    data.KBS.append(row)
    data.KB_FILES[row["name"]] = []
    return j(row)


@app.get("/api/v1/kb/{name}/files")
async def kb_files(name: str):
    return j({"files": data.KB_FILES.get(name, [])})


@app.post("/api/v1/kb/{name}/files")
async def kb_upload(name: str):
    row = {
        "id": data.KB_COUNTER["next_file_id"],
        "filename": "上传文档.md",
        "status": "processing",
        "chunk_count": 0,
        "error_msg": None,
        "create_time": data.ago(0),
    }
    data.KB_COUNTER["next_file_id"] += 1
    data.KB_FILES.setdefault(name, []).append(row)
    for kb in data.KBS:
        if kb["name"] == name:
            kb["file_count"] = len(data.KB_FILES[name])
    return j({"ok": True, "file": row})


@app.post("/api/v1/kb/{name}/search")
async def kb_search(name: str, request: Request):
    return j({"results": data.KB_SEARCH_RESULTS.get(name, []), "search_mode": "vector"})


@app.put("/api/v1/kb/{name}")
async def kb_update(name: str):
    return j({"ok": True, "name": name})


@app.post("/api/v1/kb/{name}/rebuild")
async def kb_rebuild(name: str):
    for f in data.KB_FILES.get(name, []):
        if f["status"] in ("failed", "pending"):
            f.update({"status": "success", "error_msg": None, "chunk_count": max(1, f["chunk_count"])})
    return j({"ok": True})


@app.delete("/api/v1/kb/{name}")
async def kb_delete(name: str):
    data.KBS[:] = [k for k in data.KBS if k["name"] != name]
    data.KB_FILES.pop(name, None)
    return j({"ok": True})


# ── 兜底：未实现的端点一律静默 200 ─────────────────────────────────────────

async def _json(request: Request) -> dict:
    try:
        body = await request.body()
        return json.loads(body) if body else {}
    except Exception:
        return {}


@app.get("/{full_path:path}")
async def fallback_get(full_path: str):
    return j({})


@app.post("/{full_path:path}")
async def fallback_post(full_path: str):
    return j({"ok": True})


@app.put("/{full_path:path}")
@app.patch("/{full_path:path}")
@app.delete("/{full_path:path}")
async def fallback_write(full_path: str):
    return j({"ok": True})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8010, log_level="warning", access_log=False)
