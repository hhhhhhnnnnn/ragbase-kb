# M10b 工具审批（interrupt 审批）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans（本计划默认 inline 逐任务实施 + TDD；如选 subagent 模式则用 subagent-driven-development）。步骤用 checkbox（`- [ ]`）跟踪。实施前运行 SDD workspace 脚本建账本：`bash C:\Users\ly\.dsh\skills\subagent-driven-development\scripts\sdd-workspace docs/plans/2026-12-08-ragbase-m10b-approval.md`（在 D:\GithubDevelop\ragbase 下执行）。

**Goal:** `approval_tools` 名单内的工具调用经 LangGraph `interrupt()` 暂停待审；用户经 `POST /api/v1/chat/resume` 批准/拒绝后同一轮对话续跑完成；assistant 恒单行落库（跨请求合并）。

**Architecture:** 图新增 async `approve` 节点（interrupt → 裁决 → ToolMessage 回灌 → 回 agent 续循环）；chat.py 保留现有 `astream_events(v2)` 事件映射（增量改动），流末经 `aget_state` 检测 pending interrupt 发 `approval_required` 帧；resume 端点以 `Command(resume=)` + 同 `thread_id` 续跑（**不 RemoveMessage**）；checkpointer 换回 `AsyncSqliteSaver`（lifespan 内安装——V2-5 预留的换回点）。

**Tech Stack:** langgraph 1.2.22（interrupt/Command——**async 路径要求 Python ≥3.11**，故 Task 1 先升 venv 到 3.12）/langchain 1.4.10/langchain-core 1.7.7/aiosqlite；前端 React 18 + vitest（web/，Node ≥18）。

**Spec:** docs/specs/2026-12-08-m10b-approval-design.md（含 2026-12-08 spike 证据表，行为权威；衔接 v2 设计文档 Builder 裁定 2——本里程碑落地其预留的 /chat/resume）

## Global Constraints

- 无 commit：git 由用户自主操作，实施全程只改工作区。
- `approval_tools=[]`（默认）行为与现状**逐字节一致**：既有 119 项 pytest 不改一行、绿-to-绿（这是每个任务的隐含验收）。
- SSE 既有帧字段一律不改；只**新增** `approval_required` 帧与 `done` 的可选字段 `pending_approval`；done 恒末帧纪律不破。
- message 行永不删除；一轮 assistant 恒单行（跨请求合并，spec §6）。
- 前端只新增审批卡 + reducer case，其余零改动；审批卡纸感浅色、无蓝紫渐变（项目基线）。
- Windows/PowerShell 5.1 纪律：判定结果看命令输出文本，不信 `2>&1 | Select-String` 造成的 exit-code 伪影；写文件用 UTF-8（`Get-Content -Encoding`）。
- 测试命令统一 `Set-Location D:\GithubDevelop\ragbase; .\.venv\Scripts\python.exe -m pytest ...`。

## Review Focus（五项，全部有钉子测试）

1. **零回归**：`approval_tools=[]` 全量既有测试绿-to-绿 → 钉在 M10b-1 Step 2（全量）与 M10b-3（既有用例零改动）。
2. **单行完整性**：中断前的 delta/tool_call/refs 与 resume 侧合并为**一行** assistant → 钉在 M10b-4 `test_resume_merges_full_turn_into_one_row`。
3. **放弃轮**：pending 审批被新一轮 chat 静默作废，无幽灵审批卡、无幽灵行 → 钉在 M10b-4 `test_new_turn_discards_pending_approval`。
4. **守门**：无 pending resume 409、跨用户 404、非法 decision 422，全部开流前 → 钉在 M10b-4 `test_resume_guards`。
5. **resume 侧失败兜底**：LLM 失败/断连时部分回答落库不重复、error 后 done 恒末帧 → 钉在 M10b-4 `test_resume_error_path_saves_partial`。

## 任务依赖

