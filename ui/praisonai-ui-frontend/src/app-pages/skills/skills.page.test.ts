/**
 * SkillsPage tests (ragbase P3, design §5.2): SSR initial frame (optimistic
 * admin → the create button shows), and the theme-follow source contract —
 * zero hex colours / raw palette classes in the page (design §7.0).
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import SkillsPage from './SkillsPage'

test('skills page renders header and toolbar skeleton', () => {
  const out = renderToStaticMarkup(createElement(SkillsPage))
  assert.match(out, /技能/)
  assert.match(out, /新建技能/)
})

test('source contract: no hex colours, no raw palette classes in the page (tokens only)', () => {
  const src = readFileSync(join(process.cwd(), 'src/app-pages/skills/SkillsPage.tsx'), 'utf8')
  assert.doesNotMatch(src, /#[0-9a-fA-F]{3,8}\b/, '禁止 hex 色值——一切走 token（主题跟随铁律）')
  assert.doesNotMatch(src, /(?:bg|text|border)-(?:zinc|gray|slate|stone|neutral)-\d+/, '禁止裸 palette 类')
  assert.match(src, /aiui-card-grid/, '卡片网格必须用 .aiui-card-grid（app-pages.css）')
  assert.doesNotMatch(src, /grid-template-columns:\s*repeat/, '禁内联任意值列定义')
})

test('source contract: word counter against cap, empty-state copy, PATCH-only enable toggle', () => {
  // 终审 I6 的可达子集：交互链路需 jsdom 基建（本批次未引入），payload 纯函数
  // 已在 model 层全覆盖；这里用源码契约钉住页面必须存在的 UI 事实。
  const src = readFileSync(join(process.cwd(), 'src/app-pages/skills/SkillsPage.tsx'), 'utf8')
  assert.match(src, /32_000/, '字数上限提示（32K）')
  assert.match(src, /创建你的第一个技能/, '空态引导文案')
  assert.match(src, /\/enabled/, '启停走 PATCH /enabled 端点')
})
