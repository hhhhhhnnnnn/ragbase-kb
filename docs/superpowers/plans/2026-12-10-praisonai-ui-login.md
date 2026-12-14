# PraisonAIUI 登录适配（ragbase 认证桥接）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 PraisonAIUI 前端具备真正的登录能力——ragbase 侧补 `/api/auth/status` 与登录代理端点，前端把既有 TokenGate（令牌门）升级为"账号密码登录（主）+ 访问令牌（高级）"双模式登录页，JWT 用户以本人身份使用 aiui 全链路（会话/审批/附件归属校验沿 P1 已建机制自动生效）。

**Architecture:** 纯增量延续。ragbase 侧两个新端点（`GET /api/auth/status` 自校验免守卫；`POST /aiui/auth/login` 复用 auth.py 的 user 查询 + verify_password + create_access_token 同款校验，返回形状与 `/api/v1/auth/login` 逐字一致）；前端把 `ShellApp` 挂载的 `TokenGate` 替换为新 `LoginPage`（沿用 TokenGate 视觉语言：KeyRound 图标 + 居中表单 + Input/Button + aria 语义，样式全走 tokens）；启动注入脚本改为"不覆盖已登录身份"（sessionStorage 已有 token 时跳过写入），使 api_token 成为默认身份、用户显式登录后保持本人 JWT。

**Tech Stack:** FastAPI + pydantic（既有）；前端 React 19 + shadcn/tailwind tokens（既有）；测试 pytest + httpx（后端）、vitest（前端组件纯函数部分）。

**Spec:**
- 前端契约权威：`ui/praisonai-ui-frontend/src/lib/auth.ts`（TOKEN_STORAGE_KEY / AUTH_STATUS_URL=/api/auth/status 逐字固定 / verifyAndStoreToken 判定 res.ok && data.authenticated）、`src/lib/TokenGate.tsx`（视觉与 aria 基准）、`src/shell/ShellApp.tsx:203`（TokenGate 挂载点：manifest 401 → TokenGate → onAuthenticated=reload）
- ragbase 认证：`app/api/auth.py`（login 返回形状）、`app/security.py`（JWT decode / api_token 比对）
- P1 身份贯穿机制：账本 `.superpowers/sdd/2026-12-10-praisonai-ui-gateway-p1.md/progress.md`（Conn.principal / resolve_for_session 归属 / 附件 user_id）

## Global Constraints

- **纯增量**：不改 chat.py / conversations.py / security.py / auth.py / 任何既有函数；`/api/auth/status` 不声明 `get_current_user`（自读 Authorization 校验——因 P1 已将守卫改逐 include，aiui_router 天然无全局守卫依赖）；`main.py` 本次零改动。
- **前端契约逐字固定**：`AUTH_STATUS_URL = '/api/auth/status'` 不改（auth.ts:15）；status 响应形状 `{"authenticated": bool, "username"?: string, "is_admin"?: bool}`（verifyAndStoreToken 只读 authenticated；username/is_admin 为本项目增强）。
- **登录响应形状与 `/api/v1/auth/login` 逐字一致**：`{access_token, token_type:"bearer", username, is_admin}`；401 泛化文案 `"用户名或密码错误"`（防枚举，与 auth.py 同文案）。
- **免登录语义不回归**：api_token 已配置 + 启动注入 = 免登录（现状）；api_token 为空 = 必须登录（本地无账号时禁用）。登录身份优先于注入身份（刷新不回退）。
- **前端改动最小面**：新增 `LoginPage.tsx` + 修改 `ShellApp.tsx` 一处挂载 + `lib/auth.ts` 增一个 `login(username,password)` 纯函数；TokenGate.tsx 保留（令牌模式由 LoginPage 内嵌复刻，原组件不删不改）。
- **检查点**：沿 P0/P1 约定——账本记录代替 git commit，用户统一 commit。

## Review Focus

