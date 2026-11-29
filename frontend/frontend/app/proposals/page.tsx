'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { Clock3, Download, FileText, Fingerprint, RefreshCw } from 'lucide-react'
import { config } from '@/config/env'
import {
  apiRequest,
  computeRouteFeeUsd,
  downloadPdf,
  formatEventTitle,
  formatTargetDisplay,
  formatProposalStatus,
  formatRelativeTime,
  getStoredUser,
  isActionableStatus,
} from '@/lib/api'
import type { ProposalResponse, RouteOption } from '@/lib/types'
import { CHECK_ALERTS, PROPOSALS_CHANGED } from '@/components/alert-center'
import { TokenIcon } from '@/components/app-shell'
import {
  getOutputToken,
  getRouteFeeUsd,
  getRouteProtocolTitle,
  getRouteTimeLabel,
  RouteComparison,
} from '@/components/route-comparison'
import { SupportEscalation } from '@/components/support-escalation'

export default function Proposals() {
  const router = useRouter()
  const [rows, setRows] = useState<ProposalResponse[]>([])
  const [selectedRoutes, setSelectedRoutes] = useState<Record<string, RouteOption>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState('')
  const [pdfBusyId, setPdfBusyId] = useState('')
  const [summaryPdfBusy, setSummaryPdfBusy] = useState(false)

  async function handleDownloadAuditPdf(proposalId: string) {
    setPdfBusyId(proposalId)
    setError('')
    try {
      await downloadPdf(
        config.endpoints.proposalAuditPdf,
        { proposal_id: proposalId },
        `belo-auditoria-${proposalId.slice(0, 8)}.pdf`,
      )
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo generar el comprobante PDF.')
    } finally {
      setPdfBusyId('')
    }
  }

  async function handleDownloadSummaryPdf() {
    const activeUser = getStoredUser()
    if (!activeUser?.id) return
    setSummaryPdfBusy(true)
    setError('')
    try {
      await downloadPdf(
        config.endpoints.userSummaryPdf,
        { user_id: activeUser.id },
        `belo-resumen-${activeUser.belotag.replace('$', '')}.pdf`,
      )
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo generar el resumen PDF.')
    } finally {
      setSummaryPdfBusy(false)
    }
  }

  const load = useCallback(async (silent = false) => {
    const activeUser = getStoredUser()
    if (!activeUser?.id) {
      router.replace('/login')
      return
    }
    if (!silent) {
      setLoading(true)
      setError('')
    }
    try {
      const result = await apiRequest<ProposalResponse[]>(
        config.endpoints.userProposals,
        {},
        { user_id: activeUser.id },
      )
      setRows(Array.isArray(result) ? result : [])
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : 'No se pudieron cargar las propuestas desde el backend.',
      )
    } finally {
      setLoading(false)
    }
  }, [router])

  useEffect(() => {
    void load()
    const refresh = () => void load(true)
    window.addEventListener(PROPOSALS_CHANGED, refresh)
    return () => window.removeEventListener(PROPOSALS_CHANGED, refresh)
  }, [load])

  async function decide(proposal_id: string, decision: 'APPROVE' | 'REJECT', selectedRouteId?: string) {
    setBusy(proposal_id)
    setNotice('')
    setError('')
    try {
      const payload: Record<string, unknown> = { decision, decided_via: 'WEB_UI' }
      if (decision === 'APPROVE' && selectedRouteId) {
        payload.selected_route_id = selectedRouteId
      }
      const updated = await apiRequest<ProposalResponse>(
        config.endpoints.proposalDecide,
        { method: 'POST', body: JSON.stringify(payload) },
        { proposal_id },
      )
      setRows((current) => current.map((p) => (p.id === proposal_id ? updated : p)))
      window.dispatchEvent(new Event(CHECK_ALERTS))
      setNotice(
        decision === 'APPROVE'
          ? 'Propuesta aprobada y ejecutada correctamente.'
          : 'Propuesta rechazada.',
      )
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo registrar tu decisión.')
    } finally {
      setBusy('')
    }
  }

  const pendingRows = rows.filter((p) => isActionableStatus(p.status))
  const resolvedRows = rows.filter((p) => !isActionableStatus(p.status))

  return (
    <div className="subpage">
      <div className="welcome-row">
        <div>
          <div className="eyebrow">
            <span className="eyebrow-line" />
            CENTRO DE DECISIONES
          </div>
          <h1>
            Tus <span>propuestas</span>
          </h1>
          <p className="subtitle">Vos decidís qué pasa con cada movimiento.</p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="button-secondary"
            onClick={() => void handleDownloadSummaryPdf()}
            disabled={summaryPdfBusy}
          >
            <Download size={15} /> {summaryPdfBusy ? 'Generando PDF...' : 'Descargar resumen PDF'}
          </button>
          <button className="button-secondary" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={15} /> {loading ? 'Actualizando…' : 'Actualizar'}
          </button>
        </div>
      </div>

      {error && (
        <div className="inline-error" role="alert">
          {error}
        </div>
      )}
      {notice && (
        <div className="toast-message" role="status">
          {notice}
        </div>
      )}

      <div className="panel full-proposals">
        <div className="panel-heading">
          <div>
            <div className="section-kicker">
              <Clock3 size={13} /> PENDIENTES
            </div>
            <h2>Esperando tu aprobación</h2>
          </div>
          <span className="count-badge">{pendingRows.length}</span>
        </div>
        <p>Revisá el destino, la ruta y el motivo de cada operación antes de aprobarla.</p>

        <div className="inbox-list">
          {loading ? (
            <div className="skeleton-line" />
          ) : pendingRows.length > 0 ? (
            pendingRows.map((p) => {
              const ev = p.normalized_event
              const activeRoute = selectedRoutes[p.id] ?? p.selected_route ?? null
              const feeUsd = activeRoute
                ? getRouteFeeUsd(activeRoute)
                : computeRouteFeeUsd(p.selected_route)
              const routeLabel = activeRoute ? getRouteProtocolTitle(activeRoute) : ev.to_chain
              const timeLabel = activeRoute ? getRouteTimeLabel(activeRoute) : null
              const netOut = activeRoute ? Number(activeRoute.estimated_output ?? 0) : null
              const outToken = activeRoute
                ? getOutputToken(activeRoute, ev.to_currency)
                : ev.to_currency
              const isCustomRoute = Boolean(
                activeRoute &&
                  p.selected_route &&
                  activeRoute.route_id !== p.selected_route.route_id,
              )
              return (
                <div key={p.id} className="proposal-card-wrap">
                  <article className="proposal-row">
                    <TokenIcon ticker={ev.from_currency} chain={ev.from_chain} />
                    <div className="proposal-info">
                      <strong>
                        {formatEventTitle(ev.event_type)} <span>· {formatTargetDisplay(ev)}</span>
                      </strong>
                      <small>{p.human_explanation || p.rule_evaluation_reason}</small>
                      <div className="proposal-route">
                        <span>
                          <span className="route-dot" />{' '}
                          {isCustomRoute ? 'Ruta elegida' : 'Ruta sugerida'}{' '}
                          <b>
                            {routeLabel} · ${feeUsd.toFixed(2)}
                            {timeLabel ? ` · ${timeLabel}` : ''}
                          </b>
                        </span>
                        {activeRoute && (
                          <span className="route-direct">
                            Costo {Number(activeRoute.total_cost_pct).toFixed(2)}%
                            {netOut !== null
                              ? ` · Neto ${netOut.toLocaleString('es-AR', { maximumFractionDigits: 2 })} ${outToken}`
                              : ''}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="proposal-amount">
                      <strong>
                        {Number(ev.amount).toLocaleString('es-AR', { maximumFractionDigits: 2 })}{' '}
                        <small>{ev.from_currency}</small>
                      </strong>
                      <span>{formatRelativeTime(p.created_at)}</span>
                    </div>
                    <div className="proposal-actions">
                      <button
                        type="button"
                        className="button-secondary"
                        disabled={pdfBusyId === p.id}
                        onClick={() => void handleDownloadAuditPdf(p.id)}
                      >
                        <FileText size={14} />{' '}
                        {pdfBusyId === p.id ? 'Generando PDF...' : 'Descargar comprobante PDF'}
                      </button>
                      {p.status !== 'SUSPICIOUS_HOLD' && (
                        <Link href={`/approve/${p.id}`} className="button-secondary">
                          Revisar
                        </Link>
                      )}
                      <button
                        className="reject-button"
                        disabled={busy === p.id}
                        onClick={() => void decide(p.id, 'REJECT')}
                      >
                        Rechazar
                      </button>
                      {p.status === 'SUSPICIOUS_HOLD' ? (
                        <Link href={`/approve/${p.id}`} className="approve-button">
                          Revisar caso
                        </Link>
                      ) : (
                        <button
                          className="approve-button"
                          disabled={busy === p.id}
                          onClick={() => void decide(p.id, 'APPROVE', activeRoute?.route_id)}
                        >
                          {busy === p.id ? '…' : 'Aprobar'}
                        </button>
                      )}
                    </div>
                    <Link
                      href={`/audit/${p.id}`}
                      className="audit-link"
                      aria-label="Ver auditoría"
                    >
                      <Fingerprint size={17} />
                    </Link>
                  </article>
                  <RouteComparison
                    proposal={p}
                    selectable
                    selectedRouteId={activeRoute?.route_id}
                    onSelectRoute={(route) =>
                      setSelectedRoutes((prev) => ({ ...prev, [p.id]: route }))
                    }
                  />
                  <SupportEscalation proposal={p} />
                </div>
              )
            })
          ) : (
            <div className="empty-state" style={{ padding: '24px 0', textAlign: 'center' }}>
              <strong>Todo al día</strong>
              <p style={{ color: '#858596', fontSize: 11, marginTop: 6 }}>
                No tenés propuestas pendientes de aprobación.
              </p>
            </div>
          )}
        </div>
      </div>

      {resolvedRows.length > 0 && (
        <div className="panel full-proposals" style={{ marginTop: 16 }}>
          <div className="panel-heading">
            <div>
              <div className="section-kicker">
                <Fingerprint size={13} /> HISTORIAL
              </div>
              <h2>Propuestas resueltas</h2>
            </div>
            <span className="count-badge">{resolvedRows.length}</span>
          </div>
          <div className="inbox-list">
            {resolvedRows.map((p) => {
              const ev = p.normalized_event
              const statusInfo = formatProposalStatus(p.status)
              return (
                <div key={p.id} className="proposal-card-wrap">
                  <article className="proposal-row">
                    <TokenIcon ticker={ev.from_currency} chain={ev.from_chain} />
                    <div className="proposal-info">
                      <strong>
                        {formatEventTitle(ev.event_type)} <span>· {formatTargetDisplay(ev)}</span>
                      </strong>
                      <small>{p.human_explanation || p.rule_evaluation_reason}</small>
                    </div>
                    <div className="proposal-amount">
                      <strong>
                        {Number(ev.amount).toLocaleString('es-AR', { maximumFractionDigits: 2 })}{' '}
                        <small>{ev.from_currency}</small>
                      </strong>
                      <span>{formatRelativeTime(p.created_at)}</span>
                    </div>
                    <div className="proposal-actions">
                      <span className={`status-pill ${statusInfo.tone}`}>{statusInfo.label}</span>
                      {p.execution_receipt?.belo_approval_url && (
                        <a
                          href={p.execution_receipt.belo_approval_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="approve-button"
                        >
                          Confirmar en app Belo
                        </a>
                      )}
                      <button
                        type="button"
                        className="button-secondary"
                        disabled={pdfBusyId === p.id}
                        onClick={() => void handleDownloadAuditPdf(p.id)}
                      >
                        <FileText size={14} />{' '}
                        {pdfBusyId === p.id ? 'Generando PDF...' : 'Descargar comprobante PDF'}
                      </button>
                    </div>
                    <Link
                      href={`/audit/${p.id}`}
                      className="audit-link"
                      aria-label="Ver auditoría"
                    >
                      <Fingerprint size={17} />
                    </Link>
                  </article>
                  <RouteComparison proposal={p} />
                  <SupportEscalation proposal={p} />
                </div>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
