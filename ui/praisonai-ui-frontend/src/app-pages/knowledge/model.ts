/**
 * Knowledge page data (ragbase two-level model, frontend-kb-users-pages):
 * pure functions (app-pages.test.tsx) — kb rows from GET /api/v1/kb, file
 * rows from GET /api/v1/kb/{name}/files, hits from POST …/search, the L2
 * similarity bar, and the shared text helpers (file kinds, byte sizes,
 * marked snippets) the two-level page and the search view both use.
 *
 * The upstream flat single-store layer (KnowledgeRow/knowledgeRows,
 * storeStatus, uploadError, the 0..1 relevance) is gone: ragbase is
 * multi-kb, per-user, and its FAISS score is an L2 distance.
 */
import { toMs } from '../shared'

const str = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : null)
const obj = (v: unknown) => (v && typeof v === 'object' ? (v as Record<string, unknown>) : {})
const FILE_TYPES: Record<string, string> = { pdf: 'PDF', md: 'Markdown', markdown: 'Markdown', txt: 'Text file', csv: 'CSV', json: 'JSON', doc: 'Word', docx: 'Word', html: 'HTML' }

export function fileType(filename: string | null): string {
  if (!filename) return 'Text'
  const ext = /\.([a-z0-9]+)$/i.exec(filename)?.[1]?.toLowerCase()
  return ext ? (FILE_TYPES[ext] ?? ext.toUpperCase()) : 'File'
}

export function formatBytes(n: number): string {
  return n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`
}

export interface Segment {
  text: string
  hit: boolean
}

const terms = (query: string) => [...new Set(query.toLowerCase().split(/\s+/).filter((t) => t.length > 1))]

/** `text` split into segments, the query's words marked. */
export function marked(text: string, query: string): Segment[] {
  const ts = terms(query)
  if (!ts.length || !text) return text ? [{ text, hit: false }] : []
  const re = new RegExp(`(${ts.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi')
  return text.split(re).filter(Boolean).map((part) => ({ text: part, hit: ts.includes(part.toLowerCase()) }))
}

/** About `size` characters of `text` around the first match, its matches marked. */
export function snippet(text: string, query: string, size = 160): Segment[] {
  const flat = text.replace(/\s+/g, ' ').trim()
  const at = Math.min(...terms(query).map((t) => flat.toLowerCase().indexOf(t)).filter((i) => i >= 0), Number.POSITIVE_INFINITY)
  const start = Number.isFinite(at) ? Math.max(0, at - Math.floor(size / 3)) : 0
  let part = flat.slice(start, start + size)
  if (start > 0) part = `…${part.replace(/^\S*\s/, '')}`
  if (start + size < flat.length) part = `${part.replace(/\s\S*$/, '')}…`
  return marked(part, query)
}

// ── ragbase（frontend-kb-users-pages Task 7）：多库两级模型的数据层 ──

export interface KbRow {
  id: number
  name: string
  description: string
  embedModel: string
  fileCount: number
  created: number
}

const list = (body: unknown, keys: string[]): unknown[] => {
  if (Array.isArray(body)) return body
  const b = obj(body)
  for (const k of keys) if (Array.isArray(b[k])) return b[k]
  return []
}

const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0)

/** GET /api/v1/kb → 库列表行（容裸数组与 {items:[…]}）。 */
export function kbRows(body: unknown): KbRow[] {
  return list(body, ['items']).flatMap((raw): KbRow[] => {
    const e = obj(raw)
    const id = typeof e.id === 'number' ? e.id : Number.NaN
    if (!Number.isFinite(id)) return []
    return [{
      id,
      name: str(e.name) ?? '',
      description: str(e.description) ?? '',
      embedModel: str(e.embed_model) ?? '',
      fileCount: num(e.file_count),
      created: toMs(e.create_time),
    }]
  })
}

const FILE_STATUS: Record<string, { label: string; tone: KbFileTone }> = {
  success: { label: '已索引', tone: 'ok' },
  failed: { label: '索引失败', tone: 'bad' },
  processing: { label: '索引中', tone: 'warn' },
  pending: { label: '等待索引', tone: 'idle' },
}

export type KbFileTone = 'ok' | 'warn' | 'bad' | 'idle'

/** status 译成页面语言；未知值原样显示，不编词。 */
export function fileStatus(status: string): { label: string; tone: KbFileTone } {
  return FILE_STATUS[status] ?? { label: status, tone: 'idle' }
}

// ragbase P1（async-ingest）：后端上传立即返回 pending，索引在后台执行——
// 存在非终态行时页面需要轮询；全部终态（含 failed）即停。
export function shouldPoll(rows: readonly FileRow[]): boolean {
  return rows.some((r) => r.status === 'pending' || r.status === 'processing')
}

// ragbase P1 终审 I5（设计 §4：无自动恢复 → 60s 过期提示）：轮询持续超过
// 限制仍未终态（进程崩溃/重启后注册表丢失）→ 页面提示手动重新索引。
export function isStalePolling(pollingSince: number | null, now: number, limitMs = 60_000): boolean {
  return pollingSince != null && Number.isFinite(pollingSince) && now - pollingSince > limitMs
}

export interface FileRow {
  id: number
  filename: string
  status: string
  statusLabel: string
  tone: KbFileTone
  failed: boolean
  chunks: number
  error: string | null
  created: number
}

/** GET /api/v1/kb/{name}/files → 文档列表行（容裸数组与 {files:[…]}）。 */
export function fileRows(body: unknown): FileRow[] {
  return list(body, ['files']).flatMap((raw): FileRow[] => {
    const e = obj(raw)
    const id = typeof e.id === 'number' ? e.id : Number.NaN
    if (!Number.isFinite(id)) return []
    const status = str(e.status) ?? ''
    const info = fileStatus(status)
    return [{
      id,
      filename: str(e.filename) ?? '',
      status,
      statusLabel: info.label,
      tone: info.tone,
      failed: info.tone === 'bad',
      chunks: num(e.chunk_count),
      error: str(e.error_msg),
      created: toMs(e.create_time),
    }]
  })
}

export interface Hit {
  chunkId: number
  fileId: number
  filename: string
  content: string
  score: number
}

/** POST /api/v1/kb/{name}/search → 检索命中（容 {results:[…]} 与裸数组）。 */
export function searchHits(body: unknown): Hit[] {
  return list(body, ['results']).flatMap((raw): Hit[] => {
    const e = obj(raw)
    const chunkId = typeof e.chunk_id === 'number' ? e.chunk_id : Number.NaN
    if (!Number.isFinite(chunkId)) return []
    return [{
      chunkId,
      fileId: num(e.file_id),
      filename: str(e.filename) ?? '',
      content: typeof e.content === 'string' ? e.content : '',
      score: num(e.score),
    }]
  })
}

/**
 * FAISS L2 距离（越小越相关）→ 视觉百分比：1/(1+d)，仅作条形显示与排序观感，
 * 不是概率。null/负值没有可显示的距离 → null。
 */
export function similarityPct(score: number | null): number | null {
  return score == null || score < 0 ? null : Math.round(100 / (1 + score))
}
