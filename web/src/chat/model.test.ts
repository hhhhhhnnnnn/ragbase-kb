import { describe, expect, it } from 'vitest'
import { clearApproval, fromHistory, reduceEvent, type ChatMessage } from './model'

const seed = (): ChatMessage => ({ role: 'assistant', content: '' })

describe('reduceEvent', () => {
  it('folds a full streaming sequence into one message', () => {
    let m = seed()
    const evs = [
      { event: 'mcp_warning', data: { server: 'fs', detail: '连接失败' } },
      { event: 'delta', data: { text: '我算一下' } },
      { event: 'delta', data: { text: '：' } },
      { event: 'tool_call', data: { name: 'calculator', args: { expression: '1+1' } } },
      { event: 'tool_result', data: { name: 'calculator', result: '1+1 = 2' } },
      {
        event: 'refs',
        data: { refs: [{ chunk_id: 1, file_id: 2, filename: 'a.md', title: null, score: 0.1 }] },
      },
      { event: 'delta', data: { text: ' 答案是 2' } },
      { event: 'done', data: { message_id: 9 } },
    ]
    for (const e of evs) m = reduceEvent(m, e)
    expect(m.content).toBe('我算一下： 答案是 2')
    expect(m.toolCalls).toEqual([
      { name: 'calculator', arguments: { expression: '1+1' }, result: '1+1 = 2' },
    ])
    expect(m.warnings).toEqual([{ server: 'fs', detail: '连接失败' }])
    expect(m.refs?.[0].filename).toBe('a.md')
    expect(m._done).toBe(true)
  })

  it('test_reducer_ignores_events_after_done (RF#4)', () => {
    let m = reduceEvent(seed(), { event: 'done', data: { message_id: 1 } })
    m = reduceEvent(m, { event: 'delta', data: { text: '迟到' } })
    expect(m.content).toBe('')
  })

  it('attaches each tool_result to the first unresolved same-name call', () => {
    let m = seed()
    m = reduceEvent(m, { event: 'tool_call', data: { name: 'web_search', args: { query: 'a' } } })
    m = reduceEvent(m, { event: 'tool_call', data: { name: 'web_search', args: { query: 'b' } } })
    m = reduceEvent(m, { event: 'tool_result', data: { name: 'web_search', result: 'R1' } })
    m = reduceEvent(m, { event: 'tool_result', data: { name: 'web_search', result: 'R2' } })
    expect(m.toolCalls?.map((t) => t.result)).toEqual(['R1', 'R2'])
  })

  it('folds no_hit and error banners', () => {
    let m = seed()
    m = reduceEvent(m, { event: 'no_hit', data: {} })
    m = reduceEvent(m, { event: 'error', data: { detail: 'llm 流式失败' } })
    expect(m.noHit).toBe(true)
    expect(m.error).toBe('llm 流式失败')
  })
})

describe('approval (M10b-5)', () => {
  const calls = [
    { name: 'mcp_fs_write_file', arguments: { path: 'D:/docs/季度报告.md' }, id: 'call_1' },
  ]

  it('approval_required 挂起待审卡并结束该流（迟到事件忽略）', () => {
    let m = seed()
    m = reduceEvent(m, { event: 'delta', data: { text: '我准备写入文件。' } })
    m = reduceEvent(m, { event: 'approval_required', data: { calls, conversation_id: 7 } })
    expect(m.pendingApproval).toEqual(calls)
    expect(m._done).toBe(true) // 后端发完 approval_required + done 即断流
    m = reduceEvent(m, { event: 'delta', data: { text: '迟到' } })
    expect(m.content).toBe('我准备写入文件。')
  })

  it('done(pending_approval) 只收尾，不动待审卡', () => {
    let m = seed()
    m = reduceEvent(m, { event: 'approval_required', data: { calls } })
    m = reduceEvent(m, { event: 'done', data: { message_id: null, pending_approval: true } })
    expect(m._done).toBe(true)
    expect(m.pendingApproval).toEqual(calls)
  })

  it('clearApproval 清卡后，resume 流事件照常折叠进同一消息', () => {
    let m = seed()
    m = reduceEvent(m, { event: 'approval_required', data: { calls } })
    m = clearApproval(m)
    expect(m.pendingApproval).toBeNull()
    m = reduceEvent(m, { event: 'tool_call', data: { name: 'web_search', args: { query: 'x' } } })
    m = reduceEvent(m, { event: 'tool_result', data: { name: 'web_search', result: 'R' } })
    m = reduceEvent(m, { event: 'delta', data: { text: '写好了' } })
    m = reduceEvent(m, { event: 'done', data: { message_id: 5 } })
    expect(m.toolCalls?.[0]).toEqual({ name: 'web_search', arguments: { query: 'x' }, result: 'R' })
    expect(m.content).toBe('写好了')
    expect(m.pendingApproval).toBeNull()
  })

  it('calls 非数组时回退空数组（协议防御）', () => {
    const m = reduceEvent(seed(), { event: 'approval_required', data: { calls: 'oops' } })
    expect(m.pendingApproval).toEqual([])
  })
})

describe('fromHistory', () => {
  it('maps persisted rows (refs + tool_calls, results not persisted)', () => {
    const rows = [
      { id: 1, role: 'user', content: 'q', refs_json: null, tool_calls_json: null },
      {
        id: 2,
        role: 'assistant',
        content: 'a',
        refs_json: [{ chunk_id: 1, file_id: 1, filename: 'g.md', title: null, score: 0.2 }],
        tool_calls_json: [{ name: 'calculator', arguments: { expression: '2' } }],
      },
    ]
    const out = fromHistory(rows)
    expect(out).toHaveLength(2)
    expect(out[0]).toEqual({ role: 'user', content: 'q' })
    expect(out[1].refs?.[0].filename).toBe('g.md')
    expect(out[1].toolCalls).toEqual([{ name: 'calculator', arguments: { expression: '2' } }])
    expect(out[1].toolCalls?.[0].result).toBeUndefined()
  })
})
