# ragbase M6（管理控制台前端）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> **执行模式：** **C——助手实现全部前端与后端装配代码（`web/**` 全部 + `app/main.py` 挂载），开发者逐文件 review；全部 git 提交由开发者掌控（助手不自行 commit/push）。**

**Goal:** 为 M1–M5 的全部后端能力交付一个 Web 控制台：对话（三模式 SSE 流式 + 工具卡/引用卡）、知识库管理、MCP 连接管理；`npm run build` 产物由 FastAPI 挂载，单进程同源交付。

**Architecture:** `web/`（React 18 + Vite + TS + AntD 5 + TanStack Query）：`src/sse.ts` 纯函数解析 POST SSE，`src/api/` 薄封装（错误归一化），`src/pages/` 三页（chat/kb/mcp），流式路径与历史回读共用统一消息模型与渲染组件。后端唯一改动是 `app/main.py` 在 dist 存在时挂载静态目录 + SPA fallback。

**Tech Stack:** React 18、Vite ≥5、TypeScript 5、Ant Design 5（中文 locale）、TanStack Query v5、react-router-dom 6、react-markdown、vitest（仅纯函数测试）；npm，Node 18+（实测 24.19）。

**Spec:** `docs/specs/2026-11-22-m6-console-frontend-design.md`（已批准 2026-11-22）

## Global Constraints

- **后端 API 面与 SSE 契约固定**（M1–M5 已交付）：`/api/v1/{kb,conversations,chat,mcp}` + `/health`；事件 `refs/no_hit/delta/tool_call/tool_result/mcp_warning/error/done`，`done` 恒末帧。本计划**不改任何后端业务代码**；唯二后端改动 = `app/main.py` 挂载块 + `tests/test_web_mount.py`
- 前端代码全部在 `web/`（独立 package.json）；根 `pyproject.toml` 不动；`.gitignore` 追加 `web/node_modules/`、`web/dist/`
- 前端不内嵌业务规则：mode 三值与默认、工具命名、状态机文案一律消费后端返回
- 错误分层（设计 §6-5）：网络/5xx → AntD message 全局；422 → 表单字段内联；SSE `error` → 流内红条
- vitest 只测纯函数（SSE 解析 / 错误归一化 / 消息 reducer），不引入组件测试栈
- 开发工作流：终端一 `uvicorn`（8900）+ 终端二 `npm run dev`（5173，proxy `/api` 与 `/health` → 8900，天然无 CORS）
- 所有命令在仓库根的 `web/` 下用 npm 执行（Windows PowerShell）

## Review Focus

1. **SSE 分帧边界**：网络 chunk 会把 `event:`/`data:` 行从中间切断（粘包/半包）——解析器必须缓冲拼接、不丢事件不重事件。测试：Task 1 `test_parses_events_split_across_chunks`（一次喂半行、拼完再喂）。
2. **422 detail 形状**：FastAPI 校验错误的 `detail` 是 `[{loc, msg, type}]` **数组**（409/404/413/415/502 才是字符串）——ApiError 必须归一化，否则表单直接显示 `[object Object]`。测试：Task 1 `test_api_error_normalizes_fastapi_422_detail`；Task 4 表单映射手动验证。
3. **流中断**：流式中切换会话/卸载组件 → AbortController 中断 fetch，已收内容保留、无僵尸 setState。验证：Task 2 手动步骤（流中切换会话，控制台无 React 警告、旧会话消息完整）。
4. **done 收敛**：`done` 后到达的尾包（防御后端异常/网络尾迹）不再追加渲染。测试：Task 2 `test_reducer_ignores_events_after_done`。
5. **dist 缺失回退**：纯 API 部署（无 `web/dist`）时 main 不挂载、行为与现在一致。测试：Task 5 `test_no_mount_when_dist_missing`。

---

### Task 1: web 脚手架 + SSE 内核 + 应用外壳

**Files:**
- Create: `web/`（Vite react-ts 模板）、`web/vite.config.ts`（proxy + test 配置）、`web/src/sse.ts`、`web/src/sse.test.ts`、`web/src/api/client.ts`、`web/src/api/client.test.ts`、`web/src/api/health.ts`、`web/src/App.tsx`（布局+路由+健康点）、`web/src/pages/{ChatPage,KbPage,McpPage}.tsx`（占位）
- Modify: `.gitignore`（追加 `web/node_modules/`、`web/dist/`）

