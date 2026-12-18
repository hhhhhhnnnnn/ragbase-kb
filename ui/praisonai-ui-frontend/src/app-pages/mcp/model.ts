/**
 * MCP page data (ragbase P3, design §5.1): pure functions over the
 * GET /api/v1/mcp payloads — the admin view (McpConnectionOut: carries
 * url/command/args_json/headers_json/env_json/cwd) vs the redacted public
 * view (McpConnectionPublic: server_name/transport/timeout/enabled/description
 * only, redaction guaranteed by the backend) — plus the create/edit form ⇄
 * API payload conversion. Transport-conditional fields per the MCP schemas:
 * stdio → command/args/cwd/env; sse & streamable_http → url/headers.
 *
 * Theme note (design §7.0): this layer holds no colours; all rendering goes
 * through the shell's tokens, so the page follows theme-preset and dark-mode
 * switches.
 */

const obj = (v: unknown) => (v && typeof v === 'object' ? (v as Record<string, unknown>) : {})
const num = (v: unknown, fallback = 30) => (typeof v === 'number' && Number.isFinite(v) ? v : fallback)
const bool = (v: unknown) => v === true
const mapOf = (v: unknown): Record<string, string> | undefined => {
  const o = obj(v)
  if (!o || Array.isArray(o)) return undefined
  const out: Record<string, string> = {}
  for (const [k, val] of Object.entries(o)) if (typeof val === 'string') out[k] = val
  return out
}
const listOf = (v: unknown): string[] | undefined => {
  if (!Array.isArray(v)) return undefined
  return v.filter((x): x is string => typeof x === 'string')
}

export type McpTransport = 'stdio' | 'sse' | 'streamable_http'
const TRANSPORTS: McpTransport[] = ['stdio', 'sse', 'streamable_http']
const transportOf = (v: unknown): McpTransport => {
  const s = typeof v === 'string' && (TRANSPORTS as string[]).includes(v) ? (v as McpTransport) : 'stdio'
  return s
}

export interface McpRow {
  id: number
  serverName: string
  transport: McpTransport
  enabled: boolean
  description: string
  timeout: number
  /** admin view (McpConnectionOut) — the redacted public view never sets these. */
  admin: boolean
  url?: string
  command?: string
  args?: string[]
  headers?: Record<string, string>
  env?: Record<string, string>
  cwd?: string
}

/** Rows from GET /api/v1/mcp: admin sees McpConnectionOut, others McpConnectionPublic. */
export function mcpRows(payload: unknown): McpRow[] {
  const list = Array.isArray(payload) ? payload : []
  return list.map((raw): McpRow => {
    const p = obj(raw)
    // The admin view always carries `command` (nullable) — its presence marks the view.
    const admin = 'command' in p
    const row: McpRow = {
      id: typeof p.id === 'number' ? p.id : 0,
      serverName: typeof p.server_name === 'string' ? p.server_name : '',
      transport: transportOf(p.transport),
      enabled: bool(p.enabled),
      description: typeof p.description === 'string' ? p.description : '',
      timeout: num(p.timeout),
      admin,
    }
    if (admin) {
      row.url = typeof p.url === 'string' && p.url ? p.url : undefined
      row.command = typeof p.command === 'string' && p.command ? p.command : undefined
      row.args = listOf(p.args_json)
      row.headers = mapOf(p.headers_json)
      row.env = mapOf(p.env_json)
      row.cwd = typeof p.cwd === 'string' && p.cwd ? p.cwd : undefined
    }
    return row
  })
}

// ── create/edit form ⇄ API payload ────────────────────────────────────────

export interface McpForm {
  serverName: string
  transport: McpTransport
  command: string
  /** one argument per line */
  argsText: string
  url: string
  /** JSON object text; invalid JSON → undefined payload field for the page to flag */
  headersText: string
  envText: string
  cwd: string
  timeout: number
  enabled: boolean
  description: string
}

export function emptyForm(): McpForm {
  return {
    serverName: '',
    transport: 'stdio',
    command: '',
    argsText: '',
    url: '',
    headersText: '',
    envText: '',
    cwd: '',
    timeout: 30,
    enabled: true,
    description: '',
  }
}

/** Editable form state from a row (the edit dialog's initial value; a public row fills only the visible name/state). */
export function rowToForm(row: McpRow): McpForm {
  return {
    serverName: row.serverName,
    transport: row.transport,
    command: row.command ?? '',
    argsText: (row.args ?? []).join('\n'),
    url: row.url ?? '',
    headersText: row.headers ? JSON.stringify(row.headers) : '',
    envText: row.env ? JSON.stringify(row.env) : '',
    cwd: row.cwd ?? '',
    timeout: row.timeout,
    enabled: row.enabled,
    description: row.description,
  }
}

const jsonOrUndefined = (text: string): Record<string, string> | undefined => {
  const t = text.trim()
  if (!t) return undefined
  try {
    const parsed: unknown = JSON.parse(t)
    return mapOf(parsed)
  } catch {
    return undefined
  }
}

const lines = (text: string): string[] =>
  text.split('\n').map((s) => s.trim()).filter((s) => s.length > 0)

/**
 * Form state → POST payload（含身份字段 server_name/transport）。Only the
 * fields the transport accepts are present on the result (`in` checks hold);
 * empty optional list/map fields become null (explicitly cleared), invalid
 * JSON text becomes undefined so the page can flag the field before sending.
 */
export function toCreateBody(form: McpForm, transport: McpTransport = form.transport): Record<string, unknown> {
  const base: Record<string, unknown> = {
    server_name: form.serverName.trim(),
    transport,
    timeout: num(form.timeout),
    enabled: form.enabled,
    description: form.description.trim(),
  }
  if (transport === 'stdio') {
    base.command = form.command.trim()
    base.args = lines(form.argsText)
    base.cwd = form.cwd.trim() || null
    base.env = jsonOrUndefined(form.envText) ?? (form.envText.trim() ? undefined : null)
  } else {
    base.url = form.url.trim()
    base.headers = jsonOrUndefined(form.headersText) ?? (form.headersText.trim() ? undefined : null)
  }
  return base
}

/**
 * Form state → PUT payload（McpConnectionUpdate extra=forbid：**不得携带
 * server_name/transport**——改名/换传输 = 删除重建）。条件字段规则同上。
 */
export function toUpdateBody(form: McpForm, transport: McpTransport = form.transport): Record<string, unknown> {
  const body = toCreateBody(form, transport)
  delete body.server_name
  delete body.transport
  return body
}

/** The form's fields for `transport` are all valid (nothing undefined). */
export function formComplete(form: McpForm, transport: McpTransport): boolean {
  const body = toCreateBody(form, transport)
  for (const v of Object.values(body)) if (v === undefined) return false
  return body.server_name !== '' && body.transport !== undefined
}
