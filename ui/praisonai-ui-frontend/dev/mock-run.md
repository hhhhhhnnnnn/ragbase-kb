# PraisonAIUI 全量 Mock 启动指南

> 目标：无真实后端完整跑通前端（所有页面可导航、有像样的 mock 数据、无控制台报错）。
> 技术要点与端点清单见 `mock-guide.md`；本文只讲"怎么跑"。

## 文件

| 文件 | 作用 |
|---|---|
| `dev/mock_server.py` | mock 后端（FastAPI+uvicorn，127.0.0.1:8010，HTTP+SSE+WS 单端口） |
| `dev/mock_data.py` | 各页面 fixtures（中文数据，ragbase 语境） |
| `dev/dashboard_stub.js` | legacy 视图占位运行时（由 mock 按 `/plugins/dashboard.js` 返回） |
| `dev/mock-manifest.json` | `?partial=1` 模式下 `/api/shell/manifest` 返回的完整清单 |
| `vite.config.ts` | 已加 `/welcome /health /profiles` 代理前缀 + watcher 忽略 `.*.tmpdir`（防 EBUSY 崩溃） |

## 启动（两个后台进程）

```powershell
# ① mock 后端（8010）
D:\GithubDevelop\ragbase\.venv\Scripts\python.exe D:\GithubDevelop\ragbase\ui\praisonai-ui-frontend\dev\mock_server.py

# ② vite dev（5199，代理指向 mock）
cd D:\GithubDevelop\ragbase\ui\praisonai-ui-frontend
$env:AIUI_DEV_BACKEND = "http://127.0.0.1:8010"
node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5199
```

## 体验入口

- 完整外壳（推荐）：`http://127.0.0.1:5199/dev/shell-dev.html?page=<页面id>`
  - React 完整渲染页：`chat` `chat-canvas` `overview` `sessions` `agents` `knowledge` `logs` `config` `cron` `connect`(需 `&partial=1`) `api-reference`(需 `&partial=1`) `hello-blocks`
  - `connect` / `api-reference` 用 `?partial=1&page=...`（mock-manifest.json 里有这两个页）
  - 其余页面为 legacy 视图占位卡（移植版没有上游 dashboard.js 运行时）
  - `chat-canvas` 想要画布布局：`?page=chat-canvas&layout=chat-canvas`
- 切换布局：⌘K/Ctrl+K 命令面板搜 "Switch layout"（Quiet Workbench / Chat / Chat and Canvas）

## 聊天演示剧本（直接在输入框发消息）

- 任意消息 → 脚本化中文 markdown 回复（token 流式）
- 消息含 **「审批」/「approval」** → 工具卡 + `run_paused` 审批门；在 Overview/Approvals 里 Approve 后**同一 run 续跑**
- 消息含 **「工具」/「搜索」/「检索」** → 推理步骤 + knowledge_search 工具卡 + 引用列表

> 注意：本仓的 KnowledgePage 是 ragbase 两级重写版（`GET /api/v1/kb` → 库列表，
> `GET /api/v1/kb/{name}/files` → 文档，`POST …/search` → 检索），mock-guide.md §4
> 里旧的扁平 `/api/knowledge*` 端点该页已不再使用（mock 中两套都保留了）。

## 已验证

- 12 个页面截图：`D:\GithubDevelop\ragbase\shots-mock\`（overview/chat/chat-canvas/sessions/agents/knowledge/logs/config/cron/connect/api-reference/hello-blocks + sheet.png）
- WS 协议探测：subscribe/chat/pong、run 帧序、审批暂停→REST 放行→续跑 全部符合 `chat-engine/transports.ts` 契约
- 每页截图均无控制台错误、无横向溢出、无加载失败资源

## 排障

- mock 全量请求日志：`dev/mock-requests.log`（逐请求落盘）
- vite 侧全量请求日志：启动 vite 前设 `$env:AIUI_REQ_LOG="<日志路径>"`
- 未实现的端点一律回 `200 {}` / `{"ok":true}`，前端当作空数据处理
- ⚠️ Windows 下不要在 vite 运行时用会"临时文件+改名"方式写盘的工具改前端树内文件（vite.config 已忽略 `.*.tmpdir`，正常写工具已安全；外部编辑器若仍触发 EBUSY，重启 vite 即可）
