# ragbase v2.0

精简的 RAG + Agent + MCP 基座服务：以「后续产品底座」为定位，参照 Langchain-Chatchat 的架构经验搭建，只保留三条核心能力线（RAG 知识库问答、Agent 工具调用、MCP 外部工具生态）+ 多用户鉴权 + 会话记忆。

**v2.0 后端以 LangGraph 原生重建**（回归 M1 钉定的 LangChain 框架选型在 2026 年的正确形态）：

- 对话图 = 自建 `StateGraph`（`app/agent/graph.py`）：agent 节点（`bind_tools`）+ tools 节点（统一执行）+ 条件路由 + rag 检索前置节点；SSE 经 `astream_events(v2)` 映射 v1 兼容协议帧——**前端零改动**。
- 三模式矩阵（设计文档 Builder 裁定 1）：
  - `rag`：图内检索前置节点（强制检索）→ 无工具直答；`refs`/`no_hit` 由检索节点经 `dispatch_custom_event` 直发；
  - `agent_with_kb`：开场不检索；`web_search` + `search_knowledge_base` 由模型自主调用；引用只落库 `refs_json`；
  - `agent`：`web_search`/`get_current_time`/`calculator`，无 KB 语义。
- 会话记忆（V2-5）：message 表 = 唯一真相源；历史窗口超 token 阈值自动压缩为 `conversation.summary` 注入 system（**永不删除 message 行**）；工具轮数耗尽强制无工具收尾。
- 多用户（M9 语义不变）：JWT 登录 + 数据隔离 + admin 主密钥旁路；MCP 连接为 admin 托管共享资源（普通用户只读脱敏视图）。

- v2 设计文档：[docs/specs/2026-12-02-v2-backend-design.md](docs/specs/2026-12-02-v2-backend-design.md)（含 Builder 裁定，行为权威）
- v2 实施计划：[docs/plans/2026-12-02-ragbase-v2-backend.md](docs/plans/2026-12-02-ragbase-v2-backend.md)
- LangGraph 迁移 spike 证据：[spike/REPORT.md](spike/REPORT.md)
- v1 里程碑文档（架构经验存档）：`docs/specs/`、`docs/plans/` 下 2026-11 系列

## 安装

要求 Python ≥3.10,<3.13。**工具审批（M10b interrupt）依赖 langgraph 的 async 上下文语义，运行时建议 Python 3.12**（≥3.11）。

```bash
python -m venv .venv
# Windows 激活：.venv\Scripts\activate    Linux/macOS：source .venv/bin/activate
pip install -e ".[dev]"
```

## 配置

单文件 `config.yaml`（项目根），环境变量 `RAGBASE_<大写字段名>` 优先于文件，如 `RAGBASE_ROOT`、`RAGBASE_API_PORT`。`config.yaml` 不入库（真实密钥不入版本控制）：新克隆 `cp config.example.yaml config.yaml`。

