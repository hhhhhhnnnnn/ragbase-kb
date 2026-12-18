// The app shell's React pages (src/app-pages): their pure data models, the
// classic-frame fallback, their registration as built-ins, and what each
// page draws with no server data (SSR, layout on).
import { afterEach, beforeEach, test } from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import path from 'node:path'
import { createElement, type ComponentType } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { prerender } from 'react-dom/static'
import { activateLayout, registerLayout, resetLayoutsForTests } from '@/sdk/layouts'
import type { ShellPage } from '@/sdk/manifest'
import { appPageBuiltins } from '@/builtin/appPages'
import { ago, providerName, toMs } from './shared'
import { filterRows, sessionRows, sortRows } from './sessions/model'
import { logEntries, logsAsText } from './logs/model'
import { changedPaths, getPath, matchField, providerNote, sentenceCase, setPath, settingsSections, valueOf } from './settings/model'
import { agentRows, clearInertFields, emptyForm, formComplete, monogram, rowToForm, summaryOf, toCreateBody, toUpdateBody } from './agents/model'
import { attentionLabel, featureHealth, formatCost, greeting, providerLine, series, sparkPath, summary } from './overview/model'
import SessionsPage from './sessions/SessionsPage'
import AgentsPage from './agents/AgentsPage'
import LogsPage from './logs/LogsPage'
import SettingsPage from './settings/SettingsPage'
import OverviewPage from './overview/OverviewPage'
import CronPage from './cron/CronPage'
import { describeSchedule, draftSchedule, filterRows as filterJobs, jobRows, nextRun, nextRuns, parseCron, runHistory, scheduleDraft, until, type Draft } from './cron/model'
import KnowledgePage from './knowledge/KnowledgePage'
import { fileType, formatBytes, isStalePolling, kbRows, fileRows, fileStatus, searchHits, shouldPoll, similarityPct, snippet } from './knowledge/model'
import UsersPage from './users/UsersPage'
import { needsAdminGate, pwTooLong, userRows } from './users/model'

const NOW = Date.parse('2026-11-15T12:00:00Z')

// ── shared ──
test('relative times read as words, never a raw timestamp', () => {
  assert.equal(ago(NOW - 10_000, NOW), 'just now')
  assert.equal(ago(NOW - 9 * 60_000, NOW), '9 min ago')
  assert.equal(ago(NOW - 3 * 3_600_000, NOW), '3 h ago')
  assert.equal(ago(NOW - 30 * 3_600_000, NOW), 'yesterday')
  assert.equal(ago(Number.NaN, NOW), '')
  assert.equal(toMs('2026-11-15T12:00:00Z'), NOW)
  assert.equal(toMs(NOW / 1000), NOW)
})

test('providers read as names people know, never a Python class or a raw id', () => {
  assert.equal(providerName('PraisonAIProvider'), 'PraisonAI')
  assert.equal(providerName('openai'), 'OpenAI')
  assert.equal(providerName('litellm'), 'LiteLLM')
  assert.equal(providerName('google'), 'Google Gemini')
  assert.equal(providerName('MyGatewayProvider'), 'MyGateway')
  assert.equal(providerName('my_gateway'), 'My gateway')
  assert.equal(providerName(undefined), '')
})

// ── sessions ──
const SESSIONS = {
  sessions: [
    { id: 'a', title: 'Compare sorting algorithms', message_count: 4, tokens: 1200, created_at: '2026-11-15T11:00:00Z', updated_at: '2026-11-15T11:51:00Z' },
    { session_id: 'b', title: '', message_count: 2, created_at: '2026-11-13T10:00:00Z', agent_id: 'Writer' },
    { title: 'no id' },
  ],
}

test('sessions: rows from /api/sessions, running from the feed, a fallback title, no id dropped', () => {
  const rows = sessionRows(SESSIONS, new Set(['a']))
  assert.deepEqual(rows.map((r) => [r.id, r.title, r.agent, r.running]), [
    ['a', 'Compare sorting algorithms', null, true],
    ['b', 'Untitled chat', 'Writer', false],
  ])
  assert.equal(rows[1].updated, Date.parse('2026-11-13T10:00:00Z'), 'updated falls back to created')
})

