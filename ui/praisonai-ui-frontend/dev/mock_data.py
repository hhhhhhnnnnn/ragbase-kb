"""PraisonAIUI 全量 mock 数据（fixtures）。

数据集中在本模块，按页面分组；mock_server.py 只做路由与协议。
时间统一用 epoch 秒（与上游 server 一致），前端 toMs() 兼容秒/毫秒/ISO。
内容语境沿用 ragbase 项目（中文），供产品演示与 UI 开发。
"""
from __future__ import annotations

import time

NOW = time.time()


def ago(seconds: float) -> float:
    """epoch 秒，`seconds` 秒前。"""
    return NOW - seconds


MIN, HOUR, DAY = 60, 3600, 86400

# ── 外壳 / 通用 ────────────────────────────────────────────────────────────

HEALTH = {"status": "ok"}

PROVIDER = {"status": "ok", "provider": "openai", "detail": "mock provider", "api_key": "set"}

FEATURES = {
    "features": [
        {"name": "knowledge", "health": {"status": "ok"}},
        {"name": "approvals", "health": {"status": "ok"}},
        {"name": "cron", "health": {"status": "ok"}},
        {"name": "mcp", "health": {"status": "ok"}},
        {"name": "realtime", "health": {"status": "degraded"}},
    ]
}

CONFIG_RUNTIME = {
    "config": {
        "provider": {"name": "openai", "api_base": ""},
        "model": {"name": "gpt-4o-mini", "temperature": 0.7, "max_tokens": 4096},
        "server": {"host": "127.0.0.1", "port": 8900, "debug": False},
        "auth": {"require_auth": False, "api_key": ""},
        "logging": {"level": "INFO", "format": "%(asctime)s %(levelname)s %(name)s - %(message)s"},
    }
}

CONFIG_DEFAULTS = {"defaults": CONFIG_RUNTIME["config"]}

CONFIG_SCHEMA = {
    "schema": {
        "properties": {
            "provider": {
                "title": "Provider",
                "description": "Connect the service that runs your models.",
                "properties": {
                    "name": {"type": "string", "title": "Provider Name", "enum": ["openai", "anthropic", "google", "ollama", "litellm"], "default": "openai"},
                    "api_key": {"type": "string", "title": "API Key", "format": "password", "default": ""},
                    "api_base": {"type": "string", "title": "API Base URL", "default": ""},
                },
            },
            "model": {
                "title": "Model",
                "properties": {
                    "name": {"type": "string", "title": "Model Name", "default": "gpt-4o-mini"},
                    "temperature": {"type": "number", "title": "Temperature", "minimum": 0, "maximum": 2, "default": 0.7},
                    "max_tokens": {"type": "integer", "title": "Max Tokens", "minimum": 1, "default": 4096},
                },
            },
            "server": {
                "title": "Server",
                "properties": {
                    "host": {"type": "string", "title": "Host", "default": "127.0.0.1"},
                    "port": {"type": "integer", "title": "Port", "default": 8900},
                    "debug": {"type": "boolean", "title": "Debug", "default": False},
                },
            },
            "auth": {
                "title": "Auth",
                "properties": {
                    "require_auth": {"type": "boolean", "title": "Require Auth", "default": False},
                    "api_key": {"type": "string", "title": "API Key", "format": "password", "default": ""},
                },
            },
            "logging": {
                "title": "Logging",
                "properties": {
                    "level": {"type": "string", "title": "Level", "enum": ["DEBUG", "INFO", "WARNING", "ERROR"], "default": "INFO"},
                    "format": {"type": "string", "title": "Format", "default": "%(asctime)s %(levelname)s %(name)s - %(message)s"},
                },
            },
        }
    }
}

NOTIFICATIONS = {
    "notifications": [
        {"id": "n1", "title": "知识库重建完成", "description": "ragbase-manuals（5 条）已用新向量模型重建索引", "type": "success", "source": "knowledge", "created_at": ago(12 * MIN), "read": False},
        {"id": "n2", "title": "Cron 任务成功", "description": "每日晨报 已按计划运行完成", "type": "info", "source": "cron", "created_at": ago(2 * HOUR), "read": False},
        {"id": "n3", "title": "工具审批待处理", "description": "shell 命令等待你的批准", "type": "warning", "source": "approvals", "created_at": ago(3 * HOUR), "read": False},
        {"id": "n4", "title": "新版本可用", "description": "PraisonAIUI 0.3.154 已发布", "type": "info", "source": "system", "created_at": ago(1 * DAY), "read": True, "pinned": True},
    ]
}