```
M10b-1（venv 3.12）──→ M10b-2（持久 checkpointer）──→ M10b-3（approve 节点+事件帧）──→ M10b-4（resume 端点+合并）──→ M10b-5（前端）──→ M10b-6（实机验收+终审）
```

严格串行：每个任务的接口是下一个任务的输入；总量预估 2–3 天。

---

### Task M10b-1 运行时升级（venv 3.10 → 3.12）

**Files:**
- 重建：`.venv`（整目录删除重建）
- Modify：`README.md`「安装」节
- 验证：全量回归（不改任何业务代码）

**接口/决策：**
- 3.12 已装（`py -3.12` = `C:\Users\ly\AppData\Local\Programs\Python\Python312\python.exe`）；spike 已验证 `pip install -e ".[dev]"` 干净（临时 venv `%TEMP%\rb-m10b-spike`，可复用其 pip 缓存）。
- requires-python 保持 `>=3.10,<3.13`（README 注明：**工具审批（M10b）要求运行时 ≥3.11 的 async 语义，建议 3.12**）。
- 不改 pyproject 依赖清单（3.12 全部有 wheel，spike 已证）。

- [ ] **Step 1**：`Remove-Item .venv -Recurse -Force` → `py -3.12 -m venv .venv` → `.venv\Scripts\python.exe -m pip install -e ".[dev]"`
- [ ] **Step 2**：全量回归 `.\.venv\Scripts\python.exe -m pytest -q` → 预期 **119 passed**。任何失败：先看 traceback 定位（预期零修改；若确因 3.10→3.12 语义差异失败，按最小改动修复并在 ledger 记录）
- [ ] **Step 3**：README 安装节补一句建议与原因；ledger 记录升级 + spike 结论（含 3.10 失败证据：interrupt 后 resume 重放不消费）

---

### Task M10b-2 持久化 checkpointer（AsyncSqliteSaver lifespan 安装）

**Files:**
- Modify：`app/agent/graph.py`（`get_checkpointer` 重构 + 新增 `init_checkpointer` / `close_checkpointer`）
- Modify：`app/main.py`（lifespan 安装与收尾）
- Modify：`app/services/conversation_service.py`（`_try_delete_thread` → async）
- Modify：`app/api/conversations.py`（delete 端点 → `async def`）
- Test（Create）：`tests/test_checkpoint_persistence.py`

**接口签名（精确）：**
```python
# app/agent/graph.py
def init_checkpointer(saver) -> None          # lifespan 调用：以 str(get_settings().data_dir) 为键注册
def get_checkpointer():                        # 已安装 → 持久实例；未安装 → InMemorySaver 兜底（单元测试语义不变）
async def close_checkpointer() -> None         # lifespan shutdown：await 关闭 aiosqlite 连接
```
- main.py lifespan（async 上下文内构造——AsyncSqliteSaver 构造时绑事件循环，V2-5 已证不能在 sync 侧建）：
```python
conn = await aiosqlite.connect(str(data_dir / "checkpoints.db"))
init_checkpointer(AsyncSqliteSaver(conn))
try: yield
finally: await close_checkpointer()
```
- AsyncSqliteSaver 惰性建表（首次写入自动 setup）；连接对象由 init 时保存进模块级 `_CHECKPOINT_CONNS`，close 用它。
- `_try_delete_thread` 改：`async def _try_delete_thread(cid)`，`fn = getattr(ckpt, "adelete_thread", None)`（getattr 防御与"失败只告警"纪律保留）；`delete_conversation` 变 async 并 `await` 之；conversations.py delete 端点改 `async def`（sync Session 调用阻塞数毫秒，项目已接受的形态）。

- [ ] **Step 1**：写 `tests/test_checkpoint_persistence.py` 三个失败测试：
  - `test_lifespan_installs_async_sqlite_saver`：tmp root 下 `with TestClient(create_app())` 内（lifespan 已跑）`get_checkpointer()` 是 `AsyncSqliteSaver` 实例，且 `data/checkpoints.db` 文件存在
  - `test_fallback_in_memory_without_lifespan`：不经 lifespan 直接 `get_checkpointer()`（tmp root 键未安装）→ InMemorySaver
  - `test_delete_conversation_clears_checkpoints_async`：chat 产生 checkpoint → DELETE 会话（async 端点）→ `asyncio.run(ckpt.aget_tuple(...))` 为 None（断言形态复用 tests/test_memory.py::test_delete_conversation_clears_checkpoints）
