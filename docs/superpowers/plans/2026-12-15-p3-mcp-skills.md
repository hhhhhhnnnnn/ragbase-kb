# P3：MCP 管理页 + 技能系统 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans（用户既定 inline 模式）逐 Task 实施。步骤用 checkbox（`- [ ]`）跟踪。

**Goal:** 释放 MCP 管理页（前端 native 页 + 删 legacy web/），新建技能系统（PG 表 + CRUD API + agent 两段式注入 + 技能管理页）。

**Architecture:** MCP 页为纯前端释放（后端 API 已齐）；技能系统全栈新建——`skills` 表（user_id 无 FK 照项目统一模式，0=系统托管）→ `/api/v1/skills` own 隔离 CRUD → `make_load_skill_tool` 闭包工具 + system 清单注入（仅 agent/resume 路径）→ skills 前端页。前端均走 manifest 注册制（`appPages.ts` pagePlugin 模式）。

**Tech Stack:** FastAPI + SQLAlchemy + LangGraph（后端）；React 19 + Vite + PraisonAIUI shell（前端）；alembic（迁移）。

**Spec:** docs/superpowers/specs/2026-12-15-p3-mcp-skills-design.md（本计划从 spec 论证，两者同读）

## Global Constraints

- 各 Task **不单独跑全量测试套件**，只跑本 Task 定向测试；批次末 Task 10 统一验证（用户既定指令）
- 后端测试命令：`.\.venv\Scripts\python.exe -m pytest --timeout=60 --timeout-method=thread -q <file>`；前端：`node scripts/run-tests.mjs`（在 `ui/praisonai-ui-frontend/` 下）
- 前端基线 6 fail 噪音（workbench CRLF、catalog/artifacts ENOENT、legacy page-types、docs rehype）不算失败
- **commit 由用户执行**（P1/P2 既定）：每个 Task 末尾的步骤是「账本记账」，不是 git commit；批次末提示用户 commit
- 账本：`.superpowers/sdd/2026-12-15-p3-mcp-skills/progress.md`，每 Task 完成后记一行
- 前端文案全部中文；页面组件照 KnowledgePage/UsersPage 模式（ListDetail/useJson/fetchJson/Modal/notify + 源码契约测试）
- **主题跟随铁律（用户明确要求）**：MCP/技能页**全 token 实现**（DESIGN.md「Tokens only」——零 hex、零裸 Tailwind palette 类、零 `px-*` 控件覆写），一切着色经 `--ui-*`/shadcn 变量；页面必须正确跟随**主题预设切换（Pro 靛蓝/蓝/青/石墨四预设，`proThemePresets()`）**与明暗模式。默认 accent = **Pro Graphite**：shell 启动时 `THEME_PRESET_KEY`（localStorage `aiui-theme-preset`）无用户选择 → 默认应用 `pro.graphite`；已保存的任何手动选择必须被尊重（见 Task 10）
- 技能名 pattern `^[\w-]{1,64}$`（\w 含中文）；description ≤200；content 1..32_000 字符
- `Skill.user_id` **无 FK**、`default=0`（0 = 系统托管/api_token 免登录通道共享池）——照 KB/MCPConnection 统一模式
- MCP 凭据脱敏由后端保证（admin=`McpConnectionOut`、普通用户=`McpConnectionPublic`），前端不得自行回显敏感字段

## Review Focus

1. **api_token 免登录通道**（合成 principal id=0 无 users 行）：技能读写必须归 `user_id=0` 共享池，不得因 FK/归属炸 500。测试见 Task 5 步骤 1（`test_api_token_principal_uses_system_pool`）。
2. **跨用户越权**（PUT/DELETE 他人技能）：必须 404 不暴露存在性。测试见 Task 6 步骤 1（`test_other_users_skill_is_404`）。
3. **重复名 / 超限输入**：同用户重名 409；content >32_000、name 非法 422。测试见 Task 6 步骤 1（`test_duplicate_name_409` / `test_content_over_limit_422`）。
4. **load_skill 引用已禁用/已删除技能**（resume 场景高发）：返回引导文本不炸、列出可用名。测试见 Task 7 步骤 1（`test_load_skill_miss_returns_guidance`）。
5. **rag 模式不得注入技能**（无工具执行面）：rag 分支 tools 无 load_skill、messages 无技能清单。测试见 Task 8 步骤 1（`test_rag_mode_has_no_skills`）。

