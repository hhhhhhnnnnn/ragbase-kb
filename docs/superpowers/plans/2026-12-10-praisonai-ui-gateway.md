# PraisonAIUI 前端接入 ragbase（网关式）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 ragbase 内新增 `app/aiui` 网关包（v1 SSE 帧 → PraisonAIUI wire 事件翻译 + 会话桥接 + 静态伺服 + api_token 鉴权桥接），使 `ragbase/ui/`（PraisonAIUI 前端，自 Langchain-Chatchat 仓库迁入）**完全替代** `web/` 现有前端；登录暂不做（走官方 api_token 主密钥通道，服务端注入）。

**Architecture:** 纯增量 `app/aiui/` 包。`POST /run` 网关**直接调用既有 chat 路由函数**（手动物化依赖），消费其 `EventSourceResponse.body_iterator` 的 v1 帧并翻译为 aiui wire 事件；`/api/*` 契约 REST 桥接到现有 conversations/message 服务（uuid→int 会话映射表，alembic 迁移新增）；前端静态产物由 SPA 注入伺服（打样代码来自 Langchain-Chatchat 仓库 `praisonai-ui-frontend/` 的 chatchat 适配器，其中 static_ui 协议已端到端验证）。

**Tech Stack:** FastAPI + sse-starlette + SQLAlchemy 2.0 + alembic（ragbase 既有）；pytest 8 + httpx（dev extra）；前端 React 19 + Vite 7。

**Spec:** 前端契约表 `ui/README-EXTRACT.md`（迁入后路径；打样副本现位于 `D:\GithubDevelop\Langchain-Chatchat\praisonai-ui-frontend\README-EXTRACT.md`）；wire 语义 `ui/src/chat-engine/{protocol,transports}.ts`；v1 帧语义 `app/api/chat.py` 模块 docstring；本计划自含翻译映射表。

## Global Constraints

- aiui 契约路径**逐字固定**：`/api/shell/manifest`、`/api/pages`、`/api/status`、`/api/health`、`/api/sessions`、`/api/chat/history/{sid}`、`/agents`、`/api/agents/definitions`、`/starters`、`/welcome`、`/run`、`/cancel`、`/api/feedback`。
- wire 事件逐字固定：`run_started` → [`references`] → `token`* → `run_completed`（`content` 必须为全文）；异常 `run_error`。
- **纯增量**：不修改 chat.py / conversations.py / security.py / 任何既有函数；`main.py` 仅两处增量（注册 aiui + web mount 加开关）。
- **路由顺序硬约束**：aiui 的 SPA 兜底路由必须注册于 `app.mount("/", StaticFiles(directory=web/dist, html=True))` **之前**；"替代 web" 定位下 web mount 由配置开关 `web_mount`（默认 False）控制。
- **鉴权裁定（用户指令：登录暂不做）**：config.yaml 设 `api_token`（主密钥）→ 全局 `get_current_user` 依赖放行为合成 admin `Principal(id=0)`；服务端把该 token 注入前端存储（启动 HTML 注入脚本），前端既有机制自动携带。**安全代价入账本**：任何能打开页面者可见 token，等价于无鉴权，仅限 localhost/内网部署；未来收紧只换注入方式。
- `/api/*` 契约路径在 api_token 缺失时必须保持 **401**（全局鉴权行为不回归）；`/starters` `/run` `/cancel` `/welcome` `/agents` `/sessions` 不带 /api 前缀，天然豁免。
- `done{message_id}` 恒为 v1 末帧；`approval_required`（待审批轮）在 P0 网关呈现为**可见的 assistant 提示**（SSE 通道无审批应答能力，完整闭环 = P1 WS 通道），不得静默吞掉。
- 前端 `session_id` 是客户端生成的 UUID 字符串，ragbase 主键是 **int 自增**——翻译层必须落 `aiui_session_map` 映射表（alembic 迁移新增，只增）。
- refs 翻译必须核对 `retrieval_service.to_refs` 的实际字段名并映射出前端渲染所需的 `name` 与 `url`（打样教训：缺这两个字段引用不可点击）。

## Review Focus

