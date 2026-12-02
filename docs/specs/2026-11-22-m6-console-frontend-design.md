# ragbase M6（管理控制台前端）设计稿

- 日期：2026-11-22
- 状态：待开发者批准
- 关联：主设计 [2026-11-12-rag-agent-mcp-base-design.md](2026-11-12-rag-agent-mcp-base-design.md)（其 §8「前端形态阶段 6 再议」——本稿即再议结论）；M1–M5 已交付全部后端能力
- 执行模式：**C——助手实现全部前端代码，开发者逐文件 review**（开发者掌控全部 git 提交的既有规则不变）

## 1. 意图与定位

M1–M5 的全部能力（知识库、摄取、对话、Agent 三模式、MCP 工具生态）已经通过 HTTP + SSE 完整暴露，但只有 API 没有脸。M6 给 ragbase 一个**自带的 Web 控制台**：对话为主角、知识库与 MCP 管理为两翼。

定位纪律：ragbase 是「纯 API 底座」，前端只是**消费者**——本里程碑不新增任何后端业务逻辑，前端也不内嵌任何业务规则（mode 默认值语义、工具命名规则等一切以后端返回为准）。

## 2. 目标 / 非目标 / 反目标

**目标**

1. **对话页**：三模式切换（rag / agent / agent_with_kb）；SSE 流式渲染——delta 增量拼接成 Markdown、refs 引用来源卡（消息下方，文件名+标题+得分）、工具调用内联卡（tool_call 名字+参数 → tool_result 结果，折叠展开）、`mcp_warning` 黄色提示条、`error` 红条；会话管理（新建可选绑库、删除、切换、历史回读——messages API 渲染 `refs_json` / `tool_calls_json`）。
2. **知识库页**：库列表（新建 / 改描述 / 删除）；文件列表（上传带进度、状态徽标 pending/running/success/failed、失败原因、reingest 可调 chunk 参数、删除、整库 rebuild——rebuild 有确认弹窗，因其会全库重嵌并改写 embed_model 关联行为）。
3. **MCP 页**：连接列表 + enabled 开关（即 PUT）；新建表单按 transport 动态切换字段（stdio→command/args/env/cwd；sse、streamable_http→url/headers）；编辑时 `server_name`/`transport` 置灰禁改（后端 Update 层 forbid，前端同步禁用并提示「删除重建」）。
4. **交付形态**：`npm run build` 产物由 FastAPI 挂载静态目录，**单进程同源**交付（uvicorn 起来控制台就在 `/`）。

**非目标**

- 登录 / 权限（后端无鉴权，前端不做假门）
- 移动端适配（桌面优先，≥1024px）
- 主题系统、国际化（AntD 中文 locale 即可）
- 仪表盘 / 统计页
- 前端组件测试体系（仅 vitest 测 SSE 解析器纯函数）
- 消息编辑 / 重新生成（后端 API 不支持）

**反目标（就算可行也不做）**

- 前端复制后端业务规则或默认值
- 为视觉效果引入重型依赖（虚拟列表、动画库）

## 3. 约束

- **后端 API 面固定**：`/api/v1/{kb,conversations,chat,mcp}` + `/health`，本里程碑不改任何后端业务代码；后端仅新增「挂载前端构建产物」的装配代码（main.py + 极少量）
- **SSE 契约固定**（M3/M4/M5 已钉）：`refs / no_hit / delta / tool_call / tool_result / mcp_warning / error / done`，`done` 恒末帧；`data` 均为 JSON 字符串
- **POST SSE**：chat 是 POST 流，浏览器 `EventSource`（仅 GET）不可用——必须 `fetch` + `ReadableStream` 解析
- 开发环境：Node 18+（实测本机 24.19 / npm 11.17 ✓）；后端 uvicorn 127.0.0.1:8900 不变
- 仓库纪律：前端代码全部在 `web/` 目录，根 `pyproject.toml` 不动；`.gitignore` 追加 `web/node_modules/`、`web/dist/`

## 4. 技术选型（已议定）

> **方向变更（2026-11-23）**：实现先行「深色工程工作台」后，开发者拍板切换为备选 **B「白暖调纸感工作台」**——暖纸底 `#f7f3ec` + 白面板 + 深墨文字 + 青绿强调 `#14b8a6`（钮上深字保证对比度）；以下选型表不变，仅视觉层按本段执行。

