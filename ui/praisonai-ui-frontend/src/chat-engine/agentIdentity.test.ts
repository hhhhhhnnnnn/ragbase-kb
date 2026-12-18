/**
 * P4 deep-link identity tests (p4-agents plan Task 8): the pure helpers
 * (URL param, local welcome copy, monogram), the session-row identity fields
 * normalizeSession carries, and the ChatPage source contract pinning the UI
 * facts a source scan can reach (the interaction chain needs jsdom infra
 * this batch doesn't add — same caveat as the agents page tests).
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'

import { normalizeSession } from './api'
import { agentMonogram, agentParamFromLocation, welcomeFor } from './agentIdentity'

// ── agentParamFromLocation ──────────────────────────────────────────────────

test('agentParamFromLocation: present, absent, encoded CJK, blank', () => {
  assert.equal(agentParamFromLocation('http://h/chat?agent=%E8%B4%A2%E5%8A%A1%E5%8A%A9%E6%89%8B'), '财务助手')
  assert.equal(agentParamFromLocation('http://h/chat'), null)
  assert.equal(agentParamFromLocation('http://h/chat?agent='), null)
  assert.equal(agentParamFromLocation('http://h/chat?agent=%20'), null, '空白参数视为未指定')
  assert.equal(agentParamFromLocation('http://h/chat?session=a&agent=ops'), 'ops')
  assert.equal(agentParamFromLocation('not a url'), null)
})

// ── welcomeFor ──────────────────────────────────────────────────────────────

test('welcomeFor: identity line with and without a description', () => {
  assert.equal(welcomeFor({ name: '财务助手', description: '财报解读' }), '我是 财务助手，财报解读。有什么可以帮你？')
  assert.equal(welcomeFor({ name: 'ops-bot', description: '' }), '我是 ops-bot。有什么可以帮你？')
})

// ── agentMonogram ───────────────────────────────────────────────────────────

test('agentMonogram: latin initials vs CJK first two chars', () => {
  assert.deepEqual([agentMonogram('Research bot'), agentMonogram('writer'), agentMonogram('财务助手')], ['RB', 'W', '财务'])
})

// ── normalizeSession: identity fields ───────────────────────────────────────

test('normalizeSession carries agent identity fields (P4)', () => {
  const row = normalizeSession({ id: 'a', title: 't', agent_id: 5, agent_name: '财务助手', agent_missing: true })
  assert.equal(row.agent, '财务助手', 'agent_name（字符串）优先于数值 agent_id')
  assert.equal(row.agentMissing, true)
  const plain = normalizeSession({ id: 'b', title: 't2' })
  assert.equal(plain.agent, undefined)
  assert.equal(plain.agentMissing, false)
})

// ── ChatPage source contract ────────────────────────────────────────────────

test('ChatPage source contract: lock, by-name identity, local welcome, missing fallback', () => {
  const src = readFileSync(join(process.cwd(), 'src/chat-engine/ChatPage.tsx'), 'utf8')
  assert.match(src, /fetchAgentByName/, '锁定身份走 by-name 端点')
  assert.match(src, /data-chat-agent-identity/, '头部身份角标')
  assert.match(src, /welcomeFor\(identity\)/, '本地欢迎白（身份落地即覆盖）')
  assert.match(src, /原智能体已删除/, '悬空回落灰字')
  assert.match(src, /!draftAgent \|\| sessionId\) url\.searchParams\.delete\('agent'\)/, '锁定草稿保留 ?agent=；产生会话/解锁后移除')
  assert.doesNotMatch(src, /s\.agent === lockedName/, '会话列表不过滤（切换自由，角标区分归属——验收反馈）')
})

test('ChatPage source contract: identity race + session compatibility (P4 final review)', () => {
  const src = readFileSync(join(process.cwd(), 'src/chat-engine/ChatPage.tsx'), 'utf8')
  assert.match(src, /useState\(urlAgent \?\? ''\)/, '深链锁定只作用于草稿（?agent= → draftAgent）')
  assert.match(src, /sessionId === draftSid/, '草稿创建的会话沿用锁定名（行数据未刷新前的过渡）')
  assert.match(src, /const activeAgentName = !sessionId/, '身份随活动上下文派生：草稿=锁定名/会话=行绑定')
})

test('ChatPage source contract: locked new-draft heading shows the agent name (P4 验收反馈)', () => {
  const src = readFileSync(join(process.cwd(), 'src/chat-engine/ChatPage.tsx'), 'utf8')
  assert.match(src, /draftLocked && identity/, '锁定态新草稿标题 = 智能体名（未产生会话标题前）')
  assert.match(src, /identity\.name === activeAgentName/, '标题与角标只认「活动会话实际绑定」的 agent')
})

test('ChatPage source contract: free switching (验收反馈——切换会话不再被困)', () => {
  const src = readFileSync(join(process.cwd(), 'src/chat-engine/ChatPage.tsx'), 'utf8')
  assert.doesNotMatch(src, /row\.agent !== lockedName/, '不得强制回落新草稿（切换必须自由）')
  assert.doesNotMatch(src, /s\.agent === lockedName/, '会话列表不过滤（全部会话可见，角标区分）')
  assert.match(src, /sessions: sessions\.sessions as ChatSession\[\]/, 'rail 使用全量会话列表')
})