**Interfaces:**
- Produces: `parseSSEChunk(text: string, buffer: string) -> { events: Array<{event: string; data: unknown}>; rest: string }`——SSE 帧解析纯函数（`\n\n` 分帧、`event:`/`data:` 行、data 先 `JSON.parse` 失败则保原字符串）
- Produces: `postSSE(url: string, body: unknown, opts: { onEvent: (e: {event: string; data: unknown}) => void; signal?: AbortSignal }): Promise<void>`——fetch POST + ReadableStream 逐 chunk 过解析器
- Produces: `class ApiError extends Error { status: number; detail: string }` + `apiFetch<T>(path: string, init?: RequestInit): Promise<T>`——detail 归一化：字符串原样；FastAPI 422 数组取各项 `loc[last] + ": " + msg` 拼接；无 detail 用状态文本
- Produces: 外壳——Sider 三菜单（对话 `/chat/:id?`、知识库 `/kb`、MCP `/mcp`），顶栏健康点（`useHealth` 轮询 `/health` 30s，绿/红）+ 版本号；`QueryClientProvider` 装配

- [ ] **Step 1（助手）：脚手架**——`npm create vite@latest web -- --template react-ts`；装依赖 `antd react-router-dom @tanstack/react-query react-markdown` 与 `vitest`；`vite.config.ts`：`server.proxy = { "/api": "http://127.0.0.1:8900", "/health": "http://127.0.0.1:8900" }` + `test: { environment: "node" }`；`.gitignore` 追加两行
- [ ] **Step 2（助手）：TDD SSE 解析器**——先写 `web/src/sse.test.ts` 失败用例：完整两事件一帧、`test_parses_events_split_across_chunks`（RF#1：`"event: delta\nda"` + `"ta: {\"text\":\"a\"}\n\n"` 两段喂入恰出一事件）、无 `event:` 行默认 `event: "message"`、`rest` 缓冲跨调用保留；`npx vitest run` 确认红 → 实现 `parseSSEChunk` → 绿
- [ ] **Step 3（助手）：TDD 错误归一化**——先写 `web/src/api/client.test.ts`：`test_api_error_normalizes_fastapi_422_detail`（RF#2：输入 `{"detail":[{"loc":["body","url"],"msg":"Field required","type":"missing"}]}` → detail 含 `"url: Field required"`）、字符串 detail 原样；红 → 实现 `ApiError`/`apiFetch` → 绿
- [ ] **Step 4（助手）：外壳**——App.tsx 布局 + 三占位页 + 健康点；`npm run dev` 起 5173，后端 8900 在跑时菜单可导航、健康点绿
- [ ] **Step 5（开发者）：** `git add web .gitignore && git commit -m "feat(web): scaffold, sse parser core and app shell"`

---

### Task 2: 对话页（聊天核心）

**Files:**
- Create: `web/src/api/{chat,conversations}.ts`、`web/src/chat/model.ts`、`web/src/chat/model.test.ts`、`web/src/components/{MessageBubble,ToolCard,RefsCard,Banners}.tsx`、`web/src/pages/ChatPage.tsx`
- Consumes: Task 1 的 `postSSE` / `apiFetch`

