# 设计：前端知识库两级页 + 用户管理页（对齐 ragbase 接口）

日期：2026-12-12　|　状态：待用户批准　|　前置批次：登录适配（已验收）、PostgreSQL 切换（已验收）

> **本设计取代** 2026-12-12-admin-blocks-pages-design.md（kind=blocks 服务端驱动方案）。
> 取代理由见 §Approaches。原文档将标注 superseded 归档。

## 1. 意图与背景

用户方向裁定：**前端已有的页面大体能满足已实现的知识库接口——页面不大改，做小的相关改动补缺，前端接口路径对齐 ragbase 后端**。

侦察结论支撑该方向：

- 后端管理面在 M9 已基本落地：KB 库级 CRUD + `/rebuild`（`app/api/kb.py`，含用户归属过滤）、文档级上传/列表/删除/单文件 reingest（`app/api/files.py`）、admin 用户管理 list/create/patch（`app/api/users.py`，含防自锁 + 停用/改密即 token 失效）。原 blocks 方案里最重的后端活（块树端点 + action 分发 + `/api/admin/*` 新面）整体免掉。
- 前端 `builtin.knowledge`（`src/app-pages/knowledge/KnowledgePage.tsx`）是上游打磨过的页面：List/Detail 布局、搜索高亮、上传、删除确认、骨架屏、空态；401 踢登录链路已在登录适配中打通。
- blocks 方案的固有短板（core 词表无 password 形态 → Q4 密码明文、表单能力弱）在 React 页面里天然消失。
- 唯一的真实缺口是**模型不匹配**：上游页面是"全局单库、平铺条目"，ragbase 是"多库、文档挂库、按用户隔离"。这决定了页面必须是两级（用户已裁定方案 A）。

## 2. 目标 / 非目标 / 反目标

**目标**

1. Knowledge 页两级化：库列表 → 库详情（文档列表），全部操作对齐 `/api/v1/kb*` 现成接口。
2. 新增用户管理页（admin 专属）：对齐 `/api/v1/users` 现成接口。
3. manifest 注册两页；users 页仅 admin 可见。
4. 后端补三个小缺口：KB 搜索端点、`KbOut.file_count`、`KbCreate.embed_model` 可选化（§5）。

**非目标**

- 不做 blocks 协议端点（随方案废弃）。
- 不动聊天引擎（P1 已闭环）。
- 不注册上游其他内置页（sessions/config/overview 等维持 8900 现状，只有 chat 一页）。
- embed_model 不暴露到任何前端表单（服务端部署配置，且当前向量模型仍在搁置期）。

**反目标**

- 不让前端改动散落失控：改动集中在 knowledge 页目录、新增 users 页目录、builtin 注册表、nav 过滤一处；涉及上游副本的改动以注释标注 ragbase 改动。
- 不在页面/API 泄露服务端内部信息（FileOut 已保证无 path；前端不得请求内部字段）。

## 3. Approaches（已裁定）

**页面模型**（用户已选 A）：

- **A 前端两级化（选定）**：库列表 → 库内文档列表，路径全对齐 `/api/v1/kb*`。中等改动但全是既有组件重组，功能完整：建库/改描述/rebuild/上传/删除/单文件 reingest 全有落点；后端除搜索端点外零新增。
- B 后端平铺适配（否决）：8900 加 `/api/knowledge` 平铺聚合端点，前端几乎不动；但建库/改描述/rebuild 无入口、库归属被抹掉，两头都要动，总成本更高且语义扭曲。

**实现形态**（本次方向变更的核心裁定）：

- C kind=blocks 服务端驱动（原设计，废弃）：零前端构建是唯一优点；后端要新写块树协议面，前端交互能力被 core 词表封顶（Q4 密码明文即其产物）。
- D 复用 React 页面 + 路径对齐（选定）：接受 vite build + sync 分钟级门禁（管线成熟），换交互能力上限与最小后端工作量。

## 4. 已裁定的实现细节（builder 直接照做）

### 4.1 后端（三个小活，全部 TDD）

1. **搜索端点** `POST /api/v1/kb/{name}/search`
   - 入参 `KbSearchIn {query: str(min_length=1), top_k: int|None}`；`extra="forbid"` 与既有 schema 风格一致。
   - 出参 `{"results": [{chunk_id, file_id, filename, content, score}]}`（来自 `retrieval_service.search`，含 filename 回表；meta 不外传——页面用不到，保持最小面）。
   - 归属：`scope.resolve_kb`（非本人/不存在 → 404，与库级路由一致）；空库/无命中 → `{"results": []}`；`EmbeddingError` → 502（与 rebuild 同款 `_detail`）。
   - deps 复用 `get_embedder`/`get_store_factory`（rebuild 同款）。
