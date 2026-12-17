# Run 台账（run ledger）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建 run 台账地基（run 表 + 事件 seq 缓冲），点亮前端任务看板/运行检查器/命令栏的 `/api/runs*` REST、WS `run_attach/run_snapshot/run_status` 重连三件套与 `step_start/step_end` 步骤树，并记录每次执行的 token 用量。

**Architecture:** `run` 表（SQLAlchemy + alembic）登记每次执行的元数据与用量；进程内 `RunRegistry` 缓冲每 run 的事件流（seq 单调、token 合并）供 WS 重连回放与实时状态；chat `_gen` 采集 usage 并按 opt-in 发 step 帧；gateway/WS 的 `ledger_wrap` 统一做 seq 分配与状态迁移；REST `/api/runs*` 与 WS handlers 按 layoutTypes.ts 逐字段输出。前端零改动。

**Tech Stack:** FastAPI + SQLAlchemy 2.0 + LangGraph astream_events v2 + alembic；测试 pytest（FakeChat/FakeEmbedder 合同件照 tests/ 既有模式）。

**Spec:** docs/superpowers/specs/2026-12-16-run-ledger-design.md（本计划从 spec 论证，两者同读；字段契约以 spec「契约来源」为准）

## Global Constraints

- 各 Task **不单独跑全量测试套件**，只跑本 Task 定向测试；批次末 Task 7 统一验证
- 后端测试命令：`.\.venv\Scripts\python.exe -m pytest --timeout=60 --timeout-method=thread -q <file>`
- **commit 由用户执行**（P1/P2/P3 既定）：每个 Task 末尾步骤是「账本记账」，不是 git commit；批次末提示用户 commit
- 账本：`.superpowers/sdd/2026-12-16-run-ledger/progress.md`，每 Task 完成后记一行
- **前端零改动**：所有 wire/REST 形状以 spec「契约来源」逐字段对齐（`RunStatus` 五值枚举 `running|waiting|completed|failed|cancelled`，时间戳 epoch 毫秒）
- **v1 SSE 契约零破坏**：默认（`with_steps=False`）帧序列与现状逐帧一致；`done` 恒末帧、`error` 后截断等纪律不动
- **并行进程协调**：`app/api/chat.py`、`app/aiui/gateway.py`、`app/aiui/ws.py`、`app/aiui/ui_routes.py`、`app/db/models.py`、`app/aiui/manifests.py` 为共享热点文件——每个 Task 动手前**重读最新版本**再改；migration `down_revision` 以实施时 `alembic heads` 实测为准
- 时间戳 DB 存 naive UTC（照 `ui_routes._ms` 惯例），REST 出口转 epoch ms
- `Run.user_id` **无 FK**、`default=0`（照 KB/Skill 统一模式）；agent_name 为 None 时落库归一「通用智能体」
- 后台 DB 写一律 `asyncio.to_thread` + 短会话，session_factory 为模块级函数（测试 monkeypatch 点，照 `app/api/ingest_tasks.py` 模式）

## Review Focus

1. **未知/已死 run_id 的 `run_status`**：必须立即回 `active:false`（前端 store 由此当场收尾 turn，不得等 60s 超时）。测试见 Task 5（`test_run_status_unknown_run_is_inactive`）。
2. **`run_attach` 空集语义**：无活运行 / 未归属会话 → 空 `runs` 数组（不是错误帧；transports 对「无应答」按无运行处理）。测试见 Task 5（`test_run_attach_empty_and_forbidden`）。
3. **取消的落库语义**：`chat_abort`/断连 → run 行落 `cancelled`（非 failed），已产生的 usage 仍落。测试见 Task 4（`test_cancel_marks_run_cancelled`）。
4. **resume 复用同一 run 行**：审批暂停 → `waiting`，resume 续跑同 run_id → `completed`，绝不出现第二行。测试见 Task 4（`test_resume_reuses_same_run_row`）。
5. **跨用户越权**：B 用户 `GET /api/runs/{A 的 run}` → 404；列表只见自己的 run。测试见 Task 6（`test_run_detail_scoped_404`）。

