# P1 异步摄取 + 会话管理接线 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans (inline，本项目既定方式) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 上传立即返回、后台线程池摄取（状态机 pending→processing→success/failed）+ 前端状态轮询；workbench 侧栏会话行补 重命名/删除/绑定知识库，`/api/sessions` 行补绑定字段。

**Architecture:** 上传端点改 async——落库 pending 后 `asyncio.create_task` 后台摄取，任务体用 `asyncio.to_thread` 跑同步 `ingest_file`（嵌入是同步 httpx），模块级 `asyncio.Lock` 串行化；任务注册表 `dict[file_id → Task]` 支撑并发 409 与测试等待。前端 `KnowledgePage` 按行状态动态轮询；`SessionList` 行操作经回调 props 接 workbench Frame → chat-engine 既有 store 动作（rename/delete 已有）与新增绑库 PATCH。

**Tech Stack:** FastAPI asyncio + to_thread；pytest；React 19 + node --test。

**Spec:** docs/superpowers/specs/2026-12-14-async-ingest-session-mgmt-design.md（builder 四问裁定已含 §4.1）

**账本（检查点）:** `.superpowers/sdd/2026-12-14-async-ingest-session-mgmt/progress.md`

**基线:** 1b9d687（嵌入切换与维度防护已提交）

## Global Constraints

- 后端 `.\.venv\Scripts\python.exe -m pytest --timeout=60 --timeout-method=thread`；前端 `node scripts/run-tests.mjs`。
- **git commit 由用户指令执行**——本计划不含 commit 步骤；任务完成即记账本。
- 前端文件一律 write/edit 工具；文案中文；ragbase 改动处 `// ragbase:` 标注。
- 单进程假设（run_server.py）；内存锁/注册表仅进程内（设计约束）。
- 非终态状态集 = `{pending, processing}`；终态 = `{success, failed}`。
- 构建+同步+重启只在 Task 6 统一做。

## Review Focus

1. 上传立即返回 `pending`（响应先于摄取完成）——慢嵌入下不阻塞请求。测试：Task 1。
2. 摄取进行中删除文件/重建/删库 → `409 正在索引`（注册表覆盖三类操作），杜绝 FAISS/DB 竞争。测试：Task 2。
3. 摄取失败落 `failed + error_msg`（用户可见），reingest 可重试。测试：Task 1。
4. 会话绑库/解绑后 `/api/sessions` 行 `kb_name/kb_id` 三态正确。测试：Task 3。
5. 前端轮询只在存在非终态文件时启用，全部终态即停（不留常驻轮询）。测试：Task 4。

---

### Task 1: 摄取任务注册表 + 上传异步化

**Files:**
- Create: `app/api/ingest_tasks.py`
- Modify: `app/api/files.py`（upload_file 异步化 + 竞争检查）
- Test: `tests/api/test_files_api.py`

**Interfaces:**
- Produces（ingest_tasks.py）:
  - `def register(file_id: int, task: asyncio.Task) -> None`
  - `def has_active(file_id: int) -> bool`
  - `def has_active_for_kb(kb_id: int, file_ids: list[int]) -> bool`（注册表值需携带 kb_id——注册时以 `(file_id, kb_id)` 入表）
  - `def pop(file_id: int) -> None`（完成时移除）
  - `INGEST_LOCK: asyncio.Lock`（摄取串行）
  - `DONE: set[int]`（完成/失败落痕，测试轮询用）
- files.py 上传流程：`create_file_record(status=pending)` → `asyncio.create_task(_run_ingest(file_id, kb.id, body, deps…))` → `register` → 返回 FileOut(pending)。`_run_ingest`：置 processing → `async with INGEST_LOCK: await asyncio.to_thread(ing.ingest_file, …)` → success；`Exception → failed + str(exc)[:200]`；finally `pop + DONE.add`。后台 DB 用 `SessionLocal()`（app/db/base 导出；若无则本任务补导出）。
- 依赖取用：`_deps(session, user)` 的 embedder/store_factory 实例须在请求内取出后**传入任务**（不携带 session——ingest_file 只吃 embedder/store）。

- [ ] **Step 1: 写失败测试**（tests/api/test_files_api.py 追加）

