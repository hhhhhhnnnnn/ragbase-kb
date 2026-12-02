/** POST SSE 客户端：解析器为纯函数（vitest 钉死），postSSE 只管 fetch/流/中断。 */
import { mergeHeaders, notifyUnauthorized, readApiError } from './api/client'

export type SSEEvent = { event: string; data: unknown }

/** 解析一段网络 chunk + 上次遗留缓冲 → 完整事件列表 + 新缓冲。
 *
 * 规则（SSE 规范 + sse-starlette 实际行为）：
 * - `\n\n`（规范为 `\r\n\r\n`，先归一化）分帧
 * - `event:`/`data:` 字段；值前导一个空格剥掉；`:` 开头是注释/ping，忽略
 * - 无 `event:` 字段默认 "message"；无 `data:` 的帧丢弃
 * - data 先 JSON.parse，失败保原字符串
 */
export function parseSSEChunk(text: string, buffer: string): {
  events: SSEEvent[]
  rest: string
} {
  const combined = (buffer + text).replace(/\r\n/g, '\n')
  const frames = combined.split('\n\n')
  const rest = frames.pop() ?? ''
  const events: SSEEvent[] = []
  for (const frame of frames) {
    let event = 'message'
    const dataLines: string[] = []
    for (const line of frame.split('\n')) {
      if (line.startsWith(':')) continue
      const idx = line.indexOf(':')
      if (idx === -1) continue
      const field = line.slice(0, idx).trim()
      let value = line.slice(idx + 1)
      if (value.startsWith(' ')) value = value.slice(1)
      if (field === 'event') event = value
      else if (field === 'data') dataLines.push(value)
    }
    if (dataLines.length === 0) continue
    const raw = dataLines.join('\n')
    let data: unknown = raw
    try {
      data = JSON.parse(raw)
    } catch {
      /* 保原字符串 */
    }
    events.push({ event, data })
  }
  return { events, rest }
}

/** POST 并逐事件回调；AbortSignal 中断即停（RF#3）；非 2xx 抛 ApiError。 */
export async function postSSE(
  url: string,
  body: unknown,
  opts: { onEvent: (e: SSEEvent) => void; signal?: AbortSignal },
): Promise<void> {
  const resp = await fetch(url, {
    method: 'POST',
    headers: mergeHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(body),
    signal: opts.signal,
  })
  if (resp.status === 401) notifyUnauthorized()
  if (!resp.ok) throw await readApiError(resp)
  if (!resp.body) throw new Error('响应无流主体')

  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let rest = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    // stream:true 保证多字节 UTF-8 在 chunk 边界被正确拼接
    const { events, rest: next } = parseSSEChunk(decoder.decode(value, { stream: true }), rest)
    rest = next
    for (const e of events) opts.onEvent(e)
  }
}
