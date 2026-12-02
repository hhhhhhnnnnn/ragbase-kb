import { afterEach, describe, expect, it, vi } from 'vitest'
import { parseSSEChunk, postSSE } from './sse'

describe('parseSSEChunk', () => {
  it('parses complete frames into events', () => {
    const text = 'event: delta\ndata: {"text":"你"}\n\nevent: done\ndata: {"message_id":7}\n\n'
    const { events, rest } = parseSSEChunk(text, '')
    expect(events).toEqual([
      { event: 'delta', data: { text: '你' } },
      { event: 'done', data: { message_id: 7 } },
    ])
    expect(rest).toBe('')
  })

  it('parses events split across chunks without losing or duplicating (RF#1)', () => {
    const first = parseSSEChunk('event: delta\nda', '')
    expect(first.events).toEqual([])
    expect(first.rest).not.toBe('')
    const second = parseSSEChunk('ta: {"text":"a"}\n\n', first.rest)
    expect(second.events).toEqual([{ event: 'delta', data: { text: 'a' } }])
    expect(second.rest).toBe('')
  })

  it('defaults event name to message and keeps raw string when data is not JSON', () => {
    const { events } = parseSSEChunk('data: plain text\n\n', '')
    expect(events).toEqual([{ event: 'message', data: 'plain text' }])
  })

  it('ignores comment/ping lines (sse-starlette keepalive)', () => {
    const { events } = parseSSEChunk(': ping\n\nevent: delta\ndata: "x"\n\n', '')
    expect(events).toEqual([{ event: 'delta', data: 'x' }])
  })

  it('normalizes CRLF separators (SSE spec uses \\r\\n)', () => {
    const { events } = parseSSEChunk('event: delta\r\ndata: "y"\r\n\r\n', '')
    expect(events).toEqual([{ event: 'delta', data: 'y' }])
  })

  it('keeps trailing partial frame in rest for next call', () => {
    const { events, rest } = parseSSEChunk('event: refs\ndata: {"refs":[]}\n\nevent: do', '')
    expect(events).toHaveLength(1)
    expect(rest).toBe('event: do')
  })
})

describe('postSSE 鉴权头 (M7)', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('存有令牌时 fetch 附带 Authorization: Bearer', async () => {
    vi.stubGlobal('localStorage', { getItem: () => 'tk-2', setItem: vi.fn() })
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      body: { getReader: () => ({ read: async () => ({ done: true }) }) },
    } as unknown as Response)
    vi.stubGlobal('fetch', fetchMock)
    await postSSE('/api/v1/chat', {}, { onEvent: () => {} })
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tk-2')
    expect((init.headers as Record<string, string>)['Content-Type']).toBe('application/json')
  })
})