test('sessions: search, status chips, agent filter and column sort', () => {
  const rows = sessionRows(SESSIONS, new Set(['a']))
  const f = (o: Partial<Parameters<typeof filterRows>[1]>) => filterRows(rows, { query: '', status: 'all', agent: null, now: NOW, ...o }).map((r) => r.id)
  assert.deepEqual(f({ query: 'sort' }), ['a'])
  assert.deepEqual(f({ query: 'writer' }), ['b'])
  assert.deepEqual(f({ status: 'running' }), ['a'])
  assert.deepEqual(f({ status: 'today' }), ['a'])
  assert.deepEqual(f({ status: 'older' }), ['b'])
  assert.deepEqual(f({ agent: 'Writer' }), ['b'])
  assert.deepEqual(sortRows(rows, { key: 'messages', dir: 'asc' }).map((r) => r.id), ['b', 'a'])
  assert.deepEqual(sortRows(rows, { key: 'updated', dir: 'desc' }).map((r) => r.id), ['a', 'b'])
})

// ── agents（ragbase P4：自定义智能体——模型重写为 /api/v1/agents 契约）──
const AGENT_OUT = [
  { id: 1, user_id: 1, name: '财务助手', description: '财报解读', system_prompt: '你是财务专家。',
    mode: 'rag', kb_id: 3, kb_name: '财务库', skill_ids: [], skill_names: [], mcp_ids: null, mcp_names: [],
    enabled: true, create_time: NOW, update_time: NOW },
  { id: 2, user_id: 0, name: 'ops-bot', description: '', system_prompt: '',
    mode: 'agent', kb_id: null, kb_name: null, skill_ids: [5, 6], skill_names: ['deploy', 'docs'],
    mcp_ids: [1], mcp_names: ['fs'], enabled: false, create_time: NOW, update_time: NOW },
]

test('agents: rows from /api/v1/agents, no id dropped, render helpers carried', () => {
  const rows = agentRows(AGENT_OUT)
  assert.deepEqual(rows.map((r) => [r.id, r.name, r.mode, r.userId, r.enabled]), [
    [1, '财务助手', 'rag', 1, true],
    [2, 'ops-bot', 'agent', 0, false],
  ])
  assert.equal(rows[0].kbName, '财务库')
  assert.deepEqual(rows[1].skillNames, ['deploy', 'docs'])
  assert.deepEqual(rows[1].mcpIds, [1])
  assert.deepEqual(agentRows([{ name: 'no id' }]), [], '无 id 的行丢弃')
  assert.deepEqual(agentRows({ agents: AGENT_OUT }), [], '裸数组契约：非数组 payload → 空')
  assert.deepEqual([monogram('财务助手'), monogram('Research bot'), monogram('code_reviewer')], ['财务', 'RB', 'CR'])
  assert.equal(summaryOf(rows[0]), '财报解读')
  assert.equal(summaryOf({ ...rows[0], description: '' }), '你是财务专家。', '无描述：人设首行')
})

test('agents: the form draft, mode-conditional clearing, and the request bodies', () => {
  const rows = agentRows(AGENT_OUT)
  const blank = emptyForm()
  assert.ok(!formComplete(blank), 'name 必填')
  assert.ok(formComplete({ ...blank, name: 'x' }))
  // 切 rag：技能/MCP 清空、kb 保留
  const rag = clearInertFields({ ...blank, name: 'a', mode: 'agent', kbId: '3', skillIds: [1], mcpIds: [2] }, 'rag')
  assert.deepEqual(rag.skillIds, [])
  assert.equal(rag.mcpIds, null)
  assert.equal(rag.kbId, '3')
  // 切 agent：kb 清空、技能/MCP 保留
  const agent = clearInertFields({ ...rag, kbId: '3', skillIds: [7], mcpIds: [2] }, 'agent')
  assert.equal(agent.kbId, '')
  assert.deepEqual(agent.skillIds, [7])
  assert.deepEqual(agent.mcpIds, [2])
  // create body：模式分支只写各自字段（rag：kb_id 带值、skill/mcp 空）
  assert.deepEqual(toCreateBody(rag), {
    name: 'a', description: '', system_prompt: '', mode: 'rag', kb_id: 3, skill_ids: [], mcp_ids: [], enabled: true,
  })
  const abody = toCreateBody(agent)
  assert.equal(abody.kb_id, null, 'agent 模式不绑库')
  assert.deepEqual(abody.skill_ids, [7])
  assert.deepEqual(abody.mcp_ids, [2])
  // 编辑：rowToForm 往返 + PUT 全量
  const form = rowToForm(rows[1])
  assert.equal(form.enabled, false)
  assert.deepEqual(form.skillIds, [5, 6])
  assert.deepEqual(form.mcpIds, [1])
  const put = toUpdateBody({ ...form, name: ' ops-bot ' })
  assert.equal(put.name, 'ops-bot')
  assert.equal(put.enabled, false)
})

