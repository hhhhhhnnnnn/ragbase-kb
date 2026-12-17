// composer 内的工具权限触发器（tool-permission-mode Task 6，视觉标准 explore/a.html）：
// h32 幽灵文字钮（盾牌 + 档名 + chevron），上开菜单三行（图标 + 档名 + 一句描述），
// 当前档 accent-soft + 勾；静态渲染断言结构与档名（交互走 e2e）。
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { ComposerToolMode } from './ComposerToolMode'

test('the trigger names the current mode', () => {
  const html = renderToStaticMarkup(createElement(ComposerToolMode, { value: 'ask', onChange: () => {} }))
  assert.match(html, /data-composer-toolmode/)
  assert.match(html, /每次询问/)
})

test('each mode names itself; allow warns about direct execution', () => {
  for (const [value, label] of [['view', '仅查看'], ['ask', '每次询问'], ['allow', '完全同意']] as const) {
    const html = renderToStaticMarkup(createElement(ComposerToolMode, { value, onChange: () => {} }))
    assert.match(html, new RegExp(label))
    if (value === 'allow') assert.match(html, /名单内工具将直接执行/)
  }
})

test('the open menu lists the three modes with one-line descriptions and checks the current one', () => {
  const html = renderToStaticMarkup(createElement(ComposerToolMode, { value: 'allow', onChange: () => {}, defaultOpen: true }))
  assert.match(html, /仅查看/)
  assert.match(html, /不调用任何工具/)
  assert.match(html, /每次询问/)
  assert.match(html, /每次调用前先征求你的同意/)
  assert.match(html, /完全同意/)
  assert.match(html, /名单内工具直接执行/)
  assert.match(html, /data-tool-mode="view"/)
  assert.match(html, /data-tool-mode="ask"/)
  assert.match(html, /data-tool-mode="allow"[^>]*aria-checked="true"/)
  assert.match(html, /当前会话记住所选档位/)
})
