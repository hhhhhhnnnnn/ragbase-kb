# ragbase v2.0 后端重建设计（LangGraph 原生）

日期：2026-12-02　状态：待批准
背景：M1-M9 完成后（master 分支保留全量历史），用户决定推倒后端、保留前端（master-v-2.0 分支），按"框架优先"新原则以 LangGraph 原生重建。Spike（spike/REPORT.md）已验证三大风险点全部可行。

## 意图

v2.0 后端以 **LangGraph 为 agent 编排框架**重建（回归 M1 钉定的 LangChain 框架选型在 2026 年的正确形态），恢复 v1 全部产品能力，并以框架原生方式获得：会话短期记忆（checkpointer）、自动压缩（Summarization 模式）、敏感工具审批（interrupt，M10b 直接铺好挂载点）。

## 目标 / 非目标 / 反目标

- 目标（v2.0 第一版 = v1 能力的框架原生版）：KB CRUD + 摄取/检索；三模式对话（rag/agent/agent_with_kb）流式 SSE；MCP 客户端（stdio/sse/streamable_http）工具合流；**会话记忆**（同会话多轮上下文 + 超限自动压缩摘要）；多用户鉴权（JWT + admin 主密钥 + 数据隔离，M9 语义不变）；Web 控制台无缝对接（前端零改动或极小改动）。
- 非目标：深色主题重做、M10b interrupt 审批的完整实现（本版只预留挂载点）、长期记忆 Store（M10c）、Docker、开放注册。
- 反目标：任何未登录请求可见他人数据；SSE 丢失 delta 流式体验。

## 约束（Spike 结论为硬约束）

1. **config 透传**：所有节点函数签名接 `config` 并透传给模型/工具调用（spike 坑 #1，违反 = 流式事件全失）。
2. SqliteSaver 手动构造（`SqliteSaver(sqlite3.connect(...))`），不走上下文管理器。
3. glm-5.3 流式 chunk 的文本提取沿用 `chunk.text` 经验（spike 发现 content 形态需核对）。
4. 无蓝紫渐变；前端零改动原则——**SSE 事件协议保持 v1 兼容**（delta/tool_call/tool_result/mcp_warning/error/done + refs/no_hit）。
5. 框架优先治理规则：任何手写实现若与 langchain/langgraph 官方 API 重叠，设计必须给出可验证的"为什么不用"。

## 架构

### 分层

```
FastAPI（路由薄壳，沿用 M9 security.py 鉴权 + scoping 模式）
  ├─ /api/v1/auth /users        ← security.py/users.py 近乎原样移植（纯 FastAPI，无 LangGraph）
  ├─ /api/v1/kb /files          ← 摄取与检索（原 ingest/kb 逻辑移植，服务对象化保留）
  ├─ /api/v1/conversations      ← 会话/消息 CRUD（新增 summary 列）
  ├─ /api/v1/chat + /chat/resume← LangGraph 图执行入口（SSE）
  └─ /api/v1/mcp                ← 连接 CRUD（admin 托管语义不变）
LangGraph 图（agent/graph.py）：
  检索节点(rag/agent_with_kb 前置) → agent 节点(ChatOpenAI.bind_tools) → tools 节点(统一执行) → …循环 → END
工具层：web_search/time/calculator（StructuredTool）+ MCP 工具（LoopRunner 桥接 → StructuredTool，生命周期沿用 v1 适配）
持久化：SQLAlchemy（业务表 + summary 列）× SqliteSaver（checkpointer，独立文件，thread_id=conversation.id）
```

### 关键决策

