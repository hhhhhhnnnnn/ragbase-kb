# 工具权限三档模式（view / ask / allow）设计

日期：2026-12-16 ｜ 状态：待评审
取代：~~2026-12-16-approval-always-session-design.md~~（已废弃——按会话级总开关语义重新收敛）

## 意图

对话级三档工具权限选择器，用户在聊天界面为**每个会话**选定一档：

| 档位 | 语义 | 后端效果 |
|---|---|---|
| **仅查看** (view) | **不允许调用任何工具** | agent 拿不到任何工具（内置/MCP/技能全不装）→ 无工具单节点直答；知识库检索不属于"工具"，rag 检索照常 |
| **询问** (ask) | 名单内工具每次打断审批 | 现状行为，默认档 |
| **完全同意** (allow) | 名单内工具直接执行，不打断 | 建图时 approval_tools 视为空 → 永不进 approve 节点 |

非名单工具三种模式下都照常自动执行（名单只管"要审批的那部分"）。allow 模式 = 把名单在**本会话**内整体放行。

## 关键既有事实

- `graph.py build_graph(llm, tools=None)` 已支持无工具直答图（单 agent 节点 START→agent→END，无 route/approve）✓
- `build_graph` 的工具与 approval_tools 均已参数化，`chat()` 组装时按模式裁剪即可，图代码不动 ✓
- allow/view 模式下**不会产生审批卡**，前端审批通道（interrupt/resume）零改动 ✓
- `user_id=0`（api_token 共享身份）无特殊处理——模式跟着会话走，没有规则表 ✓

## 设计

### 存储与传参
- `conversation` 表加列 `tool_mode`：`'ask'`(默认) | `'allow'` | `'view'`；迁移 `down_revision=e6f7a8b9c0d1`
- `ChatIn` / `RunIn` 加字段 `tool_mode: Literal["view","ask","allow"] | None = None`；**None = 沿用会话值，显式传入则更新会话值**——前端选择器改一次，会话记住
- WS chat 消息顶层 `tool_mode` 字段同样读入 RunIn（HTTP/WS 两通道等价）
- `GET /api/sessions` 每行回显 `tool_mode`（前端刷新后恢复显示的唯一来源）

### 生效逻辑（chat() 组装处）
- **view** → 不合流 MCP（跳过 open_bundle/LoopRunner）、不挂技能、不装 BUILTIN_TOOLS → `build_graph(llm, tools=None, ...)`
- **ask** → 现状
- **allow** → `build_graph(..., approval_tools=set())`（route 永远不进 approve）
- resume 路径：`ResumeIn` 不带 mode，自然沿用会话列值 ✓

### build_graph 小改
- 加参 `approval_tools: set | None = None`；None = 现状（读 config），传入空集/集合则覆盖。现有测试零感知。

### 前端
- **真实 composer 内添加，不重设计**（`chat-engine/Thread.tsx` Composer）：触发器紧跟附件钮在底行左端，完全照抄现成 `[data-composer-model]` 下拉语法——h32 幽灵钮（盾牌图标 + 档名 + chevron，muted 色，hover muted 底）
- 点开向上浮出菜单（卡面 + hairline + shadow-md，radius 12）：三行 = 图标 + 档名 + 一句描述，当前档 accent-soft + 勾；菜单底注「当前会话记住所选档位，下一轮生效」
- **输入框默认加高**：textarea `min-height: 84px`（原 `min-h-8` 单行）≈ 三行
- allow 档 `aria-label`/`title` 附安全提示（名单内工具将直接执行，不再询问）；图标钮类控件必须有 aria-label
- 对比探索定稿：`docs/superpowers/prototypes/tool-permission-mode/explore/a.html`（视觉标准，2026-12-17 选定 01）；早期「聊天头部分段选择器」方案作废

### 正交性
`tool_mode` 与模式选择（rag/agent）正交：rag 会话本无工具，view 档无额外效果；agent 会话 view 档 = 无工具直答。

## 方案取舍

- **每工具×档位规则表**（上一版 always 设计）：粒度细，但表+匹配+撤销面复杂；用户明确要的是会话级总开关语义 → 否
- **仅随请求、不持久**：换会话/刷新即丢，体验差 → 否
- **已选**：会话列持久 + 请求可覆盖，单一来源

## 验证面

- view：无任何工具事件、无 MCP 连接、直答路径与无工具图一致
- ask：现状逐帧一致（回归）
- allow：名单工具不打断直接执行，无审批卡
- 选择器写会话列、默认 'ask' 与现状一致；resume 尊重会话档位
- 迁移 up/down 可逆