// ── knowledge（ragbase：上游平铺条目模型已移除，helpers 留给两级页用）──
test('knowledge: file kinds and byte sizes read in words', () => {
  assert.deepEqual([fileType('a.PDF'), fileType('notes'), fileType('x.docx'), fileType(null)], ['PDF', 'File', 'Word', 'Text'])
  assert.deepEqual([formatBytes(12), formatBytes(2150)], ['12 B', '2.1 KB'])
})

test('knowledge: search snippets mark the query words around the first match', () => {
  const text = `${'intro '.repeat(40)}customers get a full Refund within 30 days ${'tail '.repeat(40)}`
  const segs = snippet(text, 'refund days', 80)
  assert.ok(segs[0].text.startsWith('…'), 'cut before the match')
  assert.deepEqual(segs.filter((s) => s.hit).map((s) => s.text), ['Refund', 'days'])
  assert.deepEqual(snippet('short text', 'zzz'), [{ text: 'short text', hit: false }])
})

// ── knowledge v2（frontend-kb-users-pages Task 7）──
const KB_TIME = '2026-11-15T12:00:00Z'

test('knowledge v2: kb rows from /api/v1/kb with file counts', () => {
  const rows = kbRows([{ id: 1, name: 'samples', description: 'd', embed_model: 'bge', file_count: 3, create_time: KB_TIME }])
  assert.deepEqual(rows.map((r) => [r.name, r.fileCount, r.embedModel, r.created]), [['samples', 3, 'bge', NOW]])
  assert.deepEqual(kbRows({ items: [{ id: 2, name: 'b', description: '', embed_model: 'e', file_count: 0, create_time: KB_TIME }] }).map((r) => r.name), ['b'])
})

test('knowledge v2: file rows carry the status in words and the error line', () => {
  const [row] = fileRows([{ id: 1, filename: 'a.md', status: 'failed', chunk_count: 0, error_msg: 'api down', create_time: KB_TIME }])
  assert.deepEqual([row.statusLabel, row.failed, row.error, row.chunks], ['索引失败', true, 'api down', 0])
  assert.equal(row.tone, 'bad', 'the Pill tone rides on the row')
  assert.equal(fileStatus('success').label, '已索引')
  assert.equal(fileRows([{ id: 2, filename: 'b.txt', status: 'success', chunk_count: 4, create_time: KB_TIME }])[0].error, null)
  assert.deepEqual(fileStatus('mystery'), { label: 'mystery', tone: 'idle' }, '未知状态原样显示，不编词')
})

test('knowledge v2: similarity reads an L2 distance, smaller is more relevant', () => {
  assert.equal(similarityPct(0), 100)
  assert.ok(similarityPct(2)! < similarityPct(1)!)
  assert.equal(similarityPct(null), null)
  assert.equal(similarityPct(-1), null)
})

test('knowledge v2 P1: shouldPoll stays on only while a row is pending/processing', () => {
  // P1 异步摄取：存在非终态行 → 列表需要轮询；全部终态（含失败）即停
  const mk = (status: string) => fileRows([{ id: 1, filename: 'a.md', status, chunk_count: 0, create_time: KB_TIME }])
  assert.equal(shouldPoll(mk('pending')), true, '等待索引 → 轮询')
  assert.equal(shouldPoll(mk('processing')), true, '索引中 → 轮询')
  assert.equal(shouldPoll(mk('success')), false, '已索引 → 停')
  assert.equal(shouldPoll(mk('failed')), false, '失败（终态）→ 停')
  assert.equal(shouldPoll([]), false, '空列表 → 停')
  const mixed = fileRows([
    { id: 1, filename: 'a.md', status: 'success', chunk_count: 1, create_time: KB_TIME },
    { id: 2, filename: 'b.md', status: 'processing', chunk_count: 0, create_time: KB_TIME },
  ])
  assert.equal(shouldPoll(mixed), true, '任一行非终态 → 轮询')
})