1. **路由顺序**：aiui 兜底若落在 web mount 之后，`/chat` 会被旧前端 dist 吃掉 → 测试钉住 `GET /chat` 返回注入 HTML（`data-aiui-shell="react"`）。
2. **鉴权双向**：无 token 时 `/api/sessions` 必须 401（全局鉴权不回归）；带 `Authorization: Bearer <api_token>` 必须 200；`/api/v1/conversations` 既有 401 行为不变 → 测试双向钉住。
3. **v1→aiui 翻译顺序**：`run_started` 首帧、`done` 场景 `run_completed` 恒末帧、`error` 场景 `run_error` 且**其后不得再有任何帧**（v1 的 error 后还有 done 帧，翻译层必须截断）；pending approval 场景必须产生可见 assistant 提示帧 → 测试逐条钉住。
4. **refs 字段名**：按 `to_refs` 实际输出核对（实现者第一步打印真实形状），断言翻译结果含 `name`/`url`。
5. **uuid→int 映射**：同一 UUID 的多次 `/run` 必须落在同一 conversation（映射表命中），且 `/api/sessions` 列表不产生重复标题会话 → 测试钉住。

---

## 背景与现状（实施者必读）

### ragbase 侧（全部已核实）

| 事实 | 位置 | 对适配的意义 |
|---|---|---|
| v1 SSE 帧协议：`{event, data}` 双字段（`delta`/`refs`/`no_hit`/`tool_call{name,args}`/`tool_result{name,result}`/`error{detail}`/`done{message_id,pending_approval}`/`approval_required{calls}`/`mcp_warning`），**done 恒末帧**，error 后仍落库并补 done | `app/api/chat.py` `_gen()` | 翻译映射表见 Task 5 |
| chat 端点 `POST /api/v1/chat`（`ChatIn: query/conversation_id/mode/top_k/score_threshold`）返回 `EventSourceResponse`；**user 消息即时落库**；mode ∈ rag / agent_with_kb / agent；KB 解析自 conversation 绑定 | `app/api/chat.py:216-279`、`app/api/schemas.py` | 网关直接调用路由函数（依赖手动物化），零改动复用 |
| `chat()` 是可直接调用的路由函数，依赖 `get_session/get_embedder/get_store_factory/get_llm` 均为 FastAPI 依赖生成器/函数，可手动物化 | `app/api/chat.py:217-224`、`app/api/deps.py` | Task 5 Step 1 探察每个依赖的物化方式 |
| Conversation：int 主键 / title / kb_id / user_id（0=系统托管）/ summary；Message：**user 与 assistant 分行**，content Text 无列宽限制，refs_json / tool_calls_json 结构化 | `app/db/models.py:65-85` | 历史桥接天然简单；无 4096 截断问题 |
| conversations API 全套 + `conversation_service`（list 带 principal 过滤：admin 见全部；create 带 user_id；delete 为 **async** 且清理 checkpointer） | `app/api/conversations.py`、`app/services/conversation_service.py` | REST 桥接薄层 |
| 鉴权：全局 `dependencies=[Depends(get_current_user)]`；仅拦 `/api/*`；**`api_token` 主密钥旁路 → 合成 admin `Principal(id=0)`**；非 /api 路径豁免 | `app/main.py:50`、`app/security.py:74-80`、`app/core/config.py`（api_token 字段） | "暂不做登录"的官方通道（Task 3） |
| 静态：`web/dist` 存在时挂载 `"/"`（html=True）**吃掉一切未匹配 GET** | `app/main.py:64-67` | Task 2 的顺序硬约束与 web_mount 开关 |
| alembic 迁移化 init_db；alembic 骨架存在 → 新表必须走迁移 | `app/db/base.py:69-99` | Task 3 的映射表迁移 |

### 前端侧（已端到端打样验证）