---

### Task 1: Run 模型 + migration + run_ledger 服务

**Files:**
- Modify: `app/db/models.py`（追加 `Run` 类）
- Create: `migrations/versions/<rev>_run_ledger.py`（`<rev>` 自取，`down_revision` = 实施时 `alembic heads` 实测值）
- Create: `app/services/run_ledger.py`
- Test: `tests/api/test_run_ledger.py`

**Interfaces:**
- Consumes: `app.db.base.Base/get_engine`；`app.core.config.get_settings`
- Produces（后续 Task 依赖，签名逐字）:
  - `app.db.models.Run`（列见 spec D1）
  - `run_ledger.ensure_run(run_id: str, conversation_id: int, session_id: str | None, user_id: int, agent_name: str | None, mode: str) -> None`——幂等：同 id 已存在时不重建、不覆盖任何列
  - `run_ledger.abump_run(run_id: str, *, status: str | None = None, error: str | None = _UNSET, tokens_in: int = 0, tokens_out: int = 0, llm_calls: int = 0, tool_calls: int = 0, end: bool = False) -> None`（async；`to_thread` 短会话；**终态行 no-op**；`error=_UNSET` 哨兵 = 不改 error 列；`end=True` 写 `end_time`）
  - `run_ledger.build_steps(events: list[dict]) -> list[dict]`——事件配对纯函数：`step_start{step_id,label,kind,start}`+`step_end{step_id,end,status}` → `{id,kind,label,startedAt,endedAt,status}`；`tool_call_started{name,tool_call_id}`+`tool_call_completed` → `{id,kind:'tool',toolName,...}`；未闭合 → `status:'running'`；approval 帧 → `{kind:'approval'}`
  - `run_ledger.session_factory() -> Session`

- [ ] **Step 1: 写失败测试** `tests/api/test_run_ledger.py`：`test_run_roundtrip`（建行读回各列默认值）；`test_ensure_run_idempotent`（同 id 二次调用不重建不改列）；`test_abump_terminal_is_noop`（completed 后 bump status/tokens 均不生效）；`test_abump_accumulates_and_ends`（两次 tokens_in 增量累加 + end 写 end_time）；`test_build_steps_pairs_and_unclosed`（闭合 step/tool 配对、未闭合 running、approval 帧）
- [ ] **Step 2: 跑测确认失败** `pytest tests/api/test_run_ledger.py -q` → FAIL（模块/表不存在）
- [ ] **Step 3: 实现** `Run` 模型（索引：`user_id+create_time`、`conversation_id`）+ migration + `run_ledger.py`（`_UNSET = object()` 哨兵；`abump_run` 的 UPDATE 仅在 `status` 非终态或 `status is None` 时改状态列；`build_steps` 按 spec D8 配对规则）
- [ ] **Step 4: 跑测确认通过** 同 Step 2 → PASS
- [ ] **Step 5: 账本记账**

### Task 2: RunRegistry（内存事件缓冲）

**Files:**
- Create: `app/services/run_registry.py`
- Test: `tests/api/test_run_registry.py`

**Interfaces:**
- Consumes: 无（纯内存）
- Produces:
  - `class RunRegistry`：`register(run_id: str, session_id: str) -> None`；`append(run_id: str, ev: dict) -> int`（返回分配的 seq，每 run 从 1 单调递增；`ev["type"]=="token"` 且上一条缓冲也是 token → 文本拼进上一条、seq 沿用，不新增）；`snapshot_for_session(session_id: str) -> list[dict]`（每项 `{run_id, session_id, seq, events:[每条带 seq]}`）；`snapshot_for_run(run_id: str) -> list[dict]`（带 seq 的事件列表）；`is_alive(run_id: str) -> bool`（已注册且未 pop）；`pop(run_id: str) -> None`；`set_task(run_id: str, task: asyncio.Task) -> None`（取消用，可选）
  - 模块级单例 `run_registry = RunRegistry()`；缓冲 `deque(maxlen=400)`