| 维度 | 选定 | 备选与否决理由 |
|---|---|---|
| 框架 | **React 18 + Vite + TypeScript** | Vue 3（生态同等好，但 AI 聊天类库明显更少）；Svelte（生态薄）；htmx/无框架（聊天流 UI 写不动）。React 18 而非 19：AntD 5 官方支持线，稳 |
| UI 组件库 | **Ant Design 5**（中文 locale） | shadcn/ui（颜值高但管理台件要自己攒）；Arco |
| 聊天流式 | **手写 `useSSE` hook**（fetch + ReadableStream，`event:`/`data:` 行解析器为纯函数） | `@microsoft/fetch-event-source`（可用，但省的代码有限且自带重连语义与我们契约不合）；Vercel AI SDK `useChat`（data parts 协议要适配层，绑 React 生态过深） |
| 服务端状态 | **TanStack Query v5**（kb / files / conversations / mcp 的 CRUD 缓存与失效） | 裸 fetch + 手动刷新（列表页重复代码多） |
| 客户端状态 | **不引入 zustand**——当前会话 id 进 URL（`/?cid=123` 或 `/chat/:id`），流式态留在聊天组件内 | 全局 store（三个页面间无共享客户端态，YAGNI） |
| Markdown | **react-markdown**（引用角标 `[1]` 用 remark 插件或后处理高亮，代码块默认样式起步） | 暂不做代码高亮主题（非目标） |
| 测试 | **vitest，仅 SSE 解析器纯函数**（单测+多事件分帧粘包用例） | 组件 RTL 测试体系（非目标，保持精简） |
| 构建/开发 | **Vite**；开发 `vite dev` + proxy `/api`→8900（后端零改动、无 CORS）；生产 `npm run build` → FastAPI 静态挂载 | 独立前端服务/nginx（多一个部署件，没必要） |

包管理 npm（本机已有）。全部前端依赖锁定在 `web/package.json`。

## 5. 页面与交互

布局：AntD `Layout`——左侧 Sider 菜单（对话 / 知识库 / MCP），顶栏右侧健康状态点（轮询 `/health`，绿/红）+ 版本号。路由 react-router-dom，三条路由 + 根重定向到对话页。

**① 对话页 `/chat/:id?`**

```
┌──────────┬───────────────────────────────────┐
│ 会话列表   │ 模式选择 [rag|agent|agent_with_kb]  │
│ ＋新建    │───────────────────────────────────│
│ （弹窗可选 │ ▐ user：算一下 (2+3)*4 再查下时间    │
│  绑知识库）│ ▐ assistant：                      │
│ ● 会话A   │   ┌ 🔧 calculator {"expression":…} │
│ ○ 会话B   │   └ (2+3)*4 = 20    ← 工具卡可折叠  │
│          │   ⚠ mcp_warning: fs 连接失败已跳过    │
│          │   答案是 20，当前时间…（流式 Markdown）│
│          │   📎 引用来源：[1] guide.md｜标题｜0.42│
│          │───────────────────────────────────│
│          │ [输入框………………] [发送]              │
└──────────┴───────────────────────────────────┘
```

- 发送后：fetch-SSE 开流；`delta` 逐段追加进当前助手气泡；`refs` 到达即存（不是先发？——按后端契约 refs 在 delta 之前，随最终气泡一起渲染）；`done` 后刷新会话列表标题侧不做（会话标题后端不更新）
- 中途关流（组件卸载 / 切换会话）：AbortController 中断，保留已收内容（后端 finally 落库部分回答）
- `no_hit` 渲染为一条灰色轻提示「知识库未命中」；`error` 红条展示 detail
- 历史消息（GET messages）：assistant 气泡渲染 `refs_json` 引用卡与 `tool_calls_json` 工具卡（与流式路径同构）
- 空状态（无会话）：引导「新建会话」大按钮

**② 知识库页 `/kb` + `/kb/:name`**

- 库列表卡片/表格：name、description、embed_model、创建时间；操作：改描述（弹窗表单）、删除（Popconfirm，红色警示「将删除全部文件与向量」）、点进文件列表
- 文件页：上传区（拖拽+点击，multipart 进度条；415/413/502 的 detail 透传为错误消息）；表格列——filename、状态徽标（pending 灰 / running 蓝 / success 绿 / failed 红+失败原因 tooltip）、chunk_count、时间；行操作——reingest（弹窗可选 chunk_size/chunk_overlap）、删除；页头——整库 rebuild 按钮（确认弹窗警示全库重嵌）

**③ MCP 页 `/mcp`**