打样实现：`D:\GithubDevelop\Langchain-Chatchat\libs\chatchat-server\chatchat\server\aiui\`（static_ui 的 SPA 注入/守卫逻辑可直接移植；chat_adapter 的 kb_chat 耦合部分**不迁移**，ragbase 走网关翻译）。前端源码：`D:\GithubDevelop\Langchain-Chatchat\praisonai-ui-frontend\`（依赖已验证可装：Node 24 + `npm_config_cache` 重定向 + `npm ci --ignore-scripts`）。

### File Structure（新建文件总览）

```
ui/                                  # 前端源码整体迁入（自 Langchain-Chatchat/praisonai-ui-frontend 复制）
app/aiui/
├── __init__.py                      # aiui_router 汇总
├── manifests.py                     # MANIFEST / AGENTS(=三模式映射) / STARTERS / WELCOME
├── ui_routes.py                     # 契约 REST 端点（manifest/pages/status/health/sessions/history/agents/starters/welcome/cancel/feedback）
├── gateway.py                       # POST /run：调 chat() 路由函数 + v1→aiui 帧翻译
├── static_ui.py                     # 移植自打样（SPA 注入 + immutable + JSON 404 守卫）
├── session_map.py                   # uuid→conversation_id 映射（表操作）
└── deps.py                          # 手动物化 get_session/embedder/store_factory/llm + DEV_PRINCIPAL
app/aiui_static/                     # 前端构建产物（sync 脚本落盘；gitignore）
migrations/versions/xxxx_aiui_session_map.py   # 映射表迁移
scripts/sync_aiui_ui.py              # ui/ 构建 → app/aiui_static
tests/api/test_aiui_gateway.py       # 全部测试
```

修改：`app/main.py`（注册 aiui 路由与静态 + web mount 加 `web_mount` 开关）；`app/core/config.py`（`web_mount: bool = False`；api_token 已存在则只写文档）；`config.example.yaml`（补 api_token/web_mount 注释）。`.gitignore` 增补 `app/aiui_static/`。

---

### Task 0: 探察与冲突排查（半天，先做）

**Files:** 只读探察，不改代码。

- [ ] **Step 1**: 路由冲突 grep：`/run /agents /sessions /starters /welcome /cancel /api/shell /api/chat/history` 在 `app/` 下无既有定义（预期无冲突；ragbase 顶层前缀是 `/api/v1/*`，aiui 契约用 `/api/*` 但不同子路径，逐一确认）。
- [ ] **Step 2**: 读 `app/api/deps.py`，确定 `get_embedder/get_store_factory/get_llm` 三个依赖的物化方式（普通函数 or 生成器；生成器用 `next()`），把结论写进 `app/aiui/deps.py` 的 docstring（该文件 Task 1 创建）。
- [ ] **Step 3**: 读 `app/services/retrieval_service.py` 的 `to_refs`，**打印真实 refs 字段名**（预期含 name/url 之类），写进账本。
- [ ] **Step 4**: 读 `ui/src/lib/auth.ts` 与 `TokenGate.tsx`（迁入后路径），确认前端 token 的存储 key 与注入方式（sessionStorage key 名），写进账本。
- [ ] **Step 5**: 确认 pytest 环境：ragbase/.venv 是否有 pytest+httpx；确认测试如何构建 app（`create_app()` 直连 or 依赖覆盖）。

---

### Task 1: aiui 包骨架 + 清单/静态配置端点

**Files:**
- Create: `app/aiui/__init__.py`、`manifests.py`、`ui_routes.py`（本任务先挂 manifest/pages/status/health/starters/agents）
- Create: `tests/api/test_aiui_gateway.py`

**Interfaces:**
- Produces: `aiui.aiui_router: APIRouter`；`manifests.MANIFEST/AGENTS/STARTERS/WELCOME_MESSAGE`。
- **AGENTS = 三模式映射**（前端智能体选择器 → ChatIn.mode）：`[{name:"知识库问答",mode:"rag"},{name:"知识库+智能体",mode:"agent_with_kb"},{name:"通用智能体",mode:"agent"}]`。

- [ ] **Step 1: 写失败测试**（app fixture：`create_app()` 前设置环境使 web/dist 缺省；断言 `/api/shell/manifest` 200 且逐键：`sdk==1`、`pages[0].id=="chat"`、`legacy.viewsBase=="/plugins/views/"`；`/agents` 返回 3 个 agent 且含 `mode` 字段——前端只用 name/description，mode 供 /run 用）。
- [ ] **Step 2**: 跑 FAIL（模块缺失）。
- [ ] **Step 3**: 实现（manifest 精简为 chat 单页，`title:"对话"`，其余字段照抄打样样本 `Langchain-Chatchat/praisonai-ui-frontend/dev/mock-manifest.json`）。
- [ ] **Step 4**: PASS → 保存检查点（本仓库无 git 则以文件保存为准；有 git 则 commit `feat(aiui): gateway skeleton`）。

---

### Task 2: 鉴权桥接（api_token + 前端注入）+ 静态伺服 + main.py 接线

**Files:**
- Create: `app/aiui/static_ui.py`（移植打样 `Langchain-Chatchat/libs/chatchat-server/chatchat/server/aiui/static_ui.py`，改 3 点：boot JSON 版本取 ragbase `__version__`、注入脚本额外写 token、目录默认 `app/aiui_static`）
- Modify: `app/main.py`（create_app 内：aiui include_router + register_aiui_static + 兜底路由**注册于 web mount 之前**；web mount 包进 `if get_settings().web_mount:`）
- Modify: `app/core/config.py`（新增 `web_mount: bool = False`）
- Copy: `Langchain-Chatchat/praisonai-ui-frontend/` → `ragbase/ui/`（不含 node_modules；随后在新目录 `npm ci --ignore-scripts`；`.gitignore` 增补 `app/aiui_static/` 与 `ui/node_modules/`）
- Create: `scripts/sync_aiui_ui.py`（`ui/` → `npm run build` → dist 复制到 `app/aiui_static`；支持 `--source`）
- Test: 追加

**Interfaces:**
- Produces: `register_aiui_static(app, static_dir=None)`；启动 HTML 注入三件：`data-aiui-shell="react"`、`#aiui-boot` JSON（`{sdk:1,version,style:"app"}`）、`<script>` 把 `settings.api_token` 写入前端 token 存储 key（Task 0 Step 4 确认的 key；api_token 未配置则不注入并 log warning：前端契约 `/api/*` 将 401）。

- [ ] **Step 1: 写失败测试**：① `GET /chat` 200 且含注入三件；② 无 token `GET /api/sessions` = 401；③ 带 `Authorization: Bearer <api_token>` = 200（api_token 由测试经 monkeypatch settings 注入）；④ `GET /api/v1/conversations` 无 token 仍 401（既有行为不回归）；⑤ `GET /assets/index.js` cache-control=immutable；⑥ `GET /api/missing` JSON 404 非 HTML；⑦ web_mount=False 时 `GET /` 返回注入 HTML（替代定位）。
- [ ] **Step 2**: FAIL → 实现 →（copy 前端源码 + npm ci 用打样已验证的参数）→ PASS。
- [ ] **Step 3**: 保存检查点 `feat(aiui): auth bridge + static serving replacing web`。

---

### Task 3: 会话桥接 + uuid→int 映射表

**Files:**
- Create: `migrations/versions/<rev>_aiui_session_map.py`（表：`aiui_session_map(uuid String(64) PK, conversation_id Integer, create_time)`）
- Create: `app/aiui/session_map.py`
- Modify: `app/aiui/ui_routes.py`（挂 sessions/history/改名/删除）
- Test: 追加

**Interfaces:**
- Consumes: `conversation_service.{list_conversations,get_conversation,get_messages,delete_conversation}`、`Principal(id=0, username="aiui", is_admin=True)`（is_admin=True → list 见全部；P0 单机语义成立）。
- Produces: `GET /api/sessions` → `{sessions:[{id:"<int str>", title, untitled, updated_at(ms)]}`（title 用 conv.title，空则"新对话"；updated_at = 该会话最后一条消息时间，缺省 conv.create_time，**naive UTC → UTC 毫秒**，打样教训）；`GET /api/chat/history/{sid}` → 逐行拆 user/assistant（refs_json 非空时附 `references` 数据恢复，字段名与 Task 5 核对一致）；`DELETE /sessions/{sid}` 调 async delete（路由 async）；`session_map.resolve_or_create(uuid, title) -> conversation`（存在即命中；否则 `conversation_service.create_conversation(session, kb=None, title, user_id=0)` + 写映射）。

- [ ] **Step 1: 写迁移文件**（down_revision 接当前 head；upgrade 建表 / downgrade 删表）。
- [ ] **Step 2: 写失败测试**：直接调 service 建 conv + Message(user/assistant) → `/api/sessions` 含之且 `updated_at` 距 UTC now < 2 分钟；`/api/chat/history/{sid}` 拆出 user/assistant 两行；PATCH 语义——ragbase 的会话更新是改绑 KB 而非改名 → **P0 裁定：改名映射为 create/update 不可行，前端改名按钮调用将得到 200 no-op**（title 由 ragbase 会话创建时的 title 决定；重命名 P1 加列或忽略）→ 测试断言 PATCH 返回 200 且列表 title 不变（记录 no-op 裁定）；DELETE 后列表与 history 均空。
- [ ] **Step 3**: FAIL → 实现 → PASS → 检查点 `feat(aiui): session bridge with uuid mapping`。

---

### Task 4: agents 的 mode 语义补全（/run 前置）

**Files:**
- Modify: `app/aiui/ui_routes.py`（/agents 输出补 mode）
- Test: 断言三 agent 的 mode 与 ChatIn.mode 字面一致（"rag"/"agent_with_kb"/"agent"）。

- [ ] **Step 1: 写失败测试 → 实现 → PASS → 检查点**（预计 15 分钟，与 Task 1 重叠则并入）。

---

### Task 5: POST /run 网关（核心）

**Files:**
- Create: `app/aiui/gateway.py`
- Modify: `app/aiui/ui_routes.py`（注册 POST /run）
- Test: 追加（monkeypatch 点设计见下）

**Interfaces:**
- Consumes: `app.api.chat.chat`（路由函数直接调用）+ `app/aiui/deps.py` 物化的四个依赖 + `session_map.resolve_or_create` + `sessions.get_history`。
- Produces: `gateway.run_stream(payload) -> async generator of SSE frames`；翻译映射表：

| v1 帧（EventSourceResponse.body_iterator 的 `{event, data}`） | aiui wire 事件 |
|---|---|
| （流开始） | `run_started {run_id}` 首帧 |
| `delta {"text"}` | `token {token}`（累计全文） |
| `refs {"refs":[...]}` | `references {references:[...]}`（字段名按 Task 0 Step 3 核对映射出 name/url；同 url 去重） |
| `no_hit` | 忽略（无引用即无 references 帧） |
| `tool_call {name,args}` | `tool_call_started {name, args, tool_call_id:name+seq}` |
| `tool_result {name,result}` | `tool_call_completed {name, result, tool_call_id:同上}` |
| `error {detail}` | `run_error {error: detail}` **且截断后续帧（v1 error 后还有 done）** |
| `done {"message_id", "pending_approval"?}` | 无 pending → `run_completed {run_id, content: 累计全文}`；pending_approval=true → **assistant 可见提示**（`token`："⏸ 该轮包含待审批的工具调用，请在 P1 审批通道中处理"）+ `run_completed{content: 同文本}` |
| `approval_required {calls}` | P0 翻译为 `token` 提示（内容列出待审批工具名）+ 账本裁定：完整审批闭环 = P1 WS 通道 |
| `mcp_warning` | 忽略（P0） |

- [ ] **Step 1: 写失败测试**（monkeypatch `gateway._chat_response`：返回构造的 EventSourceResponse 替身——`SimpleNamespace(body_iterator=iter([{event,delta,...}...]))`，绕过真实 LLM）：
  1. `test_run_event_order_and_full_content`：FAKE_V1 = [delta 你好, delta ！, done{message_id:"7"}] → types == [run_started, token, token, run_completed]，末帧 content == "你好！"；
  2. `test_refs_translation`：FAKE_V1 含 refs 帧（字段名按 Task 0 Step 3 实测）→ references 在 token 前、含 name/url；
  3. `test_tool_frames_translation`：tool_call+tool_result → tool_call_started/completed 成对；
  4. `test_error_truncates_done`：error 帧后跟 done 帧 → 仅 run_error，无 run_completed；
  5. `test_pending_approval_visible`：approval_required + done{pending_approval:true} → 存在含"审批"的 assistant 可见帧且 run_completed 有内容；
  6. `test_uuid_maps_to_same_conversation`（session_client + 真实 chat 函数太重 → 拆两层：翻译层纯单测如上 + 映射层测试 `resolve_or_create` 同 uuid 两次返回同一 conversation_id 且 sessions 列表无重复）。
- [ ] **Step 2**: FAIL → 实现 gateway.py（deps 物化 + `await chat(body=ChatIn(...), user=DEV_PRINCIPAL, session=..., embedder=..., store_factory=..., llm=...)` → `resp.body_iterator`）。
- [ ] **Step 3**: PASS → 检查点 `feat(aiui): /run gateway translating v1 frames`。

---

### Task 6: welcome / cancel / feedback

**Files:**
- Modify: `app/aiui/ui_routes.py`
- Test: 追加

**Interfaces:**
- `POST /welcome` → SSE：`{"type":"message","content":WELCOME_MESSAGE}` + `{"type":"end"}`（WELCOME 提到"回答附带引用来源，可点击查看出处"——Task 5 修复后该承诺成立）。
- `POST /cancel` → `{"ok":true}`（P0；真取消 = P1：LangGraph astream 任务的 cancellation）。
- `POST /api/feedback` → **ragbase Message 无反馈列** → P0 返回 200 `{"ok":true,"noop":true}`（前端乐观 UI 不回滚；持久化反馈 = P1 加列迁移）。账本裁定：noop 而非 404（与打样不同——ragbase 无现成反馈存储可回退）。

- [ ] **Step 1: 写失败测试 → 实现 → PASS → 检查点** `feat(aiui): welcome/cancel/feedback endpoints`。

---

### Task 7: 端到端验收（真实服务 + 浏览器清单）

- [ ] `scripts/sync_aiui_ui.py` 同步产物 → 起 `uvicorn app.main:create_app` → 浏览器 `http://127.0.0.1:<port>/chat`：
  1. 外壳启动：侧边栏"对话"页（中文 manifest）；
  2. 欢迎语（/welcome）+ 三条开场推荐（/starters）；
  3. 三智能体切换（/agents）；
  4. 发消息：真实 rag 模式流式回答 + **可点击引用**（refs 翻译）；agent 模式工具卡片；无 KB 绑定会话走 agent 模式纯工具；
  5. 刷新 → 会话保留、历史恢复（含 refs 恢复如果做了）；
  6. 改名 no-op 确认、删除会话生效；
  7. 未知 `/api/xxx` JSON 404；旧 web 前端不再出现（web_mount=False）；
  8. `Using HTTP` 回退标识正常（无 WS 后端属预期）。
- [ ] 把清单勾选结果写进账本；检查点 `test(aiui): e2e acceptance`。

## 风险与对策

| 风险 | 对策 |
|---|---|
| `chat()` 路由函数直接调用的依赖物化（生成器/async 混合） | Task 0 Step 2 逐一探察并写入 deps.py docstring；测试全走替身 |
| refs 字段名与前端期望不一致 | Task 0 Step 3 实测打印；Review Focus #4 钉住 |
| uuid→int 映射表与 alembic head 漂移 | 迁移文件以当前 head 为 down_revision；init_db 的三态语义照旧 |
| api_token 注入 = 等价无鉴权 | 账本安全裁定（用户指令"登录暂不做"）；仅 localhost/内网；收紧时只换注入 |
| 前端迁入后与 Langchain-Chatchat 仓库副本漂移 | ragbase/ui 为唯一活跃副本；原仓库副本降级为打样参考（README 注明） |
| `_gen` 的 MCP bundle/断连兜底逻辑在网关路径同样生效（chat() 内部已处理） | 网关不重复处理断连落库——ragbase 自己有 finally 兜底（chat.py:198-212） |

## 时间线（1 名熟悉 ragbase 的后端）

D1：Task 0+1；D2：Task 2；D3：Task 3+4；D4~5：Task 5+6；D6：Task 7 → **P0 约 5~6 个工作日**。P1（审批闭环 WS 通道、检索可视化 thinking、KB 管理 blocks 页、真取消、反馈持久化列）另计 3~5 天。
