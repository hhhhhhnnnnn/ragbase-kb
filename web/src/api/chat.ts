import { postSSE, type SSEEvent } from '../sse'

export type ChatMode = 'rag' | 'agent' | 'agent_with_kb'

export type ResumeDecision = 'approve' | 'reject'

/** POST SSE 流式问答；事件契约见后端 chat_service / agent_service。 */
export function streamChat(
  body: { conversation_id: number; query: string; mode: ChatMode },
  opts: { onEvent: (e: SSEEvent) => void; signal?: AbortSignal },
): Promise<void> {
  return postSSE('/api/v1/chat', body, opts)
}

/** M10b-4：待审轮裁决续跑（approve=执行被扣住的工具 / reject=回灌拒绝文本）。 */
export function resumeChat(
  body: { conversation_id: number; decision: ResumeDecision },
  opts: { onEvent: (e: SSEEvent) => void; signal?: AbortSignal },
): Promise<void> {
  return postSSE('/api/v1/chat/resume', body, opts)
}