---

### Task 1: McpPage 数据层（model.ts）+ manifest 注册

**Files:**
- Create: `ui/praisonai-ui-frontend/src/app-pages/mcp/model.ts`
- Create: `ui/praisonai-ui-frontend/src/app-pages/mcp/mcp.test.ts`
- Modify: `ui/praisonai-ui-frontend/src/builtin/appPages.ts`（追加一行 pagePlugin）
- Modify: `app/aiui/manifests.py`（`_MCP_PAGE` + pages 数组）

**Interfaces:**
- Consumes: 后端 `GET /api/v1/mcp`（admin → `McpConnectionOut` 全字段含 url/command/args_json/headers_json/env_json/cwd；普通用户 → `McpConnectionPublic` 仅 id/server_name/transport/timeout/enabled/description）
- Produces: `type McpRow = { id; serverName; transport; enabled; description; timeout; admin: boolean; url?; command?; args?; headers?; env?; cwd? }`；`mcpRows(payload: unknown[]): McpRow[]`（按「有无 url 字段」判 admin 视图）；`emptyForm()` / `toFormBody(form, transport)`（创建/编辑表单 ↔ API payload 换算，transport 条件字段裁剪）

- [ ] **Step 1: 写失败测试** `mcp.test.ts`：`mcpRows` 对 Out 载荷判 admin=true、对 Public 载荷判 admin=false 且不携带凭据字段；`toFormBody` 在 stdio 下只带 command/args/cwd/env、在 sse/streamable_http 下只带 url/headers
- [ ] **Step 2: 跑测确认失败** `node scripts/run-tests.mjs app-pages/mcp` → FAIL（模块不存在）
- [ ] **Step 3: 实现** `model.ts`（纯函数层，照 knowledge/model.ts 风格）
- [ ] **Step 4: 跑测确认通过** 同 Step 2 → PASS
- [ ] **Step 5: manifest 注册**：`manifests.py` 加 `_MCP_PAGE = {"id": "mcp", "title": "MCP 连接", "kind": "native", "icon": "🔌", "group": "管理", "order": 7, "source": "builtin"}`（**无 adminOnly**）；`appPages.ts` 追加 `pagePlugin('ragbase.mcp', 'mcp', () => import('@/app-pages/mcp/McpPage'))`；`tests/api/test_aiui_gateway.py` 的 manifest 断言补 mcp 页 id
- [ ] **Step 6: 定向验证** `pytest tests/api/test_aiui_gateway.py -q` + `node scripts/run-tests.mjs app-pages/mcp` → 全 PASS
- [ ] **Step 7: 账本记账**

### Task 2: McpPage 页面组件

**Files:**
- Create: `ui/praisonai-ui-frontend/src/app-pages/mcp/McpPage.tsx`
- Modify: `ui/praisonai-ui-frontend/src/app-pages/mcp/mcp.test.ts`（或新增 `mcp.test.tsx` 渲染测试）

**Interfaces:**
- Consumes: Task 1 的 `McpRow/mcpRows/emptyForm/toFormBody`；`fetchJson/useJson`（`@/sdk/services`、`../shared`）；`Modal/ModalActions/notify/Button/ListDetail`（照 KnowledgePage 导入模式）
- Produces: 默认导出 `McpPage`（page: ShellPage）——列表（server_name/transport Pill/enabled/description）、admin 判断（行.admin 或 `/api/auth/status`，照 UsersPage 模式）、新建/编辑 Modal（transport 三选 + 条件字段显隐 + enabled 开关）、删除确认 Modal、重复名 409 notify、普通用户只读态（无操作按钮 + 顶部说明行「MCP 连接由管理员统一配置，你可以在对话中使用已启用的连接」）