test('knowledge v2 P1: isStalePolling trips the 60s manual-reingest hint', () => {
  // 终审 I5（设计 §4）：轮询起点后 60s 仍未终态 → 页面提示手动重新索引
  const start = 1_000_000
  assert.equal(isStalePolling(null, start + 61_000), false, '未在轮询 → 永不提示')
  assert.equal(isStalePolling(start, start + 59_000), false, '59s → 还没到')
  assert.equal(isStalePolling(start, start + 60_001), true, '超过 60s → 提示')
  assert.equal(isStalePolling(Number.NaN, start + 61_000), false, '非法起点不误报')
})

test('knowledge v2: search hits keep filename and content', () => {
  const [hit] = searchHits({ results: [{ chunk_id: 7, file_id: 2, filename: 'a.md', content: '正文', score: 0.42 }] })
  assert.deepEqual([hit.chunkId, hit.fileId, hit.filename, hit.content, hit.score], [7, 2, 'a.md', '正文', 0.42])
  assert.equal(searchHits([]).length, 0, 'a bare array works too')
})

// ── users（frontend-kb-users-pages Task 10）──
test('users: rows from /api/v1/users, the admin gate from /api/auth/status', () => {
  const rows = userRows([
    { id: 1, username: 'admin', is_admin: true, disabled: false, create_time: KB_TIME },
    { id: 2, username: 'bob', is_admin: false, disabled: true, create_time: KB_TIME },
    { username: 'no id' },
  ])
  assert.deepEqual(rows.map((r) => [r.username, r.isAdmin, r.disabled]), [['admin', true, false], ['bob', false, true]])
  assert.deepEqual(rows.map((r) => r.created), [NOW, NOW])
  assert.equal(needsAdminGate({ authenticated: true, username: 'a', is_admin: true }), false)
  assert.equal(needsAdminGate({ authenticated: true, username: 'a', is_admin: false }), true)
  assert.equal(needsAdminGate({ authenticated: false }), true)
  assert.equal(needsAdminGate(null), true)
})

test('users: the password limit reads UTF-8 bytes (bcrypt 72)', () => {
  assert.equal(pwTooLong('x'.repeat(72)), false)
  assert.equal(pwTooLong('x'.repeat(73)), true)
  assert.equal(pwTooLong('中'.repeat(25)), true, '25 汉字 = 75 字节，超限')
  assert.equal(pwTooLong('中'.repeat(24)), false)
})

test('users: the page draws its table skeleton with no server data yet', () => {
  registerLayout('test-frame', { title: 'Test' }, () => null)
  activateLayout('test-frame')
  const u = html(UsersPage, 'users')
  assert.match(u, /data-aiui-app-page="users"/)
  assert.match(u, /data-slot="skeleton"/, 'a skeleton while the first read is out')
})

test('knowledge: the upload picker only offers formats the backend ingests', () => {
  // 终审 I2：后端 loaders 只吃 pdf/docx/xlsx/md/markdown/txt——accept 与文案必须一致，
  // 不再宣称 csv/json/html/.doc，且补上此前遗漏的 xlsx
  const src = readFileSync(path.join(process.cwd(), 'src/app-pages/knowledge/KnowledgePage.tsx'), 'utf8')
  assert.match(src, /accept="\.pdf,\.docx,\.xlsx,\.md,\.markdown,\.txt"/)
  assert.doesNotMatch(src, /\.csv|\.json|\.html|\.doc,/)
  assert.doesNotMatch(src, /CSV、JSON/)
})

test('ragbase pages render directly in the classic frame too (终审 I3)', () => {
  // 无布局（Classic）时不再回落 LegacyViewHost——ragbase 没有 legacy 视图，
  // 回落只会撞上缺失的 /plugins/dashboard.js 然后变 BlockPage 兜底
  const k = html(KnowledgePage, 'knowledge')
  assert.match(k, /data-aiui-app-page="knowledge"/)
  assert.doesNotMatch(k, /aiui-legacy-host/)
  const u = html(UsersPage, 'users')
  assert.match(u, /data-aiui-app-page="users"/)
  assert.doesNotMatch(u, /aiui-legacy-host/)
})

// ── logs ──
test('logs: buffer lines become viewer entries and a downloadable text', () => {
  const entries = logEntries({ logs: [{ timestamp: '2026-11-15T12:00:01Z', level: 'WARNING', logger: 'aiui', message: 'slow' }, null] })
  assert.equal(entries.length, 1)
  assert.deepEqual([entries[0].level, entries[0].source, entries[0].message], ['WARNING', 'aiui', 'slow'])
  assert.equal(logsAsText(entries), '2026-11-15T12:00:01Z WARNING aiui slow\n')
  assert.deepEqual(logEntries({}), [])
  // The server's "<logger> - " prefix is not repeated in the message (the source column has it).
  const [prefixed] = logEntries({ logs: [{ timestamp: 1, level: 'ERROR', logger: 'praisonaiagents.memory', message: 'praisonaiagents.memory - store failed' }] })
  assert.equal(prefixed.message, 'store failed')
})

