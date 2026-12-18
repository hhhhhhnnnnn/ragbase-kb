# P4 自定义智能体（agents）设计

日期：2026-12-17 ｜ 状态：待评审
前置：P3（技能/MCP 管理页）已终审完成；`docs/superpowers/specs/2026-12-16-tool-permission-mode-design.md`（会话级工具权限三档）已设计未实施，与本批正交。

## 意图

P1–P3 攒齐了三块积木：知识库（素材）、MCP 连接（工具）、技能（方法论）。本批把它们组合成**用户可定义的智能体**：管理页创建角色（名称/描述/人设提示词/模式/绑库/勾技能/选 MCP 连接），卡片「开始对话」进入聊天页按该角色专门渲染。原对话组件保留为**通用对话**（知识库问答/通用智能体选择器不变）。

## 用户裁定（Rulings）

1. **对话分流**：原 chat 组件保留 = 通用对话；自定义 agent 从管理页进入，对话页专门渲染该 agent 的会话（会话绑定 agent 身份）。
2. **人设提示词**：agent 定义含用户自定义 system prompt（如「你是叙事领域的专家…」）。
3. **MCP 连接级选择**：表单勾选启用哪些 MCP 连接（连接的全部工具生效）；工具级勾选不做。

## 关键既有事实（ recon 已核实）

- `RunIn.agent` 已传智能体名；`gateway._agent_mode()`（gateway.py:60）按静态 AGENTS 映射 mode，未知 → `agent`。`run_started` 帧回显 `agent_name`。
- `GET /api/agents/definitions`（ui_routes.py:138）现返回 `{"agents": AGENTS}` 静态只读两行；聊天页 `fetchAgents()`（chat-engine/api.ts:111）合并 `/agents` + `/api/agents/definitions`，**是聊天页选择器的数据源**。
- `normalizeSession` 已读 `agent_id`/`agent` 字段（ChatSession.agent 槽位现成，当前恒空）。
- `assemble()`（agent_v2.py）：agent 模式 system = `SYSTEM_PROMPTS['agent']` + 摘要**并入同帧**；rag 模式 `with_system=False`，摘要独立成帧，RAG/NO_HIT system 由检索节点按命中**前置**注入。
- `_attach_skills`（chat.py:380，P3 §5.2）：查 own+enabled 技能 → 挂 `load_skill` 工具 + 技能清单 SystemMessage **prepend** 到消息首部；resume 恒挂工具不重注清单。
- `open_bundle`（app/mcp/client.py:86）：`select(MCPConnection).where(enabled==True)`（:100）全量连接 → 过滤点单一清晰。单 server 失败累积 warnings 跳过。
- 会话：`conversation.kb_id` 单库 FK（models.py:70）；新建会话 `resolve_for_session`（session_map.py:55）按身份归属；`patch_session` 支持 kb 绑定/改名。
- 归属惯例：`user_id` 无 FK、default=0（0 = api_token/admin 托管共享池）、own 隔离 404（Skill/MCPConnection/Run 同款）；名称校验 `^[\w-]{1,64}$` 含中文禁空格。
- 迁移链 head = `d9eaf1b2c3d4`（skills）。⚠️ tool-permission-mode 批次若先实施，其实际 head 以实施时 `alembic heads` 为准——两批迁移均未落盘，先后顺序按实施顺序锚定。

## 设计

### 数据模型

**agent_definitions 表**（`AgentDefinition`，照 Skill 同款惯例）：

