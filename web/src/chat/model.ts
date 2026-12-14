/** 统一消息模型：流式路径（reduceEvent 折叠 SSE 事件）与历史回读（fromHistory）共用，
 *  ChatPage 与渲染组件只认这一个类型（设计 §6-3）。 */

export type Ref = {
  chunk_id: number
  file_id: number
  filename: string
  title?: string | null
  score?: number | null
}

export type ToolCall = {
  name: string
  arguments: Record<string, unknown>
  /** 历史行没有 result——后端 tool_calls_json 只存 {name, arguments}（设计 §9-1） */
  result?: string
}

/** M10b-5：approval_required 帧携带的待审批工具调用（后端 payload.calls） */
export type ApprovalCall = {
  name: string
  arguments: Record<string, unknown>
  id?: string
}

export type StreamWarning = { server: string; detail: string }

export type ChatMessage = {
  role: 'user' | 'assistant'
  content: string
  refs?: Ref[]
  toolCalls?: ToolCall[]
  warnings?: StreamWarning[]
  noHit?: boolean
  error?: string
  /** M10b-5：approval_required 挂起的待审批卡（裁决发起 resume 时经 clearApproval 清掉） */
  pendingApproval?: ApprovalCall[] | null
  /** done 后到达的一切事件被忽略（RF#4） */
  _done?: boolean
}

type Ev = { event: string; data: unknown }

/** 把一个 SSE 事件折叠进当前助手消息。调用方用 seed {role:'assistant', content:''} 起步。 */
export function reduceEvent(cur: ChatMessage, ev: Ev): ChatMessage {
  if (cur._done) return cur
  const d = (ev.data ?? {}) as Record<string, unknown>
  switch (ev.event) {
    case 'delta':
      return { ...cur, content: cur.content + String(d.text ?? '') }
    case 'refs':
      return { ...cur, refs: Array.isArray(d.refs) ? (d.refs as Ref[]) : [] }
    case 'no_hit':
      return { ...cur, noHit: true }
    case 'tool_call': {
      const toolCalls = [
        ...(cur.toolCalls ?? []),
        { name: String(d.name ?? ''), arguments: (d.args ?? {}) as Record<string, unknown> },
      ]
      return { ...cur, toolCalls }
    }
    case 'tool_result': {
      const toolCalls = [...(cur.toolCalls ?? [])]
      // 结果按调用顺序到达：挂到第一个同名且未挂结果的调用上
      for (let i = 0; i < toolCalls.length; i++) {
        if (toolCalls[i].name === d.name && toolCalls[i].result === undefined) {
          toolCalls[i] = { ...toolCalls[i], result: String(d.result ?? '') }
          break
        }
      }
      return { ...cur, toolCalls }
    }
    case 'mcp_warning': {
      const warnings = [
        ...(cur.warnings ?? []),
        { server: String(d.server ?? ''), detail: String(d.detail ?? '') },
      ]
      return { ...cur, warnings }
    }
    case 'error':
      return { ...cur, error: String(d.detail ?? '未知错误') }
    case 'approval_required':
      // M10b-3/4 帧序：approval_required + done(pending_approval) 后即断流——
      // 卡挂到当前气泡上并按 done 收尾（resume 流经 clearApproval 清卡后续跑）
      return {
        ...cur,
        pendingApproval: Array.isArray(d.calls) ? (d.calls as ApprovalCall[]) : [],
        _done: true,
      }
    case 'done':
      return { ...cur, _done: true }
    default:
      return cur
  }
}

export type HistoryRow = {
  id: number
  role: string
  content: string
  refs_json: Ref[] | null
  tool_calls_json: Array<{ name: string; arguments: Record<string, unknown> }> | null
}

/** messages API 行 → 统一模型（历史态无工具结果、无当轮警告）。 */
export function fromHistory(rows: HistoryRow[]): ChatMessage[] {
  return rows.map((r) => {
    if (r.role !== 'assistant') return { role: 'user' as const, content: r.content }
    const msg: ChatMessage = { role: 'assistant', content: r.content, _done: true }
    if (r.refs_json && r.refs_json.length > 0) msg.refs = r.refs_json
    if (r.tool_calls_json && r.tool_calls_json.length > 0) {
      msg.toolCalls = r.tool_calls_json.map((t) => ({ name: t.name, arguments: t.arguments }))
    }
    return msg
  })
}

/** M10b-5：用户发起裁决（resume）时清掉待审卡——同时重开消息流：
 * approval_required 曾按 done 收尾（RF#4 会忽略迟到事件），resume 的事件必须
 * 继续折叠进同一条消息（单气泡），故 _done 一并复位。 */
export function clearApproval(cur: ChatMessage): ChatMessage {
  return cur.pendingApproval == null && !cur._done
    ? cur
    : { ...cur, pendingApproval: null, _done: false }
}
