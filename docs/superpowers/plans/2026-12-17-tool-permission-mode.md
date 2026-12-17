# 工具权限三档模式（view / ask / allow）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 对话级三档工具权限选择器——仅查看（不装配任何工具）、每次询问（现状审批）、完全同意（名单内工具跳过审批直接执行），随会话持久化。

**Architecture:** 模式真源 = `conversation.tool_mode` 列（默认 `'ask'`）。请求可显式携带 `tool_mode`（HTTP `/run` RunIn、WS chat 消息、v1 ChatIn），传入即更新会话列；`chat()` 建图时按生效档裁剪：view → `build_graph(llm, None)`（跳过 MCP/技能装配），allow → `approval_tools=set()` 传参。前端在聊天头部加三档分段选择器（按已交付原型），随每轮 ask 发送并从 sessions 列表回读。

**Tech Stack:** FastAPI + SQLA + Alembic + LangGraph（后端）；React + tsx/vitest（前端，chat-engine）。

**Spec:** `docs/superpowers/specs/2026-12-16-tool-permission-mode-design.md`；视觉标准 = 原型 `docs/superpowers/prototypes/tool-permission-mode/index.html`（Task 1 已完成，截图同目录 `shots/`）。

## Global Constraints

- 默认档 `'ask'` = **现状逐帧一致**；不传 `tool_mode` 的旧客户端行为零变化（additive 契约）。
- `Literal["view","ask","allow"]`，非法值 → 422；`None` = 沿用会话列值。
- `build_graph` 新参 `approval_tools: set[str] | None = None`：`None` = 现状（读 `get_settings().approval_tools`），传入集合则覆盖（allow 传 `set()`）。现有调用零感知。
- rag 模式与 tool_mode 正交：rag 图无工具，view/allow 对 rag 分支无效果（检索照常）。
- resume 路径不改：`ResumeIn` 无 mode 字段；view/allow 下不产生新 interrupt，既有 pending 审批仍走原决策通道。
- `user_id=0`（api_token）无特殊处理——模式跟会话走。
- 前端 tokens-only（DESIGN.md）：分段选择器用 `bg-fill-3`/`bg-background`/`border-hairline`/`text-tier-*`，控件高 28px（`sm`），焦点环 2px；不引新依赖、不动审批通道。
- 迁移 `down_revision = "e6f7a8b9c0d1"`（run-ledger 之后），列带 `server_default="ask"`，up/down 可逆。

## Review Focus

1. **非法/边界值**：`tool_mode="VIEW"`/`""` → ChatIn/RunIn 的 Literal 应 422；`None` 必须回到会话列值而不是报错。→ Task 4 Step 1 的 `test_chatin_tool_mode_literal_422`。
2. **view × rag 正交**：rag 会话在 view 档下检索照常（refs/no_hit 帧在），不因"无工具"变直答闲聊。→ Task 4 Step 1 的 `test_view_mode_rag_unaffected`。
3. **allow 档既有 pending**：切 allow 前已冻结的审批轮，resume 决策通道照常工作（放行/拒绝都可达，不因档位丢失 checkpoint）。→ Task 4 Step 1 的 `test_pending_approval_survives_mode_switch`。
4. **默认值不漂移**：新建会话列值 = `'ask'`（模型 default + 迁移 server_default 双保险）；down 迁移后列消失。→ Task 2 的迁移测试。
5. **旧客户端零变化**：不带 tool_mode 的 ask 在 ask 档会话上事件帧序列与基线一致（含 mcp_warning 首帧语义）。→ Task 4 Step 1 的 `test_no_tool_mode_is_baseline_identical`。

---

### Task 1: 前端原型（已完成，视觉标准）

**Files:** `docs/superpowers/prototypes/tool-permission-mode/index.html`（早期头部选择器方案）+ `explore/a.html`（**定稿视觉标准**：真实 composer 添加式 · 模型按钮同款触发器 · 2026-12-17 选定）

实现 Task 6 以 `explore/a.html` 为唯一视觉标准：触发器 = 附件钮右侧 h32 幽灵文字钮（盾牌 14px + 档名 + chevron，muted 色 hover muted 底，复用 `[data-composer-model]` 语法）；菜单向上浮出（卡面 + hairline + shadow-md，radius 12，三行图标+档名+描述，当前档 accent-soft + 勾，底注「当前会话记住所选档位，下一轮生效」）；textarea 默认加高 `min-height:84px`。

### Task 2: `conversation.tool_mode` 列 + 迁移

