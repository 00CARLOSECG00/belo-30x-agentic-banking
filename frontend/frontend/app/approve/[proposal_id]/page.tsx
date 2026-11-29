'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useParams } from 'next/navigation'
import {
  ArrowRight,
  Check,
  ChevronLeft,
  Clock3,
  Fingerprint,
  LockKeyhole,
  ShieldAlert,
  ShieldCheck,
  X,
} from 'lucide-react'
import { config } from '@/config/env'
import {
  apiRequest,
  computeRouteFeeUsd,
  type ExecutionMode,
  formatEventTitle,
  formatTargetDisplay,
  formatProposalStatus,
  getAccessToken,
  getExecutionMode,
  isActionableStatus,
  isDemoTarget,
  setExecutionMode as persistExecutionMode,
} from '@/lib/api'
import type { ProposalResponse, RouteOption } from '@/lib/types'
import type { SecurityCase } from '@/lib/case-types'
import { TokenIcon } from '@/components/app-shell'
import { SecurityCasePanel } from '@/components/security-case'
import {
  getOutputToken,
  getRouteFeeUsd,
  getRouteProtocolTitle,
  getRouteTimeLabel,
  RouteComparison,
} from '@/components/route-comparison'
import { SupportEscalation } from '@/components/support-escalation'

// The signed part of a magic link travels after "#t=", so it never reaches server logs.
function readLinkValue(): string {
  return new URLSearchParams(window.location.hash.slice(1)).get('t') ?? ''
}

function linkHeaders(value: string): Record<string, string> {
  return value ? { 'X-Approval-Token': value } : {}
}