- 表格：server_name、transport 标签、连接摘要（stdio→command+args 首项；http 类→url）、enabled 开关、timeout、操作（编辑/删除）
- 新建/编辑抽屉：transport 单选（新建可选）→ 表单动态字段——stdio：command、args（tag 输入）、env（key-value 编辑器）、cwd；sse / streamable_http：url、headers（key-value）；校验规则镜像后端（stdio 必 command、http 类必 url、server_name 限 `[A-Za-z0-9_-]{1,50}`）；422 的 detail 逐字段透传

## 6. 关键实现决策

1. **目录**：`web/`（独立 package.json、tsconfig、vite config）；`web/src/api/`（fetch 封装 + 各资源模块）、`web/src/hooks/`（useSSE）、`web/src/pages/`（chat / kb / mcp）、`web/src/components/`（消息气泡、工具卡、引用卡等）、`web/src/sse.ts`（解析器纯函数）
2. **SSE 解析器为纯函数**：`(chunk: string, buffer) => {events, rest}`——粘包/半包正确性用 vitest 钉死；`useSSE` 只管 fetch/abort/生命周期
3. **事件 → 渲染的映射表**：一个 `reduceSSEEvent(state, event)` 纯函数决定每类事件如何改变 UI 状态（流式路径与历史回读共用同一渲染组件——消息模型统一为 `{role, content, refs?, toolCalls?, warning?}`）
4. **后端装配（唯一的后端改动）**：`app/main.py` 在所有 API 路由之后——若 `web/dist` 存在则 `app.mount("/", StaticFiles(html=True))`，并为非 `/api`、非静态资源路径返回 `index.html`（SPA 刷新 404 问题）；dist 不存在（纯后端部署）则完全不挂载，行为与现在一致
5. **错误分层**：网络/5xx → AntD message 全局提示；422 → 表单字段内联；SSE error 事件 → 流内红条；三条路径不混用
6. **开发工作流**：终端一 `uvicorn`（8900），终端二 `npm run dev`（5173，proxy `/api` 与 `/health`）——README M6 章节写清

## 7. 交付与验收

- 交付物：`web/` 全部源码 + `app/main.py` 挂载改动 + README M6 章节 + vitest 解析器测试
- 验收口径：
  1. `npm run build` 后单进程 uvicorn，浏览器 `/` 即控制台，三页全通
  2. 真实 LLM/嵌入配置下：`agent_with_kb` 提问 → SSE 可见工具卡与引用卡；关一个 MCP server（enabled）→ 黄条出现、对话不受影响
  3. `web/` 内 `npx vitest run` 绿；后端 `pytest` 全绿（挂载改动不破坏既有 143 用例）
- 里程碑完成后 ragbase M1–M6 全线收官

## 8. 留给实施计划的细节

- 任务切分顺序（倾向：脚手架与 SSE 内核 → 聊天页 → KB 页 → MCP 页 → 后端挂载与 README 收尾）
- 各表单字段级清单与 AntD 组件选型
- vitest 用例清单

## 9. 评审决议（builder check 2026-11-22，助手拍板，开发者可否决）

1. **历史工具卡只显示名字+参数**：后端 `tool_calls_json` 只存 `{name, arguments}` 不存结果——接受流式/历史的不对称（流中有 result、历史没有）；`mcp_warning` 同理只存在于当轮流内，不进历史。
2. **agent 模式 refs 回填**：`refs` SSE 事件只在 rag 模式存在；agent/agent_with_kb 的引用仅落库 `refs_json` → **`done` 后前端 GET messages 回填引用卡**（每轮一次额外 GET，不改 SSE 契约）。
3. **KB 新建表单的 embed_model**：必填自由文本 + placeholder 提示「当前生效模型见 config.yaml 的 embedding_model」——前端不复制默认值；不加后端端点（守住 §3「后端唯一改动=挂载」）。`/health` 暴露生效模型属后端范围扩展，留给后续里程碑。
4. **三 mode 恒可用**：不按会话是否绑库做门控（未绑定语义由后端自然呈现：rag 模式 no_hit 提示、agent_with_kb 工具返回「当前会话未绑定知识库」）；mode 不持久化，刷新回默认 `agent_with_kb`。
5. **同步摄取的进度反馈 = 轮询**：文件列表存在 pending/running 行时 TanStack Query `refetchInterval` 2s；上传字节进度由 XHR onProgress 提供；大库 rebuild 分钟级，以逐文件状态推进作反馈——不做异步任务队列（后端范围）。
6. **会话标签**：新建弹窗可选输入 title；列表标签 = `title || 会话 #id`。不做改名端点、不客户端截取首条消息当标题（列表接口不返回消息内容，避免 N+1 拉取）。