| 列 | 类型 | 说明 |
|---|---|---|
| id | int PK | |
| user_id | int, default=0，无 FK | 0 = admin 共享池；非 0 归属创建者 |
| name | String(64) | `^[\w-]{1,64}$`（禁空格——进深链 URL 与网关参数）；`UniqueConstraint("name","user_id", name="uq_agent_name_user")` |
| description | String(200) | 卡片/欢迎白显示用 |
| system_prompt | Text, default="" | 人设提示词；空 = 纯通用行为 |
| mode | String(10) | `'rag'` \| `'agent'` |
| kb_id | int, nullable | rag 模式绑库；null = 全库融合。**只是新会话的初始绑库值**（创建会话时写入 `conversation.kb_id`，此后每轮检索读会话列，见「chat 接线」）。应用层归属校验，不加 FK（项目惯例） |
| skill_ids | JSON, default=[] | 勾选的技能 id 列表（空 = 不注入任何技能） |
| mcp_ids | JSON, nullable | 勾选的 MCP 连接 id 列表；**null = 全部连接**（兼容/未配置），`[]` = 明确不挂 MCP |
| enabled | bool, default=True | 停用后不可新开对话（历史会话回落通用） |
| create_time / update_time | DateTime | onupdate 照 Skill |

**conversation 加列** `agent_id` int nullable（绑定的 AgentDefinition.id，无 FK）：
- null = 通用对话；**新建会话时绑一次，后续不漂移**（换选择器 = 换会话）
- agent 被删 → 列悬空：新轮回落通用 agent 行为，列表渲染「原智能体已删除」提示（历史可读，不级联删会话）

### API

**管理页数据源 `/api/v1/agents`**（照 skills.py 模式，own + 共享池）：
- `GET /api/v1/agents` → `AgentOut[]`（含 kb_name/skill 名单/mcp 名单的渲染辅助字段）
- `POST / PUT /{id} / DELETE /{id}` —— own 隔离 404（admin 可管共享池）；name/长度校验同技能；IntegrityError → 409；update 先拒显式 null → 422（P3 同款）
- `AgentCreate/Update`：name, description, system_prompt(≤8000), mode, kb_id, skill_ids, mcp_ids, enabled
- **admin 创建一律落共享池**（`user_id=0 if user.is_admin else user.id`，照 kb/attachments 惯例；admin 无私有 agent）
- **保留字**：静态智能体名（知识库问答/通用智能体）不可被自定义 agent 占用，Create/Update 命中 → 422
- **归属校验**：普通用户建 agent 只能绑自己可见的库（`scope.resolve_kb`）；admin 建共享池 agent 可绑任意库——**库随 agent 分发**（共享 agent 的绑库对使用者生效，语义同 MCP 共享连接）
- `GET /api/v1/agents/by-name/{name}` → AgentOut（聊天页深链渲染身份用；不可见/不存在一律 404）

**聊天契约端点不动**：`GET /api/agents/definitions` 保持静态两行 → 聊天页选择器/`fetchAgents` 零改动（自定义 agent 天然不混入通用选择器，满足裁定 1）。

### 名称与引用解析（builder check 裁定汇总）

- **名称解析优先级**（gateway `_agent_mode` 与 by-name 一致）：**own def > 共享池 def > 静态 AGENTS**。静态名已被保留字挡住，自定义名永不劫持通用对话。
- **引用分发语义**：`skill_ids/kb_id/mcp_ids` 是 **def 作者视角的引用**，运行时按引用行现状（enabled）解析，**不按调用者归属重查**（与「库随 agent 分发」同一条规则）。候选列表 = 各管理页相同的可见集合（技能页 own 集合 / MCP 页 Public 集合）。悬空引用自愈：技能被删/停用 → `load_skill` 引导文本（P3 机制）；MCP 连接被删 → `open_bundle` 自然跳过。
- **KB 解析**：`def.kb_id` 只在**新建会话时**写入 `conversation.kb_id`；此后每轮检索一律读会话列（`chat()` 现状不动），会话内改绑/解锁照旧（patch_session 不动）；def.kb_id=null → 会话不绑库 → 全库融合按**当前使用者**可见库（P2 语义不变）。落地时验证 `_make_retriever` 对会话绑定非本人库（共享 agent 分发）的权限路径——若存在 owner 硬校验，按分发语义放行「会话绑定的库」（计划列显式任务）。
- **模式条件字段**：rag agent 的技能/MCP、agent 模式的绑库均为不生效字段——**表单按模式显隐，切模式时清空另一分支字段再提交**（表单纪律保证不存假值）；API 不做模式互斥硬校验（宽容收储），接线严格按 mode 分支只读生效字段。
- **KB 删除联动**：`delete_kb_obj` 照会话先例加一行 `AgentDefinition.kb_id → null`（agent 回落全库融合），不阻塞删除。

