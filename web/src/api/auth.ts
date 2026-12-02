/** M9 认证 API：登录 → JWT 存 localStorage（键沿用 ragbase-token）。 */
import { apiFetch } from './client'

export type LoginResult = { access_token: string; username: string; is_admin: boolean }

export function login(username: string, password: string): Promise<LoginResult> {
  return apiFetch<LoginResult>('/api/v1/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
}

export type Me = { id: number; username: string; is_admin: boolean }

export function me(): Promise<Me> {
  return apiFetch<Me>('/api/v1/auth/me')
}