| 决策点 | 选定 | 理由/备注 |
|---|---|---|
| 图形态 | 自建 StateGraph（非 create_agent）：agent 节点 + tools 节点 + 条件路由，手动透传 config | 与 v1 三模式/自定义事件语义对齐成本最低；create_agent 的预设提示词/状态模型反而要适配 |
| 会话记忆 | checkpointer（thread_id=conversation.id）+ **压缩节点**：消息超阈值（按 token 估算 >N）时把更早轮次摘要为 `conversation.summary`，注入 system（沿用官方 Summarization 模式语义，落库自有） | 窗口 6 轮 + 摘要，spike 未覆盖压缩节点（实现期首测） |
| interrupt 挂载点 | tools 节点执行前检查审批策略表（config `approval_tools`，默认 `mcp_*` 必批），命中→ 中断返回 `approval_required` 事件（v2.0 先以"拒绝即跳过该工具"的简化版落地，完整 interrupt/resume 在 M10b） | 为 M10b 预留，不在本版实现 |
| MCP 生命周期 | 沿用 v1 LoopRunner + 连接管理（每次请求建立 bundle，结束关闭）；工具以 StructuredTool + config 透传进 tools 节点 | spike 已验证协同 |
| 鉴权/隔离 | security.py（JWT/api_token/get_current_user）、scope.resolve 模式、users/auth 路由原样移植；conversation.user_id 写入 + 读取校验不变 | M9 语义零变更 |
| SSE 映射 | astream_events(version="v2") → 协议事件：on_chat_model_stream→delta；on_tool_start→tool_call；on_tool_end→tool_result；图异常→error；图结束→done（refs/no_hit 由检索节点事件直发） | spike 事件统计已验证齐备 |

### 里程碑切分（每步有可运行产物）

- **V2-1 框架骨架**（1 天）：FastAPI + DB(三态 init_db + 迁移重建含 summary) + security/users/auth 移植 + health + web 挂载；pytest 骨架恢复。
- **V2-2 LangGraph 对话**（2-3 天）：图 + 三模式 + SSE 映射 + 会话/消息落库 + 检查点；对话测试族。
- **V2-3 KB 能力**（1-2 天）：摄取/检索/KB 路由移植（对象化接口保留）+ rag 检索节点。
- **V2-4 MCP**（1 天）：CRUD + LoopRunner 桥接工具合流 + admin 托管语义。
- **V2-5 会话记忆压缩**（1 天）：压缩节点 + summary 列 + 运行详情展示（只读）。
- **V2-6 收尾**（1 天）：README/check.ps1/实机验收（多用户隔离矩阵重跑）。

## Builder check 裁定（2026-12-02，4 问 4 答）

1. **三模式行为矩阵（对齐 v1，逐格钉死）**（Q1）：
   - `rag`：**检索前置节点**（强制检索）→ agent 节点**不绑定任何工具** → 产出 refs/no_hit 事件；refs_json 来自检索结果。
   - `agent_with_kb`：**无前置检索**；绑定 `web_search` + `kb_search`（知识库检索作为模型自主调用的工具）→ **无 refs/no_hit 事件**；refs_json = 最后一次 kb_search 工具结果。
   - `agent`：绑定 `web_search`/`time`/`calculator`（无 KB 工具）；无 refs 语义。
   - 图拓扑按模式**装配差异**：rag 无 tools 节点边（模型不可能调 web_search，事件集与 v1 一致）；设计图原文"agent_with_kb 前置检索"系笔误，以本节为准。
2. **审批挂载点 = (c) 减 resume**（Q2）：tools 节点实现策略检查缝（`approval_tools: []` 配置，**默认空 = 无审批**，MCP 开箱即用）；命中策略的工具 → 简化"拒绝即跳过"分支落地（一个 if，非完整 interrupt）；`/chat/resume` **不建**（M10b 随 interrupt 一起做）。含审批事件不在 v2.0 兼容事件集内。
3. **数据原地保留**（Q3）：**延续 v1 alembic 链**（新增 migration：conversation 加 summary 列），**不重建迁移链**——M9 存量库（alembic_version=f91b02ef2e99）直接 `upgrade head` 存活；kb.id 不变 ⇒ FAISS/uploads 目录零冲突；"推倒"指代码架构，不含用户数据。想要全新开始的人删 `data/` 即可（文档注明）。
4. **真相源分层**（Q4）：`message` 表 = **LLM 可见历史与前端历史的唯一真相源**；checkpointer 只承载**轮内工具循环状态**（丢失/不连续时下一轮从 message 表装配重建，不信任陈旧 checkpoint）；删除会话 → 尽力 `delete_thread` 清检查点（API 不在则记日志跳过）；**压缩永不删除 message 行**（只写 summary 列 + 图输入装配时裁剪）。

## 留给 builder 的

节点/状态字段命名、SSE 映射的精确实现、压缩节点的 token 估算方式（建议 langchain-core count_tokens_approximately）、测试文件组织、前端对接细节核验。
