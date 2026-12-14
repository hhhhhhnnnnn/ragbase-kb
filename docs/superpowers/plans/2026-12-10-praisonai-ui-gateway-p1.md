# PraisonAIUI 接入 P1：WS 审批闭环 / 真取消 / 附件 / 会话绑库 / refs 可点击 / 反馈持久化 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 P0 网关（`app/aiui/`，已上线替代 web/）之上补齐交互闭环：WebSocket 通道打通工具审批（复用 M10b interrupt/resume）与真取消、聊天附件（文档类）、会话绑定知识库（rag 模式可用）、引用可点击（文件源码票据预览）、反馈持久化与会话改名。

**Architecture:** 新增 `/api/chat/ws`（FastAPI WebSocket，沿用前端 transports.ts 既有协议：subscribe/ping/chat/ask_response/chat_abort），**抽取 P0 `gateway.run_stream` 的帧翻译为通道无关核心**供 SSE/WS 双通道共用；审批复用 M10b `chat_resume` 路由函数（网关手动物化依赖的同款模式）；取消 = asyncio 任务取消 + 放弃轮落库语义；附件 = 新端点 + `message.attachments_json` 列（alembic）+ 上下文文本注入；refs 可点击 = 一次性票据 + 流式文件源码端点。

**Tech Stack:** FastAPI WebSocket + sse-starlette（既有）；SQLAlchemy 2.0 + alembic；pytest 8 + httpx + starlette TestClient.websocket；前端零改动为默认目标（协议字段照抄 transports.ts/protocol.ts 已实测形状）。

**Spec:**
- wire/WS 协议：`ui/praisonai-ui-frontend/src/chat-engine/transports.ts`（头部注释 = WS 消息/应答契约）与 `protocol.ts`（run_paused/approvalGate 消费字段，286-334 行已实测）
- v1 帧语义：`app/api/chat.py` 模块 docstring；P0 网关与裁定：`docs/superpowers/plans/2026-12-10-praisonai-ui-gateway.md` + 账本 `.superpowers/sdd/2026-12-10-praisonai-ui-gateway.md/progress.md`
- 审批语义：`docs/specs/2026-12-08-m10b-approval-design.md`（M10b interrupt/resume + chat_resume 契约）
- 前端契约表：`ui/praisonai-ui-frontend/README-EXTRACT.md`

## Global Constraints

- **纯增量延续 P0**：不改 chat.py / conversations.py / security.py / 既有函数语义；`main.py` 增量点 = 注册 WS 路由与附件路由两处。
- **前端零改动为默认目标**：所有 wire 字段逐字照抄 `transports.ts`/`protocol.ts`；若探察发现字段与预期不符，以探察实测为准并在账本裁定，不猜。
- **契约路径逐字固定（新增，Task 0 实测校准）**：`/api/chat/ws`、`/api/auth/ws-ticket`、`/api/chat/attachments`（multipart：字段 `file`+`session_id`；响应 `{attachment_id|id, filename, content_type, size}`）、`/api/approvals/{approval_id}/{approve|deny}`（审批决策是 **REST**，body `{reason, always?}`，不是 WS ask_response）、`/api/knowledge`、`/api/auth/source-ticket`、`/api/aiui/source/{file_id}`、`/api/feedback`（body `{session_id, message_id, value: 1|-1}`）；P0 既有契约不变。
- **WS 帧字段（transports.ts 实测）**：chat = `{type:'chat', content, session_id, agent_name, attachment_ids, client_turn_id, regenerate?}`（正文字段是 **content** 非 message）；ask_response = `{type:'ask_response', response, session_id, run_id}` → `{type:'ask_response_ack'}`；chat_abort = `{type:'chat_abort', run_id}` → `{type:'chat_abort_result', status, run_id}`；subscribe = `{type:'subscribe', session_ids:[...]}` → `{type:'subscribed'}`；ping → `pong`。ragbase 无 ask（提问）语义：ask_response 一律 ack（防 UI 卡），审批决策走 REST approvals。
- **反馈标识映射**：前端点赞的 message.id 是前端本地标识（流式回复无后端 message.id）——反馈持久化用独立表 `aiui_feedback(session_id, message_id, value)` 原样存储，不强行映射 Message 行（**偏离 P0 计划的 Message.feedback 列设计**）。
- **鉴权**：`/api/*` 走全局守卫不变；WS 握手用 `?ticket=`（单次票据）优先、`?token=` 兜底（transports.ts 原生行为，token 不再出现在非 WS URL）；`/api/aiui/source/{file_id}` 仅票据放行（`<a>` 导航无 Bearer 头）。
- **审批语义不变**：名单外 calls 一并暂缓、批准=全执行、拒绝=名单内拒绝文本；resume 走 M10b `chat_resume` 同一实现（assistant 单行落库）；SSE 通道保持 P0 提示行为不回归。
- **取消语义 = 放弃轮**：取消轮按 P0 放弃轮处理（仅 user 行落库，assistant 不落库），前端 `run_cancelled` 收尾。
- **附件边界**：仅文档类（复用 rag loaders 可解析格式）；图片存档不入模型并返回明确提示文本；单附件 ≤10MB、注入上下文截断 8000 字符。
- **检查点**：沿 P0 既有约定——各任务以账本记录代替 git commit，最终由用户统一 commit。

