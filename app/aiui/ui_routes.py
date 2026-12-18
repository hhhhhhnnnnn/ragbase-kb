"""AIUI 契约 REST 端点（路径逐字固定，见计划 Global Constraints）。

Task 1：manifest/pages/status/health/starters/agents（+definitions）。
Task 3：sessions/history/改名（no-op）/删除；Task 5 追加 POST /run；Task 6 追加 welcome/cancel/feedback。
无前缀 router——契约路径本身带或不带 /api 前缀逐字注册；/api/* 下的端点天然落入
全局 get_current_user 守卫（api_token 主密钥放行），非 /api 前缀端点豁免。
"""
import json
import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import func as sa_func
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import __version__
from app.aiui.gateway import RunIn
from app.aiui.manifests import AGENTS, MANIFEST, STARTERS, visible_pages
from app.aiui.session_map import DEV_PRINCIPAL, drop_for_conversation
from app.api.auth import LoginIn
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import AgentDefinition, AiuiSessionMap, KB, Message
from app.security import Principal, get_current_user
from app.services import conversation_service as convs

aiui_router = APIRouter(tags=["aiui"])


def require_api_token(request: Request, session: Session = Depends(get_session)) -> None:
    """终审 C1：非 /api 契约路径里的破坏性/昂贵路由（/run、/sessions*）显式 Bearer
    校验——get_current_user 只拦 /api/*，非 /api 路径会被豁免，不能扩大到删除与
    LLM 消耗。只读启动端点（/agents /starters /welcome）保持豁免。
    api_token 为空 = 鉴权关闭（本地开发语义），放行。
    登录适配（plan Task 4 D3）：api_token 之外接受有效 JWT（真实前端登录后
    /api/sessions、/sessions/{id}、/run 携 JWT；归属由下游 user_id 收敛）。"""
    expected = get_settings().api_token
    if not expected:
        return
    from app.aiui.auth_bridge import resolve_status

    if resolve_status(session, request).get("authenticated"):
        return
    raise HTTPException(status_code=401, detail="未登录",
                        headers={"WWW-Authenticate": "Bearer"})


def contract_user(request: Request, session: Session = Depends(get_session)) -> Principal:
    """登录适配（plan Task 4）：非 /api 契约路径的身份——api_token/JWT 真实解析，
    api_token 空（鉴权关闭）时回退 anon admin。get_current_user 对非 /api 路径
    恒豁免 anon admin，承载不了 JWT 身份。"""
    from app.aiui.auth_bridge import principal_from_bearer

    p = principal_from_bearer(session, request.headers.get("Authorization", ""))
    if p is not None:
        return p
    return Principal(id=0, username="anon", is_admin=True)


def _resolve_sid(session: Session, sid: str) -> int | None:
    """终审 C2：sid 双轨——纯数字 = conversation id；其余 = aiui_session_map 的 UUID。"""
    if sid.isdigit():
        return int(sid)
    row = session.get(AiuiSessionMap, sid)
    return row.conversation_id if row else None


@aiui_router.get("/api/shell/manifest", dependencies=[Depends(get_current_user)])
def shell_manifest(user: Principal = Depends(get_current_user)) -> dict:
    """外壳启动闸门（登录适配补）：401 才能把外壳踢到登录页——公开时登录页永远
    不会出现（空 api_token 模式的浏览器侧缺口）。api_token 模式经注入令牌照常 200。
    adminOnly 页（用户管理）按身份服务端过滤后才下发。"""
    return {**MANIFEST, "pages": visible_pages(user)}


@aiui_router.get("/api/auth/status")
def auth_status(request: Request, session: Session = Depends(get_session)) -> dict:
    """登录适配（plan Task 1）：前端 auth.ts 的 AUTH_STATUS_URL 逐字固定此路径。
    自校验 Bearer（api_token 主密钥 / M9 JWT），无效一律 200 {authenticated:false}——
    不声明 get_current_user，不 401（verifyAndStoreToken 语义依赖）。"""
    from app.aiui.auth_bridge import resolve_status

    return resolve_status(session, request)


@aiui_router.post("/aiui/auth/login")
def aiui_login(body: LoginIn, session: Session = Depends(get_session)) -> dict:
    """登录适配（plan Task 1）：凭据登录代理——直接委托 M9 auth.login 路由函数，
    响应形状/401 泛化文案与 /api/v1/auth/login 逐字一致（零漂移）。"""
    from app.api.auth import login as auth_login

    return auth_login(body, session)


