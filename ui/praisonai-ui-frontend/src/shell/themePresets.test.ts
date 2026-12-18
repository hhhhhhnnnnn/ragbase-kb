/**
 * Default theme preset tests (ragbase P3, design §7.0): with no stored
 * choice the shell defaults to Pro Graphite (the user rejected the upstream
 * indigo default); any stored choice — including Pro Indigo — is respected.
 */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { DEFAULT_PRESET_ID, getSelected, resetThemePresetForTests, setThemePreset } from './themePresets'

/** node has no localStorage: a minimal in-memory stand-in for persistence assertions. */
const store = new Map<string, string>()
;(globalThis as Record<string, unknown>).localStorage = {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => void store.set(k, v),
  removeItem: (k: string) => void store.delete(k),
}

test('no stored choice → the default preset is Pro Graphite', () => {
  resetThemePresetForTests()
  assert.equal(getSelected(), DEFAULT_PRESET_ID)
  assert.equal(DEFAULT_PRESET_ID, 'pro.graphite')
})

test('a stored choice is respected (indigo survives the graphite default)', () => {
  store.clear()
  resetThemePresetForTests()
  setThemePreset('pro.indigo')
  assert.equal(getSelected(), 'pro.indigo')
})

test('choosing "默认" (null) persists the graphite preset across reload', () => {
  // 终审 I4：显式选「默认」曾只删 key → 刷新后又落默认，语义拧巴。
  // 现在 null = 显式选择默认，持久化 graphite 预设 id。
  store.clear()
  resetThemePresetForTests()
  setThemePreset('pro.indigo')
  setThemePreset(null)
  assert.equal(getSelected(), DEFAULT_PRESET_ID, '会话内立即回到 graphite')
  assert.equal(store.get('aiui-theme-preset'), 'pro.graphite', '持久化（刷新后仍是 graphite）')
})
