# Run 台账（run ledger）设计 — 2026-12-16

## 背景与目标

ragbase 后端缺一层「run 台账」：每次 agent 执行（用户一条消息触发的完整执行）没有结构化登记，导致前端三个已建好的布局特性（任务看板 mission-board、运行检查器 run-inspector、命令栏最近运行）无数据可用，WS 断线/刷新丢运行，token 用量无记录。

目标：一次打好「run 表 + 事件 seq 缓冲」地基，点亮前端 `/api/runs*` REST、WS `run_attach/run_snapshot/run_status` 三件套、`step_start/step_end` 步骤树。**前端零改动**（协议与 UI 均已存在，见证据）。

## 契约来源（逐字段钉死，实施以这些为准）

- 状态词表：`RunStatus = 'running' | 'waiting' | 'completed' | 'failed' | 'cancelled'`
  （ui/praisonai-ui-frontend/src/sdk/layoutTypes.ts:191）——DB、REST、WS 全链路只用这五个值；审批暂停 = `waiting`，错误 = `failed`。
- `RunSummary`（layoutTypes.ts:193）：`{id, sessionId?, agent?, startedAt(ms), endedAt?, status, stepCount?, tokens?, cost?, approximate?}`
- `RunDetail extends RunSummary`（:220）：`{steps: RunStep[], model?, tokensIn?, tokensOut?}`；run-inspector 的 `normalizeRunDetail`（layout-features/run-inspector/api.ts:26）只认 `id` + `startedAt` 必填。
- `RunQuery`（:227）：`{after?: run_id 游标, agent?, limit?}`
- `RunKpis`（:234）：`{window: 'today'|'24h'|'7d', runs, runsDelta?, successRate?(0..1，cancelled 排除), cost?, budget?, p50Ms?, p95Ms?}`
- `AgentStatus`（:247）：`{name, state: 'running'|'waiting'|'idle', elapsedMs?, lastRunAt?, model?, tokensToday?, costToday?}`
- WS：`run_attach`→`{type:'run_snapshot', session_id, runs:[{run_id, session_id, seq, events}]}`、`run_status`→`{type:'run_status', run_id, active: bool}`（transports.ts:617/622 消费）。
- 步骤树 wire：`step_start {step_id, name, label?, start}` / `step_end {step_id, end, status}`（protocol.test.ts:365-372、protocol.ts:499-502 已实现）。
- manifest 需含插件记录 `{"name": "builtin.run-ledger", "status": "ok"}`（run-inspector `hasRunLedger`，api.ts:14-19），否则 run-inspector 不查询台账。
- 前端轮询每 5s，404 → status `off` 静默停（runsFeed.ts:114）。

## 设计裁定

**D1 数据模型**：`run` 表（user_id 无 FK 照项目统一模式，0=系统托管）：
`id String(32) PK`（uuid4().hex，与 wire run_id 同源）、`conversation_id int idx`、`session_id String(64) null`（前端会话标识，v1 直连为 null）、`user_id int idx`、`agent_name String(100) null`（None 归一「通用智能体」）、`mode String(20)`、`status String(20) default 'running'`、`error Text null`、`tokens_in/tokens_out/llm_calls/tool_calls int default 0`、`model String(100) null`（=settings.llm_model）、`events_json Text null`（终态时落库的非 token 事件，截 64KB，供 RunDetail 时间线）、`create_time / end_time`。

**D2 状态机**：创建即 `running`（ensure_run 幂等，同 id 重复调用不重建不改）；命中审批 interrupt → `waiting`；resume 复用**同一 run 行**回到 `running`（waiting 非终态可直接迁移）；终态一次性写入（completed/failed/cancelled + end_time + usage），终态后再 bump 一律 no-op。

**D3 用量采集**：chat `_gen` 内 `on_chat_model_end` 读 `chunk/消息 usage_metadata`（input_tokens/output_tokens）累计 `llm_calls`；`on_tool_start` 累计 `tool_calls`；终态前 bump 落库。模型不回 usage_metadata → 计数 0，不报错。

