/** REST 薄封装：错误归一化为 ApiError（detail 恒为可读字符串）。 */

export class ApiError extends Error {
  status: number
  detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

/** payload（json body）→ 可读 detail 字符串。FastAPI 两种形状归一化（RF#2）：
 *  - 字符串（409/404/413/415/502…）原样
 *  - 数组（422 pydantic 校验）→ "字段: 消息" 逐项拼接
 */
export function detailFromPayload(payload: unknown, fallback: string): string {
  const raw = (payload as { detail?: unknown } | null)?.detail
  if (typeof raw === 'string') return raw
  if (Array.isArray(raw)) {
    return raw
      .map((item) => {
        const it = item as { loc?: unknown[]; msg?: string }
        const field = Array.isArray(it.loc) ? String(it.loc[it.loc.length - 1]) : '?'
        return `${field}: ${it.msg ?? 'invalid'}`
      })
      .join('；')
  }
  return fallback
}

export async function readApiError(resp: Response): Promise<ApiError> {
  let payload: unknown = null
  try {
    payload = await resp.json()
  } catch {
    /* 空/非 JSON body */
  }
  return new ApiError(resp.status, detailFromPayload(payload, `HTTP ${resp.status}`))
}

/* ── M7 极简鉴权：localStorage 令牌 + 统一头合并 + 401 广播 ── */

export const TOKEN_KEY = 'ragbase-token'

export function getStoredToken(): string {
  return globalThis.localStorage?.getItem(TOKEN_KEY) ?? ''
}

export function setStoredToken(token: string): void {
  globalThis.localStorage?.setItem(TOKEN_KEY, token)
}

/** 鉴权头：有令牌时返回 Authorization，无则空对象。fetch 走 mergeHeaders，XHR 上传等手动设头场景直接用它。 */
export function authHeaders(): Record<string, string> {
  const token = getStoredToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

/** 合并鉴权头与调用方 headers；纯对象/元组保留原始键名大小写，Headers 实例经 forEach（键名小写化）。 */
export function mergeHeaders(init?: HeadersInit): Record<string, string> {
  const out = { ...authHeaders() }
  if (init) {
    if (init instanceof Headers) init.forEach((v, k) => { out[k] = v })
    else if (Array.isArray(init)) for (const [k, v] of init) out[k] = v
    else Object.assign(out, init)
  }
  return out
}

/** 401 统一广播：AuthGate 监听后弹令牌录入框（sse 流与 REST 共用）。 */
export function notifyUnauthorized(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('ragbase:unauthorized'))
  }
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(path, {
    ...init,
    headers: mergeHeaders(init?.headers),
  })
  if (resp.status === 401) notifyUnauthorized()
  if (!resp.ok) throw await readApiError(resp)
  return (await resp.json()) as T
}