APPROVALS = [
    {
        "id": "ap_static_1", "tool_call_id": "tc_static_1", "tool_name": "shell",
        "agent_name": "ops-watcher", "risk_level": "high", "session_id": "s2",
        "description": "重启 ragbase 服务进程", "arguments": {"cmd": "systemctl restart ragbase"},
        "created_at": ago(26 * MIN),
    },
    {
        "id": "ap_static_2", "tool_call_id": "tc_static_2", "tool_name": "postgres_query",
        "agent_name": "kb-curator", "risk_level": "medium", "session_id": "s3",
        "description": "批量更新 knowledge 条目的 metadata.source 字段", "arguments": {"query": "UPDATE kb_entries SET source='upload' WHERE source IS NULL"},
        "created_at": ago(52 * MIN),
    },
]

# ── Chat 引擎 ──────────────────────────────────────────────────────────────

STARTERS = {
    "starters": [
        {"title": "总结部署文档", "label": "帮我总结 ragbase 部署说明的要点", "prompt": "帮我总结 ragbase 部署说明的要点", "icon": "📄"},
        {"title": "检索知识库", "label": "在知识库里检索 PostgreSQL 运维手册", "prompt": "在知识库里检索 PostgreSQL 运维手册", "icon": "🔎"},
        {"title": "演示审批", "label": "演示一个工具审批流程", "prompt": "演示一个工具审批流程", "icon": "🛡️"},
        {"title": "生成周报", "label": "根据本周运行记录生成一份周报", "prompt": "根据本周运行记录生成一份周报", "icon": "📊"},
    ]
}

AGENT_REGISTRY = {
    "agents": [
        {"name": "ragbase-researcher", "description": "检索 ragbase 知识库并回答部署与运维问题"},
        {"name": "kb-curator", "description": "整理、去重与重建知识库条目"},
        {"name": "ops-watcher", "description": "巡检服务状态并执行运维命令（需审批）"},
    ]
}

AGENT_DEFINITIONS = {
    "agents": [
        {
            "id": "agent_rag", "name": "ragbase-researcher",
            "description": "检索 ragbase 知识库并回答部署与运维问题",
            "instructions": "优先使用 knowledge_search 工具检索；引用条目来源；找不到时明确说明。",
            "system_prompt": "你是 ragbase 项目的知识助手，用中文回答，简洁、给出可执行步骤。",
            "model": "gpt-4o-mini", "temperature": 0.3,
            "tools": ["knowledge_search", "list_agents", "ask_user"],
            "status": "active", "source": "app",
            "created_at": ago(9 * DAY), "updated_at": ago(2 * DAY),
        },
        {
            "id": "agent_curator", "name": "kb-curator",
            "description": "整理、去重与重建知识库条目",
            "instructions": "每周检查重复条目；更换向量模型后触发 rebuild。",
            "system_prompt": "你是知识库管理员，谨慎执行写操作，写操作前请求审批。",
            "model": "gpt-4o", "temperature": 0.2,
            "tools": ["knowledge_upsert", "knowledge_rebuild", "postgres_query"],
            "status": "active", "source": "app",
            "created_at": ago(15 * DAY), "updated_at": ago(4 * DAY),
        },
        {
            "id": "agent_ops", "name": "ops-watcher",
            "description": "巡检服务状态并执行运维命令（需审批）",
            "instructions": "每 15 分钟巡检一次 /health；发现异常时给出修复命令并请求审批。",
            "system_prompt": "你是运维值守代理，高风险命令必须走审批门。",
            "model": "gpt-4o-mini", "temperature": 0.1,
            "tools": ["shell", "http_get", "notify"],
            "status": "paused", "source": "gateway",
            "created_at": ago(30 * DAY), "updated_at": ago(1 * DAY),
        },
    ]
}