- [ ] **Step 2**：运行确认 FAIL（当前恒 InMemorySaver / delete 同步）
- [ ] **Step 3**：按上述签名实现
- [ ] **Step 4**：全量回归 → 预期 **119 + 3 passed**（既有测试经 TestClient lifespan 自动获得持久 saver；tmp root 隔离语义不变）
- [ ] **Step 5**：ledger 记录

---

### Task M10b-3 approve 节点 + interrupt + approval_required 帧

**Files:**
- Modify：`app/agent/graph.py`（route 分流改造 + async approve 节点 + `build_graph` 增参）
- Modify：`app/api/chat.py`（构建图传快照闭包；流末 pending 检测发帧）
- Modify：`app/core/config.py` + `config.example.yaml`（approval_tools 注释更新为真审批语义）
- Test（Create）：`tests/test_approval_flow.py`

**接口签名（精确）：**
```python
# app/agent/graph.py
def build_graph(llm, tools=None, max_rounds=None, checkpointer=None,
                approval_snapshot=None):    # approval_snapshot: Callable[[], dict] | None
#   route 改造：calls 全部不在 approval_tools → "tools"；任一命中 → "approve"（targets 增 "approve"）；
#   不再"拒绝即跳过 finish"（删除该占位分支；finish 仅保留 max_rounds 收尾职责）
#   approval_tools 每次构建图时读 get_settings()（chat.py 按请求建图 → 配置即时生效）
async def approve(state: MessagesState, config=None) -> dict:
#   1) tc_list = state["messages"][-1].tool_calls
#   2) decision = interrupt({"calls": [{"name","arguments","id"}...], "refs": approval_snapshot() if approval_snapshot else []})
#      —— refs 快照由 chat.py 闭包提供（hits_out 只活在发起请求）
#   3) decision["action"] == "approve" → 逐 call：tool_map[name].invoke(args, config=config)，
#      成功/失败均转文本（v1 纪律：工具失败不抛，模型可见）→ 每个原始 call 一条 ToolMessage(tool_call_id=tc["id"])
#      decision["action"] == "reject"  → 每个待审批 call 一条 ToolMessage("用户拒绝了该工具调用", tool_call_id=...)
#      注意：非审批 call 与审批 call 同轮被扣住时一并处理（批准=全部执行，拒绝=审批名单内的写拒绝文本、
#      名单外的正常执行——以"待审批集合"为 interrupt 主体，其余 call 在 approve 分支内照常执行）
#   4) return {"messages": [...ToolMessage 列表]}
```
```python
# app/api/chat.py（agent 分支构建图时）
graph = build_graph(llm, tools, max_rounds=s.agent_max_rounds, checkpointer=checkpointer,
                    approval_snapshot=lambda: {"refs": retrieval_service.to_refs(hits_out)})
# gen() 流循环结束后、done 之前：
st = await graph.aget_state(config)
pending = bool(st.next) and any(t.interrupts for t in st.tasks)
if pending:
    calls = st.tasks[0].interrupts[0].value["calls"]
    yield {"event": "approval_required", "data": json.dumps(
        {"calls": calls, "conversation_id": conv.id}, ensure_ascii=False)}
    yield {"event": "done", "data": json.dumps({"message_id": None, "pending_approval": True}, ensure_ascii=False)}
    return   # 不落 assistant 行（轮未完成；finally 的兜底保存天然跳过——content_parts 可能为空或有部分内容，
             # 部分内容落库会破坏单行合并 → finally 增加 pending 跳过条件：if pending: 不做兜底保存）
```
- 同会话新一轮 chat 的 RemoveMessage 全量重置会**自然作废** pending interrupt（spec §5 预期行为，M10b-4 钉测试）。