**D4 RunRegistry（进程内存，app/services/run_registry.py）**：`register(run_id, session_id)` / `append(run_id, ev) -> seq`（seq 每 run 单调递增；连续 `token` 帧合并为一条等价事件防缓冲膨胀）/ `snapshot_for_session(sid)` / `snapshot_for_run(run_id)` / `is_alive(run_id)`（注册即活，pop 后 False，未知 id False）/ `pop(run_id)`。缓冲 deque maxlen=400。作用：WS 重连回放 + agents 实时状态；跨进程/重启不做（重启后前端凭 `run_status: active:false` 当场收尾）。

**D5 v1 帧扩展（opt-in）**：`ChatIn.with_steps: bool = False`；gateway/WS 通道恒传 True，v1 直连默认 False → **默认帧序列与现状逐帧一致（契约零破坏）**。启用时图节点经 `on_chain_start/end` 映射 step 帧：`retrieve→(检索知识库, tool)`、`agent→(生成回答, reasoning)`、`approve→(等待审批, approval)`、`finish→(收尾, reasoning)`、`tools→不发`（工具已有 tool_call 帧）；`step_id = astream 事件的 run_id`（天然唯一），`parent_id = parent_ids[-1]`。**不发 step_update**（文本已由 delta 流式，避免双渲染）。resume 轮不重发步骤树（时间线由 tool_call 帧补充）。

**D6 wire 接线**：gateway `translate_events` 增 `step_start/step_end` 翻译（直通字段）；新增 `ledger_wrap(events, *, run_id, session_id, conversation_id)` async 生成器——逐帧分配 seq → registry.append → yield；wire 终态驱动状态迁移（run_completed→completed、run_error→failed、run_paused→waiting、CancelledError→cancelled）+ 终态把 registry 非 token 事件落 `events_json` + registry.pop。三通道（SSE /run、WS chat、审批 resume fanout）都经它。

**D7 chat() 签名**：`chat(body, user, session, embedder, store_factory, llm, run_id=None, session_id=None, agent_name=None)`；run_id 为 None（v1 直连）时内部 uuid4 兜底并 ensure_run——**所有通道的 run 都进台账**。`chat_resume` 同参；v1 直连 resume 时查该会话最新 `waiting` 行复用其 id（无则新建）。usage bump 与状态 bump 分列（不同字段，各自 to_thread 短会话，照 ingest_tasks.session_factory 模式）。

**D8 REST `/api/runs*`**（app/api/runs.py，全局守卫内）：`GET /api/runs?after&agent&limit(默认20≤100)` → `{runs:[RunSummary]}`（tokens=in+out）；`GET /api/runs/{id}` → RunDetail（steps 由事件配对：活 run 取 registry，终态取 events_json；纯函数 `build_steps(events)` 放 run_ledger.py）；`GET /api/runs/kpis?window=`（successRate=completed/(completed+failed)，p50/p95 对 completed+failed 的时长毫秒分位，today=服务器本地零点，cost/budget 不给——无定价数据）；`GET /api/runs/agents`（registry 活 run 分组 state + DB 今日聚合补 idle）。scope：非 admin 只见 `user_id=principal.id`，跨用户 detail 404 不暴露存在性。

**D9 manifest**：`MANIFEST["plugins"] = [{"name": "builtin.run-ledger", "status": "ok"}]`。

**D10 WS handlers**（ws.py 两分支）：`run_attach` → `_owned_session` 校验（不归属/无活运行 → 空 runs，不是错误）；`run_status` → `active: registry.is_alive(run_id)`（未知 run_id 也回 false，前端据此当场收尾）。

**D11 并行协调**：chat.py/gateway.py/ws.py/models.py/manifests.py/ui_routes.py 为与另一进程共享的热点文件——实施每个 Task 前重读最新版本再改；migration 的 down_revision 以实施时 `alembic heads` 实测为准。

## 非目标（本批次不做）

`always` 记忆授权、ask-user 澄清、agentic RAG、按用户配额/限流（消费 run 表，下一批）、cost 定价、run 跨进程持久恢复、前端任何改动。
