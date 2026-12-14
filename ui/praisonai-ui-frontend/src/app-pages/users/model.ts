/**
 * Users page data (ragbase, frontend-kb-users-pages Task 10): rows from
 * GET /api/v1/users, the admin gate from GET /api/auth/status, and the
 * bcrypt 72-byte password limit the form enforces before POSTing.
 */
import { toMs } from '../shared'

const obj = (v: unknown) => (v && typeof v === 'object' ? (v as Record<string, unknown>) : {})
const str = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : null)

export interface UserRow {
  id: number
  username: string
  isAdmin: boolean
  disabled: boolean
  created: number
}

/** GET /api/v1/users → 账号列表行（无 id/用户名的行丢弃）。 */
export function userRows(body: unknown): UserRow[] {
  if (!Array.isArray(body)) return []
  return body.flatMap((raw): UserRow[] => {
    const e = obj(raw)
    const id = typeof e.id === 'number' ? e.id : Number.NaN
    const username = str(e.username)
    if (!Number.isFinite(id) || !username) return []
    return [{
      id,
      username,
      isAdmin: e.is_admin === true,
      disabled: e.disabled === true,
      created: toMs(e.create_time),
    }]
  })
}

/** true 当页面必须拒绝行动：当前身份不是已登录的 admin。 */
export function needsAdminGate(status: unknown): boolean {
  const s = obj(status)
  return !(s.authenticated === true && s.is_admin === true)
}

/** bcrypt 硬上限 72 UTF-8 字节——提交前提示，免得服务端 422。 */
export function pwTooLong(password: string): boolean {
  return new TextEncoder().encode(password).length > 72
}