AGENT_MODELS = {"models": ["gpt-4o-mini", "gpt-4o", "deepseek-chat", "glm-4.6", "ollama/qwen2.5:14b"], "default": "gpt-4o-mini"}

SESSIONS = {
    "sessions": [
        {"id": "s1", "title": "ragbase 部署排障", "agent_name": "ragbase-researcher", "platform": "web", "message_count": 12, "tokens": 8320, "created_at": ago(2 * DAY), "updated_at": ago(18 * MIN)},
        {"id": "s2", "title": "巡检：磁盘告警处理", "agent_name": "ops-watcher", "platform": "web", "message_count": 7, "tokens": 5210, "created_at": ago(1 * DAY), "updated_at": ago(40 * MIN)},
        {"id": "s3", "title": "知识库去重整理", "agent_name": "kb-curator", "platform": "web", "message_count": 5, "tokens": 3440, "created_at": ago(3 * DAY), "updated_at": ago(5 * HOUR)},
        {"id": "s4", "title": "周报草稿（Channels 同步）", "agent": "ragbase-researcher", "platform": "slack", "message_count": 3, "tokens": 1980, "created_at": ago(6 * DAY), "updated_at": ago(2 * DAY)},
    ]
}

SESSION_PREVIEWS = {
    "s1": {
        "total_messages": 12, "estimated_tokens": 8320,
        "first_message": {"role": "user", "preview": "ragbase 起不来，8900 端口被占用，帮我排查"},
        "last_message": {"role": "assistant", "preview": "已定位：8900 被旧的 uvicorn 进程占用，kill 后重启即可。"},
    },
    "s2": {
        "total_messages": 7, "estimated_tokens": 5210,
        "first_message": {"role": "user", "preview": "磁盘使用率 91%，告警持续"},
        "last_message": {"role": "assistant", "preview": "建议清理 Docker 悬空镜像与旧日志，命令已提交审批。"},
    },
    "s3": {
        "total_messages": 5, "estimated_tokens": 3440,
        "first_message": {"role": "user", "preview": "知识库里有重复的部署说明条目"},
        "last_message": {"role": "assistant", "preview": "合并了 2 组重复条目，保留最新版本并重建索引。"},
    },
    "s4": {
        "total_messages": 3, "estimated_tokens": 1980,
        "first_message": {"role": "user", "preview": "把本周运行摘要发到 #ragbase 频道"},
        "last_message": {"role": "assistant", "preview": "周报草稿已生成，等待你确认后发送。"},
    },
}

CHAT_HISTORY = {
    "s1": {
        "messages": [
            {"role": "user", "content": "ragbase 起不来，8900 端口被占用，帮我排查"},
            {
                "role": "assistant", "content": "已定位：8900 被旧的 uvicorn 进程占用。\n\n处理步骤：\n\n```bash\nnetstat -ano | findstr :8900\n# 找到 PID 后\nkill <PID>\n```\n\n然后重启 ragbase 即可。",
                "toolCalls": [{"name": "shell", "tool_call_id": "tc_h1", "result": {"pid": 31244, "port": 8900}, "icon": "🖥️"}],
            },
            {"role": "user", "content": "重启成功了，再看下服务健康"},
            {"role": "assistant", "content": "`/health` 返回 ok，模型走 gpt-4o-mini，知识库索引正常。", "suggestions": ["查看最近运行记录", "生成部署检查清单"]},
        ],
        "start": 0, "has_more": False,
    },
    "s2": {
        "messages": [
            {"role": "user", "content": "磁盘使用率 91%，告警持续"},
            {"role": "assistant", "content": "已扫描：Docker 悬空镜像占 18GB，旧日志占 9GB。清理命令需要你审批。", "suggestions": ["批准清理", "只清理日志"]},
        ],
        "start": 0, "has_more": False,
    },
}

ATTACHMENT = {"attachment_id": "att_mock_1", "name": "upload.bin", "content_type": "application/octet-stream"}

WELCOME_TEXT = "你好！这里是 **PraisonAI Mock 演示环境**：没有真实后端，所有页面数据都来自 `dev/mock_server.py`。可以直接开聊——回复是脚本化的；发送包含「审批」或「工具」的消息可以触发审批门与工具卡片。"