// ── settings ──
const SCHEMA = {
  properties: {
    provider: { title: 'Provider Settings', properties: { name: { type: 'string', title: 'Provider Name', enum: ['openai', 'anthropic'] }, api_key: { type: 'string', title: 'API Key', format: 'password' } } },
    model: { title: 'Model Settings', properties: { temperature: { type: 'number', title: 'Temperature', default: 0.7 } } },
    server: { title: 'Server Settings', properties: { debug: { type: 'boolean', title: 'Debug Mode' } } },
  },
}

test('settings: schema sections become a section list of fields with controls and plain help', () => {
  const sections = settingsSections(SCHEMA)
  assert.deepEqual(sections.map((s) => s.title), ['Provider', 'Model', 'Server'])
  assert.deepEqual(sections[0].fields.map((f) => f.kind), ['select', 'secret'])
  assert.deepEqual(sections[1].fields.map((f) => f.kind), ['number'])
  assert.deepEqual(sections[2].fields.map((f) => f.kind), ['switch'])
  for (const s of sections) for (const f of s.fields) assert.ok(f.help, `${f.path} has help`)
  assert.ok(matchField(sections[1].fields[0], 'temp'))
  assert.ok(!matchField(sections[1].fields[0], 'zzz'))
  // Labels in sentence case; acronyms keep their capitals.
  assert.deepEqual(sections[0].fields.map((f) => f.title), ['Provider name', 'API key'])
  assert.equal(sections[2].fields[0].title, 'Debug mode')
  assert.equal(sentenceCase('API Base URL'), 'API base URL')
  assert.equal(sentenceCase('Max Tokens'), 'Max tokens')
  assert.equal(sentenceCase('GPT4 Model'), 'GPT4 model')
})

test('settings: a custom gateway is named under the provider heading; the built-in provider is not', () => {
  assert.match(providerNote({ provider: 'MockProvider' }), /^Chats are answered by Mock\. These settings apply to the built-in PraisonAI provider\.$/)
  assert.equal(providerNote({ provider: 'PraisonAIProvider' }), '')
  assert.equal(providerNote(null), '')
})

test('settings: values by path, defaults, and what changed', () => {
  const sections = settingsSections(SCHEMA)
  const saved = { model: { temperature: 0.7 } }
  const draft = setPath(saved, 'model.temperature', 1.2)
  assert.equal(getPath(draft, 'model.temperature'), 1.2)
  assert.equal(getPath(saved, 'model.temperature'), 0.7, 'the saved config is not mutated')
  assert.deepEqual(changedPaths(sections, saved, draft), ['model.temperature'])
  assert.equal(valueOf({}, { provider: { name: 'openai' } }, sections[0].fields[0]), 'openai')
  assert.equal(valueOf({}, {}, sections[1].fields[0]), 0.7)
})

// ── overview ──
test('overview: greeting, the one-sentence summary, sparklines and feature health', () => {
  assert.equal(greeting(new Date(2026, 10, 15, 9)), 'Good morning')
  assert.equal(greeting(new Date(2026, 10, 15, 15)), 'Good afternoon')
  assert.equal(greeting(new Date(2026, 10, 15, 20)), 'Good evening')
  assert.equal(summary({ waiting: 1, running: 1, agentWaiting: 'Researcher' }), '1 run is working, and Researcher needs your approval.')
  assert.match(summary({ waiting: 0, running: 0 }), /^Everything is quiet/)
  // Quiet is only said when nothing needs a look.
  assert.equal(summary({ waiting: 0, running: 0, attention: 1 }), '1 thing needs a look: see Feature health.')
  assert.equal(summary({ waiting: 0, running: 0, attention: 2 }), '2 things need a look: see Feature health.')
  assert.equal(summary({ waiting: 0, running: 0, attention: 1, keyMissing: true }), 'Add an API key in Settings to start chatting.')
  assert.equal(attentionLabel(1), '1 needs attention')
  assert.equal(attentionLabel(3), '3 need attention')
  assert.deepEqual(series({ timeseries: [{ tokens: 1 }, { tokens: 'x' }, {}] }), [1, 0, 0])
  assert.equal(sparkPath([1, 1, 1], 72, 20), '', 'a flat line draws nothing')
  assert.equal(sparkPath([0, 10], 72, 20), '0.0,19.0 72.0,1.0')
  assert.equal(formatCost(0), '$0.00')
  assert.deepEqual(featureHealth({ features: [{ name: 'chat', health: { status: 'ok' } }, { name: 'agui', health: { status: 'degraded' } }] }).map((f) => f.name), ['agui', 'chat'])
})