- [ ] **Step 1: 写失败测试** `tests/api/test_run_registry.py`：`test_seq_monotonic`；`test_token_frames_coalesce`（连续 3 个 token → 1 条、seq 不增、文本拼接；token 后跟非 token → 正常新增）；`test_maxlen_eviction`；`test_snapshot_for_session_shape`（含 run_id/session_id/seq/events 带 seq）；`test_is_alive_and_pop`（未知 id False、pop 后 False）
- [ ] **Step 2: 跑测确认失败** → FAIL
- [ ] **Step 3: 实现**（token 合并判定：`ev.get("type")=="token" and buf and buf[-1].get("type")=="token"`）
- [ ] **Step 4: 跑测确认通过** → PASS
- [ ] **Step 5: 账本记账**

### Task 3: chat() 接入 run 上下文 + usage 采集 + step 帧（opt-in）

**Files:**
- Modify: `app/api/schemas.py`（`ChatIn` 加 `with_steps: bool = False`）
- Modify: `app/api/chat.py`（`chat()`/`chat_resume()` 增参、`_gen` 采集与 step 帧、终态 abump）
- Test: `tests/api/test_run_chat_integration.py`

**Interfaces:**
- Consumes: Task 1 `ensure_run/abump_run`；既有 `assemble/build_graph/build_rag_graph/_gen`
- Produces:
  - `chat(body, user, session, embedder, store_factory, llm, run_id=None, session_id=None, agent_name=None)`；`chat_resume(body, user, session, embedder, store_factory, llm, run_id=None)`——run_id None 时：chat 内 `uuid4().hex` 兜底；resume 先查该会话最新 `waiting` 行复用其 id，无则新建
  - `_gen` 新帧（仅 `with_steps=True`）：`{"event":"step_start","data":json({"step_id","name","label","kind","parent_id"?,"start":ms})}` / `{"event":"step_end","data":json({"step_id","end":ms,"status":"done"})}`；节点映射 `_NODE_STEPS = {"retrieve":("检索知识库","tool"), "agent":("生成回答","reasoning"), "approve":("等待审批","approval"), "finish":("收尾","reasoning")}`（`tools` 不发）；`step_id = ev["run_id"]`、`parent_id = ev["parent_ids"][-1] if ev.get("parent_ids") else None`
  - 终态 abump：`done` 帧前（completed 语义的状态迁移由 Task 4 wrapper 负责，此处只 bump usage/llm_calls/tool_calls）、except 分支、finally 的 CancelledError→`abump_run(status="cancelled", end=True)`

- [ ] **Step 1: 写失败测试** `tests/api/test_run_chat_integration.py`（FakeChat 带 `usage_metadata`，照 `tests/test_rag_chat_v2.py` 的装配模式）：`test_usage_recorded_on_completed`（rag 流跑完 → run 行 status=completed、tokens_in/out、llm_calls≥1）；`test_missing_usage_is_zero_not_crash`（FakeChat 无 usage_metadata → tokens=0 不炸）；`test_steps_opt_in_frames`（`with_steps=True` → step_start/step_end 按 `_NODE_STEPS` 成对出现且 step_id 唯一；默认 → 帧序列与基线一致无 step 帧）；`test_v1_direct_mints_run_row`（不传 run_id 调 chat() → 自动建行）
- [ ] **Step 2: 跑测确认失败** → FAIL
- [ ] **Step 3: 实现**（动手前重读 chat.py/schemas.py 最新版本；`on_chat_model_end` 的 `ev["data"]["chunk"]` 或最终消息上取 `usage_metadata`，两处都查）
- [ ] **Step 4: 跑测确认通过** → PASS
- [ ] **Step 5: 跑既有回归** `pytest tests/test_rag_chat_v2.py tests/api/test_resume_flow.py -q` → PASS（证明默认路径帧序列未变）
- [ ] **Step 6: 账本记账**

### Task 4: gateway wire 翻译 + ledger_wrap 接线（三通道）

**Files:**
- Modify: `app/aiui/gateway.py`（`translate_events` 增 step 分支；新增 `ledger_wrap`；`run_stream` 接线）
- Modify: `app/aiui/ws.py`（`_ws_chat` 接线；动手前重读最新版本）
- Modify: `app/aiui/ui_routes.py`（`_resume_response` 传 run_id；`_ws_resume_fanout` 接线）
- Test: `tests/api/test_run_wire.py`