## Review Focus

1. **WS 断连的 run 生命周期**：客户端断连后正在 astream 的 run 必须被取消并按放弃轮落库（不泄漏 LoopRunner/MCP bundle）→ 测试钉住"断连后 checkpointer 无悬挂任务、bundle 关闭"。
2. **审批挂起期间的多会话并发**：同一连接切会话/多连接同会话，run_paused 只发给发起 run 的会话订阅者；ask_response 带错 run_id 必须被忽略且不误 resume → 测试钉住。
3. **附件注入的注入面**：附件内容进入 user 消息上下文，必须与用户输入有明确分隔标记且截断上限生效（超长附件不撑爆 prompt）→ 测试钉住截断与分隔。
4. **票据一次性**：source-ticket/ws-ticket 用后即失效，重放同 ticket 必须 401/404 → 测试钉住重放。
5. **rag 模式在未绑库会话上的失败面**：选「知识库问答」但会话无绑定 → 必须返回明确错误引导绑库，不得静默空检索或 500 → 测试钉住。

---

### Task 0: 探察与协议抄录（半天，先做，只读）

**Files:** 只读探察，不改代码；结论写进账本。

- [ ] **Step 1**: WS 协议逐字段抄录：`transports.ts` 全文（含 chat 帧字段名 message/agent_name/session_id/client_turn_id/attachments、chat_abort、ask_response、subscribe、事件扇出按 session_id、run_id/client_turn_id 回显约定），写进账本。
- [ ] **Step 2**: 审批应答路径：`store.ts`/`useAiuiRuntime.ts` 中 approval 决策 → `respondAsk(sessionId, runId, response)` 的 response 字符串取值（预期 'approve'/'deny' 或 approve/deny）；`canAnswerAsk` 条件；写进账本。
- [ ] **Step 3**: 附件链路探察：前端 attachment 上传的端点期望（grep `attachments`、`upload`）；SendArgs.attachmentIds 如何产生；chat 帧里附件字段形状（{id,name,content_type}?）；写进账本。
- [ ] **Step 4**: `chat_resume`（app/api/chat.py）与 `chat()` 的依赖清单比对，确认 WS 侧可手动物化的最小集合；`LoopRunner`/bundle 在 resume 路径的生命周期（M10b 终审 I-1 纪律）；写进账本。
- [ ] **Step 5**: pytest 环境：starlette TestClient.websocket 可用性确认；写进账本。

---

### Task 1: WS 通道骨架（握手 + subscribe/ping/ack + 会话扇出）

**Files:**
- Create: `app/aiui/ws.py`（连接管理器 + WS 端点骨架）
- Modify: `app/main.py`（注册 WS 路由，纯增量两处之一）
- Modify: `app/aiui/ui_routes.py`（`POST /api/auth/ws-ticket`：单次票据，签发需全局鉴权通过）
- Test: 追加 `tests/api/test_aiui_ws.py`

**Interfaces:**
- Produces: `ws.Manager`——`register(session_ids, ws) -> conn`、`unregister(conn)`、`send_to_session(session_id, event: dict)`（不在线则丢弃，不报错）；`ws_ticket.create(conversation_user_id) -> str`（单次，60s 过期）。
- Consumes: `security.get_current_user`（ticket 签发鉴权）；settings.api_token。