1. **status 端点的鉴权语义**：无 Authorization → 200 `{authenticated:false}`（不是 401）；api_token 匹配 → true；JWT 有效且用户未停用 → true；JWT 过期/停用/token_version 不符 → false。任何一种返回 401/500 都会破坏 TokenGate 流程 → 逐情形测试钉住。
2. **登录端点防枚举与错误形状**：错误用户名/密码/停用用户 → 401 泛化文案（与 auth.py 同文案）；请求体缺字段 → 422（pydantic）。
3. **身份优先级**：已登录（sessionStorage 有 JWT）→ 刷新后注入脚本不得覆盖为 api_token → 测试注入脚本的 skip 分支 + 手动验收刷新后仍为本人身份。
4. **JWT 登录后的归属隔离**：用户 A 登录 → 会话列表只见 A 的会话；用户 B 的会话 id 直接访问 → 404/拒绝（复用 P1 C3 机制，端到端抽查钉住）。
5. **前端改动的契约面**：LoginPage 的成功路径必须走 `storeToken`（同一 sessionStorage key）+ `installAuthFetch` 已由 shell 安装——不得另起存储；`AUTH_STATUS_URL` 不得改值。

---

### Task 1: ragbase 认证桥接端点（status + login 代理）

**Files:**
- Modify: `app/aiui/ui_routes.py`（新增两端点 + `import jwt` 复用 security 的解码——**注意**：JWT 解码复用 `security.py` 的既有能力但不改该文件：直接调用 `app.security` 中已导出的 `create_access_token` 不行（校验侧无导出函数），故 status/login 的 JWT 校验在 aiui 侧用 `pyjwt` 按同一 claims 规则实现，secret 取 `_jwt_secret` 同源——**裁定：secret 读取走 settings.jwt_secret 与 security.py 同源逻辑，若 security 有未导出的随机 fallback 则 aiui 复制该 fallback 行为**，Task 0 探察确认）
- Test: `tests/api/test_aiui_auth_bridge.py`

**Interfaces:**
- Produces: `GET /api/auth/status` → 200 `{"authenticated": bool, "username"?: str, "is_admin"?: bool}`；`POST /aiui/auth/login` `{username,password}` → 200 同 `/api/v1/auth/login` 形状 / 401 泛化文案 / 422 缺字段。
- Consumes: settings.api_token、User 模型、verify_password、create_access_token（均已存在，直接调用不改）。

- [ ] **Step 0（探察）**: 读 `app/security.py` 全文，确认 `_jwt_secret` 的可见性与随机 fallback 逻辑；决定 aiui 侧 JWT 校验的实现位置（复制最小校验函数于 `app/aiui/auth_bridge.py`，注释标注与 security.py 的同源约束）。
- [ ] **Step 1: 写失败测试**：① 无 Authorization → status 200 `{authenticated:false}`；② Bearer=api_token → true + username=api-token + is_admin=true；③ Bearer=<JWT>（用 create_access_token 造）→ true + username=该用户；④ 停用用户 JWT → false；⑤ 过期 JWT → false；⑥ login 正确凭据 → 200 形状四字段；⑦ login 错误凭据 → 401 泛化文案；⑧ login 缺密码 → 422；⑨ **api_token 未配置 + 无 JWT → `{authenticated:false}`（不是 500/401）**。
- [ ] **Step 2**: 跑 FAIL → **Step 3**: 实现 `app/aiui/auth_bridge.py`（status 校验 + login 校验函数）与 ui_routes 两端点 → **Step 4**: PASS + 全量 → 账本检查点。

---

### Task 2: 前端登录页（LoginPage，TokenGate 风格双模式）

