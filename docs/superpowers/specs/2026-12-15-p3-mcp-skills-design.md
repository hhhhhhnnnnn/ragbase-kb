# P3 设计：MCP 管理页 + 技能系统

- 日期：2026-12-15
- 状态：设计完成，待 builder check + 用户批准
- 前置：P2（向量融合 + pgvector）已终审闭合；工作树含 P1+P2 未提交改动（基线 1b9d687）
- 流程约定：executing-plans inline + TDD + 账本（.superpowers/sdd/2026-12-15-p3-mcp-skills/progress.md）；各 Task 不单独跑套件，批次末统一验证（用户既定指令）

## 1. 意图与动机

1. **MCP 管理页**：MCP 连接是 ragbase 唯一「后端 API 齐全、新前端零入口」的能力（CRUD 五端点 + admin 托管共享 + 普通用户只读脱敏视图均为现成裁定）；目前唯一入口在 legacy `web/McpPage.tsx`。释放它之后，legacy `web/` 前端只剩回滚价值，按用户「用不到的文件就删掉」原则清理。
2. **技能系统（Skill）**：ragbase agent 的能力 = 4 个硬编码工具 + MCP 动态工具，无法让用户沉淀「怎么做某类事」的可复用知识。技能 = Claude Code 式指令包，用户在技能页创建/管理，agent 对话按需加载——把「让 agent 变强」的入口交给用户。

用户已拍板：技能形态 = Claude Code 式指令包；生效范围 = **A 全局池**（agent 按需自动加载，无会话级挂载）；功能 = 创建 / 编辑 / 删除 / 启用禁用等一系列管理功能。

## 2. 目标 / 非目标 / 反目标

**目标**
- G1 新前端 MCP 管理页：admin 增删改查 + 启停，普通用户只读脱敏列表
- G2 legacy `web/` 前端删除（`web_mount` 配置项一并移除）
- G3 技能 CRUD API + 多用户隔离 + 启停
- G4 agent 运行时接入：system 注入启用技能清单 + `load_skill` 工具按需加载正文
- G5 技能管理页（列表/创建/编辑/删除/启停）
- G6 README 与文档同步

**非目标**
- 跨用户技能共享（技能归创建者；将来可加 admin 托管，与 MCP 同构——本批次不做）
- rag 模式挂技能（rag 是检索直答，无工具循环，技能没有执行面）
- 会话级技能挂载（方案 B/C，技能多了再议）
- 技能市场 / 导入导出 / 版本历史
- 技能内脚本执行（指令包是纯文本；执行任意代码是安全面，明确不做）

**反目标**
- 全量技能正文塞 system prompt（上下文成本不可控——两段式注入是本设计的核心取舍）
- 前端绕过 API 直接改库 / 释放未对接 ragbase 后端的上游空壳页面

## 3. 约束

- 前端为 manifest 注册制：页面组件只有在 `MANIFEST.pages` 声明后才挂载（`appPages.ts` 的 `pagePlugin` 模式，参照 `builtin.users`）
- 多用户语义沿既有裁定：普通用户只见自己名下资源；admin 托管共享仅 MCP（已有）
- 后端测试跑法 `pytest --timeout=60 --timeout-method=thread`；前端 `node scripts/run-tests.mjs`（基线 6 fail 噪音：workbench CRLF、catalog/artifacts ENOENT、legacy page-types、docs rehype）
- 新表走 Base.metadata（sqlite 测试 create_all）+ alembic revision（PG 增量），参照 `c8d9e0f1a2b4` 模式
- 前端页面照 KnowledgePage/UsersPage 既有模式：`ListDetail`/`useJson`/`fetchJson`/`Modal`/`notify`/中文文案 + 源码契约测试

## 4. 方案取向（Approaches）

### MCP 管理页
- **A. ragbase 化 native 页（选定）**：自写 `McpPage`，对齐 ragbase 的 admin/普通用户双视图语义。成本：一个页面 + 测试。
- B. 释放上游 `builtin.connect`：语义不符——上游是「把 docs MCP server 装进 Cursor/VSCode」的引导页，不是连接管理 CRUD。淘汰。
- C. 继续 legacy McpPage：与新前端割裂，且阻删 legacy。淘汰。

### 技能系统
- **A. Claude Code 式指令包 + 两段式注入（选定，用户拍板）**：技能 = name/description/content 纯文本；system 只注入启用技能清单（名称+描述），模型需要时经 `load_skill` 工具加载正文。上下文成本 O(技能数) 行清单 + 按需一份正文。
- B. 全量注入 system：实现最简，但技能一多上下文爆炸，且无法追溯「用了哪个技能」。淘汰。
- C. 轻提示词模板（选中即插）：更轻但无「模型自主按需加载」语义，用户已排除。
- D. 文件目录存储（skills/ 下 SKILL.md）：编辑保存不即时、多用户隔离要自管、与全 PG 数据层割裂。淘汰，选 PG 表。