- [ ] **Step 1: 写失败测试**：① ws-ticket 签发需鉴权（无 token 401）；② `/api/chat/ws?ticket=<一次>` 握手成功且 `{"type":"ping"}` → `{"type":"pong"}`；③ `{"type":"subscribe","session_ids":["a","b"]}` → `{"type":"subscribed"}`；④ 第二次重放同 ticket 握手被拒（1008 关闭码）；⑤ 错误 ticket 拒绝；⑥ `Manager.send_to_session` 只送达订阅者。
- [ ] **Step 2**: 跑 FAIL（模块缺失）。
- [ ] **Step 3**: 实现（票据存内存 set，进程内单机语义；握手校验顺序 ticket→token 兜底；每连接持订阅集）。
- [ ] **Step 4**: PASS → 全量 pytest → 账本检查点。

---

### Task 2: 翻译器抽取 + WS chat 全流

**Files:**
- Modify: `app/aiui/gateway.py`（抽 `translate_stream(resp, run_id) -> async iterator of wire dict`：run_stream 的消费/翻译主体参数化；SSE `run_stream` 改为薄壳——行为不变，P0 测试不改动地保持绿）
- Modify: `app/aiui/ws.py`（`{"type":"chat", message, session_id, agent, client_turn_id}` → 复用 `resolve_for_session` + `_deps` + `chat()` → `translate_stream` → 事件逐帧 `send_to_session`，事件补 `run_id` 与 `client_turn_id` 回显）
- Test: `tests/api/test_aiui_ws.py` 追加

**Interfaces:**
- Consumes: Task 1 Manager；gateway `_chat_response`/`_deps`（monkeypatch 点沿 P0）。
- Produces: `gateway.translate_stream(resp, run_id, client_turn_id=None, on_terminal=None)`——SSE/WS 双通道共用；WS chat 帧处理入口 `ws.handle_chat(conn, payload)`。

- [ ] **Step 1: 写失败测试**（monkeypatch `_chat_response` 沿 P0 替身模式）：① WS chat → 收到 `run_started`（含 run_id、client_turn_id 回显）→ token → `run_completed`（content 全文）；② 翻译行为与 SSE 通道一致（refs 先于 token、error 截断——用同一 FAKE_V1 断言两通道产物等价）；③ 流结束连接保持可用（可再 chat 一轮）。
- [ ] **Step 2**: 跑 FAIL。
- [ ] **Step 3**: 实现（重构以 P0 现有 aiui 测试全绿——41 项——为约束；只许改 `run_stream` 为薄壳，不许动测试）。
- [ ] **Step 4**: PASS（P0 全量 + 新增）→ 账本检查点。

---

### Task 3: 审批闭环（run_paused + REST approvals → chat_resume）

**Files:**
- Modify: `app/aiui/gateway.py`（translate_stream 增审批分支：v1 `approval_required{calls}` → wire `run_paused {extra_data:{type:'approval_required', id: <服务端签发的 approval_id>, tool_name, arguments, description, tool_call_id?}, pause_type:'approval_required'}` 且**停止推流、保持 run 挂起**——挂起登记 `ws.pending[approval_id] = {run_id, conversation_id, session_id}`（refs 快照不必存：chat_resume 自行从 checkpoint 读）
- Modify: `app/aiui/ui_routes.py`（`POST /api/approvals/{approval_id}/{approve|deny}`，全局鉴权内，body `{reason, always?}` 忽略可选字段 → 查 `ws.pending` → 手动物化依赖调 `app.api.chat.chat_resume(ResumeIn(conversation_id, decision), user=DEV_PRINCIPAL, ...)` → 续跑流经 translate_stream 推回该 run 的会话订阅者 → 200 `{"ok":true}`；pending 未命中 → 404）
- Modify: `app/aiui/ws.py`（`ask_response` 一律回 `ask_response_ack`——ragbase 无 ask 语义，审批决策在 REST）
- Test: 追加

