import { apiFetch } from './client'

export type Kb = {
  id: number
  name: string
  description: string
  embed_model: string
  create_time: string
}

export function listKbs(): Promise<Kb[]> {
  return apiFetch<Kb[]>('/api/v1/kb')
}

export function createKb(body: {
  name: string
  description?: string
  embed_model: string
}): Promise<Kb> {
  return apiFetch<Kb>('/api/v1/kb', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

/** 后端 KbUpdate：仅允许改 description（extra=forbid）。 */
export function updateKbDescription(name: string, description: string): Promise<Kb> {
  return apiFetch<Kb>(`/api/v1/kb/${encodeURIComponent(name)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ description }),
  })
}

export function deleteKb(name: string): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(`/api/v1/kb/${encodeURIComponent(name)}`, {
    method: 'DELETE',
  })
}

/** 整库重嵌（会更新 kb.embed_model——更换 Embedding 模型的唯一途径）。 */
export function rebuildKb(name: string): Promise<{ ok: boolean; reingested: number }> {
  return apiFetch<{ ok: boolean; reingested: number }>(
    `/api/v1/kb/${encodeURIComponent(name)}/rebuild`,
    { method: 'POST' },
  )
}
