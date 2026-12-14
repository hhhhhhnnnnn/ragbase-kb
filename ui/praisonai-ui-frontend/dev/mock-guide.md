# PraisonAIUI 前端全量 Mock 指南（交接文档）

> ⚠️ **2026-12-12 更新（frontend-kb-users-pages 批次）**：ragbase 已把知识库页对接到多库两级模型，前端 KnowledgePage 现在调用 `/api/v1/kb*`（库列表/建库/文档/上传/删除/reingest/rebuild/search，见 docs/superpowers/specs/2026-12-12-frontend-kb-users-pages-design.md §4.2）。本文"各 app-page 端点清单"里的 `/api/knowledge*` 平铺条目契约**仅是该页上游原状与历史 mock 的记录**，不再对应当前页面行为——若你的 mock 进程要 mock 知识库页，请按 `/api/v1/kb*` 契约来（GET /api/v1/kb → `[{id,name,description,embed_model,file_count,create_time}]`；GET /api/v1/kb/{name}/files → `[{id,kb_id,filename,status,chunk_count,error_msg,create_time}]`；POST …/search → `{results:[{chunk_id,file_id,filename,content,score}]}`，score 为 L2 距离，越小越相关）。另：manifest 现含 knowledge 与 users 两页（users 页 adminOnly，服务端按身份过滤后才下发）。

> 读者：即将"把前端项目完整 mock 出来"的 Agent/进程。本文档整理了 2026-12-12 knowledge 页 mock 预览（已跑通）的全部关键点、实测坑清单、全量端点清单与建议架构。读完可直接开工。
>
> 现有产物位置：`ui/praisonai-ui-frontend/dev/`（mock 相关）+ 根 `style-explorer.html`（无关）。当前有一个 knowledge 页预览已跑通：`dev/knowledge-preview.html` + `dev/knowledge-preview.tsx` + `mock_api.py`（在 `.superpowers/sdd/2026-12-12-admin-blocks-pages-design/`，可迁到 dev/）。

## 1. 目标

让 PraisonAIUI 前端（`ui/praisonai-ui-frontend`，React 19 + Vite 7）在**没有任何真实后端**的情况下完整运行：所有页面可导航、有像样的 mock 数据、无控制台错误。用途：产品演示、UI 开发、设计评审。

## 2. 核心机制（已实测验证）

### 2.1 vite dev 代理

- `npm run dev` 起 vite；**所有后端路径按前缀代理**到 `AIUI_DEV_BACKEND` 环境变量指向的 mock 服务（默认 `http://127.0.0.1:8000`）。代理清单 `PROXIED_PATHS` 在 `vite.config.ts:11`：`/api /run /cancel /starters /sessions /plugins /dashboard-plugins /_aiui /_plugins /custom.js /knowledge`。
- **新增后端路径必须同时加进 PROXIED_PATHS**，否则 vite 自己回答（HTML fallback 或 JSON 404），页面拿到错误数据。
- `/api/chat/ws` 有独立 WebSocket 代理条目（`ws: true`），必须排在 `/api` 前缀规则之前（配置里已如此）。
- 页面路由路径（如 `/knowledge`、`/overview`）**不在代理清单**——它们是 SPA 路由。注意：若某页的后端端点恰好与页面路由同名（如 knowledge 的活流 `GET /knowledge`），必须加进代理清单，且 mock 端要**同时兼容带尾斜杠与不带**两种形态。

### 2.2 无壳预览模式（单页挂载，最省事）

不用外壳、直接挂页面组件（本次已跑通 knowledge 页）：

```html
<!-- dev/xxx-preview.html -->
<body style="background:#ffffff;color:#18181b;margin:0">
  <div id="root"></div>
  <link rel="stylesheet" href="/src/index.css" />
  <link rel="stylesheet" href="/src/styles/pro.css" />
  <!-- 按页面需要加 app-pages.css / page.css 等 -->
  <script type="module" src="/dev/xxx-preview.tsx"></script>
</body>
```

```tsx
// dev/xxx-preview.tsx —— 三个必须项：
import { activateLayout, registerLayout } from '@/sdk/layouts'
registerLayout('preview', { title: 'Preview' }, ((p: { children?: unknown }) => p?.children ?? null) as never)
activateLayout('preview')   // ① 不激活 → useLayout() 为空 → 页面回落 LegacyViewHost（需要 legacy 运行时，必然挂）
import { provideShellHost } from '@/sdk/services'
provideShellHost({ navigate: () => {}, getToken: () => '', getPageId: () => '', subscribeLocation: () => () => {}, setThemeMode: () => {} })
// ② 不提供 host → sdk 的 fetchJson/navigate 读 undefined
const page = { id: 'knowledge', title: 'Knowledge', kind: 'react', group: 'Agent', order: 1, source: 'builtin' }
// ③ 页面组件若由 inLayoutOnly() 包裹（app-pages 下的页面都是），必须传 page 属性，否则 page.id 崩
createRoot(document.getElementById('root')!).render(<StrictMode><XxxPage page={page} /></StrictMode>)
```

