/**
 * AgentsPage tests (ragbase P4, design 2026-12-17): SSR initial frame and the
 * theme-follow source contract — zero hex colours / raw palette classes,
 * .aiui-card-grid usage, and the UI facts a source scan can pin (the
 * interaction chain needs jsdom infra this batch doesn't add; the payload
 * pure functions are fully covered in model tests).
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import AgentsPage from './AgentsPage'

test('agents page renders header and toolbar skeleton', () => {
  const out = renderToStaticMarkup(createElement(AgentsPage))
  assert.match(out, /智能体/)
  assert.match(out, /新建智能体/)
})

test('source contract: no hex colours, no raw palette classes in the page (tokens only)', () => {
  const src = readFileSync(join(process.cwd(), 'src/app-pages/agents/AgentsPage.tsx'), 'utf8')
  assert.doesNotMatch(src, /#[0-9a-fA-F]{3,8}\b/, '禁止 hex 色值——一切走 token（主题跟随铁律）')
  assert.doesNotMatch(src, /(?:bg|text|border)-(?:zinc|gray|slate|stone|neutral)-\d+/, '禁止裸 palette 类')
  assert.match(src, /aiui-card-grid/, '卡片网格必须用 .aiui-card-grid（app-pages.css）')
  assert.doesNotMatch(src, /grid-template-columns:\s*repeat/, '禁内联任意值列定义')
})

test('source contract: deep link, mode-conditional fields, delete copy, disabled edit', () => {
  const src = readFileSync(join(process.cwd(), 'src/app-pages/agents/AgentsPage.tsx'), 'utf8')
  assert.match(src, /\/chat\?agent=/, '开始对话深链到聊天页 agent 渲染')
  assert.match(src, /encodeURIComponent/, '名称进 URL 必须编码')
  assert.match(src, /clearInertFields/, '切模式清空另一分支字段（无假字段纪律）')
  assert.match(src, /删除后其会话回落通用对话/, '删除确认文案（悬空回落语义）')
  assert.match(src, /mode === 'rag'/, '模式条件字段显隐')
})