@aiui_router.get("/api/pages")
def pages_registry(user: Principal = Depends(get_current_user)) -> list:
    """页面注册表（与 manifest.pages 同源；legacy 布局回退用）。adminOnly 同规则过滤。"""
    return visible_pages(user)


@aiui_router.get("/api/config/runtime")
def config_runtime(user: Principal = Depends(get_current_user)) -> dict:
    """当前生效配置（上游外壳 composer 模型名链路读此端点）。只读最小面：模型名。"""
    return {"config": {"model": {"name": get_settings().llm_model}}}


@aiui_router.get("/api/config/defaults")
def config_defaults(user: Principal = Depends(get_current_user)) -> dict:
    """默认配置（runtime 缺失时的兜底读点）。形状与 runtime 一致。"""
    return {"defaults": {"model": {"name": get_settings().llm_model}}}


@aiui_router.get("/api/status")
def status() -> dict:
    """外壳轮询的健康状态。"""
    return {"status": "ok", "version": __version__}


@aiui_router.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@aiui_router.get("/starters")
def starters() -> dict:
    """开场推荐（{starters:[...]}；前端 listOf 两种形状都认）。"""
    return {"starters": STARTERS}


@aiui_router.get("/agents")
def agents() -> list:
    return AGENTS


@aiui_router.get("/api/agents/definitions")
def agent_definitions() -> dict:
    return {"agents": AGENTS}


# ── Task 3：会话桥接（uuid→int 映射在 session_map；这里只做契约形状翻译）──────


def _ms(dt: datetime | None) -> int | None:
    """naive UTC（SQLite CURRENT_TIMESTAMP 惯例）→ UTC 纪元毫秒（打样教训）。"""
    if dt is None:
        return None
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


def _session_row(c, last_time: datetime | None) -> dict:
    title = c.title or "新对话"
    return {
        "id": str(c.id),  # int 主键 → 字符串（前端 normalizeSession 以字符串处理）
        "title": title,
        "untitled": not bool(c.title),
        "updated_at": _ms(last_time or c.create_time),  # 最后一条消息时间，缺省建会话时间
        # 工具权限三档（tool-permission-mode）：回显会话列值，前端刷新后恢复显示
        "tool_mode": getattr(c, "tool_mode", None) or "ask",
    }