2. **`KbCreate.embed_model` 可选化**：`str = ""`，空/缺省时由路由填 `settings.default_embed_model`。向后兼容放宽：旧调用（带 embed_model）行为不变；新测试覆盖"不带 embed_model 建库 → 200 且返回 default 值"。理由：嵌入模型是部署配置，不该让每个用户选；当前 tokenhub 向量模型未定，更不该外露。
3. **`KbOut.file_count: int`**：list/get 两路由都要返回（service 层一条聚合 count，避免 N+1）。前端库列表行需要"文档数"。

（用户管理 `/api/v1/users` 与文档级接口零改动，测试回归即可。）

**builder 检查补充的后端小活（本设计裁定）**：

4. **库名校验 500→422**：`kb_service.create_kb` 对保留名/超 50 字符抛的 `ValueError` 目前路由未捕获 → 500；改为捕获 → 422（detail 带原因）+ 测试。前端建库表单同步 `maxlength=50`。
5. **删库物理清理**：`delete_kb_obj` 目前删 DB 行 + 向量目录但不删 `data/uploads/<kb_id>`；补物理删除（新旧两种布局都清，`ignore_errors=True`）+ 测试——前端确认文案"文档与索引一并删除，不可恢复"由此才成立。
6. **admin 列表可见范围（用户已裁定：a 同规则收敛）**：`list_kbs` 对 admin 由"全量"收敛为"自己的 + user_id=0 托管"（与 `resolve_kb` 同规则，一行过滤 + 测试）——消除"列表可见、点开 404"与同名歧义；admin 跨用户知识库运维不在本批范围，将来若需要另立独立 admin 页 + 按 id 寻址设计。

### 4.2 前端 Knowledge 页两级化

数据层（`model.ts` 重写，纯函数可测）：

- `kbRows(body)`：`GET /api/v1/kb` → 行 `{id, name, description, file_count, embed_model, created}`。
- `fileRows(body)`：`GET /api/v1/kb/{name}/files` → 行 `{id, filename, status, chunk_count, error, created}`；`status` 译成页面语言（如 done→"已索引"、error→"索引失败"），`error_msg` 有值时作副行。
- `searchHits(body)`：`POST .../search` → `{id, filename, content, score}`，复用既有 `snippet`/`marked`/`relevance` 做高亮与相关度。

页面（`KnowledgePage.tsx` 改造，复用 `ListDetail`/Modal/确认对话框等既有组件）：

- **库列表视图**：行 = 名称、描述、文档数、创建时间；工具栏 `New knowledge base`（Modal：名称 + 描述；提交 `POST /api/v1/kb`，409 重名提示）；搜索框此处不做库内检索（检索进库后才有意义）。
- **库详情视图**（点行进入，narrow 下 Detail 替换列表，沿用现有 data-drill 模式）：
  - 文档列表：行 = 文件名、状态、块数、时间；上传（Modal 多文件逐个，`POST /api/v1/kb/{name}/files` multipart）；行删除（确认，`DELETE .../files/{id}`）；行操作"重新嵌入"（`POST .../files/{id}/reingest`）。
  - 库级 more 菜单：编辑描述（`PUT /api/v1/kb/{name}`）、重建索引（`POST .../rebuild`，成功 toast 显示重嵌块数——换向量模型后的合法路径）、删除知识库（`DELETE /api/v1/kb/{name}`，确认文案明确"文档与索引一并删除，不可恢复"）。
  - 库内搜索框：`POST .../search`，结果列表（文件名 + 高亮片段 + 相关度），清空即回到文档列表。**相关度口径（builder 检查裁定）**：`score` = store 原始 L2 距离（与 chat `refs_json` 同源，越小越相关，后端不做归一化）；前端 ragbase 改动区**新写**显示函数（`1/(1+d)` 单调归一仅作视觉进度条，升序排列 = 更相关），不复用上游 0..1"越大越好"语义的 `relevance()`。
  - rebuild 成功 toast 显示"已重建 N 个**文件**的索引"（API `reingested` 既有语义 = 文件数，不改 API）。
  - 不显示文件大小列（`FileOut` 无大小字段；不为此扩 API）。
  - **上传格式 = 后端 loaders 实际支持集 `.pdf/.docx/.xlsx/.md/.markdown/.txt`**（终审 I2 裁定：方向是"对齐现成接口、页面小改"，故 UI accept 与文案收窄对齐后端，不为 csv/json/html 补 loaders；此前遗漏的 xlsx 一并补入）。
- 旧链路（`/api/knowledge*`、`/api/chat/attachments` + `index_to_knowledge`）调用点全部移除。

### 4.3 前端用户管理页（新增）

