/**
 * REST helpers for the chat page. Same endpoints as views/chat.js:
 *   sessions  GET /api/sessions (falls back to GET /sessions)
 *   rename    PATCH /sessions/{id} {title}
 *   delete    DELETE /sessions/{id}
 *   agents    GET /agents, merged with GET /api/agents/definitions
 *   starters  GET /starters (the greeting, POST /welcome, is in welcome.ts)
 * Requests go through window.fetch, which the shell / legacy runtime wraps
 * with the gateway token when one is stored.
 */
import type { AiuiStarter } from './useAiuiRuntime'
import type { AgentIdentity } from './agentIdentity'

export interface ChatSession {
  id: string
  title: string
  /** True when the server had no title and `title` is a fallback. */
  untitled: boolean
  agent?: string
  platform?: string
  updatedAt?: number
  /** ragbase P1：绑定的知识库（/api/sessions 行携带；未绑定 null）。 */
  kbId?: number | null
  kbName?: string | null
  /** ragbase 工具权限三档（tool-permission-mode）：/api/sessions 行回显会话列值。 */
  toolMode?: 'view' | 'ask' | 'allow'
  /** ragbase P4：绑定但悬空/停用（前端「原智能体已删除」灰字）。 */
  agentMissing?: boolean
}

export interface ChatAgent {
  name: string
  description?: string
}

type Json = Record<string, unknown>

const str = (v: unknown): string | undefined => (typeof v === 'string' && v.trim() ? v.trim() : undefined)
const ts = (v: unknown): number | undefined => {
  if (typeof v === 'number' && Number.isFinite(v)) return v < 1e12 ? v * 1000 : v
  if (typeof v === 'string') {
    const t = Date.parse(v)
    return Number.isNaN(t) ? undefined : t
  }
  return undefined
}

async function getJson(url: string): Promise<Json | Json[] | null> {
  const res = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
  if (!res.ok) return null
  return (await res.json()) as Json | Json[]
}

function listOf(data: Json | Json[] | null, key: string): Json[] {
  if (!data) return []
  const raw = Array.isArray(data) ? data : data[key]
  return Array.isArray(raw) ? (raw.filter((x) => x && typeof x === 'object') as Json[]) : []
}

export function normalizeSession(s: Json): ChatSession | null {
  const id = str(s.id) ?? str(s.session_id)
  if (!id) return null
  const platform = str(s.platform)
  const named = str(s.title) ?? str(s.name) ?? str(s.label)
  const title = platform && !named ? platform.charAt(0).toUpperCase() + platform.slice(1) : named
  return {
    id,
    title: title ?? `Chat ${id.slice(0, 8)}`,
    untitled: !title,
    agent: str(s.agent_name) ?? str(s.agent_id) ?? str(s.agent),
    platform,
    updatedAt: ts(s.updated_at) ?? ts(s.created_at),
    kbId: typeof s.kb_id === 'number' ? s.kb_id : null, // ragbase P1
    kbName: str(s.kb_name) ?? null, // ragbase P1
    agentMissing: s.agent_missing === true, // ragbase P4
    toolMode: s.tool_mode === 'view' || s.tool_mode === 'ask' || s.tool_mode === 'allow'
      ? (s.tool_mode as 'view' | 'ask' | 'allow')
      : undefined, // ragbase 工具权限三档
  }
}

export async function fetchSessions(): Promise<ChatSession[]> {
  let data = await getJson('/api/sessions').catch(() => null)
  if (!data) data = await getJson('/sessions')
  const out = listOf(data, 'sessions').map(normalizeSession).filter((s): s is ChatSession => s !== null)
  // newest first; sessions without a timestamp keep the server's order at the end
  return out
    .map((s, i) => ({ s, i }))
    .sort((a, b) => (b.s.updatedAt ?? -Infinity) - (a.s.updatedAt ?? -Infinity) || a.i - b.i)
    .map(({ s }) => s)
}

export async function renameSession(id: string, title: string): Promise<void> {
  const res = await fetch(`/sessions/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify({ title }),
  })
  if (!res.ok) throw new Error(res.status === 404 ? 'This chat no longer exists' : `Rename failed (HTTP ${res.status})`)
}

export async function deleteSession(id: string): Promise<void> {
  const res = await fetch(`/sessions/${encodeURIComponent(id)}`, { method: 'DELETE', credentials: 'same-origin' })
  // 404: already gone (or never persisted) — the outcome the user asked for.
  if (!res.ok && res.status !== 404) throw new Error(`Delete failed (HTTP ${res.status})`)
}

/** ragbase P1：锁定/解除锁定知识库（P2 语义：`kb` 为 null = 不锁定，检索全部知识库）。 */
export async function bindSessionKb(id: string, kb: string | null): Promise<void> {
  const res = await fetch(`/sessions/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify({ kb }),
  })
  if (!res.ok) throw new Error(res.status === 404 ? 'This chat no longer exists' : `锁定失败 (HTTP ${res.status})`)
}

export async function fetchAgents(): Promise<ChatAgent[]> {
  const [registry, defs] = await Promise.all([
    getJson('/agents').catch(() => null),
    getJson('/api/agents/definitions').catch(() => null),
  ])
  const seen = new Set<string>()
  const out: ChatAgent[] = []
  const raw = (d: Json | Json[] | null): unknown[] => {
    const v = Array.isArray(d) ? d : d?.agents
    return Array.isArray(v) ? v : []
  }
  for (const a of [...raw(registry), ...raw(defs)]) {
    const rec = a && typeof a === 'object' ? (a as Json) : null
    const name = typeof a === 'string' ? str(a) : rec ? str(rec.name) ?? str(rec.agent_id) ?? str(rec.id) : undefined
    if (!name || seen.has(name.toLowerCase())) continue
    seen.add(name.toLowerCase())
    out.push({ name, description: rec ? str(rec.description) : undefined })
  }
  return out
}

/** ragbase P4：深链锁定身份（GET /api/v1/agents/by-name/{name}；404/网络错 → null = 悬空回落）。 */
export async function fetchAgentByName(name: string): Promise<AgentIdentity | null> {
  try {
    const res = await fetch(`/api/v1/agents/by-name/${encodeURIComponent(name)}`, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    })
    if (!res.ok) return null
    const p = (await res.json()) as Json
    const n = str(p.name)
    if (!n) return null
    return { name: n, description: str(p.description) ?? '' }
  } catch {
    return null
  }
}

export async function fetchStarters(): Promise<AiuiStarter[]> {
  const data = await getJson('/starters').catch(() => null)
  return listOf(data, 'starters')
    .map((s): AiuiStarter | null => {
      const prompt = str(s.message) ?? str(s.prompt)
      if (!prompt) return null
      const label = str(s.label) ?? str(s.title)
      const icon = str(s.icon)
      return { title: label ?? prompt, label: label && label !== prompt ? prompt : undefined, prompt, ...(icon ? { icon } : {}) }
    })
    .filter((s): s is AiuiStarter => s !== null)
}
