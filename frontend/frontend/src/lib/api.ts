import { config } from '@/config/env'
import type { UserBalancesResponse, UserRuleConfig, UserSessionInfo } from './types'

const TOKEN_KEY = 'token'
const USER_KEY = 'user'
const RULES_KEY = 'rules'
const BALANCES_KEY = 'balances'

export function buildApiUrl(
  template: string,
  params: Record<string, string | number> = {},
  query: Record<string, string | number | boolean | undefined> = {},
) {
  const path = template.replace(/\{([^}]+)\}/g, (_, key: string) =>
    encodeURIComponent(String(params[key] ?? '')),
  )
  const base = `${config.apiBaseUrl.replace(/\/$/, '')}/${path.replace(/^\//, '')}`
  const search = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== '') search.set(k, String(v))
  }
  const qs = search.toString()
  return qs ? `${base}?${qs}` : base
}

export function authHeaders(extra: HeadersInit = {}): HeadersInit {
  const token = typeof window === 'undefined' ? null : localStorage.getItem(TOKEN_KEY)
  return {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extra,
  }
}

async function parseErrorMessage(response: Response): Promise<string> {
  const text = await response.text().catch(() => '')
  if (!text) return `Error ${response.status}: no se pudo completar la solicitud`
  try {
    const parsed = JSON.parse(text) as { detail?: unknown; message?: string }
    if (typeof parsed.detail === 'string') return parsed.detail
    if (Array.isArray(parsed.detail)) {
      const msgs = parsed.detail
        .map((item) =>
          item && typeof item === 'object' && 'msg' in item ? String((item as { msg: unknown }).msg) : '',
        )
        .filter(Boolean)
      if (msgs.length) return msgs.join('. ')
    }
    if (typeof parsed.message === 'string') return parsed.message
  } catch {
    // Plain text response
  }
  return text
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export async function apiRequest<T>(
  template: string,
  options: RequestInit = {},
  params: Record<string, string | number> = {},
  query: Record<string, string | number | boolean | undefined> = {},
): Promise<T> {
  const response = await fetch(buildApiUrl(template, params, query), {
    ...options,
    headers: authHeaders(options.headers),
  })
  if (!response.ok) {
    throw new ApiError(await parseErrorMessage(response), response.status)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

export async function downloadPdf(
  template: string,
  params: Record<string, string | number>,
  fallbackFilename: string,
): Promise<void> {
  const token = getAccessToken()
  const headers: Record<string, string> = { Accept: 'application/pdf' }
  if (token) headers.Authorization = `Bearer ${token}`

  const response = await fetch(buildApiUrl(template, params), {
    method: 'GET',
    headers,
  })
  if (!response.ok) {
    throw new ApiError(await parseErrorMessage(response), response.status)
  }

  const blob = await response.blob()
  const disposition = response.headers.get('Content-Disposition') || ''
  const match = disposition.match(/filename="?([^";]+)"?/i)
  const filename = match?.[1] || fallbackFilename

  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function getAccessToken(): string | null {
  if (typeof window === 'undefined') return null
  return localStorage.getItem(TOKEN_KEY)
}

export function saveSession(data: {
  access_token?: string
  user: UserSessionInfo
  rules?: UserRuleConfig
  balances?: UserBalancesResponse | null
}) {
  if (typeof window === 'undefined') return
  if (data.access_token) localStorage.setItem(TOKEN_KEY, data.access_token)
  localStorage.setItem(USER_KEY, JSON.stringify(data.user))
  if (data.rules) localStorage.setItem(RULES_KEY, JSON.stringify(data.rules))
  if (data.balances) localStorage.setItem(BALANCES_KEY, JSON.stringify(data.balances))
  window.dispatchEvent(new Event('belo-session-change'))
}

export function clearSession() {
  if (typeof window === 'undefined') return
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
  localStorage.removeItem(RULES_KEY)
  localStorage.removeItem(BALANCES_KEY)
  window.dispatchEvent(new Event('belo-session-change'))
}

export function getStoredUser(): UserSessionInfo | null {
  if (typeof window === 'undefined') return null
  const raw = localStorage.getItem(USER_KEY)
  if (!raw) return null
  try {
    const parsed = JSON.parse(raw) as UserSessionInfo | { user?: UserSessionInfo }
    if ('id' in parsed && typeof parsed.id === 'string') return parsed
    if ('user' in parsed && parsed.user && typeof parsed.user.id === 'string') return parsed.user
  } catch {
    return null
  }
  return null
}

export function getStoredRules(): UserRuleConfig | null {
  if (typeof window === 'undefined') return null
  const raw = localStorage.getItem(RULES_KEY)
  if (!raw) return null
  try {
    return JSON.parse(raw) as UserRuleConfig
  } catch {
    return null
  }
}

export function getStoredBalances(): UserBalancesResponse | null {
  if (typeof window === 'undefined') return null
  const raw = localStorage.getItem(BALANCES_KEY)
  if (!raw) return null
  try {
    return JSON.parse(raw) as UserBalancesResponse
  } catch {
    return null
  }
}

export function formatRelativeTime(iso?: string | null): string {
  if (!iso) return 'Recién'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return 'Recién'
  const diffSec = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000))
  if (diffSec < 60) return 'Hace instantes'
  const diffMin = Math.floor(diffSec / 60)
  if (diffMin < 60) return `Hace ${diffMin} min`
  const diffHr = Math.floor(diffMin / 60)
  if (diffHr < 24) return `Hace ${diffHr} h`
  return date.toLocaleDateString('es-AR', { day: '2-digit', month: 'short' })
}

export function formatDateTime(iso?: string | null): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString('es-AR', {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

export function isActionableStatus(status: string): boolean {
  return status === 'PENDING_APPROVAL' || status === 'SUSPICIOUS_HOLD'
}

export function formatProposalStatus(status: string): { label: string; tone: 'pending' | 'approved' | 'rejected' } {
  switch (status) {
    case 'PENDING_APPROVAL':
      return { label: 'Pendiente', tone: 'pending' }
    case 'SUSPICIOUS_HOLD':
      return { label: 'Revisión de seguridad', tone: 'pending' }
    case 'EXECUTED':
      return { label: 'Ejecutada', tone: 'approved' }
    case 'AUTO_APPROVED':
      return { label: 'Auto-aprobada', tone: 'approved' }
    case 'HUMAN_APPROVED':
      return { label: 'Aprobada', tone: 'approved' }
    case 'BLOCKED_RULE':
      return { label: 'Bloqueada por regla', tone: 'rejected' }
    case 'REJECTED':
      return { label: 'Rechazada', tone: 'rejected' }
    case 'FAILED':
      return { label: 'Fallida', tone: 'rejected' }
    default:
      return { label: status, tone: 'pending' }
  }
}

export function formatEventTitle(eventType: string): string {
  switch (eventType) {
    case 'PAYMENT':
      return 'Pago'
    case 'INCOME_RECEIVED':
      return 'Ingreso recibido'
    case 'INVESTMENT':
      return 'Inversión'
    case 'SAVING':
      return 'Ahorro'
    case 'SWAP':
      return 'Conversión'
    case 'BELOTAG_TRANSFER':
      return 'Envío a $belotag'
    case 'PIX_PAYMENT':
      return 'Pago PIX'
    case 'BRIDGE':
      return 'Transferencia entre redes'
    default:
      return 'Operación'
  }
}

export function formatTargetDisplay(ev: {
  event_type: string
  merchant_or_target: string
  belotag?: string | null
  pix_key?: string | null
}): string {
  if (ev.event_type === 'BELOTAG_TRANSFER' || ev.belotag) {
    const tag = (ev.belotag || ev.merchant_or_target || '').replace(/^[@$]/, '')
    return `@${tag} · Red interna Belo`
  }
  if (ev.event_type === 'PIX_PAYMENT' || ev.pix_key) {
    return `PIX · ${ev.pix_key || ev.merchant_or_target}`
  }
  return ev.merchant_or_target
}

export function computeRouteFeeUsd(route?: { steps?: { estimated_fee_usd?: string | number }[] } | null): number {
  if (!route?.steps?.length) return 0
  return route.steps.reduce((acc, step) => acc + Number(step.estimated_fee_usd ?? 0), 0)
}

export type ExecutionMode = 'live' | 'simulation'

const EXECUTION_MODE_KEY = 'belo_execution_mode'

export function getExecutionMode(): ExecutionMode {
  if (typeof window === 'undefined') return 'live'
  const stored = window.localStorage.getItem(EXECUTION_MODE_KEY)
  return stored === 'simulation' ? 'simulation' : 'live'
}

export function setExecutionMode(mode: ExecutionMode): void {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(EXECUTION_MODE_KEY, mode)
}

export function isDemoTarget(ev: {
  merchant_or_target?: string | null
  belotag?: string | null
  pix_key?: string | null
}): boolean {
  return [ev.merchant_or_target, ev.belotag, ev.pix_key].some((val) => {
    const cleaned = (val ?? '').trim().toLowerCase()
    return cleaned.startsWith('demo_') || cleaned.startsWith('@demo_') || cleaned.startsWith('$demo_')
  })
}