- `src/app-pages/users/UsersPage.tsx` + `model.ts`：
  - 表格：用户名、管理员、停用、创建时间（`GET /api/v1/users`）。
  - 建号 Modal：用户名 + 密码（`<input type="password">`，前端校验 UTF-8 ≤72 字节提示）+ 管理员开关 → `POST /api/v1/users`（409 重名提示）。
  - 行操作 → `PATCH /api/v1/users/{id}`：停用/启用、重置密码（Modal）、升级/降级 admin；自己那行禁用停用/降级项（后端有防自锁 409，前端也拦一道）。
  - 守卫：`/api/auth/status` 的 `is_admin=false` → 渲染"需要管理员权限"空态（数据源已存在，`auth_bridge.resolve_status` 返回 `is_admin`）。
- 注册：`src/builtin/appPages.ts` 加 `pagePlugin('builtin.users', 'users', () => import('@/app-pages/users/UsersPage'))`。

### 4.4 manifest 与导航

- 后端 `app/aiui/manifests.py`：`MANIFEST.pages` 追加两页（**`kind:"native"` + `source:"builtin"`**）：
  - `{id:"knowledge", title:"知识库", icon:"📚", group:"知识", order:5, description:"知识库与文档管理"}`
  - `{id:"users", title:"用户管理", icon:"👥", group:"管理", order:9, description:"账号与权限管理", "adminOnly": true}`（`adminOnly` 为 ragbase 扩展字段）
- **渲染机制（builder 检查修正）**：`PageView` 先查 `getPage(pageId)` 注册表、命中即渲染（不论 kind）；builtin 页（appPages.ts）"manifest 列了才注册"。`kind:"native"` 不进插件 module 加载（loadPlugins 只 import `kind:"react"`），因此**零 loader 改动**——builder 指出的"react 无 module 报加载失败"被 native 绕开；上游 builtin.test.ts 已有 native+source 先例（builtin.artifacts）。
- **adminOnly 服务端过滤（builder 检查修正，前端零改动）**：`GET /api/shell/manifest` 本就挂 `get_current_user` 依赖——`shell_manifest` 按 `principal.is_admin` 过滤掉 `adminOnly` 页（非 admin 的 manifest 里根本没有该页）；`GET /api/pages`（pages_registry）补挂同一依赖并同规则过滤。nav/Sidebar/MobileNav/⌘K palette/layout nav 全部消费 manifest.pages，自动隐藏，无泄露。
- 前端兜底保留：UsersPage 自查 `/api/auth/status` 的 `is_admin`，非 admin 渲染"需要管理员权限"空态（防转发 URL 直达）。
- 既有测试同步：`shell/core-purity.test.ts` 的页面白名单、`builtin/builtin.test.ts` 的 builtin 名单、`app-pages.test.tsx` 注册断言等按新页补齐。

### 4.5 构建与同步门禁

- 改动完成后：`npm test`（node --test，run-tests.mjs）→ `npm run build` → `scripts/sync_aiui_ui.py` → 重启 8900 验证静态产物（既有流程，登录批次已演练）。
- dev 预览：vite `PROXIED_PATHS` 已含 `/api`（含 ws），`/api/v1/*` 无需加清单；`AIUI_DEV_BACKEND` 指向 8900 即可联调真后端。

## 5. 测试与验收

**后端（pytest，TDD，--timeout=60 --timeout-method=thread）**：

1. search 端点：本人命中返回 filename/score、他人/不存在 404、空 query 422、空库 `[]`、EmbeddingError 502。
2. embed_model 可选：缺省建库 → 200 且 `embed_model == settings.default_embed_model`；显式传入行为不变；既有必填断言调整。
3. file_count：list/get 均返回正确计数；增删文档后计数变化。
4. admin 列表同规则收敛：admin `GET /api/v1/kb` 仅含自己 + 托管库；普通用户库不出现；保留名/超长库名 → 422 不再 500；删库后 `data/uploads/<kb_id>` 目录被物理清除。
5. 既有全量回归绿。

**前端（node --test）**：

6. model 层纯函数：kbRows/fileRows/searchHits 解析、状态翻译、错误副行。
7. 页面渲染断言：两级切换（库行点击 → 详情）、建库/上传/删除/rebuild 调用的 fetch 断言、users 页建号/停用/重置密码、非 admin 空态。

**E2E（8900 真后端，PG 模式 admin/admin）**：

8. 登录 → 建库（缺省 embed_model）→ 上传文件 → 状态变"已索引" → 库内搜索有高亮命中 → 单文件 reingest → rebuild → 删库；
9. admin 建 bob → bob 登录只见自己的库（隔离不破）→ admin 停用 bob → bob 旧 JWT 立即失效 → 重置密码后新密可登；admin 自停用被前端+后端双拦；
10. 非 admin 用户 nav 不出现"用户管理"，直接访问该路由见权限空态；
11. 构建产物同步后，8900（不挂 vite）验证同上核心路径。

## 6. 留给 builder 的裁量

- 搜索结果呈现形式（列表 vs 复用 Detail）——以既有组件最省为准。
- KBFile 若有大小存储可加 Size 列，没有就不加（不为列扩 API）。
- users 页是否顺带在 Settings/config 页加入口——非目标内，默认不做。
