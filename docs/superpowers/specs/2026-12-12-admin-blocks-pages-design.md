# 管理 blocks 页设计（用户管理 + 知识库管理）

状态：**已作废（superseded）**——用户方向裁定改为"复用现有 React 前端页面 + 接口路径对齐"，新设计见
docs/superpowers/specs/2026-12-12-frontend-kb-users-pages-design.md。本文档仅留档。
日期：2026-12-12
关联：docs/superpowers/plans/2026-12-12-postgresql-switch.md（已完成，本设计验收直接跑在 PG 上）

## 意图与为什么

ragbase 向产品级方向发展：登录体系与多用户数据层已就位，但账号与知识库的运维动作（建号、停用、改密、建库、上传、删库、重建索引）目前只能靠 REST 手工调用。本设计把它们做成应用内页面，admin 登录后点侧边栏即可完成日常运维。

## 目标 / 非目标 / 反目标

**目标**
1. 两个管理页：**用户管理**、**知识库管理**，出现在侧边栏"管理"分组，**仅 admin 可见可进**；
2. 用户管理：列表（用户名/管理员/停用/创建时间）、建号（用户名+密码+管理员开关）、停用/启用、重置密码、升降级；
3. 知识库管理：列表（库名/描述/模型/文件数/归属）、建库、删除库、上传文档（multipart 摄取）、重建索引（换模型迁移路径产品化）；
4. 全部走服务端 blocks 页——**前端零构建改动**，动作闭环（POST → 返回块树整页刷新或 toast）。

**非目标**（本轮不做）
- 普通用户自助页（用户自助改密、个人知识库入口）；
- 角色细分（保持 admin/普通两级）、操作审计日志、上传进度条/异步任务队列；
- 分页（用户/知识库量级 <100，全量列表）。

**反目标**
- 不改 chat 主流程与既有端点行为；不引入前端构建产物变更（manifest 属后端数据）；不绕过既有归属/防自锁校验。

**与上游 Knowledge 页的关系**（2026-12-12 用户提问后补）
- 上游自带 `builtin.knowledge` 页（KnowledgePage，英文"Knowledge base"）：平铺知识条目模型，文件上传依赖 `POST /api/chat/attachments` 的 `index_to_knowledge` 标记——ragbase 从未实现该标记，且 `/api/knowledge*` 端点已被 P1 改接为多知识库模型，形态不匹配；
- 8900 现状：该页未被启用（侧边栏仅"对话"）；
- 本设计动作：manifest 显式禁用 `builtin.knowledge`（`"builtins": {"disabled": ["knowledge"]}`，以 builtin 启停机制的既有语义为准），管理 blocks 页成为知识库运维的**唯一正式入口**；未来若做"普通用户知识体验"，重新设计（届时再评估恢复上游页或扩展 blocks 页）；
- 验收增项：admin 与普通用户的侧边栏都不得出现英文 Knowledge 页。

## 约束

- 纯增量：新增 `app/aiui/admin_pages.py`（块树构建与动作分发）+ `manifests.py` 增两页 + `ui_routes.py` 挂四端点；**不改** chat/conversations/auth/security/既有 aiui 端点行为；
- 鉴权双保险：manifest 按 principal 过滤（普通用户侧边栏看不到"管理"组）**且**四个端点独立 `_require_admin`（绕过 UI 直调 REST 也 403）；
- 动作协议：`{action: "<动作名>", ...字段, _params}` POST 到页 actionEndpoint，按 `action` 分发；响应 `_components` 整页替换或 `{message}/{error}` toast（前端 BlockPage 既有契约，不新增前端代码）；
- 块词表仅用 core 现有类型：header/table/form/`form_action`/`text_input`/`checkbox_input`/`select_input`/`switch_input`/`button`/`button_group`/`alert`/`badge`/`file_upload`/`empty`/`divider`/`key_value_list`；
- 用户操作沿用 users.py 既有校验语义（重名 409、防自锁"不能停用或降级自己"、改密/停用触发 token_version+1 使旧 JWT 失效）——管理页动作**直接调用 users.py 路由函数**（create_user/patch_user 为纯函数式签名，username→user_id 服务端映射），不复制代码。

## Builder 检查裁定（2026-12-12，四问全裁定）

**Q1 管理范围 = 全库（按 kb.id 直取）。** admin 在 P1 既有语义里本就是全量可见可管（list_kbs admin 全量、history/会话 admin 绕归属），管理页沿用该语义：列表展示全部库（含归属列），四个动作**按 kb.id 直取对象调 service**，不经 name 归属漏斗——不算"绕过校验"（admin 超管语义），普通用户之间的隔离与普通用户路径完全不受影响。select 的 value 取 **kb.id**（(name,user_id) 同名可并存，按 name 有歧义）。admin 建库沿用托管语义（user_id=0，全员可见）。

**Q2 上传 = 附件中转（builder 实测否决了我原两个设想）。** file_upload 块硬编码上传到 `/api/chat/attachments`（无 upload-url props）、表单收集时跳过文件 input——唯一零前端改动路径：选文件即存附件（data/attachments + AiuiAttachment 行）→ 表单提交 `{action:'upload', kb_id, attachment_id}` → 动作按 attachment_id 读回字节 → ingest_service 摄取。副作用处置：①`attachment_max_mb` 配置对齐到 20MB（config.yaml 一行，消除与摄取上限的落差）②摄取**成功后清理**已消费附件（文件+行）③选后未提交的孤儿附件清理机制备案为后续 minor。**不新增第五个端点**（保持四端点约束）。

