# ragbase

精简的 RAG + Agent + MCP 基座服务：以「后续产品底座」为定位，参照 Langchain-Chatchat 的架构经验从零搭建，只保留三条核心能力线（RAG 知识库问答、Agent 工具调用、MCP 外部工具生态）。

当前已完成 **M1**（骨架 + 配置/日志 + 数据库 + 知识库 CRUD）、**M2**（文档摄取流水线）与 **M3**（检索问答：SSE 流式 + 引用溯源 + 会话历史）。后续里程碑：Agent（M4）→ MCP（M5）→ 前端（M6）。

- 设计文档：[docs/specs/2026-11-12-rag-agent-mcp-base-design.md](docs/specs/2026-11-12-rag-agent-mcp-base-design.md)
- M1 实施计划：[docs/plans/2026-11-13-ragbase-m1-skeleton.md](docs/plans/2026-11-13-ragbase-m1-skeleton.md)
- M2 实施计划：[docs/plans/2026-11-16-ragbase-m2-ingestion.md](docs/plans/2026-11-16-ragbase-m2-ingestion.md)
- M3 实施计划：[docs/plans/2026-11-18-ragbase-m3-retrieval-chat.md](docs/plans/2026-11-18-ragbase-m3-retrieval-chat.md)

## 安装

要求 Python ≥3.10,<3.13。

```bash
python -m venv .venv
# Windows 激活：.venv\Scripts\activate    Linux/macOS：source .venv/bin/activate
pip install -e ".[dev]"
```

## 配置

单文件 `config.yaml`（项目根），环境变量 `RAGBASE_<大写字段名>` 优先于文件，如 `RAGBASE_ROOT`、`RAGBASE_API_PORT`。

| 字段 | 默认值 | 说明 |
|---|---|---|
| `root` | 项目根 | 数据根目录，数据落在 `<root>/data` 下 |
| `database_url` | `sqlite:///./data/ragbase.db` | SQLAlchemy URI；生产可切 `mysql+pymysql://user:pwd@host:3306/dbname` |
| `log_level` | `INFO` | 日志级别 |
| `default_embed_model` | `bge-large-zh-v1.5` | 新建知识库的默认 Embedding 模型 |
| `api_host` | `127.0.0.1` | API 绑定地址 |
| `api_port` | `8900` | API 端口 |
| `embedding_base_url` | `https://embed.example.com/v1` | OpenAI 兼容 Embedding API 地址 |
| `embedding_api_key` | 空 | Embedding API 密钥；生产建议走 `RAGBASE_EMBEDDING_API_KEY` |
| `embedding_model` | `bge-large-zh-v1.5` | 当前生效的 Embedding 模型（全库重建时回写 kb.embed_model） |
| `embedding_batch_size` | `16` | 单批嵌入文本条数 |
| `embedding_timeout` | `60` | Embedding 请求超时（秒） |
| `chunk_size` | `750` | 分块目标长度（字符） |
| `chunk_overlap` | `150` | 相邻块重叠字符数（必须小于 chunk_size） |
| `title_enhance` | `true` | Markdown 摄取时把所在标题前置到每块 |
| `max_file_mb` | `20` | 单文件上传体积上限（MB），超出返回 413 |

> 开发期 schema 变更不做迁移：升级代码后删除 `data/ragbase.db`，启动时自动重建。

## 快速开始

```bash
# 启动（项目根目录下执行）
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
| `error` | `{"detail": "..."}` | LLM 流中失败；已生成的部分回答已落库 |
| `done` | `{"message_id": id 或 null}` | 恒为最后一帧；assistant 消息落库后的主键 |

说明：M3 每轮独立检索（prompt 不注入多轮历史）；`llm_model` 未配置时 chat 返回 503；PowerShell 消费 SSE 用 `curl.exe -N`（`-N` 关闭缓冲，实时看帧）。

## 测试

```bash
python -m pytest -v
```

## 目录结构

```
ragbase/
├── app/
│   ├── main.py        # FastAPI 装配、/health
│   ├── api/           # 路由层（schemas + kb/files 路由 + deps 依赖注入）
│   ├── services/      # 业务层（kb_service + ingest_service）
│   ├── rag/           # RAG 四件套：loaders / splitter / embedder / vectorstore
│   ├── db/            # SQLAlchemy models + engine/session
│   └── core/          # config(yaml) / logger
├── config.yaml        # 唯一配置文件
├── data/              # 运行时数据（git 忽略）：sqlite / uploads / vectorstores / logs
└── tests/
```