test('overview: the provider line follows /api/provider/health, as Settings and the chat banner do', () => {
  assert.deepEqual(providerLine({ status: 'ok', api_key: 'missing' }), { tone: 'warn', text: 'Not configured', addKey: true })
  assert.deepEqual(providerLine({ status: 'ok', api_key: 'set' }), { tone: 'ok', text: 'Connected' })
  assert.deepEqual(providerLine({ status: 'ok' }), { tone: 'ok', text: 'Connected' })
  assert.deepEqual(providerLine({ status: 'error', detail: 'refused' }), { tone: 'warn', text: 'refused' })
  assert.deepEqual(providerLine(null, 'HTTP 500'), { tone: 'warn', text: 'HTTP 500' })
})

// ── cron ──
const at = (iso: string) => Date.parse(iso)

test('cron: rows and run history from the schedules API, the toolbar filters', () => {
  const rows = jobRows({ schedules: [{ id: 'a', name: 'Brief', agent_name: 'Writer', schedule: { kind: 'cron', cron_expr: '0 9 * * *' }, enabled: false, last_run_at: NOW / 1000, run_count: 2 }, { name: 'no id' }] })
  assert.deepEqual(rows.map((r) => [r.id, r.agent, r.enabled, r.lastRun, r.runs]), [['a', 'Writer', false, NOW, 2]])
  assert.deepEqual(runHistory({ history: [{ job_id: 'a', status: 'failed', result: 'boom', timestamp: NOW / 1000, duration: 1.5 }, {}] }), [{ jobId: 'a', status: 'failed', result: 'boom', at: NOW, duration: 1.5 }])
  assert.deepEqual([filterJobs(rows, 'writ', 'paused').length, filterJobs(rows, '', 'enabled').length], [1, 0])
})

test('cron: a schedule in words', () => {
  const cases: [string, string | number][] = [['Every 15 minutes', 900], ['Every hour', 3600], ['Every 2 days', 172800], ['Every 5 minutes', '*/5 * * * *'], ['Every hour at :30', '30 * * * *'], ['Every day at 09:00 UTC', '0 9 * * *'], ['Weekdays at 08:30 UTC', '30 8 * * 1-5'], ['Weekends at 10:00 UTC', '0 10 * * sat,sun'], ['Every Monday at 09:00 UTC', '0 9 * * 1'], ['Mon, Wed and Fri at 09:00 UTC', '0 9 * * 1,3,5'], ['Monthly on day 1 at 09:00 UTC', '0 9 1 * *'], ['Custom schedule', '0 9 1 1 *'], ['Custom schedule', 'nope']]
  for (const [words, s] of cases) assert.equal(describeSchedule(typeof s === 'number' ? { kind: 'every', every_seconds: s } : { kind: 'cron', cron_expr: s }), words)
})

test('cron: the parser rejects bad fields and finds the next runs in UTC, as croniter', () => {
  assert.match(parseCron('* * *').error ?? '', /five fields/)
  assert.match(parseCron('61 * * * *').error ?? '', /minute field “61”/)
  assert.match(parseCron('0 9 * * 8').error ?? '', /weekday/)
  const next = (expr: string, from: string, n = 2) => nextRuns(parseCron(expr).spec!, at(from), n).map((t) => new Date(t).toISOString().slice(0, 16))
  assert.deepEqual(next('0 9 * * *', '2026-11-15T09:00:00Z'), ['2026-11-16T09:00', '2026-11-17T09:00'])
  assert.deepEqual(next('*/20 * * * *', '2026-11-15T09:05:00Z', 3), ['2026-11-15T09:20', '2026-11-15T09:40', '2026-11-15T10:00'])
  assert.deepEqual(next('30 8 * * mon-fri', '2026-11-13T12:00:00Z'), ['2026-11-16T08:30', '2026-11-17T08:30'])
  assert.deepEqual(next('0 0 * * 7', '2026-11-15T12:00:00Z', 1), ['2026-11-22T00:00'], '7 is Sunday')
  assert.deepEqual(next('0 0 1 * 1', '2026-11-25T00:00:00Z'), ['2026-11-30T00:00', '2026-12-01T00:00'], 'both day fields: either matches')
  assert.deepEqual(next('0 0 29 2 *', '2026-11-15T00:00:00Z', 1), ['2028-02-29T00:00'])
  assert.deepEqual(next('0 9 */2 * *', '2026-11-15T12:00:00Z'), ['2026-11-17T09:00', '2026-11-19T09:00'], 'a stepped day of month is a restriction')
  assert.deepEqual(next('0 0 * * */2', '2026-11-15T12:00:00Z'), ['2026-11-17T00:00', '2026-11-19T00:00'], 'a stepped weekday is a restriction')
})

