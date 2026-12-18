/**
 * Skills page data (ragbase P3, design §5.2): pure functions over the
 * GET /api/v1/skills payload (SkillOut[]) — card rows with the content size —
 * and the agent skill-list block preview: the same "- name：description"
 * lines the backend injects into the agent system prompt, rendered on the
 * page so the user sees exactly what the agent sees.
 *
 * Theme note (design §7.0): no colours; the page draws through shell tokens
 * and follows theme presets and dark mode.
 */
import { toMs } from '../shared'

const obj = (v: unknown) => (v && typeof v === 'object' ? (v as Record<string, unknown>) : {})
const str = (v: unknown) => (typeof v === 'string' ? v : '')
const bool = (v: unknown) => v === true

export interface SkillRow {
  id: number
  name: string
  description: string
  content: string
  enabled: boolean
  contentChars: number
  updatedMs: number
}

/** Rows from GET /api/v1/skills (SkillOut[]; content itself stays server-side per row edit). */
export function skillRows(payload: unknown): SkillRow[] {
  const list = Array.isArray(payload) ? payload : []
  return list.map((raw): SkillRow => {
    const p = obj(raw)
    const content = str(p.content)
    return {
      id: typeof p.id === 'number' ? p.id : 0,
      name: str(p.name),
      description: str(p.description),
      content,
      enabled: bool(p.enabled),
      contentChars: [...content].length,
      updatedMs: toMs(p.update_time) ?? toMs(p.create_time) ?? 0,
    }
  })
}

/** The agent's skill-list block, verbatim shape: one "- name：description" line per enabled entry's row. */
export function skillListBlock(rows: SkillRow[]): string {
  return rows.map((r) => `- ${r.name}：${r.description}`).join('\n')
}
