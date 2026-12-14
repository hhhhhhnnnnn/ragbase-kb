# M10b 工具审批（interrupt 审批）设计文档

> 状态：待用户批准。批准后按 docs/plans/2026-12-08-ragbase-m10b-approval.md 实施。
> 上游权威：docs/specs/2026-12-02-v2-backend-design.md（Builder 裁定 2：approval_tools 默认空、v2 不建 /chat/resume——本设计即裁定 2 预留的挂载点的完整实现，/chat/resume 在本里程碑落地）。

## 1. 目标与非目标

**目标**：`approval_tools` 名单内的工具调用，模型发起后不立即执行——图在审批节点经 LangGraph `interrupt()` 暂停；前端弹出审批卡（批准/拒绝）；用户裁决后经 `POST /api/v1/chat/resume` 续跑同一轮对话，全程 SSE 事件协议与现有前端兼容（新增一种事件）。

**非目标（M10b v1）**：逐 call 粒度裁决（本轮为整批全批/全拒）；审批超时自动拒绝；多管理员协同审批；审批历史审计表。

## 2. 已实测钉死的技术地基（2026-12-08 spike，全部通过）

| 结论 | 证据 |
|---|---|
| interrupt/resume 官方模式在 **async 节点 + astream_events** 下全链路工作 | 3.12 venv 实测：round1 流正常结束、`aget_state.next=('approve',)` 且 payload 完整；`Command(resume=)` 续跑到终态，模型流事件照常 |
| **Python 3.10 的 async 路径不支持 interrupt**：langgraph `get_config()` 源码明示 "Python 3.11 or later required to use this in an async context"；3.10 下手动补 contextvar 可发起 interrupt 但 **resume 重放不消费**（复测 3.12 同探针：原生全通） | spike 探针 ×3 |
| Python 3.12 已安装（py 启动器默认）且项目 `pip install -e ".[dev]"` 干净、全套依赖可用 | 临时 venv 实测 exit 0 |
| 现有 chat.py 的 `astream_events(v2)` 事件映射**无需重写**：interrupt 下流自然结束、resume 经同一映射续跑 | 3.12 实测 |
| 持久化 checkpointer 必须换回：待审批状态要跨请求/跨时刻存活（用户可能数分钟后才裁决） | 设计推导（V2-5 已备案换回点在 `get_checkpointer()` 一处） |

## 3. 运行时升级（前置）：venv 3.10 → 3.12

- 重建 `.venv`（`py -3.12 -m venv .venv` + `pip install -e ".[dev]"`）；3.12 在 requires-python（≥3.10,<3.13）范围内，全部依赖有 cp312 wheel。
- 全量回归钉住（119 项 pytest + vitest 29 + build）；README「安装」节注明建议 3.12。
- 备案：spike 探针脚本与结论进 ledger。

## 4. 图与审批语义

```
agent → route ─┬→ tools（无审批命中，现状不变）→ route_after_tools → agent/finish
               ├→ approve（命中 approval_tools）──┐
               └→ END                              │
                    approve: interrupt(payload)    │ 用户裁决（approve/reject）
                    approve → agent ←──────────────┘
```

- `route` 条件缝语义升级：命中 `approval_tools` 不再"拒绝即跳过"（V2-6 终审 M-2 的占位行为删除），改为进入 `approve` 节点。默认 `approval_tools=[]` 时永远走 tools，行为与现状逐字节一致。
- `approve` 为 **async 节点**（interrupt 的 async 路径必须；3.12 已验证）。节点体：
  1. 取最后一条 AIMessage 的 tool_calls；
  2. `decision = interrupt({"calls": [{name, arguments, id}], ...快照字段（见 §6）})`；
  3. 按 `decision.action` 分支：`approve` → 逐 call 真实执行（复用 ToolNode 同款调用，config 透传）→ 每个工具一条 ToolMessage（成功结果 / 失败文本，v1 纪律：工具失败不抛，模型可见）；`reject` → 每个待审批 call 一条 ToolMessage("用户拒绝了该工具调用")；
  4. 返回 messages → 回 agent 继续循环。
- **批量语义（v1 裁定）**：一次 interrupt 携带该轮全部命中审批的 call；用户整批批准或整批拒绝。模型多轮工具循环中可能多次进入 approve（每轮一次 interrupt），前端按流内顺序逐个呈现。
- 待审批轮的工具 **不产生** `tool_call`/`tool_result` SSE 帧（未执行不记账）；批准后 resume 流里照常产生。

## 5. SSE 事件契约与 resume 协议

**新增事件（帧序位置：所有流内容之后、done 之前）**：

| 事件 | data 形状 | 说明 |
|---|---|---|
| `approval_required` | `{"calls": [{"name", "arguments", "id"}, ...], "conversation_id": <int>}` | 图已暂停；前端渲染审批卡。此后仍发 `done {"message_id": null, "pending_approval": true}`（done 恒末帧纪律不破；新增字段前端向后兼容） |