**Interfaces:**
- Produces: `type ChatMessage = { role: "user" | "assistant"; content: string; refs?: Ref[]; toolCalls?: Array<{ name: string; arguments: Record<string, unknown> }>; warnings?: Array<{ server: string; detail: string }>; noHit?: boolean; error?: string }`（历史行无工具结果——后端不存 result，工具卡历史态只显示名字+参数）
- Produces: `reduceEvent(cur: ChatMessage, ev: {event: string; data: any}): ChatMessage`——纯 reducer：`delta` 追加 content；`refs` 存 refs；`no_hit` 置 noHit；`tool_call` 追加 toolCalls；`tool_result` 找同名末项挂 `result`（ reducer 内联保存，类型上历史态可无）；`mcp_warning` 追加 warnings；`error` 置 error；`done` 置 done 标志（内部 `_done?: boolean`，忽略其后一切事件）
- Produces: `fromHistory(rows: Array<{role; content; refs_json; tool_calls_json}>): ChatMessage[]`——历史回读映射（与流式同模型）
- Produces: `streamChat(body: {conversation_id: number; query: string; mode: string}, opts): Promise<void>`——包 `postSSE("/api/v1/chat", body, opts)`
- Produces: ChatPage——左会话列表（新建弹窗：可选绑库=GET kb + 可选标题输入；列表标签 = `title || 会话 #id`（设计 §9-6）；删除 Popconfirm），右聊天区：mode Segmented（三值**恒可用**、不按绑库门控（§9-4）；不持久化，默认 `agent_with_kb`）、消息列表（user/assistant 气泡、Markdown、引用角标 `[n]` span 高亮）、发送框；流中切会话 → `AbortController.abort()`（RF#3）；**`done` 后 GET messages 回填引用卡**（agent 模式 refs 仅落库不在流上（§9-2），回填后引用卡/工具卡与历史路径同构）

- [ ] **Step 1（助手）：TDD reducer**——`web/src/chat/model.test.ts`：完整事件序列折叠成一条消息（delta×2 + tool_call + tool_result + mcp_warning + refs + done）；`test_reducer_ignores_events_after_done`（RF#4：done 后再 delta，content 不变）；`fromHistory` 映射 refs_json/tool_calls_json；红 → 实现 → 绿
- [ ] **Step 2（助手）：渲染组件**——MessageBubble（Markdown + 角标高亮）、ToolCard（折叠：名字+参数 → 展开+result）、RefsCard（`[n] filename｜title｜score`）、Banners（no_hit 灰 / mcp_warning 黄 / error 红）
- [ ] **Step 3（助手）：ChatPage 组装**——会话 CRUD（TanStack Query）+ 流式发送 + 历史回读（GET messages → `fromHistory`）+ done 后回填（§9-2：agent 模式引用卡经 GET messages 补齐后替换渲染）
- [ ] **Step 4（助手）：手动验证**——`npm run dev` + 后端在跑：① llm 未配置时发送 → 全局 503 提示（detail 透传）；② 若已配 LLM：流式 Markdown 逐段出、工具卡/引用卡渲染；③ 流中切换会话 → 旧会话内容完整、控制台无 React 告警（RF#3）；④ 历史回读显示引用卡与工具卡
- [ ] **Step 5（开发者）：** `git commit -m "feat(web): chat page with sse streaming, tool and refs cards"`

---

### Task 3: 知识库页

**Files:**
- Create: `web/src/api/{kb,files}.ts`、`web/src/pages/KbPage.tsx`（列表 + 文件管理同文件两个视图组件）