- [ ] **Step 1: 写失败渲染测试**：admin 视图渲染出「新建连接」按钮与列表行；Public 载荷下无操作按钮且出现说明行；编辑 Modal 按 transport 显隐字段（stdio → 有 command 输入、无 url 输入）
- [ ] **Step 2: 跑测确认失败**
- [ ] **Step 3: 实现 McpPage.tsx**（照 KnowledgePage 结构；Modal 表单状态用 model.ts 的 emptyForm/toFormBody）
- [ ] **Step 4: 跑测确认通过**；`node scripts/run-tests.mjs app-pages/mcp` 全绿
- [ ] **Step 5: 账本记账**

### Task 3: SkillsPage 数据层 + manifest 注册

**Files:**
- Create: `ui/praisonai-ui-frontend/src/app-pages/skills/model.ts` + `skills.test.ts`
- Modify: `app/aiui/manifests.py`（`_SKILLS_PAGE`）+ `builtin/appPages.ts`（pagePlugin）

**Interfaces:**
- Consumes: 后端 `GET /api/v1/skills`（Task 6 产出；前端先按契约写测试，Task 6 前页面不接真实后端也能渲染测试）
- Produces: `type SkillRow = { id; name; description; enabled; contentChars; updateTime }`；`skillRows(payload: unknown[]): SkillRow[]`；`skillListBlock(rows): string`（system 清单文本的同构前端预览，仅展示用）

- [ ] **Step 1: 写失败测试**：`skillRows` 映射字段 + contentChars = content.length；`skillListBlock` 输出每行 `- {name}：{description}`
- [ ] **Step 2: 跑测确认失败** `node scripts/run-tests.mjs app-pages/skills`
- [ ] **Step 3: 实现 model.ts**
- [ ] **Step 4: 跑测确认通过**
- [ ] **Step 5: manifest 注册**：`_SKILLS_PAGE = {"id": "skills", "title": "技能", "kind": "native", "icon": "🧩", "group": "智能", "order": 3, "source": "builtin"}`；`appPages.ts` 追加 `pagePlugin('builtin.skills', 'skills', () => import('@/app-pages/skills/SkillsPage'))`；gateway manifest 断言补 skills 页 id
- [ ] **Step 6: 定向验证** 同 Task 1 Step 6 → 全 PASS
- [ ] **Step 7: 账本记账**

### Task 4: 删除 legacy web/ 前端

**Files:**
- Delete: `web/`（整目录）
- Modify: `app/main.py`（web_mount 挂载分支移除）
- Modify: `app/core/config.py`（`web_mount` 字段移除）
- Modify: `config.example.yaml` + `config.yaml` 注释（web_mount 段移除，如存在）
- Modify: `README.md`（「AIUI 前端」段与 legacy 提及处改为「legacy 前端已于 P3 移除，契约路由不变」）
- Test: 全量前端测试 + 后端启动冒烟（本 Task 允许跑前端全量——删除类改动以「无残留引用」为验收）

**Interfaces:**
- Consumes: 无
- Produces: 无 web_mount 的 main.py（启动行为不变）；前端全量测试 fail 数 ≤ 基线 6

- [ ] **Step 1: grep 确认 web/ 引用面**（main.py web_mount、config、README、tests 里对 web/ 的引用清单）
- [ ] **Step 2: 删除** `web/` 目录与上述引用点
- [ ] **Step 3: 验证**：后端 `pytest tests/ -q -k "main or config"`（main/config 相关）+ 服务器启动冒烟 `/health`；前端全量 `node scripts/run-tests.mjs`（fail ≤ 6 基线）；README 无 `web/` 残留引用（grep `web_mount|web/src` 为空）
- [ ] **Step 4: 账本记账**

### Task 5: Skill 模型 + alembic 迁移

**Files:**
- Modify: `app/db/models.py`（`class Skill(Base)`）
- Create: `migrations/versions/<rev>_skills.py`（down_revision=`c8d9e0f1a2b4`，照 `c8d9e0f1a2b4` 文件模式）
- Test: `tests/api/test_skills_api.py`（本 Task 只写模型级用例；API 用例 Task 6 续写同文件）