## 5. 设计

### 5.1 Task 组 A：MCP 管理页

**manifest**：`_MCP_PAGE = {id: "mcp", title: "MCP 连接", kind: "native", icon: "🔌", group: "管理", order: 7, source: "builtin"}`——**不设 adminOnly**（普通用户可见只读列表；页面内部按身份降级）。`appPages.ts` 注册 `pagePlugin("ragbase.mcp", "mcp", () => import("@/app-pages/mcp/McpPage"))`。

**McpPage**（`src/app-pages/mcp/`：`McpPage.tsx` + `model.ts` + `mcp.test.tsx`）：
- 数据：`GET /api/v1/mcp`——admin 得 `McpConnectionOut` 全字段，普通用户得 `McpConnectionPublic`（仅 id/server_name/transport/timeout/enabled/description）。前端以「响应里有无 url 字段」判定视图模式（无 → 只读态），或先调 `/api/auth/status`（UsersPage 既有模式）。
- 列表：行 = server_name + transport Pill + enabled 状态 + description（脱敏视图无凭据字段，天然安全）。
- admin 操作：
  - 新建/编辑 Modal，字段对齐 `McpConnectionCreate/Update`：server_name（`^[A-Za-z0-9_-]{1,50}$`，进工具名前缀）、transport（stdio / sse / streamable_http 三选）、**条件字段**：stdio → command/args/cwd/env；sse+streamable_http → url/headers；公共 → timeout/enabled/description
  - enabled 开关 = `PUT /{sid}` 只传 enabled；删除 = 确认 Modal + `DELETE /{sid}`；重复名 409 → notify 提示
- 普通用户：无操作按钮；页面顶部一行说明「MCP 连接由管理员统一配置，你可以在对话中使用已启用的连接」。

**legacy web/ 删除**（独立 Task，见 §7 待确认项）：
- 删 `web/` 目录、main.py 的 web_mount 挂载分支、`web_mount` 配置项、config 注释、README 相应段落（「旧 web/ 前端默认下线…设 true 整卷回滚」改为「legacy 前端已于 P3 移除，契约路由不变」）。
- 影响面：`web/src/pages/{ChatPage,KbPage,McpPage}.tsx` 三页的功能在新前端均有对等入口（chat/knowledge/mcp——本批次补齐最后一个）。

### 5.2 Task 组 B：技能系统

**数据模型**（`app/db/models.py` + alembic revision）：

```
Skill:
  id          INTEGER PK
  user_id     INTEGER       # 无 FK（项目统一模式，照 KB/MCPConnection）；default=0
                            # 0 = 系统托管：api_token 免登录通道（合成 admin id=0）创建/使用的技能
                            # 登录用户 → own；api_token 模式 → 取 user_id=0 的启用技能（共享池）
  name        VARCHAR(64)   # ^[\w-]{1,64}$（\w 含中文——技能名允许中文）
  description VARCHAR(200)  # system 清单里的一行介绍
  content     TEXT          # 技能正文（markdown），≤ 32_000 字符
  enabled     BOOLEAN DEFAULT true
  create_time / update_time DATETIME
  UNIQUE (user_id, name)
```

**API**（`app/api/skills.py`，`/api/v1/skills`，全部 own 隔离——非本人资源 404 不暴露存在性）：
- `GET ""` → 自己名下列表（含 enabled/content 元数据）
- `POST ""` → 创建（name/description/content 校验：name pattern+唯一 409、content ≤32_000 422）
- `GET /{id}` / `PUT /{id}`（全量更新）/ `DELETE /{id}` / `PATCH /{id}/enabled`（body `{enabled: bool}`）
- schemas：`SkillCreate / SkillUpdate / SkillOut / SkillEnabledIn`（照 Mcp 系 schema 风格）

**运行时**（`app/agent/tools/skill_tool.py` + `chat.py` 接线）：
- `make_load_skill_tool(skills: list[Skill]) -> @tool load_skill(name: str) -> str`：闭包持有 `{name: content}`（仅 enabled 技能）；命中返回正文；未命中/未启用返回引导文本（「未找到该技能或已停用：{name}」，列出可用名）。读取型工具，不进 approval 语义。
- chat.py **agent 分支**（含 resume 路径）：查当前用户 `enabled=true` 技能 → `tools.append(make_load_skill_tool(rows))`；system 追加技能清单段（每技能一行「- {name}：{description}」+ 一句「需要某技能的做法时，先调用 load_skill 加载全文再执行」）。注入点与 `assemble(with_system=False)` 的整合方式由 builder 按 `app/services/` 的 assemble 实现定。
- **resume 语义（builder check Q3 裁定）**：resume 只提交 `Command(resume=...)`、不 rerun assemble——`load_skill` 工具按 resume 时刻的启用集重新挂载（调用已禁用技能会被工具引导文本拒绝，模型自愈）；system 技能清单保持 checkpoint 内原样，不重注入。清单轻微过期可接受，不为它动 checkpoint 完整性。
- rag 分支不注入（非目标，写测试钉住）。

