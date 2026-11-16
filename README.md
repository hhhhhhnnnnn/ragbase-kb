# ragbase

精简的 RAG + Agent + MCP 基座服务：以「后续产品底座」为定位，参照 Langchain-Chatchat 的架构经验从零搭建，只保留三条核心能力线（RAG 知识库问答、Agent 工具调用、MCP 外部工具生态）。

当前为 **M1 里程碑**：项目骨架 + 配置/日志 + 数据库（六张表）+ 知识库 CRUD API。后续里程碑：文档摄取流水线（M2）→ 检索问答（M3）→ Agent（M4）→ MCP（M5）→ 前端（M6）。

- 设计文档：[docs/specs/2026-11-12-rag-agent-mcp-base-design.md](docs/specs/2026-11-12-rag-agent-mcp-base-design.md)
- M1 实施计划：[docs/plans/2026-11-13-ragbase-m1-skeleton.md](docs/plans/2026-11-13-ragbase-m1-skeleton.md)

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

## 测试

```bash
python -m pytest -v
```

## 目录结构

```
ragbase/
├── app/
│   ├── main.py        # FastAPI 装配、/health
│   ├── api/           # 路由层（schemas + kb 路由）
│   ├── services/      # 业务层（kb_service）
│   ├── db/            # SQLAlchemy models + engine/session
│   └── core/          # config(yaml) / logger
├── config.yaml        # 唯一配置文件
├── data/              # 运行时数据（git 忽略）：sqlite / uploads / vectorstores / logs
└── tests/
```
