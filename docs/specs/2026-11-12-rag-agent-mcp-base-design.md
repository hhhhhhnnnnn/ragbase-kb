# RAG + Agent + MCP 基座项目设计（工作名：ragbase）

- 日期：2026-11-12
- 状态：待批准（builder 评审意见已合入）
- 参照项目：Langchain-Chatchat 0.3.1.3（仅借鉴架构经验，不从其代码分叉）
- 文档去向：设计批准后随新项目落盘至 `D:\GithubDevelop\ragbase\docs\specs\`

## 1. 意图与背景（why）

参照 Langchain-Chatchat 的架构经验，从零构建一个精简的、以「后续产品底座」为定位的项目。原项目功能全面但包袱重：7 种向量库适配、langchain 0.1 旧版生态、MCP SDK 锁 1.4.x 且存在已知实现缺陷（stdio env 被覆盖、命令参数首项丢失、远程端点协议不支持）。本项目只保留三条核心能力线，把分层与扩展点做对，便于后续产品在此之上生长。

最终能力 = **RAG 知识库问答 + Agent 工具调用 + MCP 外部工具生态**。
OpenAI 兼容网关、鉴权体系等明确以后再议（本次不设计）。

## 2. 目标 / 非目标 / 反目标

### 目标
- **RAG**：知识库 CRUD；文档上传→解析→分割→向量化→入库；SSE 流式问答；引用溯源；会话与消息持久化。
- **Agent**：工具注册机制（装饰器风格，借鉴原项目 tools_registry 思路）；内置工具：联网搜索（后端可插拔：Tavily/Serper/博查/Bing，凭据进 config.yaml，开发者已有现成 key）+ 时间 + 简单计算。
- **MCP**：MCP Server 连接配置的 CRUD 与持久化（stdio / sse / streamable http）；对话时加载 MCP 工具并与内置工具合流进 Agent。
- **架构**：api / service / infra 分层清晰；三处可插拔扩展点——VectorStore 接口、ToolRegistry、MCP 连接层。
- **模型接入**：统一 OpenAI 兼容 API（本地 Xinference/Ollama 或云平台均可配置）。

### 非目标（本期不做）
- OpenAI 兼容网关、API 鉴权、多租户（仅留中间件占位）。
- 多向量库适配（只实现 FAISS，留接口）。
- OCR、多模态、文生图、text2sql、搜索引擎问答模式。
- 前端（最后阶段，形态届时定：Streamlit 快速起量 vs Vue/React 产品化）。

### 反目标（出现即视为失败）
- 复刻原项目「大而全」，功能压垮分层。
- 依赖旧版生态（langchain 0.1 / mcp 1.4.x），继承原项目已知缺陷。
- 隐式魔法配置：任何行为都必须能由 config.yaml + 环境变量解释。

## 3. 约束
- Python ≥3.10；Windows（开发机）与 Linux 均需可运行。
- 全部模型经 HTTP API 接入，本项目内不做本地模型推理。
- 开发顺序：后端大部分完成后再做前端（明确要求）。
- 复用形态：**模板 fork**——新产品复制本仓库改造，按单应用设计 pyproject 与目录；不做「安装依赖库」式的严格包边界纪律。
- 中文场景优先：分块、检索、prompt 模板均以中文为第一优先。
- 场景默认按「通用知识助手」设计（用户未指定垂直场景），表结构不绑定业务。

## 4. 方案取舍（approaches）

| 方案 | 内容 | 结论 |
|---|---|---|
| A 纯 RAG 核心 | 只做知识库问答主线 | 最小但缺 Agent/MCP 主线，否 |
| B RAG+Agent 双引擎 | A + 工具调用 | 仍缺 MCP，并入最终方案 |
| C 大而全精简复刻 | B + MCP + 网关 + 前端一次到位 | 背上原项目最重的包袱，否 |
| **选定** | **分阶段实现 RAG → Agent → MCP**；网关以后再议 | 依赖顺序决定：MCP 工具必须经 Agent 框架合流，Agent 依赖对话基座；分阶段保证每步可运行 |

## 5. 已定的技术决策

| 决策项 | 选择 | 理由 |
|---|---|---|
| 语言版本 | Python ≥3.10 | 与开发者现有环境一致 |
| Web 框架 | FastAPI + uvicorn + sse-starlette | 异步、自动文档，原项目同款经验可复用 |
| ORM | SQLAlchemy 2.0；默认 SQLite，URI 可切 MySQL/PG | 零部署成本起步，留生产化路径 |
| LLM 框架 | LangChain 0.3.x + langchain-openai | 原项目锁 0.1 过旧，新项目直接上新版 |
| 向量库 | faiss-cpu + 自定义 VectorStore 接口 | 免服务依赖；接口留给 Milvus/PGVector |
| 配置 | pydantic-settings + 单文件 config.yaml | 学原项目但收敛为一份 |
| MCP SDK | mcp ≥1.8（含 streamable HTTP client） | 避开 1.4.x 传输局限与已知缺陷 |
| 模型接入 | OpenAI 兼容 HTTP API | 复用开发者现有平台配置（glm 系） |
| 文档解析 | pypdf + python-docx + openpyxl + markdown 文本 | 轻量组合；OCR 明确不做 |
| 中文分割 | 自研精简版递归分割器（参照原项目思路）+ 标题增强 | 原代码可借鉴但重写收敛 |
| Agent 协议 | 原生 function calling（结构化 tool_calls），不做 ReAct 兜底 | 主力模型已实测支持；实现最简、流式事件最干净 |
| 搜索后端 | 可插拔 provider（tavily/serper/bocha/bing…），config.yaml 预留凭据项 | 开发者已有现成 key；换后端不改代码 |
| embed_model 生命周期 | 建库时绑定；不允许直接更换，改模型需走显式重建接口（全量重嵌入）；FAISS 每库一目录隔离；端点不可用时摄取/检索返回明确错误码 | 避免向量与元数据静默不一致 |

## 6. 系统结构（后端）

```
ragbase/
├── app/
│   ├── main.py            # FastAPI 装配、中间件占位（鉴权留桩）
│   ├── api/               # 路由层：kb / chat / mcp
│   ├── services/          # 业务层：kb_service / rag_service / chat_service / mcp_service
│   ├── rag/               # loader / splitter / embedder / retriever / vectorstore 接口
│   ├── agent/             # tool_registry + builtin tools + 执行循环
│   ├── mcp/               # 连接配置 + client（stdio/sse/http）+ 工具包装
│   ├── db/                # SQLAlchemy models + repository
│   └── core/              # config(yaml) / logger
├── config.yaml
├── data/                  # sqlite db / uploads / faiss index
└── tests/
```

### 数据表（SQLite 起步）

命名约定：时间字段一律以 `_time` 结尾——创建时间 `create_time`，更新时间 `update_time`，禁止使用 `_at` 后缀。

- `kb`：id, name, description, embed_model, create_time
- `kb_file`：id, kb_id, filename, path, status, chunk_count, create_time
- `kb_chunk`：id, file_id, kb_id, chunk_index, content, meta_json（向量侧仅存 faiss 索引与 chunk_id 映射）
- `conversation`：id, title, kb_id(可空), create_time
- `message`：id, conversation_id, role, content, tool_calls_json, refs_json, create_time
- `mcp_connection`：id, server_name(唯一), transport(stdio/sse/streamable_http), command, args_json, url, headers_json, env_json, cwd, timeout, enabled, description（**env 原样透传，不覆盖**——针对原项目缺陷的反教训）

## 7. 关键流程

- **摄取**：upload → 存盘 → load(pypdf/docx/xlsx/md) → 分割(中文递归+标题增强) → embed → FAISS add → kb_chunk 落库、kb_file 状态更新。API 含：失败重新摄取、按文件重建（可带新分割参数）；删除文档经 FAISS `IndexIDMap2.remove_ids` 精确移除向量，不整库重建。
- **检索问答**：query → embed → FAISS top-k(带 score 阈值) → 拼 prompt(引用编号) → LLM SSE 流式 → 回答+引用同流返回 → message 落库（refs_json）。全部候选低于阈值时：照常生成、refs 为空，回答前下发「知识库未命中」提示事件；不自动切换模式。
- **Agent 问答**：同一 /chat 入口，`mode = rag / agent / agent_with_kb` 三模式（默认 agent_with_kb）：`rag`=进循环前强制检索并拼引用；`agent`=纯工具不检索；`agent_with_kb`=「检索知识库」作为一个工具由模型自主调用（可多轮、可不检索）。builtin tools + MCP tools 合流注册进执行循环；工具事件（开始/参数/结果）以 SSE 事件下发。某 enabled 的 MCP 连接建立失败时：跳过该 server、下发警告事件，其余正常，不整体失败。
- **MCP**：连接配置 CRUD 常驻 DB；对话时按 enabled 建立 client，`list_tools` → 包装为 LangChain StructuredTool → 合流；请求结束关闭会话（生命周期与原项目一致，但不复刻其 env/args 缺陷）。stdio 的 env 直接透传表单/DB 值，参数列表不做任何截断。

## 8. 留给 builder 的决定

- Agent 执行循环：用 langchain AgentExecutor 还是自写轻量 async 循环（倾向自写，流式事件更可控）。
- 检索融合：先纯向量检索；BM25 混合留接口（原项目 ensemble 思路可后补）。
- 内置工具清单已定：联网搜索（可插拔后端）+ 时间 + 简单计算；后续工具经 tool_registry 注册增补。
- 前端形态（阶段 6 再议）。

## 9. 里程碑（每阶段结束均可运行）

1. 骨架：FastAPI + config + logger + DB 建表 + kb CRUD API
2. 摄取流水线：上传/解析/分割/向量化/状态管理
3. 检索问答：SSE 流式 + 引用溯源 + 会话历史
4. Agent 模块：tool_registry + 内置工具 + 工具事件流
5. MCP 模块：连接管理 CRUD + 三种传输 client + 工具合流
6. 前端（形态待定）

## 10. 设计者决策记录（builder 评审合入，2026-11-12）

builder 评审提出 8 个问题：3 个由开发者拍板，5 个由设计者直接决策如下，批准时可一并复核。

| # | 问题 | 决策 | 决策者 |
|---|---|---|---|
| 1 | agent 模式下知识库角色 | 三模式参数 `rag / agent / agent_with_kb`（默认 agent_with_kb，检索作为工具自主调用） | 设计者 |
| 2 | 主力模型是否支持原生 tool_calls | 已验证支持；按原生 function calling 协议实现，不做 ReAct 兜底 | 开发者 |
| 3 | embed_model 生命周期 | 建库绑定、禁止直接更换、显式重建接口、FAISS 每库一目录 | 设计者 |
| 4 | 联网搜索后端 | 开发者提供现成 API key；provider 可插拔设计，凭据进 config.yaml | 开发者 |
| 5 | 底座复用形态 | 模板 fork，按单应用设计 | 开发者 |
| 6 | 检索无命中行为 | 照常生成 + refs 空 + 「未命中」提示事件，不自动转 Agent | 设计者 |
| 7 | 摄取失败/删除语义 | 重新摄取与按文件重建进本期 API；删除用 remove_ids 精确移除 | 设计者 |
| 8 | MCP 连接失败行为 | 跳过 + SSE 警告事件，不整体失败 | 设计者 |

环境附注：目标落盘位置 `D:\GithubDevelop\ragbase` 在当前会话工作区之外，开工阶段需在新目录开会话或授权跨目录写入。