**Interfaces:**
- Consumes: Task 1 `ensure_run/abump_run/build_steps`；Task 2 `run_registry`
- Produces:
  - `translate_events` 新分支：`step_start` → `{type:"step_start", step_id, name, label, kind, parent_id?, start}`；`step_end` → `{type:"step_end", step_id, end, status}`（补 `run_id`/`client_turn_id` 照旧）
  - `async def ledger_wrap(events, *, run_id: str, session_id: str | None, conversation_id: int) -> AsyncIterator[dict]`——逐帧 `seq = run_registry.append(run_id, ev)` 后 yield；wire 终态驱动：`run_completed`→`abump(status="completed", end=True)`、`run_error`→`abump(status="failed", error=..., end=True)`、`run_paused`→`abump(status="waiting")`（**非终态不写 end_time**）；`CancelledError`→`abump(status="cancelled", end=True)` 后 re-raise；终态时把 `run_registry.snapshot_for_run(run_id)` 的**非 token 事件** dump 进 `run.events_json`（截 64KB）并 `run_registry.pop(run_id)`
  - `run_stream(payload, session, user)`：ensure_run（user_id/session_id=payload.session_id/agent_name=payload.agent）→ `ledger_wrap(translate_events(...), ...)`；`ChatIn(..., with_steps=True)`
  - `_ws_chat`：同序接线（run_id 参数已有）；`_ws_resume_fanout`：`ensure_run(pending["run_id"], ...)` 幂等复用 + wrapper 包 translate_events

- [ ] **Step 1: 写失败测试** `tests/api/test_run_wire.py`：`test_run_stream_registers_and_completes`（run_stream 跑完 → registry 无残留、run 行 completed、events_json 含 references/tool 事件）；`test_pause_marks_waiting`（审批暂停 → waiting）；`test_resume_reuses_same_run_row`（resume 后仍一行、completed）；`test_cancel_marks_run_cancelled`（对 transport 任务 cancel → cancelled 且 usage 已落）；`test_seq_on_wire`（每帧带递增 seq）
- [ ] **Step 2: 跑测确认失败** → FAIL
- [ ] **Step 3: 实现**（`_resume_response` 的 chat_resume 调用补 `run_id=pending["run_id"]`；fanout 的 wrapper 挂在 `translate_events` 外层、`manager.send_to_session` 内层不变）
- [ ] **Step 4: 跑测确认通过** → PASS
- [ ] **Step 5: 跑既有回归** `pytest tests/api/test_aiui_gateway.py tests/api/test_aiui_ws.py -q` → PASS
- [ ] **Step 6: 账本记账**

### Task 5: WS run_attach / run_status handlers

**Files:**
- Modify: `app/aiui/ws.py`（`chat_ws` 消息循环加两分支）
- Test: `tests/api/test_run_ws.py`

**Interfaces:**
- Consumes: Task 2 `run_registry`；既有 `_owned_session`
- Produces: `run_attach {session_id}` → `{"type":"run_snapshot","session_id":sid,"runs": registry.snapshot_for_session(sid)}`（未归属会话/未知会话 → runs=[]）；`run_status {run_id}` → `{"type":"run_status","run_id":rid,"session_id":None,"active": run_registry.is_alive(rid)}`

- [ ] **Step 1: 写失败测试** `tests/api/test_run_ws.py`：`test_run_attach_returns_live_run`（register 后 attach → snapshot 含该 run）；`test_run_attach_empty_and_forbidden`（无活运行 → `runs:[]`；未归属会话 → `runs:[]` 且非错误帧）；`test_run_status_unknown_run_is_inactive`（未知 run_id → `active:false`）；`test_run_status_active`（活 run → `active:true`）
- [ ] **Step 2: 跑测确认失败** → FAIL
- [ ] **Step 3: 实现**（两个 elif 分支，run_status 无需归属校验——只回布尔，不泄露数据）
- [ ] **Step 4: 跑测确认通过** → PASS
- [ ] **Step 5: 账本记账**