| 字段 | 默认值 | 说明 |
|---|---|---|
| `root` | 项目根 | 数据根目录，数据落在 `<root>/data` 下 |
| `database_url` | `sqlite:///./data/ragbase.db` | SQLAlchemy URI；生产可切 `mysql+pymysql://user:pwd@host:3306/dbname` |
| `log_level` | `INFO` | 日志级别 |
| `default_embed_model` | `bge-large-zh-v1.5` | 新建知识库的默认 Embedding 模型 |
| `api_host` | `127.0.0.1` | API 绑定地址 |
| `api_port` | `8900` | API 端口 |
| `api_token` | 空 | **admin 主密钥**（脚本/自动化旁路，映射 admin 身份）；空 = 关闭鉴权（本地开发）；环境变量 `RAGBASE_API_TOKEN` 优先，轮换后需重启。M10c(aiui)：配置后随启动页注入前端（免登录通道，等价无鉴权，仅限内网） |
| `web_mount` | `false` | `true` = 整卷回滚旧 web/ 前端（aiui 下线，`/` 出旧 UI、深链 404、契约路由仍 JSON）；默认 aiui 完全替代 |
| `jwt_secret` | 空 | M9 JWT 签名密钥；**空 = 每次启动随机生成**（重启后全部登录态失效）并告警；生产必设强随机值 |
| `session_expire_days` | `7` | 登录会话（JWT）有效期（天） |
| `embedding_base_url` | `https://embed.example.com/v1` | OpenAI 兼容 Embedding API 地址 |
| `embedding_api_key` | 空 | Embedding API 密钥；生产建议走 `RAGBASE_EMBEDDING_API_KEY` |
| `embedding_model` | `bge-large-zh-v1.5` | 当前生效的 Embedding 模型（全库重建时回写 kb.embed_model） |
| `embedding_batch_size` | `16` | 单批嵌入文本条数 |
| `embedding_timeout` | `60` | Embedding 请求超时（秒） |
| `chunk_size` | `750` | 分块目标长度（字符） |
| `chunk_overlap` | `150` | 相邻块重叠字符数（必须小于 chunk_size） |
| `title_enhance` | `true` | Markdown 摄取时把所在标题前置到每块 |
| `max_file_mb` | `20` | 单文件上传体积上限（MB），超出返回 413 |
| `llm_base_url` | `https://llm.example.com/v1` | OpenAI 兼容 LLM API 地址 |
| `llm_api_key` | 空 | LLM API 密钥 |
| `llm_model` | 空 | 模型名；**为空时 chat 端点返回 503** |
| `llm_temperature` | `0.3` | 采样温度 |
| `llm_max_tokens` | `2048` | 单次生成 token 上限 |
| `chat_top_k` | `5` | 检索返回条数默认值（请求 `top_k` 可覆盖） |
| `chat_score_threshold` | 空 | 命中分数阈值；空 = 不过滤 |
| `search_provider` | `tavily` | 联网搜索后端（可插拔） |
| `search_api_key` | 空 | 搜索 API key；为空时 web_search 返回「未配置」文本，不报错 |
| `agent_max_rounds` | `8` | Agent 工具循环最大轮数，耗尽后强制无工具收尾 |
| `memory_compress_threshold` | `1200` | 历史窗口 token 估算（count_tokens_approximately）超过该值 → 更早轮次压缩为会话摘要 |
| `memory_keep_messages` | `6` | 压缩时保留的最近消息条数（≈3 轮），其余进摘要 |
| `approval_tools` | `[]` | M10b 工具审批名单；名单内工具调用先暂停待审（前端审批卡批准/拒绝），默认空 = 不触发 |

> 鉴权与多用户：`api_token` = admin 主密钥。交互用户走 `POST /api/v1/auth/login`（用户名+密码 → JWT）；首个 admin 由 `python -m app.cli create-admin <用户名>` 引导创建，其余用户由 admin 经 `POST /api/v1/users` 管理。普通用户只见自己的知识库/会话（KB 名寻址：自己 → admin 托管 → 404 不暴露存在性）；MCP 连接为 admin 托管的共享资源（普通用户只读可用且凭据面脱敏）。`/health`、静态页面与 `/docs` 不在鉴权范围内。所有 `/api/*` 的 curl 示例都要加请求头 `-H "Authorization: Bearer <token>"`。

> 数据库迁移：升级代码**不删库**——启动时自动迁移（有版本表 → `upgrade head`，失败阻断启动；全新库 → 建表并标记 head）。v2 延续 v1 alembic 链，存量库原地升级（新增 conversation.summary 列等），`data/` 不动。迁移文件在 `migrations/`。

## 快速开始

```bash
# 1. 准备配置：复制模板为 config.yaml 后填入你的密钥（config.yaml 不入库）
cp config.example.yaml config.yaml   # Windows: Copy-Item config.example.yaml config.yaml

# 2. 启动（项目根目录下执行）
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8900
```

健康检查：`curl http://127.0.0.1:8900/health` → `{"status":"ok","version":"0.1.0"}`。

## 知识库与摄取

知识库 CRUD（`name` 允许中文/字母/数字/`_`/`-`；`embed_model` 建库绑定，改模型需走重建）：

```bash
curl -X POST http://127.0.0.1:8900/api/v1/kb -H "Content-Type: application/json" \
  -d '{"name": "samples", "description": "示例知识库", "embed_model": "bge-large-zh-v1.5"}'
```

其余：`GET /api/v1/kb`（列表）、`GET|PUT|DELETE /api/v1/kb/{name}`。重名 409、不存在 404、非法参数 422。

上传文档（pdf / docx / xlsx / md / txt；解析 → 中文分割 → 向量化 → FAISS，目录按 `kb.id`）：

```bash
curl -X POST http://127.0.0.1:8900/api/v1/kb/samples/files -F "file=@a.md"
```

其余：`GET /api/v1/kb/{name}/files`、`DELETE .../files/{file_id}`（级联清向量与原件）、`POST .../files/{file_id}/reingest`（可选 `chunk_size`/`chunk_overlap`）、`POST /api/v1/kb/{name}/rebuild`（全库重嵌 = 换 Embedding 模型的唯一途径）。状态机 `pending → running → success / failed`（失败原因见 `error_msg`）；415/422/413/404/502 语义见 API。