**Q3 重建的模型框 = 只读展示。** 换模型 = 改 config 的 `embedding_model` + 重启 + 逐库点"重建索引"（既有设计"rebuild 是换模型唯一合法途径"的延伸，不新增按请求传模型的能力）。展示口径取 **settings.embedding_model**（embedder 实际生效值）。**印章漂移消除**：config.yaml 的 `default_embed_model` 对齐为同一豆包模型（此前与 embedding_model 不一致会导致"印章写 A、向量实际 B"）；管理页建库印章显式写 embedding_model（不走 default 兜底）。

**Q4 密码输入 = v1 接受明文（守住零前端构建），标注待用户认可。** core 词表无 password 形态（text_input 不读 props.type）。处置：表单下加提示文案"密码在页面上明文显示，提交后立即哈希存储"；`password_input`（text_input 读 props.type 一行改动）列为 P2 前端增强候选——若你要求现在就做密码遮蔽，计划会加一个最小前端任务（构建+同步门禁成熟，成本可控）。

**Builder 小点采纳**：pages_registry 与 shell_manifest 同源按 principal 过滤；知识库重名错误码统一 409。

## 方案取舍

| 方案 | 说明 | 取舍 |
|---|---|---|
| **A. 服务端 blocks 页（选定）** | manifest 增两个 `kind:"blocks"` 页 + 后端块树/动作端点 | 前端零构建；成本约为 B 的 1/3；样式受 core 词表约束（表格+表单场景完全够用） |
| B. 前端 React 插件页 | manifest.plugins 挂自定义 JS，registerPage 写完整 React | 视觉/交互自由，但引入前端构建、插件加载链路与一整层验收面；对"表格+表单"管理页属于过度投入 |

## 页面草图

**用户管理**（/api/admin/users）：

```
┌ 用户管理 ──────────────────────────────────────────────┐
│ [table] 用户名 | 管理员(badge) | 状态(badge) | 创建时间  │
│         admin   ✓        启用     2026-12-01            │
│         bob     —        启用     2026-12-02            │
│ ── 创建用户 ──                                          │
│ [form action=create]                                    │
│   用户名[text_input] 密码[text_input] 管理员[checkbox]  │
│   [创建用户(form_action)]                               │
│ ── 账号操作 ──                                          │
│ [form action=set_password] 用户名[select] 新密码[text] [重置密码] │
│ [form action=set_disabled] 用户名[select] 停用[switch]  [应用]   │
│ [form action=set_admin]    用户名[select] 管理员[switch] [应用]  │
└─────────────────────────────────────────────────────────┘
```

**知识库管理**（/api/admin/kb）：

```
┌ 知识库管理 ────────────────────────────────────────────┐
│ [table] 库名 | 描述 | 模型(badge) | 文件数 | 归属        │
│ ── 创建知识库 ──                                        │
│ [form action=create] 库名[text] 描述[text] [创建]       │
│   （模型固定当前 embedding_model，页头 badge 展示）      │
│ ── 上传文档 ──                                          │
│ [form action=upload] 知识库[select] [file_upload] [上传]│
│ ── 库操作 ──                                            │
│ [form action=delete] 知识库[select] [删除库(危险态)]    │
│ [form action=rebuild] 知识库[select] 模型[text=当前] [重建索引] │
└─────────────────────────────────────────────────────────┘
```

动作响应统一：成功 → 返回整页块树（列表已刷新）+ toast message；失败 → HTTP 4xx/5xx `{detail}` → 前端 error toast（BlockPage 既有行为）。

## 端点设计（新增，均 admin-only）

| 端点 | 作用 |
|---|---|
| `GET /api/admin/users` | 用户页块树（表格取 users 全量，表单含 select 选项） |
| `POST /api/admin/users/action` | action 分发：create / set_password / set_disabled / set_admin——内部调用 users.py 同等校验（重名 409、防自锁、token_version+1） |
| `GET /api/admin/kb` | 知识库页块树（列表聚合 kb+文件数+归属用户名） |
| `POST /api/admin/kb/action` | action 分发：create / upload（multipart）/ delete / rebuild——复用 kb_service/ingest_service/scope |

manifest.pages 增两页（kind=blocks、group=管理、icon 🧑‍💼/📚、order 10/11），apiEndpoint/actionEndpoint 指向上表；`shell_manifest` 按 principal 过滤：非 admin 不含这两页。

**上传接法**（builder 实现时二选一并记录）：a. `file_upload` 块若走 action multipart → action 分发器识别 `action=upload` 直调 ingest；b. 若其协议为独立上传 URL → 块 props 给 upload url = 既有 `POST /api/v1/kb/{name}/files` 直传。两者都不新增前端代码。

## 留给 builder 的决定

- file_upload 块提交形态的核实与二选一（见上）；
- 表格块的列配置具体字段名（以 normalize/table 词表实测为准）；
- select 选项与 table 行的对应展示细节（用户名唯一，用作用户操作键）；
- 危险动作（删库）的二次确认块形态（expander 折叠确认或 badge 提示，词表内取）。

## 验收清单（进实施计划的验收任务）

1. admin 登录 → 侧边栏出现"管理"组两页；普通用户（p15alice）登录 → 侧边栏无"管理"组，直调四端点 → 403；
2. 用户管理：建号（重名 409 提示）、停用 bob → bob 旧 JWT 立即失效、重置密码后新密可登、admin 自停用被拒（防自锁）；
3. 知识库管理：建库 → 管理页列表即现；上传文档（真实豆包/可用嵌入模型）→ 文件数 +1；rag 问答命中；删库 → 列表消失、FAISS 目录清理；重建索引 → 印章回写；
4. 嵌入模型不可用时上传 → 502 toast（不被管理页吞错）；
5. 全量 sqlite 套件绿 + e2e_pg_check 22/22 不回归 + 管理页新增测试绿；
6. admin 与普通用户侧边栏均不出现英文 Knowledge 页（builtin.knowledge 已禁用）。