**Interfaces:**
- Consumes: M10b `chat_resume`（ResumeIn{conversation_id, decision:'approve'|'reject'}；409=无 pending；approval_snapshot=refs list）；Task 1 Manager。
- Produces: WS 审批全链路：前端 approvalGate UI（零改动，决策 POST approvals）→ resume 续跑帧按 run_id 扇出。

- [ ] **Step 1: 写失败测试**：① approval_required → 收到 run_paused（extra_data 含服务端签发 id/tool_name/arguments）且连接保持可用；② `POST /api/approvals/{id}/approve` → 该会话订阅者收到 tool_call_started → token → run_completed，且 conversation 恰一条 assistant 行（M10b 单行语义）；③ deny → 模型收到拒绝文本继续作答；④ 未知 approval_id → 404 且无 resume 副作用；⑤ always 字段被接受忽略（200）；⑥ SSE 通道 P0 提示行为不回归（P0 测试保持绿）。
- [ ] **Step 2**: 跑 FAIL。
- [ ] **Step 3**: 实现（resume 依赖物化沿 `_deps` 模式；pending 登记含过期清理）。
- [ ] **Step 4**: PASS → 账本检查点。

---

### Task 4: 真取消（chat_abort）

**Files:**
- Modify: `app/aiui/ws.py` + `gateway.py`（chat 启动时登记 `asyncio.Task`；`{"type":"chat_abort","run_id"}` → `task.cancel()` → 应答 `{"type":"chat_abort_result","status":"ok","run_id"}`；取消失败/未知 run_id → `status:"not_found"`）
- Test: 追加

**Interfaces:**
- Consumes: Task 2 的 run→task 登记表；Global Constraint 取消语义=放弃轮。
- Produces: 取消后内层 `chat._gen` finally 落库路径被触发（部分回答保留语义不变——v1 error/done 收口逻辑已处理），前端 `run_cancelled` 由翻译层在 CancelledError 时发出（`translate_stream` 捕获 `asyncio.CancelledError` → `run_cancelled` 帧 → 再 raise 传播）。

- [ ] **Step 1: 写失败测试**：① 慢速替身流（首 token 后挂起）→ chat_abort → 收到 chat_abort_result + run_cancelled；② 连接关闭模拟断连 → 内层 aclose 被调用（沿 I1 aclosing 语义）且无异常外泄。
- [ ] **Step 2**: 跑 FAIL。
- [ ] **Step 3**: 实现。
- [ ] **Step 4**: PASS → 账本检查点。

---

### Task 5: 聊天附件（文档类，契约端点 /api/chat/attachments）

**Files:**
- Create: `app/aiui/attachments.py`（上传/存储/抽取）
- Create: `migrations/versions/<rev>_message_attachments.py`（`message.attachments_json JSON NULL`）
- Modify: `app/db/models.py`（Message 增列，增量）、`app/aiui/ui_routes.py`（`POST /api/chat/attachments` multipart：字段 `file` + `session_id`；≤10MB、可解析才收；响应 `{"attachment_id": "...", "filename": ..., "content_type": ..., "size": n}`——前端读 attachment_id ?? id，useAiuiRuntime.ts:176）、`app/aiui/gateway.py`（RunIn.attachment_ids 消费：抽取文本 → 注入 user 消息上下文前缀）、`app/core/config.py`（`attachment_max_chars: int = 8000`）
- Test: `tests/api/test_aiui_attachments.py`

**Interfaces:**
- Produces: `attachments.store(data: bytes, name: str) -> dict(attachment_id,filename,content_type,size,path)`；`attachments.extract(ids) -> str`（拼接 `[附件1: filename]\n<内容>` 块，超 8000 字符截断加省略标记）；注入格式：附件块与用户输入间用 `---附件内容结束---` 分隔。
- Consumes: `app/rag/loaders` 既有解析（图片 → 不解析、注入占位提示「（图片暂不支持识别，已存档）」）。

- [ ] **Step 1: 写迁移文件**（down_revision 接当前 head）。
- [ ] **Step 2: 写失败测试**：① 上传 txt → 200 返回 {id,name,content_type}；② /run 带 attachment_ids → FakeChat captured 首条 user 消息含 `[附件1: a.txt]` 与文件内容；③ 8000 字截断生效；④ 图片 → 注入占位提示；⑤ 超限 → 413；⑥ user 行落库含 attachments_json（刷新历史 `attachments` 字段恢复——fromHistory 已消费该字段，protocol.ts:608-619）。
- [ ] **Step 3**: 跑 FAIL → 实现 → PASS。
- [ ] **Step 4**: 全量 → 账本检查点。