## 对话问答（三模式 + 会话记忆）

会话管理（`kb_name` 不传 = 闲聊会话）：

```bash
curl -X POST http://127.0.0.1:8900/api/v1/conversations -H "Content-Type: application/json" -d '{"kb_name": "samples", "title": "问答"}'
curl http://127.0.0.1:8900/api/v1/conversations
curl http://127.0.0.1:8900/api/v1/conversations/{cid}/messages
curl -X DELETE http://127.0.0.1:8900/api/v1/conversations/{cid}   # 尽力清理检查点
```

流式问答（SSE，`mode` 默认 `agent_with_kb`）：

```bash
curl.exe -N -X POST http://127.0.0.1:8900/api/v1/chat -H "Content-Type: application/json" \
  -d "{\"conversation_id\": 1, \"query\": \"部署步骤是什么？\", \"mode\": \"rag\"}"
```

| mode | 行为 |
|---|---|
| `rag` | 图内检索前置节点：强制检索并把引用块注入 system；无工具，不产生 tool 事件 |
| `agent` | 纯工具循环（内置工具 + MCP 合流），不做检索 |
| `agent_with_kb` | `search_knowledge_base` 作为模型自主工具（可多轮、可不检索）；引用取**最后一次**检索落库 `refs_json` |

SSE 事件契约（与 v1 逐字段兼容，前端零改动）：

| 事件 | data 形状 | 说明 |
|---|---|---|
| `refs` | `{"refs": [{"chunk_id", "file_id", "filename", "title", "score"}, ...]}` | rag 模式检索命中时最先下发 |
| `no_hit` | `{}` | rag 模式零命中/闲聊/库被删时取代 refs |
| `delta` | `{"text": "<增量文本>"}` | LLM 增量输出，可多帧 |
| `tool_call` | `{"name": "...", "args": {...}}` | Agent 决定调用某工具（agent / agent_with_kb） |
| `tool_result` | `{"name": "...", "result": "..."}` | 工具执行结果（截断 500 字符）；失败也以文本返回 |
| `approval_required` | `{"calls": [{"name", "args"}], "conversation_id"}` | M10b：审批名单内工具调用 → 暂停待审出审批卡；本轮不落库，经 `POST /api/v1/chat/resume` 裁决续跑 |
| `mcp_warning` | `{"server": "...", "detail": "..."}` | 某 enabled MCP server 连接失败被跳过；非致命 |
| `error` | `{"detail": "..."}` | 失败；已生成的部分回答已落库 |
| `done` | `{"message_id": id 或 null}` | 恒为最后一帧；空回答不落库（null）；审批暂停时带 `"pending_approval": true` 且 message_id 为 null |

**会话记忆（v2 新增）**：同会话多轮上下文自动进入模型（最近窗口由 message 表装配）；历史 token 估算超 `memory_compress_threshold` 时更早轮次自动压缩为 `conversation.summary` 注入 system——**message 行永不删除**，删会话同时尽力清理检查点。

内置工具：`get_current_time` / `calculator`（ast 白名单安全算术）/ `web_search`（Tavily，key 为空返回「未配置」文本）。工具循环最多 `agent_max_rounds` 轮，耗尽后强制「不再调用工具」直答一轮；调用序列落库 `tool_calls_json`。

**工具审批（M10b）**：配置 `approval_tools: ["web_search", ...]` 后，名单内工具的调用先暂停待审——消息流内出现「需要你的批准」卡（工具名 + JSON 参数 + 批准/拒绝）。批准=工具真实执行、结果回灌模型继续作答；拒绝=模型收到拒绝文本后作答。裁决经 `POST /api/v1/chat/resume` 续跑同一轮（assistant 单行落库）。待审轮仅在前端流内存活：刷新页面即放弃该轮（发起新一轮同样自动作废）。默认 `[]` 行为与 v1 一致。

## AIUI 前端（M10c，默认界面）

默认前端为 **PraisonAIUI**（React 19 + Vite 7，源码 `ui/praisonai-ui-frontend/`，MIT），经 `app/aiui/` 网关包接入：`POST /run` 直接调用既有 chat 路由函数并把 v1 SSE 帧翻译为 aiui wire 事件；会话桥接（前端 UUID ↔ 会话 id，`aiui_session_map` 表）；静态产物由 SPA 注入伺服（`app/aiui_static/`，gitignore）。旧 `web/` 前端默认下线（`web_mount: false`）；设 `true` 整卷回滚（`/` 出旧 UI、深链 404、契约路由仍 JSON 可用）。