**`POST /api/v1/chat/resume`**（body：`{"conversation_id": int, "decision": "approve"|"reject"}`）：
- 归属校验同 chat（ensure_conv_owner，开流前拒绝）；会话无 pending interrupt → **409**；decision 非法 → 422。
- SSE 输出与 chat 完全同协议（delta/tool_call/tool_result/refs/no_hit/mcp_warning/error/done）；`done` 恒末帧。
- 实现要点：graph input = `Command(resume={"action": decision})`，同一 `thread_id=conversation.id`；**不做 RemoveMessage 重置**（会抹掉待审轮）；不落新 user 行；不重新 assemble（历史从 checkpoint 续）。
- 待审轮被放弃的语义：同会话发起新一轮 chat 时 RemoveMessage 全量重置会自然作废 pending interrupt（等待中的审批静默失效，无需清理任务）——备案为预期行为。

## 6. 跨请求累计与落库（单行合并）

轮 = 可能跨两个请求（发起 → 中断；resume → 完成），但 **assistant 落库仍为一行**（前端单气泡，历史完整）：

- **content / tool_calls_json**：resume 完成时从**最终图状态重建**——`aget_state().values["messages"]` 中全部 AIMessage：`content = "".join(各 AIMessage.content)`（与流式 delta 累计逐字等价，已推导并会被测试钉死）、`tool_calls_json = 顺序展平全部 tool_calls`。
- **refs_json**：kb_search 的 hits 闭包只活在发起请求 → approve 节点闭包在 interrupt payload 里携带 `refs_snapshot`（= `to_refs(hits_out)`，approve 节点由 chat.py 按请求构建、天然访问 hits_out）→ resume 从 checkpoint payload 恢复，与 resume 侧新发生的 kb_search hits 合并（最后一次胜出语义不变）。
- 失败/断连兜底：resume 请求同样走 finally 三纪律（部分回答落库、GeneratorExit 保存）；发起请求侧中断时**不落 assistant 行**（轮未完成，done message_id=null 已表达）。

## 7. 持久化 checkpointer 换回

- `lifespan` 启动时构造 `AsyncSqliteSaver(aiosqlite.connect(data/checkpoints.db))`（此刻在事件循环内——V2-5 发现的构造约束）并安装为进程单例；关闭时收尾。`get_checkpointer()`：已安装则返回持久实例，未安装（单元测试/脚本）回落 InMemorySaver（测试 tmp root 隔离语义不变）。
- 删除会话清理改异步路径：`DELETE /api/v1/conversations/{id}` 端点改 async，`await adelete_thread(...)`（沿用"尽力清理，失败只告警"纪律）。
- 备案：待审轮的 checkpoint 因此跨进程存活；服务重启后 resume 仍可完成（checkpoint 恢复）。

## 8. 前端（第一次破"零改动"，最小面）

- `web/src/chat/model.ts`：reducer 新增 `approval_required` case → 消息态挂 `pendingApproval`（calls 列表）；`done` 透传 `pending_approval`。
- `ChatPage`：pendingApproval 渲染审批卡（工具名+参数，批准/拒绝两钮，纸感浅色风格）→ 点击后 POST `/chat/resume` 续接同一消息流（复用现有 SSE 消费管线）；审批卡在收到首个后续帧后收敛。
- 前端测试：reducer case + 审批卡渲染 vitest。

## 9. 安全与隔离

- resume 归属校验、开流前拒绝与 chat 一致；审批执行的工具仍走既有工具体系（无新增权限面）。
- `approval_required` 不含工具结果（结果在批准后才有）；拒绝路径 ToolMessage 只写"用户拒绝"，不回显审批人身份（单用户视角，M9 语义不变）。

## 10. 验收标准

1. `approval_tools=["web_search"]` 时：发起 → `approval_required` 帧 → `done{pending_approval:true}` → resume approve → `tool_result` → 最终 delta → `done{message_id}`；assistant 单行落库且 tool_calls_json 含被批工具、content 为两段拼接。
2. reject 路径：ToolMessage=拒绝文本进图，模型基于拒绝作答。
3. 放弃轮：中断后直接发起新一轮 chat，旧 pending 静默作废，新轮正常。
4. 无 pending 时 resume → 409；跨用户 resume → 404；非法 decision → 422。
5. `approval_tools=[]` 时全量既有测试不变绿-to-绿；全门禁（pytest/vitest/build）通过；实机验收矩阵（批准/拒绝/放弃/重启后续跑）。

## 11. 风险与已接受的限制

- refs 跨中断合并依赖 payload 快照（已验证机制）；若 approve 节点在无 hits 时中断，payload 为空列表——正常。
- 前端旧版本收到 `approval_required` 会忽略（reducer default），该轮无法审批——前端与后端同仓同发布，可接受；备案。
- `AsyncSqliteSaver` 绑定 lifespan 事件循环：单元测试回落 InMemorySaver，不触该路径（V2-5 已验证的约束）。
- （终审 M-5 备案）待审批状态只活在流式响应内：刷新页面审批卡即丢失，该轮作废（发起新一轮同样自动作废；resume 端点会以 409 拒绝无 pending 的线程）。经 API 直接 resume 未消费的 pending 轮 = 未来增强，不在 M10b 范围。
