import type { HistoryRow } from '../chat/model'
import { apiFetch } from './client'

export type Conversation = {
  id: number
  title: string
  kb_id: number | null
  create_time: string
}

export type MessageRow = HistoryRow & { conversation_id: number; create_time: string }

export function listConversations(): Promise<Conversation[]> {
  return apiFetch<Conversation[]>('/api/v1/conversations')
}

export function createConversation(body: { kb_name?: string | null; title?: string }): Promise<Conversation> {
  return apiFetch<Conversation>('/api/v1/conversations', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

/** 变更会话绑定的知识库：kbName=null = 解绑（闲聊） */
export function updateConversationBinding(cid: number, kbName: string | null): Promise<Conversation> {
  return apiFetch<Conversation>(`/api/v1/conversations/${cid}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kb_name: kbName }),
  })
}

export function getMessages(cid: number): Promise<MessageRow[]> {
  return apiFetch<MessageRow[]>(`/api/v1/conversations/${cid}/messages`)
}

export function deleteConversation(cid: number): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(`/api/v1/conversations/${cid}`, { method: 'DELETE' })
}
