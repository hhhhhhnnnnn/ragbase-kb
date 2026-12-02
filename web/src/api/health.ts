import { apiFetch } from './client'

export type Health = { status: string; version: string }

export function getHealth(): Promise<Health> {
  return apiFetch<Health>('/health')
}
