# PraisonAIUI 前端提取说明

- **来源**：https://github.com/MervinPraison/PraisonAIUI （main 分支，提取日期 2026-12-09）
- **协议**：MIT，可自由修改、商用、再分发（须保留原许可声明，见 `LICENSE` 上游仓库）
- **提取方式**：git 稀疏检出（blob:none + depth 1），只取前端相关目录

## 目录结构

| 目录 | 内容 | 用途 |
|---|---|---|
| `praisonai-ui-frontend/` | 完整 React 19 + TypeScript + Vite 7 前端源码（905 文件） | 二次开发、改 UI、自己构建 |
| `praisonai-ui-prebuilt/` | 官方提交在仓库里的**预构建静态产物**（577 文件，含 index.html + 全部 hash chunk + 字体 + 主题清单） | 不想装 Node，直接静态伺服试用 |

> 注意：`praisonai-ui-prebuilt` 里的 `index.html` 是给 aiui 的 Python 服务器动态注入后生成的模板（`#aiui-boot` + 令牌注入），**直接双击打开或纯静态伺服会是白屏/报错**——前端启动时要请求 `/api/shell/manifest` 等接口。它是"产物参考/伺服试用"，要真正用起来必须按下面的开发模式接后端。

## 怎么跑起来（官方支持的前后分离开发模式）

`vite.config.ts` 内置了 API 代理，通过环境变量 `AIUI_DEV_BACKEND` 指向任意后端：

```bash
cd praisonai-ui-frontend
npm ci                 # 首次安装依赖（注意 .nvmrc 建议 Node 22，本机 v24 一般可用）
# Windows PowerShell：
$env:AIUI_DEV_BACKEND = "http://127.0.0.1:8000"   # ← 换成你自己后端的地址
npm run dev            # 启动 Vite 开发服务器（默认 http://localhost:5173）
```

会被代理到后端的路径（见 `vite.config.ts` 第 11-22 行）：

```
/api        （含 WebSocket /api/chat/ws，已配置 ws:true）
/run  /cancel  /starters  /sessions  /plugins
/dashboard-plugins  /_aiui  /_plugins  /custom.js
```

**这就是官方意义上的"前后分离"**：前端跑在 Vite（5173），后端随便什么技术栈，只要实现下面的接口契约即可。

## 你的后端至少要实现的接口（聊天最小集）

| 方法与路径 | 作用 | 说明 |
|---|---|---|
| `GET /api/shell/manifest` | 外壳启动清单 | 页面列表、导航、布局、插件清单。**没有它整个界面起不来**。最省事的做法：本地跑一次 `pip install aiui && aiui run`，浏览器抓这个接口的 JSON 照着实现 |
| `GET /api/pages` | 页面注册表 | 与 manifest 配合 |
| `POST /run`（SSE） | 发消息 + 流式回复 | 请求体 `{message, session_id, agent, attachment_ids}`；响应为 SSE，每个 `data:` 行一个 JSON 事件：`run_started` → `token`（流式文本）→ `run_completed`（最小三件套）；可选 `reasoning_started/thinking/reasoning_completed`、`tool_call_started/completed`、`run_paused`（审批/提问）、`run_error`、`end` |
| `POST /cancel` | 停止生成 | 请求体 `{session_id}` |
| `GET /api/sessions` | 会话列表 | 可回退 `GET /sessions` |
| `PATCH /sessions/{id}`、`DELETE /sessions/{id}` | 重命名/删除会话 | |
| `GET /api/chat/history` | 历史消息 | 消息结构见 `src/chat-engine/protocol.ts` 的 `fromHistory()` |
| `GET /agents`、`GET /api/agents/definitions` | 智能体列表 | 两者会合并去重 |
| `GET /starters` | 开场推荐问题 | |
| `GET /api/status` | 健康状态 | 外壳会轮询 |

完整 wire 事件的字段定义：`src/chat-engine/protocol.ts`（纯函数 reducer，无框架依赖）；
WS 帧格式（`chat` / `chat_abort` / `ask_response` / `subscribe` / `ping`）与握手细节：`src/chat-engine/transports.ts` 头部注释；
协议的可执行规范：`src/chat-engine/protocol.test.ts`、`transports.test.ts`。

## 生产构建

```bash
npm run build     # tsc -b && vite build（产物在 dist/，另有 a2ui island 单独打包）
```