function formatCountdown(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

export default function Approve() {
  const { proposal_id } = useParams<{ proposal_id: string }>()
  // null until the address bar has been read in the browser.
  const [linkValue, setLinkValue] = useState<string | null>(null)
  const [proposal, setProposal] = useState<ProposalResponse | null>(null)
  const [access, setAccess] = useState<ProposalResponse['approval_access']>('none')
  const [expiresAt, setExpiresAt] = useState<number | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [signedIn, setSignedIn] = useState(false)
  const [chosenRoute, setChosenRoute] = useState<RouteOption | null>(null)
  const [loading, setLoading] = useState(true)
  const [resultMessage, setResultMessage] = useState('')
  const [resultTone, setResultTone] = useState<'done' | 'cancel'>('done')
  const [executionMode, setExecutionModeState] = useState<ExecutionMode>('live')

  useEffect(() => {
    setExecutionModeState(getExecutionMode())
  }, [])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [securityCase, setSecurityCase] = useState<SecurityCase | null>(null)

  useEffect(() => {
    const read = () => setLinkValue(readLinkValue())
    read()
    setSignedIn(Boolean(getAccessToken()))
    window.addEventListener('hashchange', read)
    return () => window.removeEventListener('hashchange', read)
  }, [])

  useEffect(() => {
    if (linkValue === null) return
    let active = true
    setLoading(true)
    setError('')
    setProposal(null)
    setResultMessage('')
    setSecurityCase(null)
    apiRequest<ProposalResponse>(
      config.endpoints.proposalDetail,
      { headers: linkHeaders(linkValue) },
      { proposal_id },
    )
      .then((data) => {
        if (!active) return
        setProposal(data)
        setAccess(data.approval_access ?? 'none')
        setExpiresAt(data.link_expires_at ? Date.parse(data.link_expires_at) : null)
        setNow(Date.now())
        setChosenRoute(data.selected_route ?? null)
        if (!isActionableStatus(data.status)) {
          const info = formatProposalStatus(data.status)
          setResultMessage(`Estado actual: ${info.label}`)
          setResultTone(info.tone === 'approved' ? 'done' : 'cancel')
        }
      })
      .catch((e) => {
        if (active) {
          setError(
            e instanceof Error ? e.message : 'No se pudo cargar el detalle de la propuesta.',
          )
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [proposal_id, linkValue])

  useEffect(() => {
    if (expiresAt === null) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [expiresAt])

  const activeRoute = chosenRoute ?? proposal?.selected_route ?? null
  const secondsLeft =
    expiresAt === null ? null : Math.max(0, Math.round((expiresAt - now) / 1000))
  const expired = access === 'magic_link' && secondsLeft === 0
  const canDecide = access !== 'none' && !expired
  const held = proposal?.status === 'SUSPICIOUS_HOLD'
  const waitingForCase = held && !securityCase?.can_approve

  async function decide(decision: 'APPROVE' | 'REJECT') {
    setBusy(true)
    setError('')
    try {
      const payload: Record<string, unknown> = {
        decision,
        decided_via: access === 'magic_link' ? 'MOBILE_LINK' : 'WEB_UI',
        execution_mode: executionMode,
      }
      if (decision === 'APPROVE' && activeRoute?.route_id) {
        payload.selected_route_id = activeRoute.route_id
      }
      const updated = await apiRequest<ProposalResponse>(
        config.endpoints.proposalDecide,
        {
          method: 'POST',
          body: JSON.stringify(payload),
          headers: linkHeaders(linkValue ?? ''),
        },
        { proposal_id },
      )
      setProposal(updated)
      if (decision === 'APPROVE') {
        setResultMessage('¡Operación aprobada y ejecutada!')
        setResultTone('done')
      } else {
        setResultMessage('Operación rechazada.')
        setResultTone('cancel')
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo registrar tu decisión.')
    } finally {
      setBusy(false)
    }
  }

  const ev = proposal?.normalized_event
  const feeUsd = activeRoute
    ? getRouteFeeUsd(activeRoute)
    : computeRouteFeeUsd(proposal?.selected_route)
  const routeLabel = activeRoute
    ? getRouteProtocolTitle(activeRoute)
    : ev?.to_chain || 'Belo Direct'
  const timeLabel = activeRoute ? getRouteTimeLabel(activeRoute) : ''
  const netOut = activeRoute ? Number(activeRoute.estimated_output ?? 0) : null
  const outToken =
    activeRoute && ev ? getOutputToken(activeRoute, ev.to_currency) : ev?.to_currency || ''

  return (
    <div className="approval-page">
      <Link href="/" className="approval-back">
        <ChevronLeft size={18} /> Volver a belo
      </Link>
      <div className="approval-card">
        <div className="approval-brand">
          <span className="brand-mark">b.</span>
          <span>belo</span>
        </div>
        <div className="approval-verified">
          <ShieldCheck size={14} />{' '}
          {access === 'magic_link' ? 'ENLACE FIRMADO · SIN CONTRASEÑA' : 'APROBACIÓN SEGURA'}
        </div>

        {loading ? (
          <div className="skeleton-panel" style={{ margin: '20px auto' }}>
            <div className="skeleton-line" />
            <div className="skeleton-line short" />
            <div className="skeleton-card" />
          </div>
        ) : !proposal || !ev ? (
          <div className="approval-result">
            <span className="result-icon cancel">
              <X size={27} />
            </span>
            <h1>Propuesta no disponible</h1>
            <p>{error || 'No encontramos esta solicitud de aprobación.'}</p>
            <Link href="/proposals" className="approve-button">
              Ver propuestas <ArrowRight size={16} />
            </Link>
          </div>
        ) : resultMessage ? (
          <div className="approval-result">
            <span className={`result-icon ${resultTone}`}>
              {resultTone === 'done' ? <Check size={27} /> : <X size={27} />}
            </span>
            <h1>{resultMessage}</h1>
            <p>
              {proposal.execution_receipt?.tx_hashes?.length
                ? `${proposal.execution_receipt.status === 'SIMULATED' ? 'Tx simulada' : 'Tx'}: ${proposal.execution_receipt.tx_hashes[0].slice(0, 18)}…`
                : 'Tu decisión quedó registrada en el historial de auditoría.'}
            </p>
            {(proposal.execution_receipt?.belo_approval_url ||
              proposal.execution_receipt?.belo_status === 'AWAITING_BELO_APPROVAL') && (
              <div
                className="approval-warning"
                style={{ marginTop: 10, marginBottom: 12, justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}
              >
                <span>Confirmación pendiente en la app de Belo para finalizar el envío.</span>
                {proposal.execution_receipt?.belo_approval_url && (
                  <a
                    href={proposal.execution_receipt.belo_approval_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="approve-button"
                  >
                    Confirmar en app Belo <ArrowRight size={15} />
                  </a>
                )}
              </div>
            )}
            {signedIn ? (
              <div style={{ display: 'flex', gap: 10 }}>
                <Link href={`/audit/${proposal.id}`} className="button-secondary">
                  Ver auditoría
                </Link>
                <Link href="/" className="approve-button">
                  Volver a belo <ArrowRight size={16} />
                </Link>
              </div>
            ) : (
              <p>Ya puedes cerrar esta página.</p>
            )}
          </div>
        ) : (
          <>
            <h1>
              Revisá esta
              <br />
              <span>operación.</span>
            </h1>
            <p className="approval-intro">
              {formatEventTitle(ev.event_type)} detectado. Revisá los detalles antes de continuar.
            </p>
            {held && (
              <div className="approval-warning held" role="alert">
                <ShieldAlert size={16} />
                <span>
                  Retenida por seguridad. Para aprobarla hace falta un comprobante que coincida.
                </span>
              </div>
            )}
            {held && canDecide && (
              <SecurityCasePanel
                proposalId={proposal.id}
                linkValue={access === 'magic_link' ? (linkValue ?? '') : ''}
                onChange={setSecurityCase}
              />
            )}
            <div className="approval-amount">
              <TokenIcon ticker={ev.from_currency} chain={ev.from_chain} />
              <strong>
                {Number(ev.amount).toLocaleString('es-AR', { maximumFractionDigits: 2 })}{' '}
                <small>{ev.from_currency}</small>
              </strong>
              <span>{formatTargetDisplay(ev)}</span>
            </div>
            <div className="approval-detail">
              <span>Modo de ejecución</span>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 6,
                    padding: '3px 9px',
                    borderRadius: 999,
                    fontSize: 11,
                    fontWeight: 700,
                    background:
                      executionMode === 'simulation' || isDemoTarget(ev)
                        ? 'rgba(234, 179, 8, 0.16)'
                        : 'rgba(34, 197, 94, 0.16)',
                    color:
                      executionMode === 'simulation' || isDemoTarget(ev) ? '#facc15' : '#4ade80',
                  }}
                >
                  {executionMode === 'simulation' || isDemoTarget(ev)
                    ? 'Simulación (Sandbox)'
                    : 'En vivo (Belo MCP)'}
                </span>
                {!isDemoTarget(ev) && (
                  <button
                    type="button"
                    className="button-secondary"
                    style={{ padding: '3px 8px', fontSize: 11 }}
                    onClick={() => {
                      const next: ExecutionMode = executionMode === 'live' ? 'simulation' : 'live'
                      setExecutionModeState(next)
                      persistExecutionMode(next)
                    }}
                  >
                    Cambiar a {executionMode === 'live' ? 'Simulación' : 'En vivo'}
                  </button>
                )}
              </div>
            </div>
            <div className="approval-detail">
              <span>Explicación</span>
              <strong>{proposal.human_explanation}</strong>
            </div>
            <div className="approval-detail">
              <span>Regla evaluada</span>
              <strong>{proposal.rule_evaluation_reason}</strong>
            </div>
            <div className="approval-detail">
              <span>Ruta seleccionada</span>
              <strong>
                {routeLabel}{' '}
                <small>
                  · tarifa ${feeUsd.toFixed(2)}
                  {timeLabel ? ` · ${timeLabel}` : ''}
                  {netOut !== null
                    ? ` · neto ${netOut.toLocaleString('es-AR', { maximumFractionDigits: 2 })} ${outToken}`
                    : ''}
                </small>
              </strong>
            </div>
            <div style={{ margin: '12px 0' }}>
              <RouteComparison
                proposal={proposal}
                selectable={canDecide}
                selectedRouteId={activeRoute?.route_id}
                onSelectRoute={setChosenRoute}
              />
            </div>
            <div className="approval-warning">
              <Clock3 size={16} />
              <span>
                {access === 'none'
                  ? 'Para decidir iniciá sesión o abrí el enlace que te enviamos.'
                  : expired
                    ? 'El enlace venció. Pedí uno nuevo desde Propuestas.'
                    : access === 'magic_link' && secondsLeft !== null
                      ? `Este enlace vence en ${formatCountdown(secondsLeft)} y sirve para una sola decisión.`
                      : 'Tu aprobación humana es obligatoria para firmar y ejecutar esta operación en Belo MCP.'}
              </span>
            </div>
            {canDecide ? (
              <div className="approval-actions">
                <button
                  className="reject-button"
                  disabled={busy}
                  onClick={() => void decide('REJECT')}
                >
                  Rechazar
                </button>
                <button
                  className="approve-button"
                  disabled={busy || waitingForCase}
                  title={waitingForCase ? securityCase?.next_step : undefined}
                  onClick={() => void decide('APPROVE')}
                >
                  {busy ? 'Procesando…' : waitingForCase ? 'Bloqueada' : 'Aprobar operación'}{' '}
                  <ArrowRight size={16} />
                </button>
              </div>
            ) : (
              <Link href="/login" className="approve-button approval-signin">
                Iniciar sesión <ArrowRight size={16} />
              </Link>
            )}
            {error && (
              <p className="approval-error" role="alert">
                {error}
              </p>
            )}
            <div className="support-flush">
              <SupportEscalation
                proposal={proposal}
                approvalToken={access === 'magic_link' ? (linkValue ?? '') : ''}
                refreshKey={securityCase?.ticket_id ?? ''}
              />
            </div>
            <div className="approval-safe">
              <LockKeyhole size={13} /> Tu aprobación está protegida con firma criptográfica.
            </div>
          </>
        )}
      </div>
      <div className="approval-footer">
        <Fingerprint size={14} /> Hecho para moverte libre.
      </div>
    </div>
  )
}