**Interfaces:**
- Consumes: `apiFetch`（Task 1）
- Produces: KbPage——库列表（name/description/embed_model/时间 + 新建表单：name/description/**embed_model 必填自由文本，placeholder「当前生效模型见 config.yaml 的 embedding_model」**（§9-3，前端不复制默认值）/改描述弹窗/删除 Popconfirm 红警示「将删除全部文件与向量」）；文件视图（页头=kb 名 + rebuild 按钮（确认弹窗警示全库重嵌并更新 embed_model）；上传=AntD Upload `customRequest` + XHR（字节进度条；415/413/502 的 ApiError.detail 透传为 AntD message）；表格列 filename/状态徽标（pending 灰 running 蓝 success 绿 failed 红+error_msg tooltip）/chunk_count/时间；行操作 reingest（弹窗可选 chunk_size/chunk_overlap）与删除）；**进度反馈=轮询**（§9-5：文件列表 TanStack Query `refetchInterval`——存在 pending/running 行时 2000ms，否则 false；rebuild/批量上传靠逐文件状态推进反馈）

- [ ] **Step 1（助手）：API 模块**——kb.ts（list/create/update/delete + files list/delete/reingest/rebuild）、files.ts 上传（XHR + onProgress，响应非 2xx 抛 ApiError）
- [ ] **Step 2（助手）：页面**——两个视图组件 + 全部弹窗；上传后自动刷新文件列表
- [ ] **Step 3（助手）：手动验证**——对在跑后端：建库→传 md（看状态变 success、chunk_count>0）→reingest 改参数→删文件→删库；传 .exe 之类（415）与超大文件（413）错误消息正确
- [ ] **Step 4（开发者）：** `git commit -m "feat(web): knowledge base and file management"`

---

### Task 4: MCP 页

**Files:**
- Create: `web/src/api/mcp.ts`、`web/src/pages/McpPage.tsx`（列表 + 新建/编辑抽屉）

**Interfaces:**
- Consumes: `apiFetch`；后端字段契约 = `McpConnectionCreate/Update`（`app/api/schemas.py`）
- Produces: McpPage——表格（server_name/transport Tag/连接摘要（stdio→`command args[0]…`；http 类→url）/enabled Switch（即 PUT，失败回滚开关状态）/timeout/编辑/删除）；抽屉表单——transport Radio（新建可选、编辑禁用）动态字段：stdio→command、args（Select mode="tags"）、env（自制 KeyValueEditor 行组件）、cwd；sse|streamable_http→url、headers（KeyValueEditor）；server_name 编辑态禁用 + tooltip「删除重建」；前端校验镜像后端（stdio 必 command、http 类必 url、server_name `^[A-Za-z0-9_-]{1,50}$`）；422 时 ApiError.detail 展示在表单顶部（字段定位为尽力而为，文案已含字段名）

- [ ] **Step 1（助手）：API 模块 + 页面**（含 KeyValueEditor）
- [ ] **Step 2（助手）：手动验证**——建 stdio（缺 command → 422 表单顶部「command: ...」）；建 sse 缺 url → 422；建合法 stdio + sse 各一条 → 开关切换 → 编辑（server_name/transport 置灰）→ 删除
- [ ] **Step 3（开发者）：** `git commit -m "feat(web): mcp connection management"`

---

### Task 5: FastAPI 挂载 + README + 收尾回归

**Files:**
- Modify: `app/main.py`（挂载块）、`README.md`（M6 章节）
- Create: `tests/test_web_mount.py`
- Consumes: `web/dist`（`npm run build` 产物）

**Interfaces:**
- Produces: `app/main.py`——模块级 `_WEB_DIST = <repo>/web/dist`；`create_app()` 内**所有 API 路由注册之后**：`if _WEB_DIST.exists(): app.mount("/", SpaStaticFiles(directory=_WEB_DIST, html=True))`；`SpaStaticFiles(StaticFiles)` 覆写 `get_response`：404 且路径不以 `/api` 开头 → 返回 `index.html`（SPA 刷新）
- Produces: `tests/test_web_mount.py`——`test_no_mount_when_dist_missing`（RF#5：monkeypatch `app.main._WEB_DIST` 指向不存在路径 → create_app() 路由不含挂载）；`test_mount_serves_index_and_spa_fallback`（monkeypatch 指向 tmp dist（含 index.html）→ TestClient GET `/` 200 含 html、GET `/chat/1` 200 同 index、GET `/api/v1/kb` 照常 JSON）

- [ ] **Step 1（助手）：TDD 挂载**——先写 `tests/test_web_mount.py` 两用例（红：SpaStaticFiles 未定义/无挂载逻辑）→ 实现 `app/main.py` 挂载块 → 后端 `pytest` 全绿（本机无 dist 时既有 143 用例不受影响）
- [ ] **Step 2（助手）：构建验证**——`npm run build` 产 dist → 起单进程 uvicorn：`/` 出控制台、`/chat/1` 刷新不 404、`/api/v1/kb` 照常、`/health` 照常
- [ ] **Step 3（助手）：README M6 章节**——里程碑行 M6 完成、开发/构建工作流、三页说明、验收口径
- [ ] **Step 4：全量回归**——后端 `pytest`（≥145）+ `web/` `npx vitest run` 双绿
- [ ] **Step 5（开发者）：** `git commit -m "feat: serve web console and finalize m6"`

---

## 验收口径（设计 §7）

1. `npm run build` 后单进程 uvicorn，浏览器 `/` 即控制台，三页全通
2. 真实配置下 `agent_with_kb` 提问 → SSE 工具卡与引用卡可见；关一个 enabled MCP server → 黄条出现、对话不受影响
3. 后端 pytest 全绿（挂载改动零破坏）+ 前端 vitest 绿