---

### Task 6: 会话绑知识库 + rag 模式可用

**Files:**
- Modify: `app/aiui/ui_routes.py`（`PATCH /sessions/{sid}` 增可选 `kb` 字段：字符串=绑名/显式 null=解绑，经 `scope.resolve_kb` 归属校验 → `conversation_service.update_conversation_binding`；`GET /api/knowledge` → KB 列表 `{kbs:[{id,name,description,file_count}]}`；`POST /api/knowledge`/`DELETE /api/knowledge/{name}` 薄桥接既有 KB 服务——纯增量调用）
- Modify: `app/aiui/gateway.py`（agent=知识库问答 且会话无绑定 → 直接 `run_error {"error":"该会话未绑定知识库，请先在会话设置中选择知识库"}`，不进 chat()）
- Test: 追加 `tests/api/test_aiui_sessions.py`（或并入 gateway 测试）

**Interfaces:**
- Consumes: `scope.resolve_kb(session, name, user)`、`conversation_service.update_conversation_binding(session, conv, kb)`、KB 服务（`app/services/kb_service.py` 既有，P0 未动）。
- Produces: 绑定会话 + rag 模式 = 检索真实命中；refs 帧可见（P0 翻译已支持）。

- [ ] **Step 1: 写失败测试**：① PATCH {kb:"部署库"}（admin 有库）→ 200 且 GET /api/sessions 该会话…（title 不变）；② 绑定后 /run agent=知识库问答 → chat() 收到 kb 绑定（spy captured conv.kb_id）；③ 未绑库选 rag agent → run_error 含"未绑定知识库"；④ 跨用户 KB 名 → 404（resolve_kb 归属）；⑤ 解绑 null → 闲聊。
- [ ] **Step 2**: 跑 FAIL → 实现 → PASS。
- [ ] **Step 3**: 全量 → 账本检查点。

---

### Task 7: 引用可点击（票据预览）+ 翻译器小收编

**Files:**
- Modify: `app/aiui/ui_routes.py`（`POST /api/auth/source-ticket`：body {file_id} → 校验 file 归属（经 KB scope）→ 单次票据；`GET /api/aiui/source/{file_id}?ticket=` → FileResponse 原文件，票据一次性）
- Modify: `app/aiui/gateway.py`（refs 翻译增 `url = f"/api/aiui/source/{file_id}?ticket={...}"`——票据在翻译时按 file 逐个签发；同 url 去重逻辑保留；**收编终审 Minor：历史 references 补 score，抽 `_ref_to_wire(r, ticket=None)` 公共函数**；**收编 Minor：同名工具 FIFO 配对**——open_tools 改 name→deque）
- Modify: `app/aiui/ui_routes.py` history references 复用 `_ref_to_wire`
- Test: 追加

**Interfaces:**
- Produces: `source_tickets.create(file_id, user_id) -> str`（60s 单次）；`_ref_to_wire(ref) -> {name,title,url?,score}`。
- Consumes: File 记录归属链（file→kb→scope）。

- [ ] **Step 1: 写失败测试**：① refs 帧 → references[0].url 含 `/api/aiui/source/{file_id}?ticket=`（**同步改断 P0 `test_refs_translation` 的 no-url 断言**——该裁定由本任务推翻，账本记录）；② GET 该 url 200 返回文件字节（Content-Type 正确）；③ 重放同 ticket → 401；④ 错归属 file 的票据签发 → 404；⑤ 历史 references 含 score；⑥ 同名工具两次 call → 两个不同 tool_call_id 成对完成。
- [ ] **Step 2**: 跑 FAIL → 实现 → PASS。
- [ ] **Step 3**: 全量 → 账本检查点。

---

### Task 8: 反馈持久化 + 会话改名