**前端 SkillsPage**（`src/app-pages/skills/`：`SkillsPage.tsx` + `model.ts` + `skills.test.tsx`）：
- manifest `_SKILLS_PAGE = {id: "skills", title: "技能", kind: "native", icon: "🧩", group: "智能", order: 3, source: "builtin"}`；`appPages.ts` 注册 `pagePlugin("builtin.skills", "skills", ...)`（照 users 模式）。
- 卡片/列表：name + enabled 开关（PATCH）+ description + 更新时间；创建/编辑 Modal（name/description/content，content 用等宽 textarea，下方实时字数/32K 上限提示）；删除确认 Modal。
- 空态文案引导：「创建你的第一个技能，教 agent 掌握一类任务的做法」。

### 5.3 测试

- 后端：skills API（CRUD/唯一 409/上限 422/own 隔离 404/启停）；skill_tool（命中返回正文/未启用引导文本）；chat 接线（agent 分支 tools 含 load_skill + system 含清单；rag 分支无注入；resume 注入）；mcp 页无后端改动（API 已存在，既有测试覆盖）。
- 前端：mcp/skills 页面渲染 + 源码契约测试（照 workbench.test 模式）；adminOnly 降级逻辑；manifest 断言。
- 统一批次末跑（用户既定指令），失败定向重跑。

### 5.4 文档

- README：API 段补 /api/v1/skills；「AIUI 前端」段补 MCP/技能页；legacy 移除说明。
- manifests.py：AGENTS 描述不动；页面描述照实。

## 6. 留给 builder 的决定

- system 技能清单的精确注入格式与 assemble 整合点
- 前端 transport 条件字段显隐的具体交互
- 测试用例分解与命名
- alembic revision 文件细节（照 `c8d9e0f1a2b4` 模式）
- McpPage 表单校验的前端兜底方式（后端 pydantic 校验为准）

## 7. 已确认（theirs 回收）

0. **UI 方向（2026-12-15 用户选定）**：两页均为 **方向 B「卡片画廊 + Modal 编辑」**（explore/b.html，对比页 explore/style-explorer.html）。编辑形态 = Modal（720px、radius 16、scrim ink 32%）。探索产物在 `explore/`（a/b/c + manifest + shots）。
   - **主题跟随（用户明确要求）**：MCP/技能页**全 token 实现**（DESIGN.md 铁律 Tokens only——零 hex、零裸 palette 类），自动跟随主题预设与明暗模式切换；**保留四预设切换功能**（Pro 靛蓝/蓝/青/石墨，`proThemePresets()` + `localStorage['aiui-theme-preset']`，框架既有，不动）。
   - **默认 accent = Pro Graphite（石墨）**（用户否决 indigo 淡紫——那是框架出厂默认，非 ragbase 的设计决定）。实现路径裁定：**shell 启动时 `THEME_PRESET_KEY` 无用户选择 → 默认应用 `pro.graphite`**（尊重任何已保存的手动选择）；备选=改 `pro.css` 默认种子（动上游文件，不选）。graphite 只是新默认，用户随时可在调色板切回四预设之一。
   - **飘逸化规格**（b.html 已体现 + 用户验收微调）：卡片 16px 圆角 + 淡描边（ink 5.5%）+ 柔化分层阴影 + hover 浮起 + 内容区大标题行（20/600 + tier-3 副标题）+ 虚线新建卡；**monogram tile 圆形**（rounded-full，呼应卡片圆角——用户反馈方框生硬）；卡片内边距 px-5/py-4（开关等内容不贴容器边缘——用户反馈）；transport pill 用 muted 底 mono；语义色仅 success/danger。卡片网格用普通 CSS 类 `.aiui-card-grid`（app-pages.css；Tailwind 任意值转义选择器曾未命中致卡片全宽——用户实测教训）。
   - 验收：四预设 × 明暗下 MCP/技能页渲染正常；页面源码 grep 无 hex/裸色值。
1. **legacy `web/` 删除**：用户拍板**删**（2026-12-15）。`web/` 目录、main.py web_mount 分支、`web_mount` 配置项一并移除；Task 组 A 收尾执行。
2. **技能归属**（builder check Q1）：`skills.user_id` 无 FK、default=0，照 KB/MCPConnection 统一模式；api_token 合成 admin（id=0）→ 系统托管共享池。
3. **resume 语义**（builder check Q3）：`load_skill` 按当前启用集重挂；system 清单保持 checkpoint 原样，不重注入。
