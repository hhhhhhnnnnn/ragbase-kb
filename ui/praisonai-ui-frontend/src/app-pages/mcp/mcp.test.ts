/**
 * McpPage data layer + rendering tests (ragbase P3, design §5.1 + §7.0).
 *
 * Data: pure functions over GET /api/v1/mcp payloads — the admin view
 * (McpConnectionOut, carries url/command/args/headers/env/cwd) vs the
 * redacted public view (McpConnectionPublic, no credential fields) — and the
 * create/edit form ⇄ API payload conversion with transport-conditional
 * fields (stdio → command/args/cwd/env; sse & streamable_http → url/headers).
 *
 * Rendering: SSR initial frame (optimistic admin → the create button shows).
 * Source contract: no hex colours and no raw palette classes in the page —
 * everything goes through the shell tokens, so the page follows theme presets
 * and dark mode (design §7.0 主题跟随铁律).
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import McpPage from './McpPage'
import { emptyForm, mcpRows, rowToForm, toCreateBody, toUpdateBody, type McpForm } from './model'

const OUT_PAYLOAD = [
  {
    id: 1, server_name: 'mysql-prod', transport: 'stdio',
    command: 'uvx mcp-server-mysql', args_json: ['--read-only'],
    url: null, headers_json: null, env_json: { MYSQL_DSN: 'x' }, cwd: '/data',
    timeout: 30, enabled: true, description: '主库只读查询',
  },
  {
    id: 4, server_name: 'time-server', transport: 'stdio',
    command: 'uvx mcp-time', args_json: null,
    url: null, headers_json: null, env_json: null, cwd: null,
    timeout: 15, enabled: false, description: '',
  },
]

const PUBLIC_PAYLOAD = [
  { id: 1, server_name: 'mysql-prod', transport: 'stdio', timeout: 30, enabled: true, description: '主库只读查询' },
]

test('mcpRows: admin payload (has url field) marks rows admin and carries credentials', () => {
  const rows = mcpRows(OUT_PAYLOAD)
  assert.equal(rows.length, 2)
  assert.equal(rows[0].admin, true)
  assert.equal(rows[0].serverName, 'mysql-prod')
  assert.equal(rows[0].command, 'uvx mcp-server-mysql')
  assert.deepEqual(rows[0].env, { MYSQL_DSN: 'x' })
  assert.equal(rows[0].cwd, '/data')
  assert.equal(rows[1].enabled, false)
})

test('mcpRows: public payload (no url field) marks rows non-admin with no credential fields', () => {
  const rows = mcpRows(PUBLIC_PAYLOAD)
  assert.equal(rows.length, 1)
  assert.equal(rows[0].admin, false)
  assert.equal(rows[0].serverName, 'mysql-prod')
  assert.equal(rows[0].url, undefined, '脱敏视图不得携带 url')
  assert.equal(rows[0].command, undefined, '脱敏视图不得携带 command')
  assert.equal(rows[0].env, undefined, '脱敏视图不得携带 env')
})

test('emptyForm: blank enabled stdio form', () => {
  const f = emptyForm()
  assert.equal(f.serverName, '')
  assert.equal(f.transport, 'stdio')
  assert.equal(f.enabled, true)
  assert.equal(f.timeout, 30)
})

test('toFormBody: stdio keeps command fields and drops http fields', () => {
  const form: McpForm = {
    ...emptyForm(),
    serverName: 'redis-cache', description: '缓存巡检',
    command: 'uvx mcp-redis', argsText: '--port\n6379',
    cwd: '/data', envText: '{"REDIS_URL":"r://x"}',
  }
  const body = toCreateBody(form, form.transport)
  assert.equal(body.server_name, 'redis-cache')
  assert.deepEqual(body.args, ['--port', '6379'])
  assert.deepEqual(body.env, { REDIS_URL: 'r://x' })
  assert.equal(body.cwd, '/data')
  assert.equal('url' in body, false, 'stdio 不得携带 url')
  assert.equal('headers' in body, false, 'stdio 不得携带 headers')
})

test('toFormBody: http transports keep url/headers and drop stdio fields', () => {
  const form: McpForm = {
    ...emptyForm(),
    serverName: 'tavily-search', transport: 'streamable_http',
    url: 'https://example.com/mcp', headersText: '{"X-Key":"k"}',
    command: '', argsText: '', cwd: '', envText: '',
  }
  const body = toCreateBody(form, form.transport)
  assert.equal(body.url, 'https://example.com/mcp')
  assert.deepEqual(body.headers, { 'X-Key': 'k' })
  assert.equal('command' in body, false)
  assert.equal('args' in body, false)
  assert.equal('cwd' in body, false)
  assert.equal('env' in body, false)
})

test('toFormBody: empty optional list/map fields become null, not {} or []', () => {
  const form: McpForm = { ...emptyForm(), serverName: 'time-server', command: 'uvx mcp-time' }
  const body = toCreateBody(form, 'stdio')
  assert.equal(body.env, null)
  assert.deepEqual(body.args, [])
  assert.equal(body.cwd, null)
})

test('toFormBody: invalid json text yields undefined so the page can flag it', () => {
  const form: McpForm = { ...emptyForm(), serverName: 'x', envText: 'not-json' }
  const body = toCreateBody(form, 'stdio')
  assert.equal(body.env, undefined)
})

test('toUpdateBody: PUT payload excludes identity fields (server_name/transport) — extra=forbid contract', () => {
  const row = mcpRows(OUT_PAYLOAD)[0]
  const form = rowToForm(row)
  const body = toUpdateBody(form, row.transport)
  assert.equal('server_name' in body, false, 'McpConnectionUpdate extra=forbid：不得携带 server_name')
  assert.equal('transport' in body, false, 'McpConnectionUpdate extra=forbid：不得携带 transport')
  assert.equal(body.command, 'uvx mcp-server-mysql')
  assert.deepEqual(body.args, ['--read-only'])
  assert.deepEqual(body.env, { MYSQL_DSN: 'x' })
  assert.equal(body.timeout, 30)
})

test('toUpdateBody: http transport carries url/headers, not stdio fields', () => {
  const form: McpForm = { ...emptyForm(), transport: 'sse', url: 'https://x/mcp', headersText: '{"A":"b"}' }
  const body = toUpdateBody(form, 'sse')
  assert.equal('command' in body, false)
  assert.equal('args' in body, false)
  assert.equal('cwd' in body, false)
  assert.equal('env' in body, false)
  assert.equal(body.url, 'https://x/mcp')
  assert.deepEqual(body.headers, { A: 'b' })
})

test('toCreateBody: POST payload carries identity fields (server_name/transport)', () => {
  const body = toCreateBody({ ...emptyForm(), serverName: 'new-svc', transport: 'stdio', command: 'uvx x' })
  assert.equal(body.server_name, 'new-svc')
  assert.equal(body.transport, 'stdio')
  assert.equal(body.command, 'uvx x')
})

test('rowToForm: rebuilds editable form state from an admin row (round-trips through toFormBody)', () => {
  const form = rowToForm(mcpRows(OUT_PAYLOAD)[0])
  assert.equal(form.serverName, 'mysql-prod')
  assert.equal(form.transport, 'stdio')
  assert.equal(form.command, 'uvx mcp-server-mysql')
  assert.equal(form.argsText, '--read-only')
  assert.equal(form.envText, '{"MYSQL_DSN":"x"}')
  assert.equal(form.cwd, '/data')
  assert.equal(form.timeout, 30)
  assert.equal(form.enabled, true)
  const body = toCreateBody(form, form.transport)
  assert.deepEqual(body.args, ['--read-only'])
  assert.deepEqual(body.env, { MYSQL_DSN: 'x' })
})

test('rowToForm: public row fills the name, leaves credential fields blank', () => {
  const form = rowToForm(mcpRows(PUBLIC_PAYLOAD)[0])
  assert.equal(form.serverName, 'mysql-prod')
  assert.equal(form.command, '')
  assert.equal(form.url, '')
  assert.equal(form.enabled, true)
})

// ── rendering (SSR initial frame) ──────────────────────────────────────────

test('mcp page renders header and toolbar skeleton', () => {
  const out = renderToStaticMarkup(createElement(McpPage))
  assert.match(out, /MCP 连接/)
  assert.match(out, /新建连接/)
})

// ── source contract: theme-follow (design §7.0) ────────────────────────────

test('source contract: no hex colours, no raw palette classes in the page (tokens only)', () => {
  const src = readFileSync(join(process.cwd(), 'src/app-pages/mcp/McpPage.tsx'), 'utf8')
  assert.doesNotMatch(src, /#[0-9a-fA-F]{3,8}\b/, '禁止 hex 色值——一切走 token（主题跟随铁律）')
  assert.doesNotMatch(src, /(?:bg|text|border)-(?:zinc|gray|slate|stone|neutral)-\d+/, '禁止裸 palette 类')
  // 卡片网格走普通 CSS 类（app-pages.css .aiui-card-grid）——任意值转义选择器曾未命中
  // 导致卡片退化为全宽行（用户实测），禁止回归。
  assert.match(src, /aiui-card-grid/, '卡片网格必须用 .aiui-card-grid（app-pages.css）')
  assert.doesNotMatch(src, /grid-template-columns:\s*repeat/, '禁内联任意值列定义')
})