- [ ] **Step 1**：写 `tests/test_approval_flow.py` 失败测试：
  - `test_approval_tools_trigger_interrupt_frame`：monkeypatch `get_settings().approval_tools = ["web_search"]`；FakeChat tool_script=[web_search 调用]；agent 模式 SSE → 事件序含 `approval_required`（data.calls[0]["name"]=="web_search"，含 conversation_id）且末帧 `done` `message_id is None and pending_approval is True`；会话无 assistant 新行；**全程无 web_search 的 tool_call/tool_result 帧**（未执行不记账）
  - `test_empty_approval_tools_keeps_v1_behavior`：同请求 `approval_tools=[]` → 直接 tool_call/tool_result 帧（对照零差异）
- [ ] **Step 2**：运行确认 FAIL
- [ ] **Step 3**：按签名实现（route/approve/快照闭包/流末检测；config 注释同步）
- [ ] **Step 4**：全量回归 → 预期 **122+ passed**（M10b-2 的 122 基线 + 2；既有用例零改动 = Review Focus 1 的证明）
- [ ] **Step 5**：ledger 记录

---

### Task M10b-4 /chat/resume 端点 + 跨请求单行合并

**Files:**
- Modify：`app/api/schemas.py`（新增 `ResumeIn`）
- Modify：`app/api/chat.py`（resume 端点 + gen 工厂抽取）
- Test（Create）：`tests/test_resume_flow.py`

**接口签名（精确）：**
```python
# app/api/schemas.py
class ResumeIn(BaseModel):
    conversation_id: int
    decision: Literal["approve", "reject"]

# app/api/chat.py —— gen 工厂抽取（两个端点共用一份事件映射，这是本任务的结构决策）：
def _gen(*, graph, graph_input, config, conv, body_mode, hits_out, warnings, session,
         is_resume: bool):
    """返回 async generator。is_resume=False：现状逻辑（RemoveMessage 输入、累计落库）。
    is_resume=True：输入已是 Command(resume=)；done 时从最终状态重建合并（见下）。"""
# 端点：
@chat_router.post("/resume")
def chat_resume(body: ResumeIn, user=Depends(get_current_user), session=Depends(get_session),
                embedder=Depends(get_embedder), store_factory=Depends(get_store_factory),
                llm=Depends(get_llm)):
#   ① conv 404 / ensure_conv_owner（开流前，同 chat）
#   ② st = graph.aget_state 之前需先建图 → resume 的图构建与 chat 的 agent 分支相同
#      （tools + approval_snapshot 闭包 + checkpointer；kb 从 conv.kb_id 现查）
#   ③ pending 校验：await 后不可——aget_state 是 async；此处用 graph.get_state(config)（同步便捷层，
#      编译图 Pregel 提供）判 pending：无 pending → HTTPException 409 "该会话没有待审批的轮次"
#   ④ hits_out 清空、warnings=[]（resume 不重开 MCP bundle？——决策：重开。理由：resume 后模型可能继续
#      调用 MCP 工具；existing_names 传当前 tools 名集；bundle.close 仍挂 gen finally）
#   ⑤ graph_input = Command(resume={"action": body.decision})；config 同 thread_id；**无 RemoveMessage**
#   ⑥ 不落 user 行；不 assemble
```
**落库合并规则（spec §6 的实现决策，done 时刻执行）：**
```python
# is_resume=True 的完成路径：
st_final = await graph.aget_state(config)
msgs = st_final.values["messages"]
content = "".join(str(m.content) for m in msgs if getattr(m, "type", "") == "ai")   # 与流式 delta 累计逐字等价
tool_calls_log = [dict(tc) for m in msgs if getattr(m, "type", "") == "ai"
                  for tc in (getattr(m, "tool_calls", None) or [])]                  # 顺序展平（{name, arguments, id}→落库形状仍取 {name, arguments}）
payload_refs = (st.tasks 的 interrupts value 里的 "refs") or []                       # 从 aget_state tasks 读发起侧快照
refs = retrieval_service.to_refs(hits_out) if hits_out else payload_refs            # "最后一次胜出"
# 失败/断连：沿用 finally 三纪律，但 resume 侧兜底保存用同一套重建逻辑（saved 标志防重复）
```
- resume 的 `approval_required` 再检测：approve→agent 可能再次发起审批 call → 流末 pending 检测**两端点都做**（含 `pending_approval: true` 的 done）。