@aiui_router.get("/api/sessions")
def list_sessions(
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    conv_list = convs.list_conversations(session, user)
    last_map = dict(session.execute(
        select(Message.conversation_id, sa_func.max(Message.create_time))
        .group_by(Message.conversation_id)
    ).all())
    # 终审 C2：映射过的会话反向回 UUID（前端 ?session=UUID 刷新可恢复；/run 同
    # uuid 命中同一会话）；未映射的遗产会话（M10b 直建）保持 int 字符串，
    # 网关对纯数字 session_id 直用既有会话——两个方向都闭环。
    uuid_by_cid = dict(session.execute(
        select(AiuiSessionMap.conversation_id, AiuiSessionMap.uuid)).all())
    # P1（async-ingest plan Task 3）：行补绑定字段——KB 名一次取全，避免 N+1
    kb_names = dict(session.execute(select(KB.id, KB.name)).all())
    # P4：会话绑定的智能体身份一次取全（悬空 id 不在 map → agent_missing 渲染）
    agent_ids = {c.agent_id for c in conv_list if c.agent_id}
    defs = ({d.id: d for d in session.scalars(
        select(AgentDefinition).where(AgentDefinition.id.in_(agent_ids))).all()}
        if agent_ids else {})
    out = []
    for c in conv_list:
        row = _session_row(c, last_map.get(c.id))
        row["id"] = uuid_by_cid.get(c.id) or row["id"]
        row["kb_id"] = c.kb_id
        row["kb_name"] = kb_names.get(c.kb_id) if c.kb_id is not None else None
        d = defs.get(c.agent_id) if c.agent_id is not None else None
        row["agent_id"] = c.agent_id
        row["agent_name"] = d.name if d is not None else None
        row["agent_missing"] = c.agent_id is not None and (d is None or not d.enabled)
        out.append(row)
    return {"sessions": out}


@aiui_router.get("/sessions", dependencies=[Depends(require_api_token)])
def list_sessions_fallback(
    user: Principal = Depends(contract_user),
    session: Session = Depends(get_session),
) -> dict:
    """前端 api.ts 的 /sessions 回退形态（与 /api/sessions 同源；终审 C1 需 token）。"""
    return list_sessions(user=user, session=session)


@aiui_router.get("/api/chat/history/{sid}")
def chat_history(
    sid: str,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """历史消息：逐行拆 user/assistant（fromHistory 兼容形状）；P0 全量返回不分页。

    sid 双轨（终审 C2）：int 直用；UUID 经映射表解析。tool_calls_json 的
    arguments→wire 的 args；refs_json 附 references（注：前端 fromHistory P0 不
    消费 references，历史恢复暂无引用块）。"""
    cid = _resolve_sid(session, sid)
    if cid is None:
        raise HTTPException(status_code=404, detail="not found")
    conv = convs.get_conversation(session, cid)
    if conv is None:
        raise HTTPException(status_code=404, detail="not found")
    if not user.is_admin and conv.user_id != user.id:
        raise HTTPException(status_code=404, detail="not found")  # 跨用户不暴露存在性
    out = []
    for m in convs.get_messages(session, cid) or []:
        row: dict = {"id": str(m.id), "role": m.role, "content": m.content,
                     "timestamp": _ms(m.create_time)}
        if m.role == "assistant":
            row["toolCalls"] = [
                {"name": c.get("name"), "args": c.get("arguments") or {}}
                for c in (m.tool_calls_json or []) if isinstance(c, dict)
            ]
            refs = m.refs_json or []
            if refs:
                row["references"] = [
                    {"name": r.get("title") or r.get("filename"), "title": r.get("filename"),
                     "score": r.get("score")}
                    for r in refs if isinstance(r, dict)
                ]
        if m.role == "user" and m.attachments_json:
            # 前端 fromHistory 附件恢复形状 {id, name, content_type}（protocol.ts:608-619）
            row["attachments"] = [
                {"id": a.get("attachment_id"), "name": a.get("name"),
                 "content_type": a.get("content_type")}
                for a in (m.attachments_json or []) if isinstance(a, dict)
            ]
        out.append(row)
    return {"messages": out, "start": 0, "has_more": False}


@aiui_router.patch("/sessions/{sid}", dependencies=[Depends(require_api_token)])
def patch_session(
    sid: str,
    body: dict | None = None,
    user: Principal = Depends(contract_user),
    session: Session = Depends(get_session),
) -> dict:
    """会话更新（P1 Task 6/8）：body.kb = 绑知识库（显式 null=解绑，经 scope 归属
    校验）；body.title = 改名（P1 推翻 P0 no-op——title 是普通字段）。
    登录适配（plan Task 4）：非 admin 只能改本人会话（跨用户 404 不暴露存在性）。"""
    cid = _resolve_sid(session, sid)
    conv = convs.get_conversation(session, cid) if cid is not None else None
    if conv is None:
        raise HTTPException(status_code=404, detail="not found")
    if not user.is_admin and conv.user_id != user.id:
        raise HTTPException(status_code=404, detail="not found")
    if body and "kb" in body:
        from app.services import scope

        kb = scope.resolve_kb(session, body["kb"], user) if body["kb"] else None
        convs.update_conversation_binding(session, conv, kb)
    if body and body.get("title"):
        conv.title = str(body["title"])[:255]
        session.commit()
    if body and "tool_mode" in body:
        # 工具权限三档（tool-permission-mode）：合法值写会话列，非法值 422
        tm = body["tool_mode"]
        if tm not in ("view", "ask", "allow"):
            raise HTTPException(status_code=422, detail="tool_mode 必须是 view/ask/allow")
        conv.tool_mode = tm
        session.commit()
    return {"ok": True}


@aiui_router.get("/api/knowledge")
def knowledge_list(
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """KB 列表（P1 Task 6：会话绑库的数据源；管理 blocks 页 = P2）。"""
    from app.db.models import KBFile
    from app.services import kb_service

    kbs = kb_service.list_kbs(session, user)
    out = []
    for k in kbs:
        n = session.scalar(
            select(sa_func.count()).select_from(KBFile).where(KBFile.kb_id == k.id))
        out.append({"id": k.id, "name": k.name, "description": k.description,
                    "file_count": n or 0})
    return {"kbs": out}


@aiui_router.post("/api/knowledge")
def knowledge_create(
    body: dict,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    from app.services import kb_service

    try:
        kb = kb_service.create_kb(
            session, name=str(body.get("name") or ""),
            description=str(body.get("description") or ""),
            embed_model=str(body.get("embed_model") or get_settings().default_embed_model),
            user_id=0 if user.is_admin else user.id)
    except (ValueError, kb_service.KbExistsError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"id": kb.id, "name": kb.name}


@aiui_router.delete("/api/knowledge/{name}")
def knowledge_delete(
    name: str,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    from app.api import ingest_tasks
    from app.services import kb_service, scope

    kb = scope.resolve_kb(session, name, user)  # 终审 C4：归属校验（他人/托管 → 404）
    if kb is None:
        raise HTTPException(status_code=404, detail="not found")
    # P1 终审 C1：与 /api/v1/kb/{name} 删库同源互斥——摄取中拒绝删除
    if ingest_tasks.has_active_for_kb(kb.id):
        raise HTTPException(status_code=409, detail="正在索引，请稍后再试")
    kb_service.delete_kb_obj(session, kb)
    return {"ok": True}


@aiui_router.delete("/sessions/{sid}", dependencies=[Depends(require_api_token)])
async def delete_session(
    sid: str,
    user: Principal = Depends(contract_user),
    session: Session = Depends(get_session),
) -> dict:
    """删除会话（async：conversation_service 顺带尽力清理 checkpointer）+ 清映射行。
    登录适配（plan Task 4）：非 admin 只能删本人会话（跨用户 404 不暴露存在性）。"""
    cid = _resolve_sid(session, sid)
    if cid is not None:
        conv = convs.get_conversation(session, cid)
        if conv is not None and not user.is_admin and conv.user_id != user.id:
            raise HTTPException(status_code=404, detail="not found")
    if cid is None or not await convs.delete_conversation(session, cid):
        raise HTTPException(status_code=404, detail="not found")
    drop_for_conversation(session, cid)
    session.commit()
    return {"ok": True}


# ── Task 5：POST /run 网关 ──────────────────────────────────────────────────


@aiui_router.post("/run", dependencies=[Depends(require_api_token)])
async def run_endpoint(payload: RunIn, session: Session = Depends(get_session),
                       user: Principal = Depends(contract_user)):
    """终审 C1：非 /api 前缀但触发 LLM 消耗与写库 → 显式 Bearer 校验（api_token 空
    = 本地开发鉴权关闭语义，放行）。登录适配终审 #1：身份贯穿 SSE——JWT 用户按
    本人身份执行（归属校验/新建归属/附件过滤），不再以 DEV_PRINCIPAL 兜底。"""
    from sse_starlette import EventSourceResponse

    from app.aiui.gateway import run_stream

    return EventSourceResponse(run_stream(payload, session, user=user),
                               media_type="text/event-stream")


# ── Task 6：welcome / cancel / feedback ────────────────────────────────────


@aiui_router.post("/welcome")
def welcome():
    """开场白（SSE：message + end 两帧；文案按 refs url 裁定不承诺点击跳转）。"""
    from sse_starlette import EventSourceResponse

    from app.aiui.manifests import WELCOME_MESSAGE

    def gen():
        yield {"data": json.dumps({"type": "message", "content": WELCOME_MESSAGE}, ensure_ascii=False)}
        yield {"data": json.dumps({"type": "end"})}

    return EventSourceResponse(gen(), media_type="text/event-stream")


@aiui_router.post("/cancel")
def cancel() -> dict:
    """P0 假应答；真取消（LangGraph astream 任务 cancellation）= P1。"""
    return {"ok": True}


@aiui_router.post("/api/feedback")
def feedback(
    body: dict,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """前端消息反馈持久化（P1 Task 8；前端逐字契约 useAiuiRuntime.ts:191：
    {session_id, message_id, value: 1|-1}）。session_id 双轨解析（int 或 UUID 映射）。"""
    from app.db.models import AiuiFeedback

    value = body.get("value")
    if value not in (1, -1):
        raise HTTPException(status_code=422, detail="value 必须为 1 或 -1")
    sid = str(body.get("session_id") or "")
    sid_resolved = sid
    if not sid.isdigit():
        from app.db.models import AiuiSessionMap

        row = session.get(AiuiSessionMap, sid)
        if row is None:
            raise HTTPException(status_code=404, detail="not found")
        sid_resolved = sid  # 反馈按前端标识原样存储（不换 int）
    # 终审 C3 minor：会话归属校验（digits/uuid 解析到会话后按 owner）
    conv = convs.get_conversation(session, _resolve_sid(session, sid) or 0) \
        if _resolve_sid(session, sid) is not None else None
    if conv is not None and not user.is_admin and conv.user_id != user.id:
        raise HTTPException(status_code=404, detail="not found")
    mid = str(body.get("message_id") or "")
    if not mid:
        raise HTTPException(status_code=422, detail="message_id 必填")
    row = session.get(AiuiFeedback, (sid, mid))
    if row is None:
        row = AiuiFeedback(session_id=sid, message_id=mid, value=value)
        session.add(row)
    else:
        row.value = value
    session.commit()
    return {"ok": True}


@aiui_router.post("/api/chat/attachments")
async def upload_attachment(
    request: Request,
    session: Session = Depends(get_session),
    user: Principal = Depends(get_current_user),
) -> dict:
    """聊天附件上传（前端逐字契约：multipart `file`+`session_id`，useAiuiRuntime.ts:170）。

    ≤attachment_max_mb；仅文档类可解析注入，图片存档占位。响应 attachment_id 供
    /run 的 attachment_ids 消费。"""
    from app.aiui.attachments import store

    s = get_settings()
    form = await request.form()
    up = form.get("file")
    if up is None or not hasattr(up, "read"):
        raise HTTPException(status_code=422, detail="缺少 file 字段（multipart）")
    data = await up.read()
    limit = s.attachment_max_mb * 1024 * 1024
    if (getattr(up, "size", None) or 0) > limit or len(data) > limit:
        raise HTTPException(status_code=413, detail=f"附件超过 {s.attachment_max_mb}MB 上限")
    return store(session, data, up.filename or "file",
                 up.content_type or "application/octet-stream",
                 user_id=0 if user.is_admin else user.id)


@aiui_router.post("/api/auth/ws-ticket")
def ws_ticket(user: Principal = Depends(get_current_user)) -> dict:
    """WS 握手单次票据（60s 过期，携带签发者身份——终审 C3）——避免 api_token
    出现在 WS URL/访问日志。"""
    from app.aiui.ws import create_ticket

    return {"ticket": create_ticket(user)}


# ── P1 Task 7：引用可点击（source 单次票据 + 文件源码端点）──────────────────

_source_tickets: dict[str, dict] = {}


def create_source_ticket(file_id: int) -> str:
    ticket = uuid.uuid4().hex
    now = time.time()
    _source_tickets[ticket] = {"file_id": int(file_id), "exp": now + 60}
    for k in [k for k, v in _source_tickets.items() if v["exp"] < now]:
        _source_tickets.pop(k, None)
    return ticket


def consume_source_ticket(ticket: str, file_id: int) -> bool:
    info = _source_tickets.pop(ticket, None)
    return (info is not None and info["file_id"] == int(file_id)
            and info["exp"] >= time.time())


@aiui_router.post("/api/auth/source-ticket")
def source_ticket(
    body: dict,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """签发文件源码预览票据（单次 60s；`<a>` 导航无 Bearer 头 → 票据即鉴权）。"""
    from app.db.models import KB, KBFile

    fid = body.get("file_id")
    try:
        f = session.get(KBFile, int(fid)) if fid is not None else None
    except (TypeError, ValueError):
        raise HTTPException(status_code=404, detail="not found") from None
    if f is None:
        raise HTTPException(status_code=404, detail="not found")
    kb = session.get(KB, f.kb_id)
    if not user.is_admin and kb is not None and kb.user_id not in (user.id, 0):
        raise HTTPException(status_code=404, detail="not found")  # 归属不暴露
    return {"ticket": create_source_ticket(f.id)}


@aiui_router.get("/api/aiui/source/{file_id}")
def source_download(file_id: int, ticket: str = "", session: Session = Depends(get_session)):
    """文件源码（票据即鉴权；单次重放拒绝）。"""
    from pathlib import Path

    from app.db.models import KBFile

    if not consume_source_ticket(ticket, file_id):
        raise HTTPException(status_code=401, detail="ticket 无效")
    f = session.get(KBFile, file_id)
    if f is None:
        raise HTTPException(status_code=404, detail="not found")
    p = Path(f.path)
    if not p.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(p, filename=f.filename)


# ── P1 Task 3：审批决策（REST）→ chat_resume 续跑 → WS 扇出 ─────────────────


async def _resume_response(pending: dict, decision: str, session: Session):
    """resume 响应构造（monkeypatch 点）。chat_resume 内部物化工具/bundle/checkpointer，
    409 = checkpoint 无待审轮（发起轮已被放弃/已处理）。

    终审 C2：前端 wire 决策名 approve/deny → ResumeIn 字面 approve/reject 映射。"""
    from app.aiui.gateway import _deps
    from app.api.chat import chat_resume
    from app.api.schemas import ResumeIn

    resume_decision = "approve" if decision == "approve" else "reject"
    return await chat_resume(
        body=ResumeIn(conversation_id=pending["conversation_id"], decision=resume_decision),
        run_id=pending.get("run_id"),  # run-ledger：复用发起轮同一 run 行
        **_deps(session))


async def _ws_resume_fanout(pending: dict, decision: str) -> None:
    """决策受理后异步续跑并扇出。**自管 session**——本任务在请求响应返回后运行，
    请求级 DI session 已被 teardown 关闭（实测踩坑：借用请求 session → 静默丢失）。
    _new_session 为测试注入点（monkeypatch 返回测试 session）。"""
    from app.aiui.gateway import ledger_wrap, translate_events
    from app.aiui.ws import manager, register_pending
    from app.db.base import get_session

    session = _new_session()
    from loguru import logger

    logger.info(f"[ws-resume] fanout start run={pending['run_id']} conv={pending['conversation_id']} decision={decision}")
    try:
        resp = await _resume_response(pending, decision, session)
        logger.info("[ws-resume] resume response ready")

        def on_approval(approval_id: str, _data: dict) -> None:
            # 二次审批：续跑轮再次命中名单 → 登记新 pending（同 run/会话/身份）
            register_pending(approval_id, run_id=pending["run_id"],
                             conversation_id=pending["conversation_id"],
                             session_id=pending["session_id"],
                             client_turn_id=pending.get("client_turn_id"),
                             user_id=pending.get("user_id", 0))

        import contextlib

        # aclosing（评审 Important 3）：发送异常时确定性关闭 wrapper（registry 出栈不赌 GC）
        async with contextlib.aclosing(ledger_wrap(translate_events(resp, pending["run_id"],
                                                    approval_mode="pause",
                                                    client_turn_id=pending.get("client_turn_id"),
                                                    on_approval=on_approval),
                                    run_id=pending["run_id"],
                                    session_id=pending["session_id"], session=session)) as events:
            async for ev in events:
                await manager.send_to_session(pending["session_id"], ev)
    except Exception as exc:
        from loguru import logger

        logger.warning(f"[ws-resume] resume fanout failed: {exc!r}")
        try:
            await manager.send_to_session(pending["session_id"],
                                          {"type": "run_error", "run_id": pending["run_id"],
                                           "error": str(exc)[:500]})
        except Exception:
            pass
    finally:
        session.close()


def _new_session():
    from app.db.base import get_session

    return next(get_session())


@aiui_router.post("/api/approvals/{approval_id}/{decision}")
async def approval_decide(
    approval_id: str,
    decision: str,
    body: dict | None = None,  # {reason, always?}——reason 记录用，always P1 忽略
    user: Principal = Depends(get_current_user),
) -> dict:
    """审批决策（前端 store.ts:528 逐字契约）。受理即返回，续跑帧异步扇出
    （fanout 自管 session——见 _ws_resume_fanout docstring）。"""
    import asyncio

    if decision not in ("approve", "deny"):
        raise HTTPException(status_code=404, detail="not found")
    from app.aiui.ws import pop_pending

    pending = pop_pending(approval_id)
    if pending is None:
        raise HTTPException(status_code=404, detail="approval 不存在或已处理")
    # 终审 C3：决策归属——仅发起 run 的用户本人或 admin
    if not user.is_admin and pending.get("user_id", 0) != user.id:
        raise HTTPException(status_code=404, detail="approval 不存在或已处理")
    pending.setdefault("client_turn_id", None)
    asyncio.create_task(_ws_resume_fanout(pending, decision))
    return {"ok": True}
