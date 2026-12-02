# ragbase

精简的 RAG + Agent + MCP 基座服务：以「后续产品底座」为定位，参照 Langchain-Chatchat 的架构经验从零搭建，只保留三条核心能力线（RAG 知识库问答、Agent 工具调用、MCP 外部工具生态）。

当前已完成 **M1**（骨架 + 配置/日志 + 数据库 + 知识库 CRUD）、**M2**（文档摄取流水线）、**M3**（检索问答：SSE 流式 + 引用溯源 + 会话历史）、**M4**（Agent：三模式 + tool_registry + 内置工具 + 工具事件流）、**M5**（MCP：连接管理 CRUD + 三种传输 client + 工具合流）与 **M6**（Web 控制台：对话/知识库/MCP 管理）。**M1–M6 全部完成。**

- 设计文档：[docs/specs/2026-11-12-rag-agent-mcp-base-design.md](docs/specs/2026-11-12-rag-agent-mcp-base-design.md)
- M1 实施计划：[docs/plans/2026-11-13-ragbase-m1-skeleton.md](docs/plans/2026-11-13-ragbase-m1-skeleton.md)
- M2 实施计划：[docs/plans/2026-11-16-ragbase-m2-ingestion.md](docs/plans/2026-11-16-ragbase-m2-ingestion.md)
- M3 实施计划：[docs/plans/2026-11-18-ragbase-m3-retrieval-chat.md](docs/plans/2026-11-18-ragbase-m3-retrieval-chat.md)
- M4 实施计划：[docs/plans/2026-11-19-ragbase-m4-agent.md](docs/plans/2026-11-19-ragbase-m4-agent.md)
- M5 实施计划：[docs/plans/2026-11-20-ragbase-m5-mcp.md](docs/plans/2026-11-20-ragbase-m5-mcp.md)
- M6 设计稿：[docs/specs/2026-11-22-m6-console-frontend-design.md](docs/specs/2026-11-22-m6-console-frontend-design.md)｜实施计划：[docs/plans/2026-11-22-ragbase-m6-console.md](docs/plans/2026-11-22-ragbase-m6-console.md)

## 安装

要求 Python ≥3.10,<3.13。

```bash
python -m venv .venv
# Windows 激活：.venv\Scripts\activate    Linux/macOS：source .venv/bin/activate
pip install -e ".[dev]"
```

## 配置

单文件 `config.yaml`（项目根），环境变量 `RAGBASE_<大写字段名>` 优先于文件，如 `RAGBASE_ROOT`、`RAGBASE_API_PORT`。

> **旧克隆升级（M8）**：`config.yaml` 已移出版本控制（真实密钥不入库）。既有克隆请执行一次 `git rm --cached config.yaml`，随下次提交生效；之后本地改动不再进库。新克隆直接 `cp config.example.yaml config.yaml`。

| 字段 | 默认值 | 说明 |
|---|---|---|
| `root` | 项目根 | 数据根目录，数据落在 `<root>/data` 下 |
| `database_url` | `sqlite:///./data/ragbase.db` | SQLAlchemy URI；生产可切 `mysql+pymysql://user:pwd@host:3306/dbname` |
| `log_level` | `INFO` | 日志级别 |
| `default_embed_model` | `bge-large-zh-v1.5` | 新建知识库的默认 Embedding 模型 |
| `api_host` | `127.0.0.1` | API 绑定地址 |
| `api_port` | `8900` | API 端口 |
| `api_token` | 空 | M7 极简鉴权令牌；**空 = 关闭鉴权**（本地开发），非空 = `/api/*` 全部要求 `Authorization: Bearer <token>`；环境变量 `RAGBASE_API_TOKEN` 优先，轮换后需重启进程 |
| `embedding_base_url` | `https://embed.example.com/v1` | OpenAI 兼容 Embedding API 地址 |
| `embedding_api_key` | 空 | Embedding API 密钥；生产建议走 `RAGBASE_EMBEDDING_API_KEY` |
| `embedding_model` | `bge-large-zh-v1.5` | 当前生效的 Embedding 模型（全库重建时回写 kb.embed_model） |
| `embedding_batch_size` | `16` | 单批嵌入文本条数；部分模型有输入上限（如 doubao-embedding-vision 单批最多 10，超限报错），按所用模型调整 |
| `embedding_timeout` | `60` | Embedding 请求超时（秒） |
| `chunk_size` | `750` | 分块目标长度（字符） |
| `chunk_overlap` | `150` | 相邻块重叠字符数（必须小于 chunk_size） |
| `title_enhance` | `true` | Markdown 摄取时把所在标题前置到每块 |
| `max_file_mb` | `20` | 单文件上传体积上限（MB），超出返回 413 |
| `llm_base_url` | `https://llm.example.com/v1` | OpenAI 兼容 LLM API 地址（M3） |
| `llm_api_key` | 空 | LLM API 密钥；生产建议走 `RAGBASE_LLM_API_KEY` |
| `llm_model` | 空 | 模型名；**为空时 chat 端点返回 503** |
| `llm_temperature` | `0.3` | 采样温度 |
| `llm_max_tokens` | `2048` | 单次生成 token 上限 |
| `chat_top_k` | `5` | 检索返回条数默认值 |
| `chat_score_threshold` | 空 | 命中分数阈值；空 = 不过滤 |
| `search_provider` | `tavily` | 联网搜索后端（可插拔，M4） |
| `search_api_key` | 空 | 搜索 API key；为空时 web_search 返回「未配置」文本，不报错 |
| `agent_max_rounds` | `8` | Agent 工具循环最大轮数，耗尽后强制总结（M4） |