**Files:**
- Create: `ui/praisonai-ui-frontend/src/lib/LoginPage.tsx`
- Modify: `ui/praisonai-ui-frontend/src/lib/auth.ts`（增 `login(username, password): Promise<{ok, token?, username?}>` 调 `POST /aiui/auth/login`，错误透传 detail）
- Modify: `ui/praisonai-ui-frontend/src/shell/ShellApp.tsx:203`（`<TokenGate onAuthenticated={reload} />` → `<LoginPage onAuthenticated={reload} />`；import 换源）
- Test: `ui/praisonai-ui-frontend/src/lib/LoginPage.test.tsx`（组件纯渲染/模式切换/错误显示断言，沿前端既有 node 断言风格）

**Interfaces:**
- Consumes: `storeToken` / `installAuthFetch`（lib/auth 既有）；`AUTH_STATUS_URL`（不改）。
- Produces: `LoginPage({ onAuthenticated })`——成功路径仅 `storeToken(access_token)` + `onAuthenticated()`。

**UI 设计（已选定：explore 第 1 轮「02 工作台门厅 · 左栏预告（已拼合 A 头部）」，2026-12-11 用户确认；候选与对比页见 explore/ + style-explorer.html，截图 shots/explore/）：**

```
┌────────────── 45% ┌─ zinc-50 #f7f7f8 面板，右缘 hairline ─┐ ┌────── 55% 白底 ──────┐
│ [墨色瓦片 P] ragbase          （顶部 40px/48px padding）   │      🔑 KeyRound 24px muted   │
│                                                            │      登录 ragbase             │
│ 登录后，回到你的工作台        Geist 32px/700 -0.03em      │      （A 式居中头部：          │
│ 会话、知识库与工具都在这里…   15px text-muted-foreground  │       图标+标题+副文案        │
│                                                            │       全部居中 16px/500）     │
│ ▪ 知识库问答    检索知识库后回答，回答附带引用来源         │                               │
│ ▪ 知识库+智能体 知识库检索与工具调用结合     （AGENTS 三    │   用户名 [Input 盒式]         │
│ ▪ 通用智能体    不绑知识库，纯工具智能体      模式事实文案）│   密  码 [Input 盒式]         │
│   每条：32px #eef2ff 圆角图标格内 indigo lucide 图标        │   [错误行 role=alert]         │
│                                                            │   [登录 Button indigo]        │
│ localhost:8900 · ragbase v2.0 · Using HTTP   （底部 mono）  │   ────── 或 ──────            │
│                                                            │   [使用访问令牌 outline]      │
└────────────────────────────────────────────────────────────┴───────────────────────────────┘
```

- 骨架：`grid grid-cols-[45%_55%]`，左栏 `bg-muted/50`（zinc-50）`border-r`，右栏白底居中表单列 `max-w-sm`；窄屏（<lg）折叠为单列表单、左栏隐藏（`hidden lg:flex`）。
- 左栏内容 = 真实产品事实：AGENTS 三模式文案（manifests.py 同源）、`localhost:8900`、版本号取 `__version__`——实现时以常量数组内联，注释标注与 manifests.py 的同源约束。
- 右栏头部逐项对齐 TokenGate：KeyRound `size-6 text-muted-foreground` → `h1 text-base font-medium` → 副文案 `text-sm text-muted-foreground`，居中列 `items-center gap-2 text-center`。
- 表单区（字段/错误行/按钮/分隔/令牌次按钮）与原 TokenGate 语法一致：盒式 Input h-9、`text-destructive` 错误、primary Button、hairline 分隔"或"、outline 次按钮"使用访问令牌"。
- aria：`aria-labelledby` 标题、错误 `role=alert` + `aria-describedby`、`aria-invalid`——逐项对齐 TokenGate.tsx:32-63。中文文案；组件根 `data-aiui-boot="auth"` 沿 TokenGate。
- 品牌瓦片：墨色圆角方块内白字 "P"（`bg-foreground text-background`，对齐 Pro look 默认品牌瓦片语法）。
- 模式状态机：`mode: 'credentials' | 'token'`（默认 credentials）；credentials 提交 → `login()` → 成功 `storeToken(token)` + `onAuthenticated()`；失败显示服务器 detail（泛化文案）。token 模式 = 原 verifyAndStoreToken 流程。