**Interfaces:**
- Consumes: `Base`（app/db/models.py 既有声明式基类）
- Produces: `class Skill(Base)`：`__tablename__ = "skills"`；`id: Mapped[int]` PK；`user_id: Mapped[int] = mapped_column(default=0)`（**无 FK**）；`name: Mapped[str] = mapped_column(String(64))`；`description: Mapped[str] = mapped_column(String(200), default="")`；`content: Mapped[str] = mapped_column(Text)`；`enabled: Mapped[bool] = mapped_column(default=True)`；`create_time/update_time: Mapped[datetime]`（照 KB 的 `func.now()` 模式）；`__table_args__ = (UniqueConstraint("name", "user_id", name="uq_skill_name_user"),)`

- [ ] **Step 1: 写失败测试**（sqlite 内存 session）：建表后 insert 同 (user_id, name) 两行触发 IntegrityError；`user_id=0` 可正常插入（api_token 模式归属）——测试名 `test_unique_name_per_user` / `test_system_pool_user_zero_allowed`
- [ ] **Step 2: 跑测确认失败** `pytest tests/api/test_skills_api.py -q` → FAIL（无 Skill）
- [ ] **Step 3: 实现** `Skill` 模型 + alembic revision（`op.create_table("skills", ...)`，无方言守卫需求——普通表 sqlite 也要建，revision 内直接 create；downgrade drop）
- [ ] **Step 4: 跑测确认通过**；真实 PG 冒烟 `.\.venv\Scripts\python.exe -m alembic upgrade head` → 无错（登录 PG 后 `SELECT to_regclass('skills') IS NOT NULL` 为 t）
- [ ] **Step 5: 账本记账**

### Task 6: skills CRUD API

**Files:**
- Modify: `app/api/schemas.py`（`SkillCreate/SkillUpdate/SkillEnabledIn/SkillOut`）
- Create: `app/api/skills.py`（`skills_router = APIRouter(prefix="/api/v1/skills", tags=["skills"])`）
- Modify: `app/main.py`（include_router，照 users_router 模式）
- Test: `tests/api/test_skills_api.py`（续写）

**Interfaces:**
- Consumes: Task 5 的 `Skill` 模型；`get_current_user`/`get_session`（deps 模式）；`_require_admin` 不需要（全部 own）
- Produces:
  - `SkillCreate(name: str = Field(pattern=r"^[\w-]{1,64}$"), description: str = Field(default="", max_length=200), content: str = Field(min_length=1, max_length=32000))`
  - `SkillUpdate(name/description/content 全 Optional)`；`SkillEnabledIn(enabled: bool)`；`SkillOut(id, name, description, content, enabled, create_time, update_time)`（`model_validate` from_attributes）
  - 路由：`GET ""` / `POST ""` / `GET /{sid}` / `PUT /{sid}` / `DELETE /{sid}` / `PATCH /{sid}/enabled`——全部按 `user_id == principal.id` own 隔离，他人资源 404；重名 IntegrityError → 409「技能已存在: {name}」

- [ ] **Step 1: 写失败测试**（client 模式照 tests/test_files_api.py 的 TestClient fixture）：CRUD 全链路；`test_duplicate_name_409`；`test_content_over_limit_422`（32_001 字符）；`test_name_pattern_422`（含 `/` 等非法字符）；`test_other_users_skill_is_404`（用户 B PUT/GET 用户 A 的技能 → 404）；`test_api_token_principal_uses_system_pool`（principal id=0 建技能 → 存出 user_id=0，再 GET 可见）；`test_enabled_patch_flips`
- [ ] **Step 2: 跑测确认失败**
- [ ] **Step 3: 实现** schemas + skills.py + main.py 注册
- [ ] **Step 4: 跑测确认通过** `pytest tests/api/test_skills_api.py -q`
- [ ] **Step 5: 账本记账**

### Task 7: load_skill 工具

**Files:**
- Create: `app/agent/tools/skill_tool.py`
- Test: `tests/test_skill_tool.py`