> 鉴权与多用户（M7/M9）：`api_token` = **admin 主密钥**（脚本/自动化旁路，映射 admin 身份）。交互用户走 `POST /api/v1/auth/login`（用户名+密码 → JWT）；首个 admin 由 `python -m app.cli create-admin <用户名>` 引导创建，其余用户由 admin 经 `POST /api/v1/users` 管理。普通用户只见自己的知识库/会话；MCP 连接为 admin 托管的共享资源（普通用户只读可用）。`/health`、静态页面与 `/docs` 不在鉴权范围内。所有 `/api/*` 的 curl 示例都要加请求头 `-H "Authorization: Bearer <token>"`。

> 数据库迁移（M8）：升级代码**不再删库**——启动时自动迁移（有版本表 → `upgrade head`，失败会阻断启动并报错，不会带旧 schema 静默运行；全新库 → 建表并标记最新版本；M8 之前的存量库首次启动自动补标记）。迁移文件在 `migrations/`，模型变更后用 `alembic revision --autogenerate -m "说明"` 生成；SQLite 改列/改类型由 batch 模式自动处理（env.py 已配 `render_as_batch=True`）。损坏的老库仍可删 `data/ragbase.db` 重建（兜底）。

## 快速开始

```bash
# 1. 准备配置：复制模板为 config.yaml 后填入你的密钥（config.yaml 不入库）
cp config.example.yaml config.yaml   # Windows: Copy-Item config.example.yaml config.yaml

# 2. 启动（项目根目录下执行）
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8900
```

健康检查：

```bash
curl http://127.0.0.1:8900/health
# {"status":"ok","version":"0.1.0"}
```

创建知识库（`name` 允许中文/字母/数字/`_`/`-`；`embed_model` 建库绑定，不可更新，改模型需走重建）：

```bash
curl -X POST http://127.0.0.1:8900/api/v1/kb \
  -H "Content-Type: application/json" \
  -d '{"name": "samples", "description": "示例知识库", "embed_model": "bge-large-zh-v1.5"}'
```

其余接口：`GET /api/v1/kb`（列表）、`GET /api/v1/kb/{name}`、`PUT /api/v1/kb/{name}`（仅 `description`）、`DELETE /api/v1/kb/{name}`。重名创建返回 409，不存在返回 404，非法参数返回 422。

## 文档摄取（M2）

上传文档（支持 pdf / docx / xlsx / md / txt；自动解析 → 中文分割 → 向量化 → 入 FAISS）：

```bash
# bash / curl
curl -X POST http://127.0.0.1:8900/api/v1/kb/samples/files -F "file=@a.md"
```

```powershell
# PowerShell（curl 是 Invoke-WebRequest 别名，需用 curl.exe 或原生 cmdlet）
curl.exe -X POST http://127.0.0.1:8900/api/v1/kb/samples/files -F "file=@a.md"
# 或
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8900/api/v1/kb/samples/files" -Form @{ file = Get-Item "a.md" }
```

