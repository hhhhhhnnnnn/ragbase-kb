/**
 * Agents model tests (ragbase P4, design 2026-12-17): pure functions over
 * GET /api/v1/agents payloads — row mapping, the form ⇄ payload conversion
 * with mode-conditional field clearing, and the tile monogram. The shared
 * assertions in app-pages.test.tsx cover the same contract from the shell's
 * perspective; this file is the page-owned detail suite.
 */
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { agentRows, clearInertFields, emptyForm, formComplete, monogram, rowToForm, summaryOf, toCreateBody, toUpdateBody } from './model'

const T = 1763200000000

const OUT = [
  { id: 1, user_id: 1, name: '财务助手', description: '财报解读', system_prompt: '你是财务专家。', mode: 'rag',
    kb_id: 3, kb_name: '财务库', skill_ids: [], skill_names: [], mcp_ids: null, mcp_names: [],
    enabled: true, create_time: T, update_time: T },
  { id: 2, user_id: 0, name: 'ops-bot', description: '', system_prompt: '', mode: 'agent',
    kb_id: null, kb_name: null, skill_ids: [5, 6], skill_names: ['deploy', 'docs'], mcp_ids: [1], mcp_names: ['fs'],
    enabled: false, create_time: T, update_time: T + 1 },
]

test('rows: mapping, no id dropped, updated falls back to created', () => {
  const rows = agentRows(OUT)
  assert.deepEqual(rows.map((r) => [r.id, r.name, r.mode, r.userId, r.enabled, r.updated]), [
    [1, '财务助手', 'rag', 1, true, T],
    [2, 'ops-bot', 'agent', 0, false, T + 1],
  ])
  assert.deepEqual(agentRows([{ name: 'no id' }, 'junk', null]), [], '无 id/非对象行丢弃')
  assert.deepEqual(agentRows(undefined), [])
})

test('rows: dangling render helpers are already dropped server-side; ids stay authoritative', () => {
  const rows = agentRows([{ ...OUT[1], skill_names: ['deploy', 'docs'], mcp_names: [] }])
  assert.deepEqual(rows[0].skillIds, [5, 6])
  assert.deepEqual(rows[0].mcpNames, [])
})

test('monogram: latin initials vs CJK first two chars', () => {
  assert.deepEqual([monogram('Research bot'), monogram('writer'), monogram('code_reviewer'), monogram('财务助手'), monogram('')], ['RB', 'W', 'CR', '财务', '?'])
})

test('form roundtrip: rowToForm keeps null-mcp semantics and checkbox sets', () => {
  const form = rowToForm(agentRows(OUT)[1])
  assert.equal(form.mode, 'agent')
  assert.deepEqual(form.skillIds, [5, 6])
  assert.deepEqual(form.mcpIds, [1])
  assert.equal(form.kbId, '')
  const rag = rowToForm(agentRows(OUT)[0])
  assert.equal(rag.kbId, '3')
  assert.equal(rag.mcpIds, null)
})

test('clearInertFields: switching mode wipes the other branch only', () => {
  const full = { ...emptyForm(), name: 'x', kbId: '3', skillIds: [1, 2], mcpIds: [4] }
  const rag = clearInertFields(full, 'rag')
  assert.equal(rag.kbId, '3', 'kb 保留')
  assert.deepEqual(rag.skillIds, [])
  assert.equal(rag.mcpIds, null)
  const agent = clearInertFields(full, 'agent')
  assert.equal(agent.kbId, '')
  assert.deepEqual(agent.skillIds, [1, 2])
  assert.deepEqual(agent.mcpIds, [4])
})

test('payloads: the active mode branch writes its fields, the inert branch writes empties', () => {
  const ragBody = toCreateBody(clearInertFields({ ...emptyForm(), name: ' a ', description: ' d ', system_prompt_ok: undefined, systemPrompt: 'p', mode: 'agent', kbId: '3', skillIds: [1], mcpIds: [4] }, 'rag'))
  assert.deepEqual(ragBody, {
    name: 'a', description: 'd', system_prompt: 'p', mode: 'rag',
    kb_id: 3, skill_ids: [], mcp_ids: [], enabled: true,
  })
  const agentBody = toCreateBody(clearInertFields({ ...emptyForm(), name: 'b', mode: 'rag', kbId: '3', skillIds: [1], mcpIds: [4] }, 'agent'))
  assert.equal(agentBody.kb_id, null)
  assert.deepEqual(agentBody.skill_ids, [1])
  assert.deepEqual(agentBody.mcp_ids, [4])
  // 未配置 = null（全部连接）原样透传
  const allBody = toCreateBody({ ...emptyForm(), name: 'c' })
  assert.equal(allBody.mcp_ids, null)
  // 明确不挂 = []
  const zeroBody = toCreateBody({ ...emptyForm(), name: 'd', mcpIds: [] })
  assert.deepEqual(zeroBody.mcp_ids, [])
  // PUT = 同形状全量
  assert.deepEqual(toUpdateBody({ ...emptyForm(), name: 'e', enabled: false }), {
    name: 'e', description: '', system_prompt: '', mode: 'agent', kb_id: null,
    skill_ids: [], mcp_ids: null, enabled: false,
  })
})

test('formComplete gates only on the name', () => {
  assert.equal(formComplete(emptyForm()), false)
  assert.equal(formComplete({ ...emptyForm(), name: '  x ' }), true)
})

test('summary: description first, persona first line as fallback', () => {
  const [row] = agentRows(OUT)
  assert.equal(summaryOf(row), '财报解读')
  assert.equal(summaryOf({ ...row, description: '' }), '你是财务专家。')
  assert.equal(summaryOf({ ...row, description: '', systemPrompt: 'a\nb' }), 'a')
})