**Interfaces:**
- Consumes: Task 5 的 `Skill` 行对象（仅读 name/description/content）
- Produces: `make_load_skill_tool(skills: list) -> BaseTool`——工具名 `load_skill`，参数 `name: str`；命中返回该技能正文；未命中/已禁用返回引导文本（含「未找到技能或已停用：{name}」+ 可用技能名列表）；`skills=[]` 时工具仍可构造（返回全局引导文本）

- [ ] **Step 1: 写失败测试**：`test_load_skill_hit_returns_content`；`test_load_skill_miss_returns_guidance`（构造后把行从闭包集中剔除模拟禁用 → 调用返回引导文本且含另一可用技能名）；`test_load_skill_empty_pool_guidance`
- [ ] **Step 2: 跑测确认失败**
- [ ] **Step 3: 实现**（`@tool` 装饰器模式照 web_search.py；docstring 写清「加载技能全文」用途——bind_tools 靠它给模型选）
- [ ] **Step 4: 跑测确认通过**
- [ ] **Step 5: 账本记账**

### Task 8: chat.py 接线（agent/resume 注入 + rag 不注入）

**Files:**
- Modify: `app/api/chat.py`（agent 分支 ≈:257 与 resume 分支 ≈:310）
- Modify: `app/aiui/gateway.py` 无需改（refs 语义不变）
- Test: `tests/api/test_chat_skills.py`

**Interfaces:**
- Consumes: Task 6 的 `Skill` 查询（`select(Skill).where(user_id == user.id, enabled == True)`）；Task 7 的 `make_load_skill_tool`
- Produces: agent 分支行为——启用技能非空时 `tools` 追加 `make_load_skill_tool(rows)`，且在 `assemble(...)` 产出 messages 后 prepend 一条 `SystemMessage`（技能清单段：每行 `- {name}：{description}` + 指引「需要某技能的做法时，先调用 load_skill 加载全文再执行」；精确注入格式可由 builder 依 assemble 实现微调）；启用技能为空 → 行为与现状完全一致（不挂工具、不注入）；rag 分支不变；resume 分支同 agent 分支（清单不重注入——checkpoint 内原样，仅重挂工具）

- [ ] **Step 1: 写失败测试**（照 tests/api/test_rag_fusion.py 的 fake/real_deps 模式）：`test_agent_mode_mounts_load_skill_and_list`（启用 1 技能 → fake LLM 收到的 tools 含 load_skill、messages 首条 system 含技能名与描述）；`test_agent_mode_no_skills_unchanged`（无技能 → messages/tools 与基线一致）；`test_rag_mode_has_no_skills`；`test_disabled_skill_not_mounted`；`test_api_token_agent_uses_system_pool`（principal id=0）
- [ ] **Step 2: 跑测确认失败**
- [ ] **Step 3: 实现** chat.py 两分支接线（抽 `_attach_skills(session, user, tools, messages) -> messages` 小函数供两分支复用，避免复制）
- [ ] **Step 4: 跑测确认通过** `pytest tests/api/test_chat_skills.py tests/api/test_rag_fusion.py -q`（fusion 回归防误伤）
- [ ] **Step 5: 账本记账**

### Task 9: SkillsPage 页面组件

**Files:**
- Create: `ui/praisonai-ui-frontend/src/app-pages/skills/SkillsPage.tsx`
- Modify: `ui/praisonai-ui-frontend/src/app-pages/skills/skills.test.ts`（续写渲染测试，或拆 `skills.test.tsx`）

**Interfaces:**
- Consumes: Task 3 的 `SkillRow/skillRows`；Task 6 的 API 契约（`fetchJson('/api/v1/skills')`、PATCH `/api/v1/skills/{id}/enabled`）
- Produces: 默认导出 `SkillsPage`——卡片/列表（name + enabled 开关 + description + contentChars + updateTime）、创建/编辑 Modal（name/description/content 等宽 textarea + 实时字数/32K 提示）、删除确认 Modal、空态文案「创建你的第一个技能，教 agent 掌握一类任务的做法」、重名 409/超限 422 notify