```python
# ── 异步摄取（P1 Task 1）──
def _wait_done(file_id, timeout=10.0):
    from app.api import ingest_tasks
    import time
    end = time.time() + timeout
    while time.time() < end:
        if file_id in ingest_tasks.DONE:
            return True
        time.sleep(0.05)
    return False


def test_upload_returns_pending_then_success(client, settings):
    r = client.post("/api/v1/kb", json=CREATE_BODY)
    r = client.post(f"/api/v1/kb/samples/files",
                    files={"file": ("a.md", ("句子。" * 40).encode(), "text/markdown")})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending", "上传必须立即返回，不等嵌入"
    file_id = body["id"]
    assert _wait_done(file_id), "后台摄取超时未完成"
    files = client.get("/api/v1/kb/samples/files").json()
    assert files[0]["status"] == "success" and files[0]["chunk_count"] >= 1


def test_upload_failure_marks_failed(client, settings):
    # Boom embedder（同既有 test_upload_embedder_failure_502 模式，但断言行状态而非 502）
    ...  # override get_embedder → Boom(embed_texts 抛 EmbeddingError)
    # 上传 → 200 pending → _wait_done → files[0].status == "failed" 且 error_msg 非空
    # finally 恢复 FakeEmbedder


def test_ingest_serialized(client, settings):
    # 两个文件并发上传；记录 ingest_file 执行顺序（monkeypatch ing.ingest_file 包装记录）
    # 断言：两文件最终 success，且执行不交错（顺序 a..a..b..b 或 b..b..a..a，无 a b a b 交错）
```

（Step 1 写测试时把 `...` 补全为可运行断言；串行测试 monkeypatch `app.services.ingest_service.ingest_file` 加 sleep+序号记录。）
- [ ] **Step 2: 跑失败**（upload 返回 success 而非 pending / ingest_tasks 不存在）
- [ ] **Step 3: 实现**（ingest_tasks.py 新模块 + files.py 异步化；`_run_ingest` 内先置 processing 再锁内摄取；注意 to_thread 里用 **新 SessionLocal 会话** 与传入的 embedder/store_factory）
- [ ] **Step 4: 跑过** — `pytest tests/api/test_files_api.py -v`
- [ ] 记账本

### Task 2: 摄取中并发操作 409

**Files:**
- Modify: `app/api/files.py`（delete_file/reingest_file 检查）
- Modify: `app/api/kb.py`（rebuild_kb/delete_kb 端点检查）
- Test: `tests/api/test_files_api.py`、`tests/test_kb_api.py`

**Interfaces:**
- Consumes: `ingest_tasks.has_active(file_id)`、`has_active_for_kb(kb_id, file_ids)`
- Produces: 目标文件活跃 → `DELETE /files/{id}`、`POST /files/{id}/reingest` → 409 `正在索引，请稍后再试`；库内任一文件活跃 → `POST /rebuild`、`DELETE /api/v1/kb/{name}` → 409 同文案。

- [ ] **Step 1: 写失败测试**——上传（pending 未完成）后立即 DELETE 文件 / reingest / rebuild / 删库 → 全部 409 且 detail 含"正在索引"；`_wait_done` 后同操作恢复 200。
- [ ] **Step 2: 跑失败**（现返回 200/404 等非 409）
- [ ] **Step 3: 实现**（四个端点开头查注册表；kb 级取该库 file_ids 查 has_active_for_kb）
- [ ] **Step 4: 跑过** — 两测试文件全绿
- [ ] 记账本

### Task 3: /api/sessions 行补绑定字段

**Files:**
- Modify: `app/aiui/ui_routes.py`（`_session_row` 或 list_sessions 组装处）
- Test: `tests/api/test_aiui_sessions.py`

**Interfaces:**
- Produces: 行含 `kb_id: int | None`、`kb_name: str | None`（conversation.kb_id → KB 关联；未绑定 None）。

- [ ] **Step 1: 写失败测试**（绑定/未绑定/解绑三态：建库→建会话绑库→断言行含 kb_name→解绑→断言 None）
- [ ] **Step 2: 跑失败**
- [ ] **Step 3: 实现**（list_sessions 内一次取 KB 字典避免 N+1）
- [ ] **Step 4: 跑过** — tests/api/test_aiui_sessions.py 全绿
- [ ] 记账本

### Task 4: 前端上传状态轮询