**Files:**
- Modify: `app/db/models.py:65-73`（`Conversation`）
- Create: `migrations/versions/f8a9b0c1d2e3_conversation_tool_mode.py`
- Test: `tests/api/test_tool_mode.py`（新建，本任务先写迁移/模型用例）

**Interfaces:**
- Produces: `Conversation.tool_mode: Mapped[str]`（default `"ask"`，非空 String(16)）；迁移 revision `f8a9b0c1d2e3`，`down_revision = "e6f7a8b9c0d1"`。Task 4/5 依赖列名 `tool_mode`。

- [ ] **Step 1: 写失败测试**（`tests/api/test_tool_mode.py`，沿用现有 api 测试的 client/db fixture）

```python
def test_new_conversation_defaults_to_ask(client):
    # 建会话 → 直查 DB 行 → assert conv.tool_mode == "ask"

def test_migration_up_adds_column_with_server_default(...):
    # alembic 升到 head 后 inspector.get_columns("conversation") 含 tool_mode，
    # server_default == "ask"；down 到 e6f7a8b9c0d1 后列消失
```

- [ ] **Step 2: 跑测试确认失败** — `pytest tests/api/test_tool_mode.py -v` → FAIL（列不存在）
- [ ] **Step 3: 实现** — models.py `Conversation` 加 `tool_mode: Mapped[str] = mapped_column(String(16), default="ask", server_default=text("ask"))`（`text` 从 sqlalchemy 导入）；迁移文件照 `e6f7a8b9c0d1_run_ledger.py` 的风格写 `add_column`/`drop_column`
- [ ] **Step 4: 跑测试确认通过** — 同 Step 2 命令 → PASS
- [ ] **Step 5: Commit** — `git add ... && git commit -m "feat: conversation.tool_mode column (tool permission mode)"`

### Task 3: `build_graph` 的 `approval_tools` 覆盖参数

**Files:**
- Modify: `app/agent/graph.py:94-108`（签名 + `approval_tools` 来源行）
- Test: `tests/agent/test_graph_approval_tools.py`（新建；FakeChat/FakeTool 模式照 `tests/api/test_resume_flow.py:101` 的单实例 fake）

**Interfaces:**
- Produces: `build_graph(llm, tools=None, max_rounds=None, checkpointer=None, approval_snapshot=None, approval_tools: set[str] | None = None)`。`None` → `set(get_settings().approval_tools or [])`（原语义）；非 None → 直接用作 route 的名单（`set()` = 永不进 approve）。

- [ ] **Step 1: 写失败测试**

```python
async def test_approval_tools_none_reads_settings(): ...      # settings 名单命中 → interrupt
async def test_approval_tools_empty_set_never_approves(): ... # 同样 tool_calls → 直接进 tools 执行
async def test_approval_tools_override_widens(): ...          # 传 {"t"} 而 settings 未配 → interrupt
```

- [ ] **Step 2: 跑测试确认失败** — `pytest tests/agent/test_graph_approval_tools.py -v` → FAIL（TypeError: unexpected keyword）
- [ ] **Step 3: 实现** — 签名加参；`graph.py:108` 改为 `approval_tools = set(get_settings().approval_tools or []) if approval_tools is None else set(approval_tools)`
- [ ] **Step 4: 跑测试确认通过**（另跑既有审批相关测试确认零回归：`pytest tests -k approval -x`）
- [ ] **Step 5: Commit** — `git commit -m "feat: build_graph approval_tools override param"`

### Task 4: `chat()` 生效逻辑 + 请求字段 + 持久化

**Files:**
- Modify: `app/api/chat.py:304-390`（`chat()` 签名 + agent 分支装配）
- Modify: `app/api/schemas.py:98-108`（`ChatIn`）
- Test: `tests/api/test_tool_mode.py`（追加）

**Interfaces:**
- Consumes: Task 2 的 `conv.tool_mode`、Task 3 的 `approval_tools` 参数。
- Produces: `chat(body, user, session, embedder, store_factory, llm, run_id=None, session_id=None, agent_name=None, tool_mode: str | None = None)`；生效档解析 `effective = tool_mode if tool_mode in ("view","ask","allow") else (conv.tool_mode or "ask")`；显式传入即 `conv.tool_mode = effective` + commit（与其他会话写同域）。`ChatIn.tool_mode: Literal["view","ask","allow"] | None = None`。gateway（Task 5）以同签名 kwarg 调用。

- [ ] **Step 1: 写失败测试**（关键断言，fake LLM 返回 tool_calls 的 agent 会话）

