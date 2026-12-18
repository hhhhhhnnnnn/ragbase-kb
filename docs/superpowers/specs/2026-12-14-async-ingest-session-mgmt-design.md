# 设计：P1 异步摄取 + 会话管理接线（知识库/对话体验补全）

日期：2026-12-14　|　状态：待用户批准　|　前置：前端知识库两级页+用户管理（f99a5b4 已提交）；嵌入切换与维度防护（1b9d687 已提交，本批基线）

## 1. 意图与背景

P1 方向（用户已确认）：**异步摄取 + 会话管理接线**；检索试验台裁掉（库内搜索已覆盖同一需求）。

侦察修正了范围——早期 P1 批次已落地大量会话管理件：

- 后端 `PATCH /sessions/{sid}` 已支持 `title` 改名与 `kb` 绑库/解绑（scope 归属校验）；`DELETE /sessions/{sid}` 已存在（级联清理）
- `/api/knowledge` 列表端点（绑库下拉数据源）已存在
- 前端 `chat-engine/api.ts` 的 `renameSession`/`deleteSession` 与 `sessionsStore` 动作已接线

**真实缺口**：

1. **摄取同步阻塞**：`upload_file` 同步等待嵌入完成，大文件/慢嵌入挂起请求（前端 120s 超时风险）。
2. **workbench 侧栏无会话行操作**：重命名/删除能力在 SessionRail（chat-canvas 用），当前唯一布局的 SessionList（kit）没有入口；绑库 UI 前端未消费。
3. `/api/sessions` 行缺当前绑定知识库字段（绑库 UI 的数据源）。

## 2. 目标 / 非目标 / 反目标

**目标**

1. 上传立即返回（`status=pending`），后台线程池摄取，状态机 `pending → processing → success/failed`；前端文档列表在存在非终态文件时自动轮询（2s），全部终态后停止。
2. workbench 侧栏会话行：重命名（内联编辑）、删除（确认 + 级联）、绑定知识库（下拉：库列表 + 解绑），chat 顶栏显示当前绑定 Pill。
3. `/api/sessions` 行补 `kb_name`/`kb_id` 字段。
4. 重启自愈：重启后残留 `pending/processing` 文件在列表读取时自动重派摄取。

**非目标**

- 不做摄取并发调优（串行队列即可，嵌入 API 按批计费无并发收益）
- 不做检索试验台（裁掉，已裁定）
- 不做摄取进度百分比（chunk 级进度）；状态四态足够
- 不启用 sessions/config 等其他上游页面

**反目标**

- 不破坏 SSE 通道与同步摄取的既有测试契约（`translate_events` 不动）
- 单文件 reingest 语义不变（同步执行，409 维度引导不变）
- 不支持多 worker/多实例部署的摄取互斥（单进程假设，见 §4.1 裁定 3）

**约束**

- `run_server.py` 单进程 uvicorn：摄取锁与任务注册表为进程内实现。

## 3. Approaches（已裁定）

**摄取异步化**：

- **A 后台任务 + 串行锁（选定）**：`upload_file` 改 async——落库 `pending` → `asyncio.create_task`（内部 `asyncio.to_thread` 跑同步 `ingest_file`）→ 立即返回。模块级 `asyncio.Lock` 串行化摄取（防嵌入 API 并发与 FAISS 写竞争）。任务注册表 `dict[file_id, Task]` 支撑懒恢复与防重复派发。
- B 独立 worker 进程/队列服务（否决）：部署复杂度不成比例。
- C 保持同步（否决）：即现状痛点。

**懒恢复**：`GET files` 时发现 `pending/processing` 且不在注册表的文件 → 自动重派（重启自愈，零运维）。

**会话行操作**：kit `SessionList` 行加 hover 操作（重命名内联编辑 / 删除确认 / 绑库 Modal），经新增回调 props 由 workbench Frame 接 `chat-engine` 的既有 store 动作；绑库下拉数据源用 `/api/knowledge`（已有）。`/api/sessions` 行补 `kb_name`/`kb_id`（从 conversation.kb_id 关联）。

**技术栈**：FastAPI asyncio + 线程池；前端沿用 `useJson` 轮询与既有 Modal/确认模式；测试 pytest + node --test。

## 4. 已裁定的实现细节

### 4.1 后端异步摄取

- `upload_file` 改 `async def`：`create_file_record`（status=pending）→ 注册任务 → 返回 `FileOut`。任务体：置 `processing` → `await asyncio.to_thread(ing.ingest_file, ...)` → `success`；异常 → `failed + error_msg`（截 200）。
- 摄取串行：模块级 `asyncio.Lock`；任务注册表 `dict[int, asyncio.Task]`（file_id → task），完成时移除。
- **懒恢复**：`list_files` 同步函数无法派发异步任务——恢复挂在 `upload_file` 与独立的 `POST /api/v1/kb/{name}/files/recover`？裁定：**不新增端点**——`list_files` 保持纯读；懒恢复改为**前端轮询发现非终态超过 60s 仍 pending/processing → 提示用户点行内"重新索引"**（复用既有 reingest，语义等价）。理由：自动重派在同步路由里需要 asyncio 魔法，收益不抵复杂度；reingest 按钮已是修复路径。
  （修订：目标 4 的"自动重派"改为"提示手动重嵌"。）