DEFAULT_REPLY = (
    "收到！这是 **Mock 模式**的演示回复（脚本化，非真实模型）。\n\n"
    "- 所有页面数据来自 `dev/mock_server.py`\n"
    "- 聊天走 WebSocket `/api/chat/ws`，HTTP 兜底是 `/run`\n\n"
    "```python\n"
    "print('hello from ragbase mock')\n"
    "```\n\n"
    "| 演示项 | 触发方式 |\n|---|---|\n"
    "| 审批门 | 消息里带「审批」 |\n"
    "| 工具卡片 | 消息里带「工具」或「搜索」 |\n\n"
    "试试侧边栏的其他页面，数据都齐了。"
)

RUN_SUGGESTIONS = ["总结 ragbase 的部署要点", "演示一个审批流程", "检索 PostgreSQL 运维手册"]

# ── knowledge ──────────────────────────────────────────────────────────────

KNOWLEDGE_ENTRIES = [
    {"id": "k1", "text": "ragbase 部署说明：服务默认监听 8900 端口，配置文件 config.yaml 位于项目根目录；修改配置后需重启进程生效。知识库向量模型在 embedding_model 字段配置。",
     "metadata": {"title": "ragbase 部署说明", "source": "upload", "filename": "部署说明.md"}, "created_at": ago(0.2 * DAY)},
    {"id": "k2", "text": "PostgreSQL 16 安装与账号：本机实例 127.0.0.1:5432，应用账号 admin（非超级用户），生产环境建议使用连接池并开启 daily backup。",
     "metadata": {"title": "PostgreSQL 运维手册", "source": "upload", "filename": "pg-ops.md"}, "created_at": ago(1.1 * DAY)},
    {"id": "k3", "text": "LangGraph 检查点：checkpoint 只承载轮内状态，跨轮历史由 message 表重建；每轮 chat 会用 RemoveMessage 全量重置后再写入本轮装配。",
     "metadata": {"title": "LangGraph 检查点机制", "source": "manual"}, "created_at": ago(2.3 * DAY)},
    {"id": "k4", "text": "知识库重建：更换向量模型后必须逐库调用 rebuild 全量重嵌，重读源文件 → 新模型向量 → 重建 FAISS 索引 → 回写 kb.embed_model 印章。",
     "metadata": {"title": "向量模型迁移指南", "source": "upload", "filename": "迁移指南.md"}, "created_at": ago(3.5 * DAY)},
    {"id": "k5", "text": "审批闭环：工具命中名单时 run_paused 暂停，REST /api/approvals/{id}/approve 放行后同一 run_id 续跑，多轮审批逐次决策。",
     "metadata": {"title": "M10b 审批机制", "source": "manual"}, "created_at": ago(5 * DAY)},
]

KNOWLEDGE_STATUS = {"total": len(KNOWLEDGE_ENTRIES), "files": 3, "backend": "FaissVectorStore", "vector": True, "knowledge_indexed": True}

# ── logs ───────────────────────────────────────────────────────────────────

LOG_LINES = [
    ("INFO", "uvicorn", "Application startup complete."),
    ("INFO", "ragbase.server", "listening on 127.0.0.1:8900"),
    ("INFO", "aiui.chat", "ws connected session=s1"),
    ("DEBUG", "aiui.knowledge", "vector search hits=5 mode=vector"),
    ("INFO", "aiui.knowledge", "indexed 部署说明.md chunks=12"),
    ("WARNING", "aiui.approvals", "pending approval ap_static_1 (shell, high)"),
    ("INFO", "aiui.run", "run started agent=ragbase-researcher session=s1"),
    ("DEBUG", "aiui.llm", "provider=openai model=gpt-4o-mini stream=true"),
    ("INFO", "aiui.run", "run completed tokens=832 duration=1.9s"),
    ("ERROR", "aiui.connect", "client vscode reconnect failed: timeout"),
    ("INFO", "aiui.connect", "client cursor connected version=1.3.2"),
    ("WARNING", "aiui.cron", "job weekly-report skipped: agent paused"),
    ("INFO", "aiui.cron", "job daily-digest succeeded duration=4.2s"),
    ("DEBUG", "aiui.sessions", "compact s3 removed 2 duplicate messages"),
    ("INFO", "aiui.auth", "auth disabled (dev)"),
    ("INFO", "uvicorn.error", "GET /api/shell/manifest 200"),
    ("DEBUG", "aiui.artifacts", "artifact report.md updated session=s1"),
    ("WARNING", "aiui.provider", "provider slow: first token 2.4s"),
    ("INFO", "aiui.logs", "log buffer rotated, kept 500 lines"),
    ("ERROR", "aiui.realtime", "voice session degraded: no mic permission"),
    ("INFO", "aiui.notifications", "pushed 4 notifications"),
    ("INFO", "aiui.mcp", "mcp server filesystem ready tools=11"),
    ("DEBUG", "aiui.trace", "span chat.turn s1/turn_18 closed"),
    ("INFO", "ragbase.server", "config reloaded"),
]

