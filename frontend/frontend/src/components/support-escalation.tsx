'use client'

import { useCallback, useEffect, useState } from 'react'
import { AlertTriangle, LifeBuoy, ShieldAlert, Ticket } from 'lucide-react'
import { config } from '@/config/env'
import { ApiError, apiRequest, formatDateTime } from '@/lib/api'
import type { EscalationResponse, ProposalResponse, SupportTicket } from '@/lib/types'

/** Statuses where "el riesgo persiste" — must mirror ESCALATABLE_STATUSES in the backend. */
const ESCALATABLE_STATUSES = new Set(['SUSPICIOUS_HOLD', 'BLOCKED_RULE', 'FAILED'])

export function canEscalate(status: string): boolean {
  return ESCALATABLE_STATUSES.has(status)
}

const RISK_LABELS: Record<SupportTicket['risk_level'], string> = {
  HIGH: 'Riesgo alto',
  MEDIUM: 'Riesgo medio',
}

const TICKET_STATUS_LABELS: Record<SupportTicket['status'], string> = {
  IN_REVIEW: 'En revisión',
  RESOLVED: 'Resuelto',
  DISMISSED: 'Desestimado',
}

interface SupportEscalationProps {
  proposal: ProposalResponse
  /** Signed Magic Link token when rendered outside an authenticated session. */
  approvalToken?: string
  /** Optional key to re-fetch ticket status (e.g. after agentic proof verification). */
  refreshKey?: string
  /** Called after a ticket is created, so the parent can refresh the audit trail. */
  onEscalated?: (ticket: SupportTicket) => void
}

/**
 * UC12 — "Escalar a Soporte Belo".
 *
 * Displays the support ticket card whenever the agent (or compliance) has escalated
 * a proposal. Manual escalation is only offered for technical `FAILED` operations.
 */
export function SupportEscalation({
  proposal,
  approvalToken = '',
  refreshKey = '',
  onEscalated,
}: SupportEscalationProps) {
  const [ticket, setTicket] = useState<SupportTicket | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [formOpen, setFormOpen] = useState(false)
  const [comment, setComment] = useState('')

  const eligible = canEscalate(proposal.status)

  const loadTicket = useCallback(async () => {
    if (!eligible) {
      setLoading(false)
      return
    }
    try {
      const headers: Record<string, string> = approvalToken
        ? { 'X-Approval-Token': approvalToken }
        : {}
      const existing = await apiRequest<SupportTicket | null>(
        config.endpoints.proposalSupportTicket,
        { headers },
        { proposal_id: proposal.id },
      )
      setTicket(existing ?? null)
    } catch {
      // A missing ticket is the normal case; never block the card on this read.
      setTicket(null)
    } finally {
      setLoading(false)
    }
  }, [approvalToken, eligible, proposal.id])

  useEffect(() => {
    void loadTicket()
  }, [loadTicket, refreshKey])

  async function escalate() {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const headers: Record<string, string> = approvalToken
        ? { 'X-Approval-Token': approvalToken }
        : {}
      const result = await apiRequest<EscalationResponse>(
        config.endpoints.proposalEscalate,
        {
          method: 'POST',
          headers,
          body: JSON.stringify({ user_comment: comment.trim() || null }),
        },
        { proposal_id: proposal.id },
      )
      setTicket(result.ticket)
      setNotice(result.message)
      setFormOpen(false)
      setComment('')
      onEscalated?.(result.ticket)
    } catch (e) {
      setError(
        e instanceof ApiError || e instanceof Error
          ? e.message
          : 'No se pudo escalar la operación a Soporte Belo.',
      )
    } finally {
      setBusy(false)
    }
  }

  if (!eligible || loading) return null

  if (ticket) {
    if (proposal.status !== 'FAILED') {
    return null
  }

  return (
      <div className="support-ticket" role="status">
        <div className="support-ticket-head">
          <span className="support-ticket-icon">
            <Ticket size={13} />
          </span>
          <div>
            <strong>Ticket {ticket.ticket_id}</strong>
            <small>
              Abierto el {formatDateTime(ticket.created_at)} · Respuesta estimada en{' '}
              {ticket.sla_hours} h hábiles
            </small>
          </div>
          <span className={`support-ticket-pill ${ticket.risk_level.toLowerCase()}`}>
            {RISK_LABELS[ticket.risk_level]} · {TICKET_STATUS_LABELS[ticket.status]}
          </span>
        </div>
        <p className="support-ticket-summary">{ticket.case_summary}</p>
        {notice && <p className="support-ticket-notice">{notice}</p>}
      </div>
    )
  }

  if (proposal.status !== 'FAILED') {
    return null
  }

  return (
    <div className="support-escalate">
      {!formOpen ? (
        <button
          type="button"
          className="support-escalate-btn"
          onClick={() => setFormOpen(true)}
        >
          <LifeBuoy size={14} /> Escalar a Soporte Belo
        </button>
      ) : (
        <div className="support-escalate-form">
          <div className="support-escalate-title">
            <ShieldAlert size={13} /> Escalar a Soporte Belo
          </div>
          <p>
            Se abrirá un ticket de revisión con el resumen del caso y quedará registrado en
            la auditoría de esta operación.
          </p>
          <textarea
            className="support-escalate-input"
            placeholder="Contanos qué pasó (opcional)"
            maxLength={500}
            rows={2}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
          <div className="support-escalate-actions">
            <button
              type="button"
              className="button-secondary"
              onClick={() => {
                setFormOpen(false)
                setComment('')
                setError('')
              }}
              disabled={busy}
            >
              Cancelar
            </button>
            <button
              type="button"
              className="support-escalate-btn primary"
              onClick={() => void escalate()}
              disabled={busy}
            >
              {busy ? 'Abriendo ticket…' : 'Confirmar escalamiento'}
            </button>
          </div>
        </div>
      )}
      {error && (
        <p className="support-escalate-error" role="alert">
          <AlertTriangle size={12} /> {error}
        </p>
      )}
    </div>
  )
}