- [ ] **Step 1: 写失败渲染测试**：列表渲染行；启用开关触发 PATCH（mock fetch 断言 url+method+body）；编辑 Modal 字数提示随输入变化；空态文案
- [ ] **Step 2: 跑测确认失败**
- [ ] **Step 3: 实现 SkillsPage.tsx**（照 McpPage/KnowledgePage 结构）
- [ ] **Step 4: 跑测确认通过** `node scripts/run-tests.mjs app-pages/skills app-pages/mcp` 全绿
- [ ] **Step 5: 账本记账**

### Task 10: 默认主题预设 Graphite + 文档同步

**Files:**
- Modify: `ui/praisonai-ui-frontend/src/shell/themePresets.ts`（或 shell 启动装配点，builder 按恢复逻辑选最小侵入处）
- Modify: `README.md`（API 段补 `/api/v1/skills`；「AIUI 前端」段补 MCP/技能页与默认主题说明）
- Modify: `app/aiui/manifests.py` 页面 description（如与实际不符）
- Test: 前端测试（themePresets 相关既有测试文件内追加）

**Interfaces:**
- Consumes: `THEME_PRESET_KEY = 'aiui-theme-preset'`（shell/themePresets.ts 既有持久化键）；`proThemePresets()`（proTokens.ts）
- Produces: **默认预设行为**——`THEME_PRESET_KEY` 无用户选择时，shell 启动默认应用 `pro.graphite`；已保存的任何预设选择（含 indigo/blue/teal）原样恢复；用户切换后按既有逻辑持久化。不改 `pro.css` 上游种子。

- [ ] **Step 1: 写失败测试**：无存储值 → 启动后 html 种子为 graphite（`--seed-pro-accent` = graphite 值）；存储值为 `pro.indigo` → 恢复 indigo（不被默认覆盖）
- [ ] **Step 2: 跑测确认失败**
- [ ] **Step 3: 实现默认预设逻辑**（最小侵入：仅在无存储值时应用 pro.graphite 的 `--seed-pro-*`）
- [ ] **Step 4: 跑测确认通过**（含既有 themePresets/layouts 测试回归）
- [ ] **Step 5: README/manifests 文档同步**
- [ ] **Step 6: 账本记账**

### Task 11: 批次末统一验证（Run deferred，用户既定）

**Files:**
- Create: `.superpowers/sdd/2026-12-15-p3-mcp-skills/progress.md` 各 Task 记账（随做随写，非本 Task 才建）

**Interfaces:**
- Consumes: Task 1-10 全部产出
- Produces: 可 commit 的工作树

- [ ] **Step 1: 后端全量一次** `pytest --timeout=60 --timeout-method=thread -q`（预期：基线 + 新增全绿）
- [ ] **Step 2: 前端全量一次** `node scripts/run-tests.mjs`（fail ≤ 基线 6；新增测试全绿）
- [ ] **Step 3: build + sync + 重启 8900 冒烟**（`python scripts/sync_aiui_ui.py`；重启后 `/health` + 浏览器 DOM 验证：MCP/技能页挂载、admin CRUD 一轮、普通用户只读、技能创建后 agent 对话引用技能、**主题跟随**——切 Pro 靛蓝/蓝/青/石墨四预设 + 明暗，两页着色跟随无残留（DOM 断言取 computed style，无截图；页面源码 `grep -P '#[0-9a-fA-F]{3,6}'` 于新增 tsx/ts 零命中）
- [ ] **Step 4: 终审 fresh reviewer**（subagent_codex，终审范围 = P3 工作树增量）→ Critical/Important 一轮修复 → Minor 记账 → 账本终账
- [ ] **Step 5: 提示用户 commit**

## Self-Review 记录

- Spec 覆盖：G1（Task 1-2）/ G2（Task 4）/ G3（Task 5-6）/ G4（Task 7-8）/ G5（Task 3+9）/ G6（Task 10）——全覆盖
- 类型一致性：`make_load_skill_tool(skills: list)` 在 Task 7 定义、Task 8 同名消费；`McpRow/skillRows` 在 Task 1/3 定义、Task 2/9 同名消费——已核对
- Review Focus 五条各有归属测试（见 Global Constraints 后清单）
- 比例：计划 ≈ spec 1.5 倍，无函数体转录
