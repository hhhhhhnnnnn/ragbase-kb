import { postSSE, type SSEEvent } from '../sse'

export type ChatMode = 'rag' | 'agent' | 'agent_with_kb'

/** POST SSE 流式问答；事件契约见后端 chat_service / agent_service。 */
export function streamChat(
  body: { conversation_id: number; query: string; mode: ChatMode },
  opts: { onEvent: (e: SSEEvent) => void; signal?: AbortSignal },
): Promise<void> {
  return postSSE('/api/v1/chat', body, opts)
}