- **免登录通道**：`api_token` 配置后随启动 HTML 注入前端 token 存储（sessionStorage）——等价于无鉴权，**仅限 localhost/内网部署**；不配置则前端 `/api/*` 契约全部 401。非 `/api` 的破坏性路由（`/run`、`/sessions*`）同样要求 Bearer。
- **构建同步**：`python scripts/sync_aiui_ui.py`（前端 `npm ci --ignore-scripts` 需 Node 22+；代理拦截 GitHub 直链包时加 `NODE_OPTIONS=--use-system-ca`）；`--copy-only` 跳过构建只复制 dist。
- **P0 边界**（P1 路线见计划文档）：审批名单内工具在 aiui 通道只出可见暂停提示（SSE 单向无审批应答，闭环 = P1 WS）；聊天附件字段被忽略（上传走 KB 摄取 API）；会话改名/消息反馈为 200 no-op；引用来源显示文件名 chip（无文件预览端点，不可点击）。
- **会话语义**：aiui 会话均为不绑知识库（选「知识库问答」agent 时检索空库）；从旧前端创建的会话在列表可见，点开后续聊直接延续原会话。

## MCP 工具生态

连接配置 CRUD（`transport` 支持 `stdio` / `sse` / `streamable_http`；admin 托管共享，普通用户只读）：

```bash
curl -X POST http://127.0.0.1:8900/api/v1/mcp -H "Content-Type: application/json" -d '{
  "server_name": "fs", "transport": "stdio", "command": "npx",
  "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:/docs"],
  "env": {"NODE_ENV": "production"}
}'
```

规则：重名 409；stdio 缺 `command` / sse|http 缺 `url` → 422；`server_name`/`transport` 建立后不可改；`server_name` 只允许 `[A-Za-z0-9_-]`（拼进工具名）。工具合流：`agent`/`agent_with_kb` 模式对话开始时对每个 enabled server 建连、`list_tools`、包装为 langchain 工具并入图（命名 `mcp_{server}_{tool}`，撞名跳过并告警）。**请求级生命周期**，断连兜底关闭；单 server 失败 → `mcp_warning` 并跳过。

## 控制台前端

React 18 + Vite + TypeScript，代码在 `web/`（Node ≥18）。开发：后端 8900 + `cd web && npm run dev`（Vite 代理 /api，http://localhost:5173）。生产：`npm run build` 后由 FastAPI 挂载 `web/dist`（存在才挂载），打开 http://127.0.0.1:8900/ 即控制台（纸感浅色主题，全屏登录页）。

行为约定：agent / agent_with_kb 的引用卡在回答完成后经消息回读补齐（refs 仅落库不在流上）；工具结果不落库（历史工具卡只显示名字与参数）；流式中切换会话即中断，已生成部分由后端落库。

## 测试与质量门禁

```bash
python -m pytest            # 后端 117 项
cd web && npx vitest run    # 前端（SSE 解析/消息 reducer 等纯函数）
```

一键门禁（后端测试 → 前端测试 → 生产构建，任一失败非零退出）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\check.ps1
```

## 目录结构

```
ragbase/
├── app/
│   ├── main.py        # FastAPI 壳：health + 全路由挂载 + lifespan(init_db + 存储收敛)
│   ├── api/           # 路由层（auth/users/kb/files/mcp/conversations/chat + schemas + deps）
│   ├── services/      # 业务层（kb / ingest / retrieval / conversation / agent_v2 装配与压缩 / mcp / scope 归属裁决 / storage）
│   ├── agent/         # graph.py：StateGraph（agent/tools/rag 检索节点/finish 收尾）+ checkpointer；tools/ 内置工具 + kb_search
│   ├── mcp/           # LoopRunner（async↔sync 桥）+ 三传输 client + StructuredTool 包装
│   ├── rag/           # loaders / splitter / embedder / vectorstore / prompts
│   ├── security.py    # Principal / bcrypt / JWT / 全局鉴权依赖
│   ├── db/            # SQLAlchemy models + 三态 init_db
│   └── core/          # config(yaml) / logger
├── migrations/        # alembic 链（v1 延续，存量库原地升级）
├── spike/             # LangGraph 迁移 spike（REPORT.md = 硬约束证据）
├── web/               # 控制台前端（v2 零改动）
├── data/              # 运行时数据（git 忽略）：sqlite / uploads / vectorstores / logs
└── tests/             # pytest 117 项（含 fakes：BaseChatModel 合同 FakeChat / 确定性 FakeEmbedder）
```
