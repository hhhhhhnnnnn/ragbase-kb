# ragbase v2.0

精简的 RAG + Agent + MCP 基座服务：以「后续产品底座」为定位，参照 Langchain-Chatchat 的架构经验搭建，只保留三条核心能力线（RAG 知识库问答、Agent 工具调用、MCP 外部工具生态）+ 多用户鉴权 + 会话记忆。

**v2.0 后端以 LangGraph 原生重建**（回归 M1 钉定的 LangChain 框架选型在 2026 年的正确形态）：

- 对话图 = 自建 `StateGraph`（`app/agent/graph.py`）：agent 节点（`bind_tools`）+ tools 节点（统一执行）+ 条件路由 + rag 检索前置节点；SSE 经 `astream_events(v2)` 映射 v1 兼容协议帧——**前端零改动**。
- 两模式矩阵（P2 起 `agent_with_kb` 退役，请求里出现该 mode 自动映射为 `rag`）：
  - `rag`：图内检索前置节点（强制检索）→ 无工具直答；**绑定库只检索该库，未绑库检索用户名下全部知识库（全库融合）**；`refs`/`no_hit` 由检索节点经 `dispatch_custom_event` 直发（ref 带 `kb_name` 标注来源库）；
  - `agent`：`web_search`/`get_current_time`/`calculator`，无 KB 语义。
- 会话记忆（V2-5）：message 表 = 唯一真相源；历史窗口超 token 阈值自动压缩为 `conversation.summary` 注入 system（**永不删除 message 行**）；工具轮数耗尽强制无工具收尾。
- 多用户（M9 语义不变）：JWT 登录 + 数据隔离 + admin 主密钥旁路；MCP 连接为 admin 托管共享资源（普通用户只读脱敏视图）。

- v2 设计文档：[docs/specs/2026-12-02-v2-backend-design.md](docs/specs/2026-12-02-v2-backend-design.md)（含 Builder 裁定，行为权威）
- v2 实施计划：[docs/plans/2026-12-02-ragbase-v2-backend.md](docs/plans/2026-12-02-ragbase-v2-backend.md)
- P2 设计/计划/账本：`docs/superpowers/specs/`、`docs/superpowers/plans/`、`.superpowers/sdd/` 下 2026-12-15 向量融合批次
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
| `jwt_secret` | 空 | M9 JWT 签名密钥；**空 = 每次启动随机生成**（重启后全部登录态失效）并告警；生产必设强随机值 |
| `session_expire_days` | `7` | 登录会话（JWT）有效期（天） |
| `embedding_base_url` | `https://embed.example.com/v1` | OpenAI 兼容 Embedding API 地址 |
| `embedding_api_key` | 空 | Embedding API 密钥；生产建议走 `RAGBASE_EMBEDDING_API_KEY` |
| `embedding_model` | `bge-large-zh-v1.5` | 当前生效的 Embedding 模型（全库重建时回写 kb.embed_model） |
| `embedding_batch_size` | `16` | 单批嵌入文本条数 |
| `embedding_timeout` | `60` | Embedding 请求超时（秒） |
| `vector_backend` | `faiss` | 向量存储后端：`faiss`（本地文件，默认，本地/测试）或 `pgvector`（产品；需 PG + `vector` 扩展，先跑 `alembic upgrade head` 建表并用 `scripts/migrate_faiss_to_pgvector.py` 迁移存量） |
| `embedding_dim` | `1024` | Embedding 向量维度（pgvector 列定义与写入校验；换模型为显式运维动作：改列 + 全库 rebuild） |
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

> **向量后端切换 runbook（pgvector）**：① 部署新版本（仍 `faiss` 后端）→ ② `alembic upgrade head`（建 `kb_vectors`，PG 自动 `CREATE EXTENSION vector`——需超级用户一次性执行；docker 用 `pgvector/pgvector` 镜像）→ ③ 停写窗口跑 `python scripts/migrate_faiss_to_pgvector.py --dry-run` 核对计数 → 实际迁移（整库替换、幂等，脚本前置查 `kb_file` 的 pending/processing 行确保无活跃摄取）→ ④ 配置 `vector_backend: pgvector` 重启（启动守卫：表缺失即启动失败并指路）→ ⑤ 抽查检索命中与分数。分数语义全链路为平方 L2，两后端一致。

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

流式问答（SSE，`mode` 默认 `rag`；未绑库时检索用户名下全部知识库）：

```bash
curl.exe -N -X POST http://127.0.0.1:8900/api/v1/chat -H "Content-Type: application/json" \
  -d "{\"conversation_id\": 1, \"query\": \"部署步骤是什么？\", \"mode\": \"rag\"}"
```

| mode | 行为 |
|---|---|
| `rag` | 图内检索前置节点：强制检索并把引用块注入 system；绑定库单库锁定、未绑库全库融合；无工具，不产生 tool 事件 |
| `agent` | 纯工具循环（内置工具 + MCP 合流），不做检索 |
| `agent_with_kb` | **已退役**：请求传入自动映射为 `rag`（历史客户端兼容；resume 历史审批轮仍挂全库版 `kb_search` 工具） |

SSE 事件契约（与 v1 逐字段兼容，前端零改动）：

| 事件 | data 形状 | 说明 |
|---|---|---|
| `refs` | `{"refs": [{"chunk_id", "file_id", "filename", "title", "score", "kb_name"?}, ...]}` | rag 模式检索命中时最先下发；全库融合时 `kb_name` 标注来源库（aiui `references` 帧透传为「库名 · 文件名」） |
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