```python
async def test_view_mode_agent_has_no_tools(): ...        # tool_mode="view"：build_graph 收到 tools=None
                                                          # （monkeypatch build_graph 捕获实参）、无 open_bundle
async def test_allow_mode_passes_empty_approval_set(): ...# build_graph 收到 approval_tools=set()
async def test_explicit_tool_mode_persists_to_conv(): ... # 请求后直查 conv.tool_mode == 传入值
async def test_none_tool_mode_uses_conv_value(): ...      # 列=allow、请求不传 → 走 allow 装配
async def test_chatin_tool_mode_literal_422(client): ...  # body {"tool_mode":"off"} → 422
async def test_view_mode_rag_unaffected(): ...            # rag 模式 + view 档：refs 帧照常
async def test_pending_approval_survives_mode_switch(): ...# 照 test_resume_flow 造 pending → 会话列改 allow
                                                          # → resume approve 仍成功执行并收尾
async def test_no_tool_mode_is_baseline_identical(): ...  # 不传字段 + ask 档：与基线事件帧序列一致
```

- [ ] **Step 2: 跑测试确认失败** — `pytest tests/api/test_tool_mode.py -v` → 新增用例 FAIL
- [ ] **Step 3: 实现** — `chat()` 加 `tool_mode` 参数并按 Interfaces 解析+持久化；agent 分支（`chat.py:354` 起）：

```python
if effective == "view":
    # 仅查看：不装配任何工具（跳过 MCP/builtin/skill；bundle 恒 None）
    graph = build_graph(llm, None, checkpointer=checkpointer)
    messages = assemble(session, conv, body.query, body.mode, llm=llm)
else:
    ...  # 现状装配不动，build_graph 调用追加 approval_tools=(set() if effective == "allow" else None)
```

rag 分支零改动。`ChatIn` 加字段（schemas.py:106 旁，带中文注释说明三档语义）。
- [ ] **Step 4: 跑测试确认通过** + 回归 `pytest tests/api -x`
- [ ] **Step 5: Commit** — `git commit -m "feat: chat() honors conversation tool_mode (view/ask/allow)"`

### Task 5: gateway 通道（RunIn/WS/sessions）+ v1 ChatIn 透传

**Files:**
- Modify: `app/aiui/gateway.py:51-57`（RunIn）、`gateway.py:83-91`（`_chat_response`）、`gateway.py:322-324`（run_stream 调用）
- Modify: `app/aiui/ws.py:207-256`（`_ws_chat` 组 RunIn 处）
- Modify: `app/aiui/ui_routes.py:163-187`（`list_sessions` 行 payload）、`ui_routes.py:245-267`（`patch_session`）
- Test: `tests/api/test_tool_mode.py`（追加）+ `tests/` 下既有 WS/gateway 测试文件追加用例（找 `run_stream`/`_ws_chat` 的现有测试文件跟随其 fixture）

**Interfaces:**
- Consumes: Task 4 的 `chat(tool_mode=)` kwarg。
- Produces: `RunIn.tool_mode: Literal[...] | None = None`；`_chat_response(..., tool_mode=None)` 透传；WS chat 消息顶层 `tool_mode` 字段读入 RunIn；`GET /api/sessions` 每行含 `"tool_mode"`；`PATCH /sessions/{sid}` 接受 `{"tool_mode": "view|ask|allow"}`（非法值 422，写 `conv.tool_mode`）。旧 payload 不带字段 → 一切照旧。

- [ ] **Step 1: 写失败测试**

```python
async def test_runin_tool_mode_passthrough(): ...      # POST /run body 带 tool_mode → chat 收到（monkeypatch _chat_response 捕获）
async def test_ws_chat_tool_mode_passthrough(): ...    # WS chat 消息带 tool_mode → RunIn.tool_mode
async def test_sessions_list_exposes_tool_mode(): ...
async def test_patch_session_tool_mode(): ...          # PATCH {"tool_mode":"view"} → 列更新；非法值 422
```

- [ ] **Step 2: 跑测试确认失败** — 对应文件 → FAIL
- [ ] **Step 3: 实现** — RunIn 加字段；`_chat_response` 签名加 `tool_mode=None` 并在 `gateway.py:89` 调用处透传；`run_stream`（gateway.py:322）与 `_ws_chat`（ws.py:254）各传 `tool_mode=payload.tool_mode`；`list_sessions` 行加 `row["tool_mode"] = c.tool_mode`；`patch_session` 加 `if body and "tool_mode" in body:` 校验 `in ("view","ask","allow")` 后写列（非法 raise 422）
- [ ] **Step 4: 跑测试确认通过** + 回归 `pytest tests -x -k "gateway or ws or sessions"`
- [ ] **Step 5: Commit** — `git commit -m "feat: thread tool_mode through gateway channels and sessions API"`

