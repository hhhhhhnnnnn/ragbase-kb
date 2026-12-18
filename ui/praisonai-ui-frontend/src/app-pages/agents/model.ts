/**
 * Agents page data (ragbase P4, design 2026-12-17): pure functions over the
 * GET /api/v1/agents payloads (AgentOut: own + shared pool rows carrying
 * user_id + mode/kb/skill/mcp selections and render helpers kb_name /
 * skill_names / mcp_names, dangling refs already dropped server-side) plus
 * the create/edit form ⇄ API payload conversion.
 *
 * Mode-conditional fields per the design's "no fake fields" rule:
 * clearInertFields wipes the other branch's fields on mode switch (rag →
 * skills/mcp cleared; agent → kb cleared); the page hides them too, and the
 * wiring only reads the active branch's fields (defense in depth).
 *
 * Theme note: this layer holds no colours; all rendering goes through the
 * shell's tokens, so the page follows theme-preset and dark-mode switches.
 */
import { toMs } from '../shared'

const obj = (v: unknown) => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {})
const bool = (v: unknown) => v === true
const listOf = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string' && !!x) : [])
const intListOf = (v: unknown): number[] | null => {
  if (!Array.isArray(v)) return null
  const out = v.filter((x): x is number => typeof x === 'number' && Number.isFinite(x))
  return out.length === v.length ? out : []
}

export type AgentMode = 'rag' | 'agent'
const MODES: AgentMode[] = ['rag', 'agent']
const modeOf = (v: unknown): AgentMode => ((MODES as string[]).includes(v as string) ? (v as AgentMode) : 'agent')

export interface AgentRow {
  id: number
  /** 0 = admin 共享池（全员可用）；非 0 = 创建者私有。 */
  userId: number
  name: string
  description: string
  systemPrompt: string
  mode: AgentMode
  kbId: number | null
  kbName: string | null
  skillIds: number[]
  skillNames: string[]
  /** null = 全部连接（未配置）；[] = 明确不挂任何 MCP。 */
  mcpIds: number[] | null
  mcpNames: string[]
  enabled: boolean
  created: number
  updated: number
}

/** Rows from GET /api/v1/agents (AgentOut[]); entries without an id are dropped. */
export function agentRows(payload: unknown): AgentRow[] {
  const list = Array.isArray(payload) ? payload : []
  const out: AgentRow[] = []
  for (const raw of list) {
    const p = obj(raw)
    const id = typeof p.id === 'number' ? p.id : 0
    if (!id) continue
    const created = toMs(p.create_time)
    const updated = toMs(p.update_time)
    out.push({
      id,
      userId: typeof p.user_id === 'number' ? p.user_id : 0,
      name: typeof p.name === 'string' && p.name ? p.name : String(id),
      description: typeof p.description === 'string' ? p.description : '',
      systemPrompt: typeof p.system_prompt === 'string' ? p.system_prompt : '',
      mode: modeOf(p.mode),
      kbId: typeof p.kb_id === 'number' ? p.kb_id : null,
      kbName: typeof p.kb_name === 'string' && p.kb_name ? p.kb_name : null,
      skillIds: intListOf(p.skill_ids) ?? [],
      skillNames: listOf(p.skill_names),
      mcpIds: intListOf(p.mcp_ids),
      mcpNames: listOf(p.mcp_names),
      enabled: bool(p.enabled),
      created,
      updated: Number.isFinite(updated) ? updated : created,
    })
  }
  return out
}

// ── create/edit form ⇄ API payload ────────────────────────────────────────

export interface AgentForm {
  name: string
  description: string
  systemPrompt: string
  mode: AgentMode
  /** kb select 的字符串态：'' = 全库融合（null）。 */
  kbId: string
  skillIds: number[]
  /** null = 全部连接（多选框全亮）；[] = 明确不挂。 */
  mcpIds: number[] | null
  enabled: boolean
}

export function emptyForm(): AgentForm {
  return { name: '', description: '', systemPrompt: '', mode: 'agent', kbId: '', skillIds: [], mcpIds: null, enabled: true }
}

/** The edit dialog's initial value from a row. */
export function rowToForm(row: AgentRow): AgentForm {
  return {
    name: row.name,
    description: row.description,
    systemPrompt: row.systemPrompt,
    mode: row.mode,
    kbId: row.kbId === null ? '' : String(row.kbId),
    skillIds: [...row.skillIds],
    mcpIds: row.mcpIds === null ? null : [...row.mcpIds],
    enabled: row.enabled,
  }
}

/**
 * 切模式清空另一分支字段（spec「模式条件字段」——表单纪律保证不存假值）：
 * rag → skill/mcp 清空、kb 保留；agent → kb 清空、skill/mcp 保留。
 */
export function clearInertFields(form: AgentForm, mode: AgentMode = form.mode): AgentForm {
  if (mode === 'rag') return { ...form, mode, skillIds: [], mcpIds: null }
  return { ...form, mode, kbId: '' }
}

/** Form state → POST payload（AgentCreate；模式分支只写各自字段）。 */
export function toCreateBody(form: AgentForm): Record<string, unknown> {
  return {
    name: form.name.trim(),
    description: form.description.trim(),
    system_prompt: form.systemPrompt.trim(),
    mode: form.mode,
    kb_id: form.mode === 'rag' && form.kbId ? Number(form.kbId) : null,
    skill_ids: form.mode === 'agent' ? [...form.skillIds] : [],
    mcp_ids: form.mode === 'agent' ? (form.mcpIds === null ? null : [...form.mcpIds]) : [],
    enabled: form.enabled,
  }
}

/** Form state → PUT payload（AgentUpdate 全字段可选——编辑总是全量提交）。 */
export function toUpdateBody(form: AgentForm): Record<string, unknown> {
  return toCreateBody(form)
}

/** The form's required fields are valid (name carries the whole gate). */
export function formComplete(form: AgentForm): boolean {
  return form.name.trim() !== ''
}

/** One line for the card: the description, else the first line of the persona. */
export function summaryOf(row: Pick<AgentRow, 'description' | 'systemPrompt'>): string {
  return (row.description || row.systemPrompt).split('\n')[0]
}

/** Tile text: latin words → initials ("Research bot" → "RB"); CJK → first two chars. */
export function monogram(name: string): string {
  const words = name.split(/[\s_-]+/).filter(Boolean)
  const latin = words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '?')[0]
  if (/^[A-Za-z]+$/.test(latin)) return latin.toUpperCase()
  const cjk = name.replace(/[\s_-]+/g, '').slice(0, 2)
  return cjk || '?'
}