**Files:**
- Create: `migrations/versions/<rev>_aiui_feedback.py`（新表 `aiui_feedback(session_id String(64), message_id String(64), value SmallInteger, create_time, PK(session_id, message_id))`——**偏离 P0 计划的 Message.feedback 列**：前端点赞的 message.id 是前端本地标识（流式回复不经后端 message.id，Global Constraint 已裁定），原样持久化；`value` 用 sa.SmallInteger + nullable=False 与模型逐属性对齐（P0 漂移守卫教训））
- Modify: `app/db/models.py`（AiuiFeedback 增类，增量）、`app/aiui/ui_routes.py`（`POST /api/feedback` body `{session_id, message_id, value: 1|-1}`——**实测形状 useAiuiRuntime.ts:191**：非法 value → 422；session 无法解析（非 int 且无映射）→ 404；成功 upsert → `{"ok":true}`（永不 403——P1 反馈已实现）。`PATCH /sessions/{sid}` {title} → title 非 null 时真改名 `conv.title = title`——**推翻 P0 no-op 裁定**）
- Test: 追加

**Interfaces:**
- Produces: 反馈持久化（前端乐观 UI 不回滚；P1 只做持久化，不做读取端点）；改名真生效（列表 title 变化）。

- [ ] **Step 1: 写迁移文件 + 失败测试**：① feedback value=1 → aiui_feedback 行存在；② value=0 → 422；③ session 无映射且非 int → 404；④ 同 (session,message) 重复提交 → upsert 覆盖；⑤ PATCH title → 列表 title 变化；⑥ title null（不带字段）→ 不改。
- [ ] **Step 2**: 跑 FAIL → 实现 → PASS。
- [ ] **Step 3**: 全量 → 账本检查点。

---

### Task 9: 端到端验收（真实服务 + 浏览器清单）

- [ ] `sync_aiui_ui.py`（如前端有改动则重建；默认零改动跳过）→ 重启 uvicorn → 浏览器 `http://127.0.0.1:8900/chat`：
  1. WS 接管：右上角不再显示 "Using HTTP"（WS 握手成功）；
  2. **审批卡实测**：配置 approval_tools 含 web_search → agent 模式触发搜索 → 前端原生 approvalGate 卡出现 → 批准 → 工具执行继续作答 → 落库单行；拒绝路径同样实测；
  3. **取消实测**：长回答进行中点停止 → run_cancelled → 历史中该轮为放弃轮；
  4. **附件实测**：上传 txt 提问内容 → 回答引用附件内容；图片上传 → 占位提示；
  5. **rag 实测**：绑库会话选知识库问答 → 流式回答 + 引用 chip 可点击打开源文件；未绑库选 rag → 明确错误提示；
  6. **反馈实测**：点赞 → 重启后 DB 值仍在；改名 → 列表即时变化；
  7. SSE 回退仍可用（模拟 WS 失败场景可跳过，pytest 已钉）。
- [ ] 清单结果写进账本；检查点 `test(aiui-p1): e2e acceptance`。

## 风险与对策

| 风险 | 对策 |
|---|---|
| WS 事件扇出与 SSE 帧序语义漂移 | Task 2 强制双通道同 FAKE_V1 等价断言；translator 单一实现 |
| resume 在 WS handler 中的 bundle/LoopRunner 生命周期 | 沿 M10b 终审 I-1 纪律 + P0 `_deps` 物化模式；Task 3 测试断言 assistant 单行 |
| CancelledError 在 aclosing/finally 中的传播路径 | Task 4 专测断连与 abort 两条路径；translate_stream 只在捕获点发 run_cancelled 后 re-raise |
| 附件内容撑爆 prompt / 注入分隔混乱 | Global Constraint 截断 8000 + 明确分隔标记；Task 5 测试钉住 |
| 票据重放/越权 | Task 7 重放 401 + 归属 404 双测试；票据内存单次 set（进程内） |
| alembic 两列迁移与 create_all 漂移 | 沿 P0 教训：列 nullable 等属性与模型逐一对齐，test_baseline_matches_create_all 守卫 |

## 时间线（1 名熟悉 ragbase 的后端）

D1 Task 0+1；D2 Task 2；D3 Task 3；D4 Task 4+5；D5 Task 6+7；D6 Task 8+9 → **P1 约 6 个工作日**。P2 远期（KB 管理 blocks 页、检索可视化 thinking、多用户 aiui 桥接、图片 vision）不在本计划。