- [ ] **Step 1: 写失败测试**（vitest，沿前端既有测试风格）：① 渲染含"登录 ragbase"标题与用户名/密码两个输入；② 空表单登录按钮 disabled；③ 填入后点击 → 调用 mock 的 login 并成功回调 onAuthenticated；④ login 失败 → 错误行显示 detail；⑤ "使用访问令牌"切换后出现令牌输入 + Continue。
- [ ] **Step 2**: FAIL → **Step 3**: 实现 auth.login + LoginPage + ShellApp 挂载替换 → **Step 4**: PASS（前端 vitest）。
- [ ] **Step 5**: `npm run build` 产物可用（`python scripts/sync_aiui_ui.py` 同步）→ 账本检查点。

---

### Task 3: 启动注入不覆盖已登录身份

**Files:**
- Modify: `app/aiui/static_ui.py`（render_index 的注入脚本：`try{if(!sessionStorage.getItem(KEY))sessionStorage.setItem(KEY,<token>)}catch(e){}`——已有 try/catch 外壳，只加 if 判空）
- Test: `tests/api/test_aiui_gateway.py` 追加

**Interfaces:**
- Consumes: 既有注入三件结构。
- Produces: 登录后刷新页面 → 注入脚本跳过 → sessionStorage 保留 JWT → 用户身份保持。

- [ ] **Step 1: 写失败测试**：模拟 sessionStorage 已有值 → GET /chat → 响应注入脚本包含 `!sessionStorage.getItem(` 判空守卫（静态断言注入脚本形态）。
- [ ] **Step 2**: FAIL → 实现 → PASS → 账本检查点。

---

### Task 4: 端到端验收（真实服务）

- [ ] 场景 A（现状不回归）：api_token 配置 + 清空 sessionStorage → 打开 /chat → shell 直连（无登录页）→ 正常对话。
- [ ] 场景 B（JWT 登录流）：api_token 配置 + 手动清 sessionStorage + 登录页凭据登录（预建普通用户）→ 登录成功 → 会话列表只见本人会话 → 对话/审批/附件全链路本人身份 → 刷新页面身份保持（不回退 api_token）。
- [ ] 场景 C（api_token 未配置）：config 注释 api_token → 打开 /chat → 登录页出现 → 凭据登录可用 → 令牌模式贴错误 token → 明确报错。
- [ ] 场景 D（隔离抽查）：用户 A 登录访问用户 B 会话 id → 404/拒绝（P1 C3 机制端到端）。
- [ ] 清单写账本；`sync_aiui_ui.py` 产物同步；检查点 `test(aiui-login): e2e acceptance`。

## 风险与对策

| 风险 | 对策 |
|---|---|
| aiui 侧 JWT 校验与 security.py 漂移（secret fallback/claims） | Task 0 探察 + 校验函数集中 auth_bridge.py 单文件 + 注释同源约束；status 对无效 JWT 只返回 false 不抛 |
| 注入脚本与登录竞争 | 判空注入 + 登录写入在后（登录页在 shell 内、注入在 HTML 头，时序天然注入先——故必须"仅空时写"） |
| api_token 空时的登录可用性 | status/login 均不依赖 api_token；login 走 JWT 签发（jwt_secret 空 = 随机 → 重启失效，README 已有告警，沿用） |
| 前端改动破坏既有 TokenGate 引用 | ShellApp 单点替换；BootScreen 的 re-export 保留（编译期发现破坏）；vitest + build 双门禁 |

## 时间线（1 人）

D1 上午 Task 1（后端端点+测试）；D1 下午 Task 2（前端登录页）；D2 上午 Task 3+4（注入守卫 + e2e）→ **约 1~1.5 个工作日**。P2（refresh 续期、/aiui/auth/me、登录页记住我、管理 blocks 页）不在本计划。