### Task 6: REST /api/runs* + manifest 插件记录

**Files:**
- Create: `app/api/runs.py`
- Modify: `app/main.py`（include `runs_router`，挂既有 `_guard`）
- Modify: `app/aiui/manifests.py`（`MANIFEST["plugins"] = [{"name": "builtin.run-ledger", "status": "ok"}]`）
- Test: `tests/api/test_runs_api.py`

**Interfaces:**
- Consumes: Task 1 `build_steps`、Task 2 `run_registry`、`Run` 模型、`get_current_user`
- Produces（形状 = layoutTypes.ts 逐字段）:
  - `GET /api/runs?after&agent&limit` → `{"runs":[{id, sessionId?, agent?, startedAt, endedAt?, status, stepCount?, tokens?}]}`（tokens=tokens_in+tokens_out；agent 过滤=agent_name 精确匹配；`after`=create_time+id 游标倒序续页；非 admin 只见 `user_id==principal.id`）
  - `GET /api/runs/{run_id}` → summary 字段 + `steps: build_steps(...)`（活 run 取 `run_registry.snapshot_for_run`，终态取 `events_json` 解析）+ `model`/`tokensIn`/`tokensOut`；跨用户 404
  - `GET /api/runs/kpis?window=today|24h|7d` → `{window, runs, runsDelta?, successRate?, p50Ms?, p95Ms?}`（successRate=completed/(completed+failed)；p50/p95 对 completed+failed 的 `(end_time-create_time)` 毫秒分位；today=本地零点起）
  - `GET /api/runs/agents` → `{"agents":[{name, state, elapsedMs?, lastRunAt?, model?, tokensToday?}]}`（registry 活 run 按 agent_name 分组 running/waiting；DB 今日聚合补 idle）

- [ ] **Step 1: 写失败测试** `tests/api/test_runs_api.py`：`test_list_shape_matches_layout_types`（造 2 行 → 响应键名逐字断言）；`test_list_scoped_by_user`（B 用户看不到 A 的行）；`test_detail_scoped_404`（跨用户 404；detail 含 steps/model/tokensIn/tokensOut）；`test_kpis_math`（2 completed 1 failed 1 cancelled → runs=4、successRate≈0.667、p50/p95 数值合理）；`test_agents_grouping`（活 run → running，仅历史 → idle + lastRunAt/tokensToday）
- [ ] **Step 2: 跑测确认失败** → FAIL
- [ ] **Step 3: 实现**（`_ms` 复用 `ui_routes._ms` 语义：naive UTC → epoch ms，可提为 runs.py 内同实现；KPI 聚合 SQL + Python 端分位；`limit` clamp 1..100）
- [ ] **Step 4: 跑测确认通过** → PASS
- [ ] **Step 5: manifest 断言回归** `pytest tests/api/test_aiui_gateway.py -q` → PASS（manifest 断言若有 plugins 需同步补）
- [ ] **Step 6: 账本记账**

### Task 7: 批次验证 + README + 账本收尾

**Files:**
- Modify: `README.md`（「对话问答」节后加 run 台账小节：四端点 + WS 三件套 + step 帧 opt-in 语义）
- 账本: `.superpowers/sdd/2026-12-16-run-ledger/progress.md`

- [ ] **Step 1: 后端全量** `.\.venv\Scripts\python.exe -m pytest --timeout=60 --timeout-method=thread -q` → 全 PASS（既有 117+ 项无回归）
- [ ] **Step 2: 前端全量** `cd ui/praisonai-ui-frontend && node scripts/run-tests.mjs` → PASS（基线噪音除外；**前端零改动**，验证协议消费侧未破坏）
- [ ] **Step 3: 一键门禁** `powershell -ExecutionPolicy Bypass -File scripts\check.ps1` → 非零退出=失败
- [ ] **Step 4: README 更新**（端点表 + 状态枚举 + `with_steps` 说明）
- [ ] **Step 5: 提示用户 commit**（列出本批次全部新增/修改文件清单）
