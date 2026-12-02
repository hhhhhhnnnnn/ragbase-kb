import { apiFetch } from './client'

export type McpTransport = 'stdio' | 'sse' | 'streamable_http'

/** 出参字段名 = 列名（*_json），与后端 McpConnectionOut 一致。 */
export type McpConnection = {
  id: number
  server_name: string
  transport: McpTransport
  command: string | null
  args_json: string[] | null
  url: string | null
  headers_json: Record<string, string> | null
  env_json: Record<string, string> | null
  cwd: string | null
  timeout: number
  enabled: boolean
  description: string | null
}

/** 入参字段名不带 _json（后端 Create/Update schema）。 */
export type McpConnectionInput = {
  server_name?: string
  transport?: McpTransport
  command?: string | null
  args?: string[] | null
  url?: string | null
  headers?: Record<string, string> | null
  env?: Record<string, string> | null
  cwd?: string | null
  timeout?: number
  enabled?: boolean
  description?: string | null
}

export function listMcp(): Promise<McpConnection[]> {
  return apiFetch<McpConnection[]>('/api/v1/mcp')
}

export function createMcp(body: McpConnectionInput): Promise<McpConnection> {
  return apiFetch<McpConnection>('/api/v1/mcp', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

/** server_name / transport 后端 forbid（改 = 删除重建），Update 不含这两个字段。 */
export function updateMcp(id: number, body: McpConnectionInput): Promise<McpConnection> {
  return apiFetch<McpConnection>(`/api/v1/mcp/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export function deleteMcp(id: number): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(`/api/v1/mcp/${id}`, { method: 'DELETE' })
}
