'use client'

import { useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { BellRing, ShieldAlert, X } from 'lucide-react'
import { config } from '@/config/env'
import { apiRequest, formatEventTitle, isActionableStatus } from '@/lib/api'
import type { ProposalResponse } from '@/lib/types'
import './alerts.css'

/** Pages dispatch this after creating or deciding something, to refresh the alerts at once. */
export const CHECK_ALERTS = 'belo-check-alerts'
/** Dispatched when a proposal changed, for example after approving it from Telegram. */
export const PROPOSALS_CHANGED = 'belo-proposals-changed'

const POLL_MS = 5000
const MAX_ALERTS = 3

export function AlertCenter({
  userId,
  onUpdate,
}: {
  userId: string
  onUpdate: (pendingCount: number, latestProposalId: string | null) => void
}) {
  const [alerts, setAlerts] = useState<ProposalResponse[]>([])
  const known = useRef<Map<string, string> | null>(null)
  const notify = useRef(onUpdate)
  notify.current = onUpdate

  useEffect(() => {
    known.current = null
    setAlerts([])
    if (!userId) return
    let active = true

    async function check() {
      let list: ProposalResponse[]
      try {
        list = await apiRequest<ProposalResponse[]>(
          config.endpoints.userProposals,
          {},
          { user_id: userId },
        )
      } catch {
        return // Transient error: the next round tries again.
      }
      if (!active || !Array.isArray(list)) return

      const waiting = list.filter((p) => isActionableStatus(p.status))
      notify.current(waiting.length, list[0]?.id ?? null)

      const previous = known.current
      const current = new Map(list.map((p) => [p.id, p.status as string]))
      known.current = current

      const fresh = previous ? waiting.filter((p) => !previous.has(p.id)) : waiting
      setAlerts((shown) => {
        const stillWaiting = shown.filter(
          (a) => isActionableStatus(current.get(a.id) ?? '') && !fresh.some((f) => f.id === a.id),
        )
        return [...fresh, ...stillWaiting].slice(0, MAX_ALERTS)
      })

      const changed =
        previous !== null &&
        (current.size !== previous.size ||
          list.some((p) => previous.get(p.id) !== p.status))
      if (changed) window.dispatchEvent(new Event(PROPOSALS_CHANGED))
    }

    const run = () => void check()
    run()
    const timer = setInterval(run, POLL_MS)
    window.addEventListener(CHECK_ALERTS, run)
    return () => {
      active = false
      clearInterval(timer)
      window.removeEventListener(CHECK_ALERTS, run)
    }
  }, [userId])

  if (alerts.length === 0) return null

  return (
    <div className="alert-stack" role="status" aria-live="polite">
      {alerts.map((p) => {
        const held = p.status === 'SUSPICIOUS_HOLD'
        const Icon = held ? ShieldAlert : BellRing
        return (
          <div key={p.id} className={`alert-card ${held ? 'held' : ''}`}>
            <Icon size={18} />
            <div>
              <strong>{held ? 'Operación retenida' : 'Esperando tu aprobación'}</strong>
              <small>
                {formatEventTitle(p.normalized_event.event_type)} ·{' '}
                {Number(p.normalized_event.amount).toLocaleString('es-AR', {
                  maximumFractionDigits: 2,
                })}{' '}
                {p.normalized_event.from_currency} · {p.normalized_event.merchant_or_target}
              </small>
            </div>
            <Link href={`/approve/${p.id}`} className="approve-button">
              Revisar
            </Link>
            <button
              type="button"
              aria-label="Cerrar aviso"
              onClick={() => setAlerts((shown) => shown.filter((a) => a.id !== p.id))}
            >
              <X size={15} />
            </button>
          </div>
        )
      })}
    </div>
  )
}