LOGS = {
    "logs": [
        {"timestamp": ago((len(LOG_LINES) - i) * 45), "level": lv, "logger": src, "message": f"{src} - {msg}"}
        for i, (lv, src, msg) in enumerate(LOG_LINES)
    ]
}

# ── cron / schedules ───────────────────────────────────────────────────────

SCHEDULES = {
    "cron_available": True,
    "schedules": [
        {"id": "job_digest", "name": "每日晨报", "message": "汇总昨天的会话、运行与告警，生成晨报发到 #ragbase", "agent_name": "ragbase-researcher",
         "schedule": {"kind": "cron", "cron_expr": "0 9 * * *"}, "enabled": True,
         "created_at": ago(12 * DAY), "last_run_at": ago(9 * HOUR), "last_status": "succeeded", "run_count": 86},
        {"id": "job_index", "name": "知识库增量索引", "message": "扫描 uploads/ 目录，增量索引新文件", "agent_name": "kb-curator",
         "schedule": {"kind": "every", "every_seconds": 3600}, "enabled": True,
         "created_at": ago(20 * DAY), "last_run_at": ago(22 * MIN), "last_status": "succeeded", "run_count": 480},
        {"id": "job_weekly", "name": "每周质量报告", "message": "统计召回率与未答问题，生成周报", "agent_name": "ragbase-researcher",
         "schedule": {"kind": "cron", "cron_expr": "0 10 * * 1"}, "enabled": True,
         "created_at": ago(30 * DAY), "last_run_at": ago(3 * DAY), "last_status": "succeeded", "run_count": 12},
        {"id": "job_cleanup", "name": "临时文件清理", "message": "清理 /tmp 下 7 天前的导出文件（已暂停）", "agent_name": "ops-watcher",
         "schedule": {"kind": "cron", "cron_expr": "30 3 * * 0"}, "enabled": False,
         "created_at": ago(45 * DAY), "last_run_at": ago(8 * DAY), "last_status": "failed", "run_count": 63},
    ],
}

SCHEDULE_HISTORY = {
    "history": [
        {"job_id": "job_digest", "status": "succeeded", "result": "晨报已生成并发送", "timestamp": ago(9 * HOUR), "duration": 4.2},
        {"job_id": "job_index", "status": "succeeded", "result": "新增 1 个文件，3 个分块", "timestamp": ago(22 * MIN), "duration": 1.1},
        {"job_id": "job_weekly", "status": "succeeded", "result": "召回率 0.87，未答问题 4 条", "timestamp": ago(3 * DAY), "duration": 36.5},
        {"job_id": "job_cleanup", "status": "failed", "result": "PermissionError: /tmp/exports", "timestamp": ago(8 * DAY), "duration": 0.4},
        {"job_id": "job_index", "status": "skipped", "result": "无新增文件", "timestamp": ago(1.4 * HOUR), "duration": 0.2},
    ]
}

# ── connect ────────────────────────────────────────────────────────────────

