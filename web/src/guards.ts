// 输入与路由参数守卫：纯函数，便于单测（guards.test.ts）

/** IME 组字确认回车判定：isComposing 之外再兜一层 keyCode 229（Safari compositionend 乱序）。 */
export function isImeConfirmingEnter(e: {
  isComposing?: boolean | null
  keyCode?: number | null
}): boolean {
  return Boolean(e.isComposing) || e.keyCode === 229
}

/** 路由 :id 参数 → 会话 id；非有限数字（NaN/缺省）一律 null，避免对 /conversations/NaN 发请求。 */
export function cidFromParam(id: string | undefined): number | null {
  if (!id) return null
  const n = Number(id)
  return Number.isFinite(n) ? n : null
}