其余接口：`GET /api/v1/kb/{name}/files`（文件列表）、`DELETE /api/v1/kb/{name}/files/{file_id}`（级联清理向量与上传原件）、`POST /api/v1/kb/{name}/files/{file_id}/reingest`（可选 body：`{"chunk_size": 500, "chunk_overlap": 100}`）、`POST /api/v1/kb/{name}/rebuild`（全库重嵌，**更新 kb.embed_model**——这是更换 Embedding 模型的唯一途径）。

状态码：不支持格式 415、空文件/非法参数 422、体积超限 413、库/文件不存在 404、Embedding 上游失败 502（detail 含原因）。文件状态机：`pending → running → success / failed`（失败原因见 `error_msg`，可 reingest 重试）。

## 对话问答（M3）

会话管理（`kb_name` 不传 = 闲聊会话，不挂知识库）：

```bash
curl -X POST http://127.0.0.1:8900/api/v1/conversations -H "Content-Type: application/json" -d '{"kb_name": "samples", "title": "问答"}'
curl http://127.0.0.1:8900/api/v1/conversations
curl http://127.0.0.1:8900/api/v1/conversations/{cid}/messages
curl -X DELETE http://127.0.0.1:8900/api/v1/conversations/{cid}
```

流式问答（SSE）：

```bash
curl.exe -N -X POST http://127.0.0.1:8900/api/v1/chat -H "Content-Type: application/json" -d "{\"conversation_id\": 1, \"query\": \"部署步骤是什么？\"}"
```

SSE 事件契约（按出现顺序）：

| 事件 | data 形状 | 说明 |
|---|---|---|
| `refs` | `{"refs": [{"chunk_id", "file_id", "filename", "title", "score"}, ...]}` | 检索命中时最先下发，供前端展示引用 |
| `no_hit` | `{}` | 检索零命中/闲聊会话时取代 refs；随后仍正常生成通识回答 |
| `delta` | `{"text": "<增量文本>"}` | LLM 增量输出，可多帧 |
| `tool_call` | `{"name": "...", "args": {...}}` | **M4**：Agent 决定调用某工具（仅 agent / agent_with_kb 模式） |
| `tool_result` | `{"name": "...", "result": "..."}` | **M4**：工具执行结果（截断 500 字符）；失败也以文本返回，不打断流程 |
| `mcp_warning` | `{"server": "...", "detail": "..."}` | **M5**：某 enabled MCP server 连接失败被跳过；非致命，其余工具照常 |
| `error` | `{"detail": "..."}` | LLM 流中失败；已生成的部分回答已落库 |
| `done` | `{"message_id": id 或 null}` | 恒为最后一帧；assistant 消息落库后的主键 |

说明：M3 每轮独立检索（prompt 不注入多轮历史）；`llm_model` 未配置时 chat 返回 503；PowerShell 消费 SSE 用 `curl.exe -N`（`-N` 关闭缓冲，实时看帧）。

## Agent 工具调用（M4）

chat 端点新增 `mode` 字段（**默认 `agent_with_kb`**——设计「默认即智能」）：

| mode | 行为 |
|---|---|
| `rag` | M3 行为：进 LLM 前强制检索并注入引用；无工具，不产生 tool 事件 |
| `agent` | 纯工具循环，不做检索 |
| `agent_with_kb` | 检索作为工具 `search_knowledge_base` 由模型自主决定调用（可多轮、可不检索）；引用取**最后一次**检索落库 `refs_json` |

内置工具（自动注册进 agent / agent_with_kb 模式）：

| 工具 | 说明 |
|---|---|
| `get_current_time` | 当前本地时间 |
| `calculator` | ast 白名单安全算术（拒绝函数调用 / 属性访问注入） |
| `web_search` | 联网搜索（Tavily 后端，可插拔）；`search_api_key` 为空时返回「未配置」文本 |

```bash
curl.exe -N -X POST http://127.0.0.1:8900/api/v1/chat -H "Content-Type: application/json" -d "{\"conversation_id\": 1, \"query\": \"算一下 (2+3)*4\", \"mode\": \"agent\"}"
```

行为约定：工具循环最多 `agent_max_rounds` 轮，耗尽后追加「直接总结」系统提示收尾一轮；工具失败以文本进入 `tool_result`（模型可见，流程不断）；工具调用序列落库 assistant 行 `tool_calls_json`（messages API 已暴露该字段）；`done` 仍恒为末帧。

## MCP 工具生态（M5）

连接配置 CRUD（常驻 DB；`transport` 支持 `stdio` / `sse` / `streamable_http`）：