### chat 接线

**gateway（run_stream）**：
1. `resolve_for_session` 后按 `payload.agent` 查 def（own+共享池，enabled）：
   - 新建会话（映射行新建分支）→ `conv.agent_id = def.id`
   - 既有会话 → 绑定不变（不漂移）；若 `payload.agent` 与会话绑定的 agent 不一致 → 仍按会话绑定执行（会话语义优先），`run_started` 回显会话绑定的名字
2. def 命中 → `mode = def.mode`；未命中（null/静态名/悬空/停用）→ 现静态 `_agent_mode` 逻辑
3. `chat()` 内部读 `conv.agent_id` 取 def（**以会话绑定为准，不重信请求参数**）

**人设注入**：
- agent 模式：def.system_prompt 非空 → 模式 system = `f"{persona}\n\n{AGENT_SYSTEM_PROMPT}"`（**拼接不替换**——通用工具纪律/中文作答要求保留）；空 = 原样
- rag 模式：persona 独立 SystemMessage 帧插在 assemble 输出首部（摘要帧之前）；检索节点仍把 RAG/NO_HIT system 前置到最前
- **注入顺序契约（本批钉死终审 deferred minor「system 共存顺序未钉」）**：
  - agent 模式：`[模式system(persona+通用纪律+摘要), 技能清单, 历史, query]` —— `_attach_skills` 的 prepend 改为「紧跟首个 SystemMessage 之后插入」（无 system 帧时保持 prepend，兼容不变）
  - rag 模式：`[RAG/NO_HIT system, persona 帧, 摘要帧, 历史, query]`

**技能子集**：`_attach_skills` 的技能池 = `def.skill_ids ∩ own+enabled`（通用对话 = 现状全量 own+enabled）；空交集且非 resume → 不挂工具不注清单（P3 行为不变）。resume 路径：池同样按会话绑定 agent 的 skill_ids 过滤，恒挂工具不重注清单（miss 引导文本自愈不变）。

**MCP 连接子集**：`open_bundle` 加参 `conn_ids: set[int] | None = None`——None = 现状全量；提供时 `.where(MCPConnection.id.in_(conn_ids))`；悬空 id 自然不命中；空集 = 零连接（空 bundle，无工具）。`chat()` agent 分支与 **`chat_resume`**（同样调用 open_bundle）均按 `conv.agent_id → def.mcp_ids` 传参。

**run_ledger**：`ensure_run` 的 agent_name 传 def.name（会话绑定解析后的名字）。

### 前端

**AgentsPage 释放**（manifest 声明 `_AGENTS_PAGE`，智能组 order 1、技能 order 3 不变；appPages.ts 注册 `builtin.agents`——注册项已存在 :51）：
- 照 mcp/skills 先例：`model.ts` 纯函数重写对接 `/api/v1/agents`（AgentRow 收窄），页面复用方向 B 卡片画廊 + `.aiui-card-grid`
- 表单：name/description/system_prompt 文本域/mode 下拉（知识库问答·rag / 工具智能体·agent）/绑库下拉（可空 = 全库融合；仅 rag 显示）/技能多选（own+enabled）/MCP 连接多选（Public 视图可见列表，默认全选）/enabled 开关
- **裁掉** upstream 的 model/temperature/tools 三字段（全局单 LLM；工具级勾选不做）——避免存了不生效的假字段
- 删除确认文案：「删除后绑定会话回落通用对话」
- 卡片「开始对话」→ `navigate('/chat?agent=' + encodeURIComponent(name))`