生产部署建议：把 `dist/` 交由你的后端框架静态伺服（或 Nginx），**前端与 API 同域**——前端全部请求都是相对路径 + `same-origin` 凭据，WS 地址取当前 `location.host`，没有可配置的 API base URL。跨域部署需用反向代理（Nginx `location`）把两者拼到同一个域下。

## 目录速览（源码）

```
src/
├── main.tsx              # 启动入口（读 #aiui-boot 数据）
├── shell/                # 应用外壳：路由、侧边栏、命令面板（核心，不含任何页面）
├── sdk/                  # @aiui/sdk 插件运行时（注册页/组件/工具渲染器的契约）
├── builtin/              # 官方内置"插件"：聊天页、审批、布局等（与第三方插件同机制）
├── chat-engine/          # ★ 聊天核心：protocol.ts（wire 事件→UI）、transports.ts（WS/SSE）、store.ts
├── app-layouts/          # 6 种可选外壳框架（chat-canvas/command/guided/mission/workbench/chat）
├── blocks/               # 服务端数据驱动页面的组件引擎
├── markdown/             # Streamdown 渲染器 + Shiki/Mermaid/KaTeX 懒加载插件
├── components/ui/        # shadcn/radix 基础组件
└── dev/*.html            # 各区域的独立开发预览页（chat-dev / shell-dev / md-dev ...）
```

## 已知注意事项

1. **依赖里有一个 GitHub 直链包**：`aidiagram-js`（package.json 指向 GitHub release tgz），`npm ci` 需要能访问 github.com。本机 git 遇到了代理 TLS 拦截（schannel 报错），npm 若同样报证书错误，可临时 `npm config set strict-ssl false`（用完记得改回）或给 npm 配置代理证书。
2. 上游迭代极快（0.3.x，几乎每日发版），API 契约虽受"向后兼容"规则保护（ARCHITECTURE.md R7），同步上游时仍建议 diff `protocol.ts` / `transports.ts`。
3. 本目录是 main 分支快照，未包含 `.git`，无法直接 git pull 跟进上游；需要跟进时重新克隆即可。
4. **本机沙箱限制（已在验证中踩过）**：npm 缓存目录默认在 `C:\Users\ly\AppData\Local\npm-cache`，受限环境写不进去，用 `npm_config_cache` 指到工作区；esbuild 需要起子进程做 IPC，受限沙箱报 `spawn EPERM`，启动 vite 需放行。
5. **dev 模式入口**：必须从 `/dev/shell-dev.html` 进入（它带 `<html data-aiui-shell="react">` 和内联启动清单）；直接刷新 `/chat` 等深链接会回落到根 index.html 加载 legacy 文档壳——生产环境由后端为每个路由注入正确 HTML，无此问题。

## ✅ 已实测验证（2026-12-09，配 `praisonai-ui-mock/mock_server.py`）

用纯 Python 标准库写的 mock 后端（8901 端口）+ 本目录 `npm run dev`（5173 端口）完成端到端验证：

| 契约 | 验证结果 |
|---|---|
| `GET /api/shell/manifest` | ✅ 外壳启动，39 页面侧边栏、命令面板、主题切换全部渲染 |
| WS 回退逻辑 | ✅ 无 WS 后端时界面显示 "Using HTTP"，自动走 SSE |
| `POST /run`（SSE） | ✅ `run_started → reasoning → tool_call → token 流 → run_completed` 全链路渲染（推理步骤、工具卡片、流式 Markdown） |
| `GET /agents` | ✅ mock 的 Helper/Coder 出现在智能体选择器 |
| `GET /starters` | ✅ 开场推荐卡片 |
| `GET /api/sessions` | ✅ 会话列表跨刷新恢复 |
| `GET /api/chat/history/{sid}` | ✅ 点开会话完整恢复用户/助手消息 |

证据截图见 `../praisonai-ui-mock/验证-*.png`。快速复现：

```powershell
# 终端 1：mock 后端（纯标准库，零依赖）
python ..\praisonai-ui-mock\mock_server.py
# 终端 2：前端
$env:AIUI_DEV_BACKEND = "http://127.0.0.1:8901"
npm run dev
# 浏览器打开 http://localhost:5173/dev/shell-dev.html?page=chat
```