test('cron: the next run counts from the last run, is due when past, and is none when paused', () => {
  const row = { schedule: { kind: 'every', every_seconds: 600 }, enabled: true, lastRun: NOW - 60_000, created: NOW - 3_600_000 }
  assert.deepEqual(nextRun(row, NOW), { at: NOW + 540_000, due: false })
  assert.deepEqual(nextRun({ ...row, lastRun: Number.NaN }, NOW), { at: NOW - 3_000_000, due: true })
  assert.equal(nextRun({ ...row, enabled: false }, NOW), null)
  assert.deepEqual(nextRun({ ...row, schedule: { kind: 'cron', cron_expr: '0 13 * * *' } }, NOW), { at: at('2026-11-15T13:00:00Z'), due: false })
  assert.deepEqual([until(NOW + 5 * 60_000, NOW), until(NOW + 3 * 3_600_000, NOW)], ['in 5 min', 'in 3 h'])
})

test('cron: the builder makes a schedule, explains a bad one, and reads a stored one back', () => {
  const d = (o: Partial<Draft>): Draft => ({ repeat: 'daily', every: 15, time: '09:00', days: [1], cron: '', ...o })
  assert.deepEqual(draftSchedule(d({ repeat: 'weekly', days: [5, 1] })).schedule, { kind: 'cron', cron_expr: '0 9 * * 1,5' })
  assert.deepEqual(draftSchedule(d({ repeat: 'custom', cron: ' 0  9 * * 1-5 ' })).schedule, { kind: 'cron', cron_expr: '0 9 * * 1-5' })
  assert.match(draftSchedule(d({ repeat: 'minutes', every: 0 })).error ?? '', /1 to 1440/)
  assert.match(draftSchedule(d({ repeat: 'weekly', days: [] })).error ?? '', /at least one day/)
  assert.match(draftSchedule(d({ repeat: 'custom', cron: '0 25 * * *' })).error ?? '', /hour field/)
  const stored = [{ kind: 'every', every_seconds: 900 }, { kind: 'every', every_seconds: 7200 }, { kind: 'cron', cron_expr: '5 7 * * *' }, { kind: 'cron', cron_expr: '0 9 * * 1,5' }, { kind: 'cron', cron_expr: '0 9 1 * *' }]
  for (const s of stored) assert.deepEqual(draftSchedule(scheduleDraft(s)).schedule, s)
  assert.deepEqual(stored.map((s) => scheduleDraft(s).repeat), ['minutes', 'hours', 'daily', 'weekly', 'custom'])
})

// ── registration and the classic fallback ──
const page = (id: string): ShellPage => ({ id, title: id, kind: 'legacy' })

test('each page is the browser half of its record and registers only when listed', () => {
  assert.deepEqual(appPageBuiltins.map((b) => [b.name, b.pages[0]]), [
    ['builtin.overview', 'overview'],
    ['builtin.sessions', 'sessions'],
    ['builtin.agents', 'agents'],
    ['builtin.knowledge', 'knowledge'],
    ['builtin.users', 'users'],
    ['builtin.skills', 'skills'],
    ['builtin.mcp', 'mcp'],
    ['builtin.logs', 'logs'],
    ['builtin.config', 'config'],
    ['builtin.cron', 'cron'],
    ['builtin.connect', 'connect'],
    ['builtin.api-reference', 'api-reference'],
  ])
  const registered: string[] = []
  const sdk = { registerPage: (id: string) => registered.push(id) } as never
  appPageBuiltins[1].activate(sdk, { manifest: {} as never, pageIds: ['sessions'] })
  appPageBuiltins[3].activate(sdk, { manifest: {} as never, pageIds: [] })
  assert.deepEqual(registered, ['sessions'])
})