- 嵌入失败语义不变：`failed + error_msg`，reingest 重试。
- 测试（TDD）：
  1. 上传立即返回 `pending`（不等嵌入完成）——用慢速 embedder（sleep）断言响应先于摄取完成；
  2. 轮询至 `success` 且 chunk_count ≥ 1；
  3. Boom embedder → `failed` + error_msg；
  4. 串行性：两个文件并发上传，摄取顺序执行（记录执行序）。

**builder 四问裁定（2026-12-14）**：

1. **上传撞维度不一致**：异步化后上传请求不再触碰向量索引（摄取在后台），上传恒为 `200 + pending`；维度不一致在后台摄取时落 `failed + error_msg`（"…请对该知识库执行重建索引"），行内可见。`409` 仅保留给同步端点（单文件 reingest / 搜索），语义不变。
2. **摄取进行中的并发操作**：凡目标文件在任务注册表中（或删除/重建/删库的目标库任一文件在注册表中）→ 一律 `409 "正在索引，请稍后再试"`；不做取消、不做排队。实现 = 注册表查询，语义清晰且杜绝 FAISS/DB 竞争。
3. **单进程假设**：写进约束——`run_server.py` 为单进程 uvicorn，本设计的内存锁/任务表仅进程内有效；多 worker 部署超出当前范围（届时需 DB 级互斥或外部队列，另立设计）。
4. **基线**：嵌入切换与维度防护修复已作为 `1b9d687` 提交；本批计划与实现从该基线开始。

### 4.2 前端上传轮询

- KnowledgePage：`useJson(files)` 常规不轮询；当 `fileRows` 存在 `status ∈ {pending, processing}` 时启用 2s 轮询（`useJson` 支持 everyMs 参数——按行状态动态切换 everyMs），全部终态即停。
- 上传 Modal 的 jobs 完成即"已提交"，行内状态由列表轮询驱动（Modal 文案"已提交，索引中"）。

### 4.3 会话行操作（workbench 侧栏）

- kit `SessionList` 行 hover 显示操作（DropdownMenu 或双 icon）：**重命名**（行内 Input 替换标题，Enter 提交/Esc 取消）、**删除**（确认文案"删除会话「{title}」及其全部消息，不可恢复。"）、**绑定知识库**（Modal：`GET /api/knowledge` 列表 + "不绑定"选项 + 当前绑定高亮 → `PATCH /sessions/{sid} {kb: name|null}`）。
- 回调 props：`onRename(id, title)` / `onDelete(id)` / `onBindKb(id)`；workbench Frame 接线到 `chat-engine` sessionsStore（rename/delete 已有）与新增的绑库调用；chat 顶栏（FrameTitle 旁）显示当前绑定 Pill（会话绑定了库时）。
- 绑库状态数据源：`/api/sessions` 行新增 `kb_name`（conversation.kb_id → KB.name 关联）与 `kb_id`。
- 未绑定库的会话行不显示 Pill；admin 与普通用户行为一致（各自只能绑自己的库，scope 已校验）。
- 测试（TDD）：
  1. `/api/sessions` 行含 `kb_name`/`kb_id`（绑定/未绑定/解绑三态）；
  2. `PATCH {kb: null}` 解绑；
  3. 前端 SessionList：行操作渲染 + 重命名内联提交回调 + 删除回调 + 绑库 Modal 打开（SSR/交互断言照既有模式）。

### 4.4 测试与验收

**后端（pytest TDD）**：异步摄取四测（§4.1）；sessions 行 kb 字段三态；既有全量回归绿。

**前端（node --test）**：SessionList 行操作/重命名/绑库 Modal 断言；KnowledgePage 轮询启用条件断言（model 纯函数 `shouldPoll(rows)`）；全量回归基线对比。

**E2E（8900 真后端）**：上传大文本（多 chunk）→ 立即返回 pending → 轮询至已索引 → 检索命中；会话重命名 → 侧栏即时更新；绑库 → chat 用知识库问答模式提问命中该库 → 解绑后 rag 模式被拒；删除会话 → 侧栏消失且消息级联删除。

## 5. 留给 builder 的裁量

- SessionList 行操作的具体形态（DropdownMenu vs hover icon 组）——以 kit 现有风格最省为准。
- 轮询实现：`useJson` everyMs 动态化或组件级 `setInterval`——选与 shared.tsx 现状最贴合者。
- 绑定 Pill 的具体样式位置（FrameTitle 旁 vs 会话行内）。
- workbench Frame 到 sessionsStore 的接线细节（props 或 feed 扩展）。
