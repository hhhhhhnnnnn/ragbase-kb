/**
 * Plugin theme presets (registerThemePreset, a plugin's themes()): the
 * viewer's choice, and the CSS that applies it. A preset only sets L0 seed
 * tokens; theme.css derives every other colour from them.
 *
 * The choice is a per-viewer convenience in localStorage; an unknown or
 * removed preset means the app's own theme.
 */
import { useEffect, useSyncExternalStore } from 'react'
import { useThemePresets, type ThemePreset } from '@/sdk/contributions'

export const THEME_PRESET_KEY = 'aiui-theme-preset'
export const THEME_PRESET_ATTR = 'data-aiui-preset'
const STYLE_ID = 'aiui-plugin-themes'

/**
 * ragbase's default preset (P3, design §7.0): Pro Graphite. The upstream
 * default accent is indigo — a default nobody chose, and one the user
 * explicitly rejected as "too AI". A viewer's own pick (any of the four
 * presets) is stored in localStorage and always wins over this default.
 */
export const DEFAULT_PRESET_ID = 'pro.graphite'

function declarations(tokens: Readonly<Record<string, string>>): string {
  return Object.entries(tokens)
    .map(([k, v]) => `${k}: ${v};`)
    .join(' ')
}

/**
 * One rule per preset and mode. Unlayered, and more specific than the
 * server's seed tag (`:root`), so the chosen preset wins; light tokens are
 * scoped to `:not(.dark)` so they never leak into dark mode. Ids and tokens
 * were validated by registerThemePreset.
 */
export function presetCss(presets: readonly ThemePreset[]): string {
  const rules: string[] = []
  for (const p of presets) {
    const sel = `html[${THEME_PRESET_ATTR}="${p.id}"]`
    if (Object.keys(p.light).length) rules.push(`${sel}:not(.dark) { ${declarations(p.light)} }`)
    if (Object.keys(p.dark).length) rules.push(`${sel}.dark { ${declarations(p.dark)} }`)
  }
  return rules.join('\n')
}

function readStored(): string | null {
  try {
    return globalThis.localStorage?.getItem(THEME_PRESET_KEY) || null
  } catch {
    return null
  }
}

let selected: string | null | undefined
const listeners = new Set<() => void>()

/** The effective preset id: the stored choice, or the ragbase default (Pro Graphite). */
export function getSelected(): string | null {
  if (selected === undefined) selected = readStored() ?? DEFAULT_PRESET_ID
  return selected
}

/** Test-only: forget the module-level choice cache. */
export function resetThemePresetForTests(): void {
  selected = undefined
}

/** Pick a preset by id, or null for the default preset (persisted as the default's id —
 * 终审 I4：选「默认」必须跨 reload 一致，曾只删 key 导致刷新回弹）。 */
export function setThemePreset(id: string | null): void {
  selected = id ?? DEFAULT_PRESET_ID
  try {
    globalThis.localStorage?.setItem(THEME_PRESET_KEY, selected)
  } catch {
    /* per-viewer convenience only */
  }
  for (const fn of [...listeners]) fn()
}

function subscribe(fn: () => void) {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}

const noPreset = () => null

/** The chosen preset id (it may name a preset that is not registered). */
export function useThemePresetChoice(): string | null {
  return useSyncExternalStore(subscribe, getSelected, noPreset)
}

/** Keep the presets' CSS and `<html data-aiui-preset>` in step with the registry and the choice. */
export function useApplyThemePresets(): void {
  const presets = useThemePresets()
  const choice = useThemePresetChoice()
  useEffect(() => {
    if (presets.length === 0) return
    const el = document.createElement('style')
    el.id = STYLE_ID
    el.textContent = presetCss(presets)
    document.head.appendChild(el)
    return () => el.remove()
  }, [presets])
  const active = choice !== null && presets.some((p) => p.id === choice) ? choice : null
  useEffect(() => {
    const root = document.documentElement
    if (active) root.setAttribute(THEME_PRESET_ATTR, active)
    else root.removeAttribute(THEME_PRESET_ATTR)
  }, [active])
}