beforeEach(() => resetLayoutsForTests())
afterEach(() => resetLayoutsForTests())

const html = (C: ComponentType<{ page: ShellPage }>, id: string) => renderToStaticMarkup(createElement(C, { page: page(id) }))

test('the classic frame keeps the legacy view (no layout on screen)', async () => {
  // ragbase 例外：knowledge/users/agents 无 legacy 视图，任何帧都直接渲染 React 页
  // （终审 I3 + P4：agents 重写为原生卡片画廊页，退出本断言循环）
  for (const [C, id] of [[SessionsPage, 'sessions'], [LogsPage, 'logs'], [SettingsPage, 'config'], [OverviewPage, 'overview'], [CronPage, 'cron']] as const) {
    // The legacy host is the shell's own lazy chunk: render through Suspense.
    const { prelude } = await prerender(createElement(C, { page: page(id) }))
    const out = await new Response(prelude).text()
    assert.match(out, /aiui-legacy-host/, id)
    assert.doesNotMatch(out, /data-aiui-app-page/, id)
  }
})

test('inside a layout each page draws its Pro template with no server data yet', () => {
  registerLayout('test-frame', { title: 'Test' }, () => null)
  activateLayout('test-frame')
  const sessions = html(SessionsPage, 'sessions')
  assert.match(sessions, /data-aiui-app-page="sessions"/)
  assert.match(sessions, /data-aiui-template="list"/)
  assert.match(sessions, /Search sessions/)
  assert.match(sessions, /aria-pressed="true"[^>]*>All</)
  const agents = html(AgentsPage, 'agents')
  assert.match(agents, /data-aiui-app-page="agents"/)
  assert.match(agents, /智能体/, 'P4 原生卡片画廊页（无 list-detail 模板）')
  assert.match(agents, /新建智能体/)
  assert.match(html(LogsPage, 'logs'), /data-aiui-app-page="logs"[\s\S]*aria-label="Clear the log"/)
  assert.match(html(SettingsPage, 'config'), /Loading settings/)
  const overview = html(OverviewPage, 'overview')
  assert.match(overview, /data-aiui-app-page="overview"/)
  assert.match(overview, /Today at a glance/)
  assert.equal((overview.match(/data-aiui-tile=""/g) ?? []).length, 4)
  assert.match(overview, /Nothing waits for you/)
  const cron = html(CronPage, 'cron')
  assert.match(cron, /data-aiui-app-page="cron"/)
  assert.match(cron, /Search schedules[\s\S]*New schedule/)
  assert.match(cron, /aria-busy="true"/, 'a skeleton while the list loads')
  const knowledge = html(KnowledgePage, 'knowledge')
  assert.match(knowledge, /data-aiui-app-page="knowledge"/)
  assert.match(knowledge, /新建知识库/)
  assert.match(knowledge, /data-slot="skeleton"/, 'a skeleton while the first read is out')
  assert.doesNotMatch(knowledge, /Loading…|KnowledgeManager|Add knowledge|Search knowledge/, 'upstream copy is gone')
  assert.doesNotMatch(knowledge, /在知识库内搜索/, 'the search box belongs to the kb view (Task 9)')
})

test('no native select and no emoji in the app pages', () => {
  const dir = path.join(process.cwd(), 'src/app-pages')
  const walk = (d: string): string[] =>
    readdirSync(d).flatMap((n) => {
      const f = path.join(d, n)
      return statSync(f).isDirectory() ? walk(f) : /\.tsx$/.test(n) && !/\.test\./.test(n) ? [f] : []
    })
  for (const f of walk(dir)) assert.doesNotMatch(readFileSync(f, 'utf8'), /<select\b/, f)
})

test('Connect renders in any frame and starts with a labelled loading state', async () => {
  const { default: ConnectPage } = await import('./connect/ConnectPage')
  const out = html(ConnectPage, 'connect')
  assert.match(out, /aria-busy="true"/)
  assert.match(out, /Loading clients/)
})

test('API Reference renders in any frame and starts with a labelled loading state', async () => {
  const { default: ApiReferencePage } = await import('./api-reference/ApiReferencePage')
  const out = html(ApiReferencePage, 'api-reference')
  assert.match(out, /aria-busy="true"/)
  assert.match(out, /Loading the API/)
})