- [ ] **Step 1**：写 `tests/test_resume_flow.py` 六个失败测试（全部经 SSE 流断言）：
  - `test_resume_merges_full_turn_into_one_row`：agent_with_kb + FakeChat(script=kb_search→…→web_search 两次工具轮造跨中断) 简化形态：tool_script=[kb_search]（第一请求 interrupt 于 approve）→ resume approve → done message_id 非空；assistant **恰一行**；`content` 精确等于两段 tokens 拼接（FakeChat tokens 断言精确值）；`tool_calls_json` 含完整调用链；`refs_json` 等于发起侧 kb_search 的 refs（payload 快照回灌）
  - `test_reject_path_model_sees_refusal`：resume reject → 流内无被批工具的 tool_result、模型最终回答基于拒绝文本（captured 消息含 "用户拒绝"）
  - `test_new_turn_discards_pending_approval`：中断后不 resume、直接新 chat → 正常 done、会话行数=正常两轮、无幽灵 assistant 行
  - `test_resume_guards`：无 pending resume → 409；mallory resume alice 会话 → 404；decision="maybe" → 422（三者都断言响应为 JSON 错误而非 SSE）
  - `test_resume_error_path_saves_partial`：resume 侧 FakeChat(error_after=1) → error 帧 + done 恒末帧 + assistant 部分行恰一行
  - `test_second_approval_round_in_same_turn`：tool_script=[web_search, web_search] + approval_tools=[web_search] → 两轮 approval_required（两次请求 resume），最终单行含两条工具调用
- [ ] **Step 2**：运行确认 FAIL
- [ ] **Step 3**：按签名与合并规则实现（gen 工厂化 + resume 端点 + 合并落库）
- [ ] **Step 4**：全量回归 → 预期 **128+ passed**
- [ ] **Step 5**：ledger 记录

---

### Task M10b-5 前端审批卡

**Files:**
- Modify：`web/src/chat/model.ts`（reducer case）+ `web/src/chat/model.test.ts`
- Modify：`web/src/pages/ChatPage.tsx`（审批卡渲染 + resume 调用）
- Modify（若需要）：`web/src/api/chat.ts`（resume 请求函数，形态对齐现有 chat 调用）

**接口/形状（精确）：**
- `LiveMessage` 增字段：`pendingApproval?: { calls: { name: string; arguments: Record<string, unknown>; id: string }[] } | null`
- reducer：`case 'approval_required': return { ...cur, pendingApproval: { calls: Array.isArray(d.calls) ? d.calls : [] } }`；`case 'done'`：`d.pending_approval === true` 时不视为轮完成（不改 `_done` 语义，仅透传字段供 UI 判断）；其余 done 行为不变
- ChatPage：`pendingApproval` 存在 → 消息尾渲染审批卡（每 call 一行：工具名 + JSON 参数折叠；「批准」「拒绝」两钮）→ 点击 → `resumeChat(conversationId, decision)` 续接现有 SSE 消费管线追加到同一消息 → 收到首个后续帧（delta/tool_result/approval_required/…）即清 `pendingApproval`
- 审批卡样式：纸感浅色（沿用现有卡片类），**无蓝紫渐变**

- [ ] **Step 1**：model.test.ts 新 case（RED）：approval_required 挂 pendingApproval；done(pending_approval) 不误关轮
- [ ] **Step 2**：实现 reducer + resumeChat api + ChatPage 审批卡
- [ ] **Step 3**：`npx vitest run` 全绿（29 + 新增）；`npm run build` 通过
- [ ] **Step 4**：ledger 记录