```bash
# 登记：stdio 必须给 command；sse / streamable_http 必须给 url
curl -X POST http://127.0.0.1:8900/api/v1/mcp -H "Content-Type: application/json" -d '{
  "server_name": "fs",
  "transport": "stdio",
  "command": "npx",
  "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:/docs"],
  "env": {"NODE_ENV": "production"}
}'

curl http://127.0.0.1:8900/api/v1/mcp                       # 列表
curl http://127.0.0.1:8900/api/v1/mcp/1                     # 详情
curl -X PUT http://127.0.0.1:8900/api/v1/mcp/1 -H "Content-Type: application/json" -d '{"enabled": false}'
curl -X DELETE http://127.0.0.1:8900/api/v1/mcp/1
```

规则：重名 409；stdio 缺 `command` / sse|http 缺 `url` → 422；`server_name` / `transport` 建立后不可改（改 = 删除重建，Update 传了即 422）；`server_name` 只允许 `[A-Za-z0-9_-]`——它要拼进工具名，function calling 对名字有字符约束。

工具合流：`agent` / `agent_with_kb` 模式下，对话开始时对每个 `enabled` 的 server 建立连接、`list_tools`、包装为 langchain 工具并入执行循环，命名 `mcp_{server_name}_{tool_name}`（与已有工具撞名则跳过该工具并告警）。**连接是请求级生命周期**：请求开始建立、请求结束（含断连）关闭。某 server 连接失败 → SSE 下发 `mcp_warning`（见上方事件契约表）并跳过，其余照常——不整体失败。

依赖与透传：`mcp>=1.8`（官方 python-sdk）；stdio 传输的 `command` / `args` / `env` / `cwd` **原样透传**（不截断参数、不合并系统环境变量——针对原项目缺陷的反教训）。

## 控制台前端（M6）

自带 Web 控制台：对话（三模式 SSE 流式 + 工具卡/引用卡）、知识库管理（上传进度/重新摄取/整库重建）、MCP 连接管理（三传输动态表单 + 启用开关）。技术栈 React 18 + Vite + TypeScript + Ant Design 5，代码在 `web/`（Node ≥18，npm）。

```bash
# 开发（两个终端：后端 8900 + 前端 5173，Vite 代理 /api 与 /health，无 CORS）
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8900
cd web && npm install && npm run dev      # http://localhost:5173

# 生产：构建后由 FastAPI 挂载（dist 存在才挂载；纯 API 部署不受影响）
cd web && npm run build                   # 产物 web/dist
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8900
# 浏览器打开 http://127.0.0.1:8900/ 即控制台（SPA 路由刷新不 404）
```

行为约定：agent / agent_with_kb 模式的引用卡在回答完成后经消息回读补齐（refs 仅落库不在 SSE 流上）；历史消息的工具卡只显示名字与参数（工具结果不落库）；上传/重建的进度反馈 = 文件列表 2s 轮询（摄取端点是同步的）；流式中切换会话即中断请求，已生成部分由后端落库。

前端测试（仅纯函数：SSE 解析 / 错误归一化 / 消息 reducer）：

```bash
cd web && npm test
```

## 测试

```bash
python -m pytest -v
```

## 质量门禁（M8）

一键跑齐三套件（后端测试 → 前端测试 → 生产构建），任一失败即非零退出，改完代码交提交前跑一次：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\check.ps1
```

## 目录结构

```
ragbase/
├── app/
│   ├── main.py        # FastAPI 装配、/health
│   ├── api/           # 路由层（schemas + kb/files/conversations/chat/mcp 路由 + deps）
│   ├── services/      # 业务层（kb / ingest / retrieval / chat / conversation / agent / mcp）
│   ├── agent/         # M4：tool_registry + 内置工具（time / calculator / web_search）
│   ├── mcp/           # M5：LoopRunner（async↔sync 桥）+ 三传输 client + 工具包装
│   ├── llm.py         # ChatOpenAI 薄包装：stream / stream_with_tools
│   ├── rag/           # RAG：loaders / splitter / embedder / vectorstore / prompts
│   ├── db/            # SQLAlchemy models + engine/session
│   └── core/          # config(yaml) / logger
├── config.yaml        # 唯一配置文件
├── web/               # M6：控制台前端（React + Vite + TS + AntD；dist 由 FastAPI 挂载）
├── data/              # 运行时数据（git 忽略）：sqlite / uploads / vectorstores / logs
└── tests/
```