CONNECT = {
    "available": True,
    "install": "pip install praisonai[mcp]",
    "server": {"name": "praisonai", "command": "praisonai mcp", "args": ["--transport", "stdio"], "url": "http://127.0.0.1:8900/mcp", "transport": "streamable-http"},
    "scopable": True,
    "scope": ["knowledge_search", "list_agents", "ask_ragbase-researcher", "run_status"],
    "clients": [
        {"id": "vscode", "label": "VS Code", "group": "editor", "deeplink": "vscode://", "command": "code", "snippet": "\"praisonai\": {\"url\": \"http://127.0.0.1:8900/mcp\"}", "config_path": ".vscode/mcp.json", "env_reference": True, "download": "https://code.visualstudio.com/download", "docs": "https://code.visualstudio.com/docs/copilot/chat/mcp-servers", "note": "Copilot Chat 的 MCP 支持", "max_tools": 128},
        {"id": "cursor", "label": "Cursor", "group": "editor", "deeplink": "cursor://", "command": "cursor", "snippet": "{\"mcpServers\": {\"praisonai\": {\"url\": \"http://127.0.0.1:8900/mcp\"}}}", "config_path": "~/.cursor/mcp.json", "env_reference": True, "download": "https://cursor.com/download", "docs": "https://docs.cursor.com/mcp", "note": "Agent 模式可直接调用工具", "max_tools": 64},
        {"id": "claude_code", "label": "Claude Code", "group": "terminal", "deeplink": None, "command": "claude mcp add praisonai --transport http http://127.0.0.1:8900/mcp", "snippet": "claude mcp add praisonai", "config_path": "~/.claude.json", "env_reference": False, "download": "https://claude.com/product/claude-code", "docs": "https://docs.anthropic.com/en/docs/claude-code/mcp", "note": "CLI 里 `claude mcp add` 一行接入", "max_tools": None},
        {"id": "windsurf", "label": "Windsurf", "group": "editor", "deeplink": "windsurf://", "command": "windsurf", "snippet": "{\"mcpServers\": {\"praisonai\": {\"serverUrl\": \"http://127.0.0.1:8900/mcp\"}}}", "config_path": "~/.codeium/windsurf/mcp_config.json", "env_reference": True, "download": "https://windsurf.com/download", "docs": "https://docs.windsurf.com/windsurf/cascade/mcp", "note": "Cascade 面板里可见", "max_tools": 100},
    ],
    "status": {
        "cursor": {"status": "connected", "last_active": ago(6 * MIN), "plaintext_secrets": []},
        "claude_code": {"status": "connected", "last_active": ago(2 * HOUR), "plaintext_secrets": []},
        "vscode": {"status": "installed", "last_active": None, "plaintext_secrets": ["api_key"]},
    },
    "connections": [
        {"name": "cursor", "version": "1.3.2", "client_id": "cursor", "first_seen": ago(9 * DAY), "last_active": ago(6 * MIN), "sessions": 34, "transport": "streamable-http"},
        {"name": "claude_code", "version": "2.0.14", "client_id": "claude_code", "first_seen": ago(3 * DAY), "last_active": ago(2 * HOUR), "sessions": 7, "transport": "stdio"},
    ],
}

CONNECT_TOOLS = {
    "ok": True,
    "server": "praisonai",
    "tools": ["knowledge_search", "knowledge_upsert", "knowledge_rebuild", "list_agents", "ask_ragbase-researcher", "ask_kb-curator", "run_status", "http_get", "shell"],
}
CONNECT_TOOLS["count"] = len(CONNECT_TOOLS["tools"])

# ── usage / overview ───────────────────────────────────────────────────────

USAGE_SUMMARY = {"total_tokens": 128400, "total_cost_usd": 1.84}