---

### Task M10b-6 实机验收 + 终审

**Files:**
- Modify：`README.md`（审批功能说明 + approval_tools 配置示例 + 3.12 建议）
- 验证：实机矩阵 + 全门禁 + 终审

- [ ] **Step 1**：重启 8900（终版代码，health OK）
- [ ] **Step 2**：实机矩阵（config.yaml `approval_tools: ["web_search"]`，ASCII 报文规避 PS5.1 编码陷阱；浏览器前端为主验通道）：
  ①发起 → approval_required 卡 → 批准 → tool_result + 最终回答，assistant 单行且含完整 tool_calls/refs；②拒绝 → 模型基于拒绝作答；③放弃轮（不 resume 直接新对话）→ 正常且无幽灵卡；④无 pending resume → 409；⑤**重启服务后 resume 仍可完成**（checkpoint 落盘生效的实机证明）；⑥`approval_tools` 移除后同请求不再触发审批（配置即时生效）
- [ ] **Step 3**：恢复 `config.yaml` 的 `approval_tools: []`（默认语义）
- [ ] **Step 4**：`powershell -ExecutionPolicy Bypass -File scripts\check.ps1` 全门禁（pytest + vitest + build，ALL CHECKS PASSED；尾部 exit-code 伪影按纪律忽略）
- [ ] **Step 5**：终审 fresh reviewer（只读子代理，审 spec/plan/ledger + 全 diff + 复跑测试）→ 单次修复通道 → ledger 收口；git 提交交还用户

---

## 附录 A：SSE 事件契约变更汇总（相对 v2.0 终版）

| 变更 | 形状 | 时机 |
|---|---|---|
| 新增 | `approval_required` `{"calls": [{name, arguments, id}...], "conversation_id": int}` | 图暂停待审（一切流内容后、done 前） |
| 扩展 | `done` 增可选字段 `pending_approval: true`（与 `message_id: null` 同帧） | 待审轮的末帧 |
| 语义 | 命中 `approval_tools` 的调用**不再**立即产生 `tool_call` 帧 | 未执行不记账；批准后 resume 流内照常产生 |

其余帧（delta/refs/no_hit/tool_call/tool_result/mcp_warning/error/done）字段与帧序不变；`approval_tools=[]` 时全协议与 v2.0 终版逐字节一致。

## 附录 B：风险与回滚

- **R1 升级 3.12 引入回归**（低，spike 已装+待全量回归）：回滚 = 重建 3.10 venv + revert README；M10b 后续任务全部暂停。
- **R2 AsyncSqliteSaver 生命周期缺陷**（中）：症状=流内 checkpoint 写失败；回滚点=`get_checkpointer()` 未安装回落 InMemorySaver 已内建——移除 lifespan 安装即回到 V2-5 行为（审批跨进程存活降级为进程内）。
- **R3 interrupt 与 MCP 合流交互**（中）：approve 扣住工具轮时 MCP bundle 生命周期仍由 gen finally 管理（已验证模式）；若 resume 期间原 bundle 已关、模型复用旧 tool_call id 调 MCP → ToolNode/approve 的"未知/失败转文本"纪律兜底，实测验收矩阵覆盖（M10b-6 ②）。
- **R4 前端旧构建收到新帧**：reducer default 分支忽略，不崩；该轮无法审批（前后端同仓同发布，可接受）。

## 附录 C：spike 证据（2026-12-08，可复跑）

1. 3.10 async interrupt：interrupt 可发起（手动补 contextvar）但 resume 重放不消费 → langgraph `langgraph/config.py get_config` 明示 async 需 ≥3.11。
2. 3.12（`%TEMP%\rb-m10b-spike` venv，未动）+ 官方 interrupt 拓扑：astream 暂停/payload/resume 执行/终态全通。
3. 3.12 + **astream_events**（chat.py 同款映射）：暂停与 resume 全通 → 现有事件映射零重写。
