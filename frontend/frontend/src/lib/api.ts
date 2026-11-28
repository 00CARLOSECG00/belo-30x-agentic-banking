import { config } from '@/config/env'

export function buildApiUrl(template: string, params: Record<string, string | number> = {}) {
  const path = template.replace(/\{([^}]+)\}/g, (_, key: string) => encodeURIComponent(String(params[key] ?? '')))
  return `${config.apiBaseUrl.replace(/\/$/, '')}/${path.replace(/^\//, '')}`
}

export function authHeaders(extra: HeadersInit = {}): HeadersInit {
  const token = typeof window === 'undefined' ? null : localStorage.getItem('token')
  return { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...extra }
}

export async function apiRequest<T>(template: string, options: RequestInit = {}, params: Record<string, string | number> = {}): Promise<T> {
  const response = await fetch(buildApiUrl(template, params), { ...options, headers: authHeaders(options.headers) })
  if (!response.ok) {
    const message = await response.text().catch(() => '')
    throw new Error(message || `Error ${response.status}: no se pudo completar la solicitud`)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}
