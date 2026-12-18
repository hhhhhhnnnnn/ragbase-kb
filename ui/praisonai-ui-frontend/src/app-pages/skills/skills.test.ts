/**
 * Skills page data layer tests (ragbase P3, design §5.2): pure functions over
 * GET /api/v1/skills (SkillOut[]) — the card row mapping with content size —
 * and the agent skill-list block preview (the same "「- name：description」
 * per line" shape the backend injects into the agent system prompt, shown on
 * the page so the user can see exactly what the agent sees).
 *
 * Theme note (design §7.0): no colours here; the page draws through tokens.
 */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { skillListBlock, skillRows } from './model'

const PAYLOAD = [
  {
    id: 1, name: '部署排障手册', description: '部署失败时的标准排查顺序与修复动作',
    content: '## 排查顺序\n1. 服务端口与进程状态\n2. 依赖服务连通性',
    enabled: true, create_time: '2026-12-15T16:42:00', update_time: '2026-12-15T16:42:00',
  },
  {
    id: 2, name: 'SQL 审查', description: '慢查询定位与索引建议的检查清单',
    content: '## 检查清单\n- 全表扫描\n- 缺失索引',
    enabled: false, create_time: '2026-12-14T10:00:00', update_time: '2026-12-15T09:00:00',
  },
]

test('skillRows: maps SkillOut[] to card rows with contentChars', () => {
  const rows = skillRows(PAYLOAD)
  assert.equal(rows.length, 2)
  assert.equal(rows[0].name, '部署排障手册')
  assert.equal(rows[0].enabled, true)
  assert.ok(rows[0].contentChars > 0, 'contentChars 按正文长度计')
  assert.equal(rows[1].enabled, false)
  assert.ok(rows[1].updatedMs > 0, 'update_time 可解析为时间戳')
})

test('skillRows: tolerates missing fields (blank description, null content)', () => {
  const rows = skillRows([{ id: 3, name: '空技能', description: null, content: null, enabled: true }])
  assert.equal(rows[0].description, '')
  assert.equal(rows[0].contentChars, 0)
})

test('skillListBlock: one "- name：description" line per row (agent 清单预览)', () => {
  const block = skillListBlock(skillRows(PAYLOAD))
  const lines = block.split('\n')
  assert.deepEqual(lines, [
    '- 部署排障手册：部署失败时的标准排查顺序与修复动作',
    '- SQL 审查：慢查询定位与索引建议的检查清单',
  ])
})

test('skillListBlock: empty rows → empty string', () => {
  assert.equal(skillListBlock([]), '')
})