_usage_curve = [180, 340, 120, 90, 60, 40, 30, 55, 210, 460, 880, 1240, 1520, 1310, 1180, 1420, 1610, 1390, 990, 760, 640, 520, 470, 610]
USAGE_TIMESERIES = {
    "timeseries": [
        {"hour": i, "tokens": _usage_curve[i], "requests": max(1, _usage_curve[i] // 90), "cost_usd": round(_usage_curve[i] / 90000, 4)}
        for i in range(24)
    ]
}

USAGE = {"total_tokens": 128400, "total_cost_usd": 1.84, "sessions": 4, "runs": 611}

# ── artifacts ──────────────────────────────────────────────────────────────

ARTIFACTS = {
    "count": 2,
    "sessions": 1,
    "artifacts": [
        {"session_id": "s1", "key": "部署检查清单.md", "title": "部署检查清单.md", "kind": "markdown", "updated_at": ago(30 * MIN), "size": 1840,
         "preview": "- [x] 8900 端口释放\n- [x] config.yaml 校验\n- [ ] 备份策略启用"},
        {"session_id": "s1", "key": "端口占用分析.json", "title": "端口占用分析.json", "kind": "json", "updated_at": ago(2 * HOUR), "size": 640,
         "preview": "{\"port\": 8900, \"pid\": 31244, \"process\": \"uvicorn\"}"},
    ],
}

# ── blocks 页（hello-blocks） ───────────────────────────────────────────────

HELLO_BLOCKS = {
    "_components": [
        {"type": "heading", "level": 1, "text": "Hello Blocks"},
        {"type": "text", "content": "这是 mock 的 blocks 页：`GET /api/plugins/hello/pages/hello-blocks` 返回 `_components` 块树，由 React 的 BlockPage 渲染。"},
        {"type": "divider"},
        {"type": "row", "items": [
            {"type": "stat", "label": "知识条目", "value": 5, "delta": "+2", "caption": "最近 24 小时"},
            {"type": "stat", "label": "今日 tokens", "value": "128.4k", "delta": "+18%", "caption": "24 小时窗口"},
            {"type": "stat", "label": "响应 p50", "value": "0.9s", "delta": "-0.2s", "caption": "流式首 token"},
        ]},
        {"type": "badge", "label": "plugin:hello", "tone": "info"},
        {"type": "alert", "tone": "info", "content": "块类型：heading / text / stat / badge / table / list / button / code — 与 dashboard.js 的 `_components` 词典一致。"},
        {"type": "table", "title": "ragbase 知识库概览",
         "columns": [{"key": "name", "label": "条目", "type": "text"}, {"key": "source", "label": "来源", "type": "badge"}, {"key": "chunks", "label": "分块", "type": "number"}],
         "rows": [
             {"name": "ragbase 部署说明", "source": "upload", "chunks": 12},
             {"name": "PostgreSQL 运维手册", "source": "upload", "chunks": 8},
             {"name": "LangGraph 检查点机制", "source": "manual", "chunks": 3},
             {"name": "向量模型迁移指南", "source": "upload", "chunks": 6},
         ]},
        {"type": "list", "items": ["在消息里发「工具」触发工具卡片", "在消息里发「审批」触发审批门", "REST 审批通过后同一 run 续跑"]},
        {"type": "button", "label": "运行示例动作", "action": "greet"},
        {"type": "code", "language": "python", "code": "from praisonaiui import aiui\n\n@aiui.page('hello-blocks')\ndef hello():\n    return aiui.cards(title='Hello Blocks')"},
    ]
}

# ── OpenAPI（api-reference 页） ─────────────────────────────────────────────

OPENAPI = {
    "info": {"title": "PraisonAI API", "version": "0.3.153"},
    "tags": [
        {"name": "core", "description": "健康检查与页面清单"},
        {"name": "chat", "description": "会话与聊天通道"},
        {"name": "knowledge", "description": "知识库与检索"},
    ],
    "paths": {
        "/health": {
            "get": {"operationId": "health", "summary": "服务健康检查", "tags": ["core"], "security": [], "responses": {}}
        },
        "/api/pages": {
            "get": {"operationId": "list_pages", "summary": "页面注册表", "tags": ["core"], "responses": {}}
        },
        "/api/sessions": {
            "get": {"operationId": "list_sessions", "summary": "会话列表", "tags": ["chat"], "responses": {}}
        },
        "/run": {
            "post": {"operationId": "run_agent", "summary": "运行一次对话（SSE 流）", "tags": ["chat"],
                     "requestBody": {"content": {"application/json": {"example": {"message": "你好", "session_id": "s1"}}}}, "responses": {}}
        },
        "/api/chat/history/{session_id}": {
            "get": {"operationId": "chat_history", "summary": "会话历史", "tags": ["chat"],
                    "parameters": [{"name": "session_id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {}}
        },
        "/api/knowledge": {
            "get": {"operationId": "list_knowledge", "summary": "知识条目列表", "tags": ["knowledge"], "responses": {}},
            "post": {"operationId": "add_knowledge", "summary": "新增知识条目", "tags": ["knowledge"],
                     "requestBody": {"content": {"application/json": {"example": {"text": "条目内容", "metadata": {"title": "标题"}}}}}, "responses": {}},
            "delete": {"operationId": "clear_knowledge", "summary": "清空知识库", "tags": ["knowledge"], "responses": {}},
        },
        "/api/knowledge/search": {
            "post": {"operationId": "search_knowledge", "summary": "向量检索", "tags": ["knowledge"],
                     "requestBody": {"content": {"application/json": {"example": {"query": "部署 端口", "limit": 50}}}}, "responses": {}}
        },
    },
    "x-websockets": [
        {"path": "/api/chat/ws", "tag": "chat", "summary": "聊天主通道（token 流 / 审批 / ask）"},
    ],
}

# ── legacy 页兜底会触碰的杂项 ───────────────────────────────────────────────

PAGES = {"pages": []}
DASHBOARD_PLUGINS = {"plugins": []}

# ── ragbase 两级知识库（/api/v1/kb*，KnowledgePage 实际读取的数据源） ──────
# 形状契约见 src/app-pages/knowledge/model.ts：kbRows / fileRows / searchHits。
# create_time 用 epoch 秒（toMs 兼容）；score 为 FAISS L2 距离（越小越相关）。

KBS = [
    {"id": 1, "name": "ragbase-docs", "description": "ragbase 部署、运维与设计文档", "embed_model": "bge-m3", "file_count": 3, "create_time": ago(20 * DAY)},
    {"id": 2, "name": "product-faq", "description": "产品 FAQ 与客户支持问答沉淀", "embed_model": "bge-m3", "file_count": 2, "create_time": ago(9 * DAY)},
    {"id": 3, "name": "meeting-notes", "description": "每周例会纪要与决议", "embed_model": "bge-large-zh", "file_count": 1, "create_time": ago(2 * DAY)},
]

KB_FILES = {
    "ragbase-docs": [
        {"id": 101, "filename": "部署说明.md", "status": "success", "chunk_count": 12, "error_msg": None, "create_time": ago(20 * DAY)},
        {"id": 102, "filename": "pg-ops.md", "status": "success", "chunk_count": 8, "error_msg": None, "create_time": ago(15 * DAY)},
        {"id": 103, "filename": "向量模型迁移指南.md", "status": "processing", "chunk_count": 0, "error_msg": None, "create_time": ago(0.1 * DAY)},
    ],
    "product-faq": [
        {"id": 201, "filename": "faq-汇总.csv", "status": "success", "chunk_count": 21, "error_msg": None, "create_time": ago(9 * DAY)},
        {"id": 202, "filename": "退款政策.docx", "status": "failed", "chunk_count": 0, "error_msg": "docx 解析失败：加密文档", "create_time": ago(5 * DAY)},
    ],
    "meeting-notes": [
        {"id": 301, "filename": "2026-W50-周会纪要.md", "status": "success", "chunk_count": 4, "error_msg": None, "create_time": ago(2 * DAY)},
    ],
}

KB_SEARCH_RESULTS = {
    "ragbase-docs": [
        {"chunk_id": 1001, "file_id": 101, "filename": "部署说明.md", "content": "ragbase 服务默认监听 8900 端口，配置文件 config.yaml 位于项目根目录；修改配置后需重启进程生效。", "score": 0.42},
        {"chunk_id": 1017, "file_id": 102, "filename": "pg-ops.md", "content": "PostgreSQL 16 本机实例 127.0.0.1:5432，应用账号 admin（非超级用户），生产建议开启连接池。", "score": 0.58},
    ],
    "product-faq": [
        {"chunk_id": 2003, "file_id": 201, "filename": "faq-汇总.csv", "content": "Q：支持哪些支付方式？ A：对公转账、微信与支付宝；发票在支付后 7 个工作日内开出。", "score": 0.51},
    ],
    "meeting-notes": [
        {"chunk_id": 3001, "file_id": 301, "filename": "2026-W50-周会纪要.md", "content": "决议：知识库检索召回率目标 0.9；M12 迁移排期下周一评审。", "score": 0.66},
    ],
}

KB_COUNTER = {"next_id": 10, "next_file_id": 400}

