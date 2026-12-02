/** M9 admin 用户管理 API。 */
import { apiFetch } from './client'

export type UserRow = {
  id: number
  username: string
  is_admin: boolean
  disabled: boolean
  create_time: string | null
}

export const listUsers = () => apiFetch<UserRow[]>('/api/v1/users')

export const createUser = (username: string, password: string, is_admin = false) =>
  apiFetch<UserRow>('/api/v1/users', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password, is_admin }),
  })

export const patchUser = (id: number, body: { disabled?: boolean; password?: string; is_admin?: boolean }) =>
  apiFetch<UserRow>(`/api/v1/users/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