### Task 6: 前端实现——真实 composer 内添加（方向 01「模型按钮同款」，2026-12-17 定稿）

**Files:**
- Modify: `ui/praisonai-ui-frontend/src/chat-engine/Thread.tsx:642-698`（Composer：挂载触发器 + textarea 加高）
- Create: `ui/praisonai-ui-frontend/src/chat-engine/presentation/ComposerToolMode.tsx`（触发器 + 上开菜单；样式进 composer.css）
- Modify: `ui/praisonai-ui-frontend/src/chat-engine/presentation/composer.css`（`[data-composer-toolmode]` 规则，照抄 `[data-composer-model]`:22-61 的语法 + 菜单浮层规则）
- Modify: `ui/praisonai-ui-frontend/src/chat-engine/transports.ts:188`（HTTP run body）及同文件 WS `type:'chat'` 发送 payload
- Modify: `ui/praisonai-ui-frontend/src/chat-engine/store.ts`（send 选项透传 `tool_mode`，沿 `agentName` 的穿线路径）
- Modify: `ui/praisonai-ui-frontend/src/chat-engine/sessionsStore.ts`（会话行类型 + 读 `tool_mode`）
- Test: `ui/praisonai-ui-frontend/src/chat-engine/Thread.test.tsx`（新建或就近）、`transports.test.ts`、`sessionsStore.test.ts`（追加）

**Interfaces:**
- Consumes: Task 5 的 RunIn/WS/sessions 契约。
- Produces: `ToolMode = "view" | "ask" | "allow"`（chat-engine 导出）；`ToolModeMenu({ value, onSelect })` 触发器+菜单组件（真实 composer 行内挂载，附件钮右侧）；send 链路可携带 `tool_mode`；sessions 行可读 `tool_mode`。
- 视觉标准 = `docs/superpowers/prototypes/tool-permission-mode/explore/a.html`。

- [ ] **Step 1: 写失败测试**

```tsx
// transports.test.ts：HTTP run body 与 WS chat payload 含 tool_mode（传了才带/未传不带——未传不带避免契约噪声）
// Thread/Composer 测试：渲染出「完全同意」触发钮（附件钮右侧）；点开菜单三行；选中「仅查看」后 run 请求 body 带 tool_mode:"view"
// sessionsStore.test.ts：列表行 tool_mode 进 store，选中会话可读出
```

- [ ] **Step 2: 跑测试确认失败** — 仓库既有前端测试命令（vitest）→ FAIL
- [ ] **Step 3: 实现** — 视觉标准 `explore/a.html`：触发器 h32 幽灵钮（盾牌 14px + 档名 + chevron，`[data-composer-toolmode]` 照抄 `[data-composer-model]` 语法，muted 色 hover muted 底，2px focus ring）；菜单向上浮出（bg-popover + border-hairline + shadow-md，radius 12，三行=图标+档名+描述，当前档 bg-accent-soft + 勾，底注「当前会话记住所选档位，下一轮生效」；Esc/点外关闭，↑↓ 可移，Enter 选中）；textarea `min-h-8` → `min-h-[84px]`；Composer 行内附件钮后挂 `<ComposerToolMode>`，值随会话从 sessionsStore 初始化、选择即更新并随下一轮发送。**allow 档安全提示**：`aria-label`/`title` 带「名单内工具将直接执行，不再询问」；icon-only 状态（v1 不做）必须有 aria-label
- [ ] **Step 4: 跑测试确认通过** + 仓库前端构建命令
- [ ] **Step 5: Commit** — `git commit -m "feat(ui): tool permission mode selector in chat header"`

### Task 7: 回归收尾

- [ ] **Step 1: 后端全量** — `pytest`（已知环境性例外：`tests/test_config.py` 2 例沙箱 WinError13，与本批无关）
- [ ] **Step 2: 前端全量** — 仓库既有前端测试命令（基线 6 处噪声见台账 progress.md，与本批无关）
- [ ] **Step 3: 迁移演练** — 本地 `alembic upgrade head` + `downgrade -1` + 再 `upgrade head`（PG 或 sqlite 均可）
- [ ] **Step 4: Commit**（如有零散）+ 通知用户可部署（`npm run sync` 重建前端产物由用户部署流程执行）