默认前端为 **PraisonAIUI**（React 19 + Vite 7，源码 `ui/praisonai-ui-frontend/`，MIT），经 `app/aiui/` 网关包接入：`POST /run` 直接调用既有 chat 路由函数并把 v1 SSE 帧翻译为 aiui wire 事件；会话桥接（前端 UUID ↔ 会话 id，`aiui_session_map` 表）；静态产物由 SPA 注入伺服（`app/aiui_static/`，gitignore）。legacy `web/` 前端已随 P3 删除（`web_mount` 配置项一并移除）；未匹配 GET 恒由 aiui SPA 兜底，`/api/*` 契约路由不变。

- **免登录通道**：`api_token` 配置后随启动 HTML 注入前端 token 存储（sessionStorage）——等价于无鉴权，**仅限 localhost/内网部署**；不配置则前端 `/api/*` 契约全部 401。非 `/api` 的破坏性路由（`/run`、`/sessions*`）同样要求 Bearer。
- **构建同步**：`python scripts/sync_aiui_ui.py`（前端 `npm ci --ignore-scripts` 需 Node 22+；代理拦截 GitHub 直链包时加 `NODE_OPTIONS=--use-system-ca`）；`--copy-only` 跳过构建只复制 dist。
- **P0 边界**（P1 路线见计划文档）：审批名单内工具在 aiui 通道只出可见暂停提示（SSE 单向无审批应答，闭环 = P1 WS）；聊天附件字段被忽略（上传走 KB 摄取 API）；会话改名/消息反馈为 200 no-op；引用来源显示文件名 chip（无文件预览端点，不可点击）。
- **会话语义**：aiui 会话默认不绑知识库——「知识库问答」agent 未绑库时**检索用户名下全部知识库（全库融合）**，绑库后单库锁定（侧栏行操作「锁定知识库」）；从旧前端创建的会话在列表可见，点开后续聊直接延续原会话。
- **界面主题**：调色板内置 Pro 靛蓝/蓝/青/石墨四预设（命令面板切换，localStorage 记忆，明暗独立）；**默认预设为 Pro 石墨**（ragbase 从未主动选过上游的 indigo 默认）。全部页面（含 MCP 连接、技能）走 token 绘制，随预设与明暗即时切换。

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

## 技能（P3）

用户可管理的技能指令包（`skills` 表，own 隔离；`user_id=0` 为 api_token 免登录通道的共享池）。agent（两模式中的 `agent`）对话时 system 注入启用技能的「名称+描述」清单，模型判断任务匹配时调用 `load_skill` 工具加载正文执行——**两段式注入**，上下文成本只随技能数线性、调用序列落 `tool_calls_json` 可追溯。

```bash
curl -X POST http://127.0.0.1:8900/api/v1/skills -H "Content-Type: application/json" -d '{
  "name": "deploy-runbook", "description": "部署失败时的标准排查顺序", "content": "## 排查顺序\n1. 端口 …"
}'
curl -X PATCH http://127.0.0.1:8900/api/v1/skills/1/enabled -H "Content-Type: application/json" -d '{"enabled": false}'
```

规则：`name` 允许中文/字母数字`_-`（1–64）且每用户唯一（重名 409）；`description` ≤200（清单一行）；`content` 1–32_000 字符（超限 422）；他人技能一律 404。前端「技能」页管理（创建/编辑/删除/启停）。rag 模式不注入技能（无工具执行面）。

## Run 台账（P4）

每次 agent 执行（用户一条消息触发的完整执行，三通道统一登记）落 `run` 表：mode/agent/status/token 用量/时长/事件快照（`events_json`，仅非 token 事件，截 64KB）。状态词表与前端 `RunStatus` 五值一致：`running / waiting / completed / failed / cancelled`（审批暂停 = `waiting`，resume 复用同 run 行）。

| 端点 | 说明 |
|---|---|
| `GET /api/runs?after&agent&limit` | RunSummary 列表（新→旧，`after`=run id 增量游标）；非 admin 只见本人 |
| `GET /api/runs/{id}` | RunDetail（含 `steps` 步骤时间线 / `model` / `tokensIn` / `tokensOut`）；跨用户 404 |
| `GET /api/runs/kpis?window=today\|24h\|7d` | runs / runsDelta / successRate（cancelled 排除）/ p50Ms / p95Ms |
| `GET /api/runs/agents` | 活 run 分组（running/waiting）+ 今日历史（idle + tokensToday） |

WS 补充两个消息（`/api/chat/ws`）：`{type:"run_attach", session_id}` → `run_snapshot`（刷新页面认领活 run，含逐帧 `seq` 事件回放；未归属/无活运行 → 空 `runs`）；`{type:"run_status", run_id}` → `{active}`（未知/已死 run 立即 `false`，前端当场收尾 turn）。

步骤树：aiui 通道请求携带 `with_steps`（gateway/WS 恒 true；v1 契约直连默认 false，**默认帧序列与 v1 逐帧一致**）→ 图节点映射 `step_start/step_end`（retrieve→检索知识库 / agent→生成回答 / approve→等待审批 / finish→收尾；tools 节点不发——工具已有 `tool_call/tool_result` 帧）。前端任务看板/运行检查器/命令栏经 manifest 插件记录 `builtin.run-ledger` 消费以上端点。registry 为进程内存（重启后 run_status 报死，前端即收尾；checkpoint 仅保护审批暂停态）。

## 测试与质量门禁

```bash
python -m pytest --timeout=60 --timeout-method=thread   # 后端
cd ui/praisonai-ui-frontend && node scripts/run-tests.mjs   # 前端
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
├── ui/praisonai-ui-frontend/  # PraisonAIUI 前端源码（React 19 + Vite 7；app/aiui_static 为构建产物）
├── data/              # 运行时数据（git 忽略）：sqlite / uploads / vectorstores / logs
└── tests/             # pytest（含 fakes：BaseChatModel 合同 FakeChat / 确定性 FakeEmbedder）
```