### 2.3 完整外壳模式（shell-dev.html）

`dev/shell-dev.html` 用内联 manifest 起完整外壳：`?page=<id>` 指定起始页、`?partial=1` 走真实 `/api/shell/manifest`。注意内联 manifest 里页面条目的 `kind`：`legacy` → 走 LegacyViewHost（需要 `/plugins/dashboard.js` 提供 legacy 运行时）；`react` → 需要 `module` 字段；mock 场景**最稳的是让 builtin 注册的 React 页接管**（上游 `builtin.appPages` 按 id 匹配注册），manifest 里不列该页或列 `source:"builtin"` 即可。

## 3. 实测坑清单（每条都真实踩过）

| 坑 | 症状 | 解法 |
|---|---|---|
| SSE 端点尾斜杠 | EventSource 报 MIME application/json | mock 端 `path.rstrip('/')` 后匹配；前端 EventSource URL 可能带/不带尾斜杠 |
| SSE MIME | EventSource 报同上 | 响应必须 `Content-Type: text/event-stream` + **保持连接不关**（心跳）+ `ThreadingHTTPServer`（每连接一线程，否则互相阻塞） |
| vite 进程随 pwsh 回收死掉 | 下一次工具调用时连接拒绝 | vite 放进 **run_in_background 后台任务**常驻，不要用 Start-Process 隐藏窗口 |
| vite watcher EBUSY 崩溃退出 | ERR_CONNECTION_REFUSED | Windows 下多次快速启停/编辑 vite.config 触发配置临时目录 watcher 竞态；**单实例、少重启、配置编辑后立即重启一次**即可规避 |
| 页面白屏 + `reading 'id' of undefined` at shared.tsx AppPage | 无 layout 上下文回落 LegacyViewHost 后无运行时 | 见 2.2 三个必须项（activateLayout + provideShellHost + page 属性） |
| PS5.1 编辑 UTF-8 文件 | 中文/emoji 全部变乱码 + BOM（文件直接损坏） | **永远用 edit/write 工具改前端文件，不要用 PowerShell Set-Content/Get-Content 转写** |
| 嵌入模型 502 | 上传/检索报 embedding 上游失败 | mock 场景无此问题；真实后端才有——mock 不需要实现 embeddings |

## 4. 全量端点清单（从 src/ 全量 grep 提取，按功能分组）

### 通用/外壳
| 端点 | 方法 | 形状要点 |
|---|---|---|
| `/api/shell/manifest` | GET | 完整 manifest（sdk/version/style/site/layout/pages/blocks/builtins）——外壳启动硬依赖；mock 场景建议返回全页 manifest |
| `/api/pages` | GET | 页面注册表数组 |
| `/health` | GET | `{status:"ok"}`（SetupBanner/探活用） |
| `/api/notifications` | GET | `{notifications:[...]}` |
| `/api/notifications/stream` | GET | **SSE**（text/event-stream 保流 + 心跳） |
| `/api/approvals/pending` | GET | `{approvals:[...]}` |
| `/api/approvals/stream` | GET | **SSE** |
| `/api/approvals/{id}/approve`、`/deny` | POST | `{ok:true}` |
| `/api/config/runtime` / `defaults` | GET | `{config:{model:{name:...}}}`（模型名展示） |
| `/api/config/schema` / `validate` / `apply` | GET/POST | 设置页 |
| `/api/provider/health` | GET | `{status,provider,detail,api_key}` |
| `/api/features` | GET | 特性开关 |
| `/starters` | GET | `{starters:[{title,label,prompt}]}` |
| `/agents`、`/api/agents/definitions`、`/api/agents/models` | GET | `{agents:[{name,description}]}` 等 |
| `/profiles`、`/profiles/select` | GET/POST | profile 选择器 |

### Chat 引擎
| 端点 | 方法 | 说明 |
|---|---|---|
| `/api/chat/ws` | **WebSocket** | 聊天主通道（token 查询参数；帧协议见 chat-engine/transports.ts）——mock 可回显 echo 流 |
| `/run` | POST(SSE) | HTTP 兜底通道 |
| `/cancel` | POST | 取消 |
| `/sessions` | GET/PATCH/DELETE | `{sessions:[...]}`；改名/删除 |
| `/api/sessions` | GET | 同上主形态 |
| `/api/chat/history/{sid}` | GET | `{messages:[...],start,has_more}` |
| `/api/chat/attachments` | POST(multipart) | 附件上传 `{attachment_id,...}` |
| `/api/feedback` | POST | `{ok:true}` |
| `/welcome` | POST(SSE) | 开场白两帧 |
| `/api/auth/ws-ticket` | POST | `{ticket}` |
| `/api/auth/status` | GET | `{authenticated:bool}`（登录页用） |