**Files:**
- Modify: `ui/praisonai-ui-frontend/src/app-pages/knowledge/model.ts`（`shouldPoll`）
- Modify: `ui/praisonai-ui-frontend/src/app-pages/knowledge/KnowledgePage.tsx`（files 列表动态轮询；上传 Modal 文案"已提交，索引中"）
- Test: `ui/praisonai-ui-frontend/src/app-pages/app-pages.test.tsx`

**Interfaces:**
- Produces: `export function shouldPoll(rows: readonly FileRow[]): boolean`（任一行 status ∈ pending/processing → true）。轮询机制：若 `useJson` 的 everyMs 可动态生效则传 `shouldPoll ? 2000 : 0`；否则组件级 `setInterval` 调 reload（builder 裁量，见设计 §5）。

- [ ] **Step 1: 写失败测试**（shouldPoll：pending→true、success/failed→false、空→false；SSR/行为断言酌情）
- [ ] **Step 2: 跑失败**
- [ ] **Step 3: 实现**（含上传 Modal 提交文案改"已提交，索引中"）
- [ ] **Step 4: 跑过** — `node scripts/run-tests.mjs`
- [ ] 记账本

### Task 5: workbench 侧栏会话行操作 + 绑库 UI

**Files:**
- Modify: `ui/praisonai-ui-frontend/src/app-layouts/kit/SessionList.tsx`（行操作 props + 重命名内联 + 删除确认 + 绑库 Modal）
- Modify: `ui/praisonai-ui-frontend/src/app-layouts/workbench/Frame.tsx`（接线回调与绑定 Pill）
- Modify: `ui/praisonai-ui-frontend/src/chat-engine/…`（绑库动作：PATCH /sessions/{sid} {kb}——api.ts 加 `bindSessionKb(id, kbName | null)`；store 若需则加）
- Test: `ui/praisonai-ui-frontend/src/app-pages/app-pages.test.tsx` 或就近测试文件

**Interfaces:**
- SessionList 新 props（均可选，缺省无操作）：`onRename?(id: string, title: string)`、`onDelete?(id: string)`、`onBindKb?(id: string)`、`kbBySession?: Record<string, string | null>`（会话 id → 绑定库显示名）。
- workbench Frame 提供：rename → sessionsStore 重命名；delete → 确认对话框 + deleteSession；bindKb → Modal（`fetchJson('/api/knowledge')` 列表 + 当前绑定 + 不绑定）→ PATCH `/sessions/{id}` `{kb: name|null}`。
- 顶栏绑定 Pill：当前会话绑定库时显示（数据源同 kbBySession）。

- [ ] **Step 1: 写失败测试**（SessionList 传 onRename/onDelete/onBindKb 渲染操作入口；重命名内联提交回调断言；绑定 Pill 断言——形式照 kit.test 既有 SSR/交互模式）
- [ ] **Step 2: 跑失败**
- [ ] **Step 3: 实现**（SessionList → workbench Frame 接线 → api.ts bindSessionKb；确认对话框复用 kit/既有 Confirm 模式；文案中文）
- [ ] **Step 4: 跑过** — `node scripts/run-tests.mjs`
- [ ] 记账本

### Task 6: 全量回归 + 构建上线 + E2E + 终审

- [ ] **Step 1: 后端全量** pytest 全绿；**前端全量** 基线对比（6 fail 基线）。
- [ ] **Step 2: build + sync + 重启 8900**
- [ ] **Step 3: E2E 脚本** `.superpowers/sdd/2026-12-14-async-ingest-session-mgmt/p1_e2e.py`：
  1. 上传多 chunk 文本 → 立即 pending → 轮询至 success → 检索命中；
  2. 摄取中删除文件 → 409；
  3. 建会话 → 绑库 → `/api/sessions` 行 kb_name 正确 → rag 模式对话命中 → 解绑 → rag 模式被拒；
  4. 会话重命名/删除 → 列表反映 + 消息级联删除。
- [ ] **Step 4: 浏览器验收**（上传轮询、侧栏行操作、绑定 Pill 截图存账本目录）
- [ ] **Step 5: 终审** fresh reviewer（subagent_codex）→ Critical/Important 一轮修复
- [ ] **Step 6: 账本终账 + 提示 commit**