**聊天页深链渲染**（chat-engine）：
- `?agent=<name>` 深链生命周期：当前 active 会话已绑同一 agent → 复用；否则**强制开新草稿**并绑定该 agent（不从别的会话借状态）
- 锁定态规则：模式选择器锁定/隐藏该会话的 agent 切换；「新对话」保持锁定（新会话仍绑同一 agent）；会话列表（rail）过滤为该 agent 的会话；URL `?agent` 参数在锁定态保留（ChatPage 现有剥参逻辑按锁定态豁免）
- 头部显示身份（monogram + name + description）；欢迎白本地渲染（`我是 {name}，{description}`；POST /welcome 不动）；无 ?agent = 现状通用对话
- 身份取数：`GET /api/v1/agents/by-name/{name}`（404 → 显示「原智能体已删除」灰字 + 解锁选择器，回落通用对话）
- 会话列表：`/api/sessions` 行加 `agent_id` + `agent_name`（join def；悬空 → `agent_name=null, agent_missing=true`）——`normalizeSession` 的 agent 槽位现成，列表项显示身份角标

### 非目标

- 每 agent 的模型/温度覆盖（全局单 LLM）
- 工具级勾选（连接级已满足裁定 3）
- agent 版本/审计/导入导出
- 共享池 agent 的协作编辑（admin 管理共享池，他人只读使用）
- MCP 连接的创建权限变化（仍 admin 托管）

## 方案取舍

- **definitions 契约扩展 vs 新端点 `/api/v1/agents`**：扩展会把自定义 agent 混进聊天页选择器（fetchAgents 合并行为），违背裁定 1 且带回归面 → 选新端点，聊天契约零改动（照 kb/users 的 /api/v1 前缀先例）
- **persona 替换 vs 拼接通用纪律**：替换会丢掉工具使用/中文作答纪律 → 拼接（persona 在前）
- **agent 绑定在会话 vs 每请求解析**：每请求解析无法支撑「列表显示身份/悬空回落/锁定选择器」→ 会话列绑定，请求参数仅用于新建时初始化
- **mcp_ids null 语义**：null=全部（兼容/未配置）而非空=全部——显式性：表单永远存显式列表，「不挂任何 MCP」必须用户明确选空
- **删除级联 vs 悬空回落**：级联删会话危险且不可逆 → 悬空回落 + 提示

## 验证面

- CRUD 矩阵：own 隔离 404 / 共享池可见性 / 409 重名 / name 规则（禁空格）/ 保留字 422 / kb 归属校验（普通用户绑他人库 → 422）/ admin 创建恒落共享池
- 网关解析矩阵：自定义名（enabled/disabled/悬空/他人私有/静态名/未知）→ mode 与绑定行为；名称优先级 own > 共享池 > 静态
- 注入顺序断言：agent 模式 [system(persona+纪律+摘要), 技能清单, …]；rag 模式 [RAG system, persona, 摘要, …]
- 技能子集：勾选过滤注入/空交集不挂/引用分发（共享 agent 的技能对使用者生效）/resume 按 def 子集恒挂 + miss 自愈
- MCP 子集：open_bundle conn_ids 过滤（含悬空 id、空集）/ resume 路径同样过滤/单 server 失败 warnings 不回归
- KB 解析：def.kb_id 初始写入会话列/会话内改绑解锁照旧/def.kb_id=null 全库融合按使用者/共享 agent 分发库的检索权限路径/删库 → def.kb_id=null 联动
- 悬空回落：删 agent 后历史会话新轮 = 通用行为 + 列表「原智能体已删除」
- 模式字段纪律：切模式清空另一分支字段/rag 分支不读 skill_ids/mcp_ids/agent 分支不读 kb_id
- 通用对话回归：静态两模式、rag 全库融合、绑库、技能全量注入、MCP 全量——零变化
- 迁移 up/down 可逆；前端：表单模式显隐/深链生命周期（复用 vs 新草稿/新对话保持锁定/rail 过滤）/会话身份角标；API E2E：真 LLM 深链对话一轮验证 persona 生效