### 各 app-page（上游完整页面族）
| 页面 | 端点 |
|---|---|
| knowledge | `GET/POST/DELETE /api/knowledge`、`GET /api/knowledge/status`、`POST /api/knowledge/search`；数据形状 `{entries:[{id,text,metadata:{title,source,filename},created_at}]}`、搜索 `{results:[{id,text,score,metadata}],search_mode}`、状态 `{total,files,backend,vector,knowledge_indexed}` |
| overview | `/api/overview`、`/api/usage/summary`、`/api/usage/timeseries?hours=24`、`/api/provider/health`、`/api/features` |
| sessions | `/api/sessions`（`{sessions:[...]}`） |
| agents | `/api/agents/definitions`、`/api/agents/models` |
| logs | `/api/logs?limit=500`、`POST /api/logs/clear` |
| config/settings | `/api/config`、`/api/config/schema`、`/runtime`、`/defaults`、`POST /validate`、`POST /apply`、`/api/provider/health` |
| cron | `/api/schedules`（GET/POST/PUT）、`/api/schedules/history`、`POST /{id}/toggle`、`/{id}/run` |
| connect | `/api/connect`、`/api/connect/tools` |
| chat-canvas | `/api/artifacts?limit=1000`、`/api/config/runtime` |
| artifacts | `/api/artifacts` |
| mission/work | `/api/runs?after=&agent=&limit=`、`/api/runs/kpis?window=`、`/api/runs/agents`、`/api/runs/{id}`、`/api/provider/health` |
| realtime/voice | `/api/realtime/sdp`、`/session`、`/transcribe`、`/voice` |
| surfaces(a2ui) | `/api/surfaces/{sid}/action` |
| docs | `/docs/*`（文档站点，静态可关） |
| debug/usage/telemetry/traces | `/api/debug`、`/api/usage`、`/api/docs/telemetry` 等 |
| actions | `/api/actions/{name}/click`（按钮动作） |
| blocks 页 | `GET {apiEndpoint}` → `{_components:[...]}` 块树；`POST {actionEndpoint}` `{action,...}` → 块树/toast |

### WebSocket 清单
- `/api/chat/ws`（聊天，含审批 interrupt/resume 帧）
- `/api/logs`（日志流，ws: true）
- HMR（vite 自有，勿动）

## 5. 建议架构

1. **单 mock 服务**（Python FastAPI 或扩展现有 `mock_api.py`），路由表按上面的分组组织；每页一个 fixtures 模块（数据集中、中文真实内容）。
2. **SSE 统一工具**：一个 `sse(handler)` 帮助函数（text/event-stream + 心跳 + ThreadingHTTPServer/asyncio）；notifications/approvals/welcome 全走它。
3. **聊天 mock**：`/api/chat/ws` 收到 chat 帧后回 `run_started → token×N → run_completed`（echo 或预设文案）；审批场景回 `run_paused` + REST 决策后续跑——前端审批 UI 可完整演示。
4. **静默端点兜底**：未实现的路由一律回 `200 {}`（多数 useJson 会当空数据处理），避免控制台报错污染验收；例外：SSE 类必须 SSE。
5. **验收**：每页用 `shoot.mjs` 截图 + 断言无控制台错误（参照本次 knowledge 预览流程）；请求日志（mock 端落盘）核对无 404。

## 6. 现有文件与启动命令

```bash
# ① 起 mock（8010）
.venv\Scripts\python.exe .superpowers\sdd\2026-12-12-admin-blocks-pages-design\mock_api.py
# ② 起 vite dev（5199，后台任务方式常驻；AIUI_DEV_BACKEND 指 mock）
cd ui\praisonai-ui-frontend
$env:AIUI_DEV_BACKEND="http://127.0.0.1:8010"
node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5199
# ③ 预览
#   knowledge 无壳预览： http://127.0.0.1:5199/dev/knowledge-preview.html
#   完整外壳：          http://127.0.0.1:5199/dev/shell-dev.html?page=<id>
# ④ 截图验收
node <oil-ui skill>/scripts/shoot.mjs "http://127.0.0.1:5199/dev/..." --size desktop --out shots/...
```

- `vite.config.ts` 本次新增（dev-only，建议保留）：PROXIED_PATHS 加 `/knowledge`；`requestLogger` 插件（env `AIUI_REQ_LOG` 开启全请求落盘——排障利器）。
- `dev/shell-dev.html` 已恢复原始内容（knowledge 条目 kind=legacy 原样）；mock 场景下如需该页以 React 渲染，把条目 kind 改为 `react` 并配 `module`，或依赖 builtin 注册语义（见 2.3）。
