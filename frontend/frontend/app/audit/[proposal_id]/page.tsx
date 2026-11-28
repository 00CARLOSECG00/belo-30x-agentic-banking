'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { useParams } from 'next/navigation'
import {
  Activity,
  ArrowLeft,
  Check,
  Clock3,
  Copy,
  Download,
  FileText,
  Fingerprint,
  ShieldCheck,
} from 'lucide-react'
import { config } from '@/config/env'
import {
  apiRequest,
  downloadPdf,
  formatDateTime,
  formatEventTitle,
  formatProposalStatus,
  getStoredUser,
} from '@/lib/api'
import type { AuditStepEntry, ProposalResponse } from '@/lib/types'

const STAGE_LABELS: Record<AuditStepEntry['stage'], string> = {
  EVENT_CAPTURED: 'Evento capturado',
  PROOF_SUBMITTED: 'Comprobante adjuntado',
  LLM_NORMALIZED: 'Normalización inteligente',
  ROUTE_OPTIMIZED: 'Ruta optimizada',
  RULE_EVALUATED: 'Reglas determinísticas evaluadas',
  NOTIFIED: 'Notificación y Magic Link',
  HUMAN_ROUTE_OVERRIDE: 'Cambio manual de ruta',
  HUMAN_DECISION: 'Decisión humana',
  MCP_EXECUTED: 'Ejecución en Belo MCP',
  ESCALATED_TO_SUPPORT: 'Escalado a Soporte Belo',
}

const ACTOR_LABELS: Record<AuditStepEntry['actor'], string> = {
  SYSTEM: 'Sistema Belo',
  LLM_AGENT: 'Agente IA',
  AGENT: 'Agente IA',
  POLICY_ENGINE: 'Motor de Políticas',
  HUMAN: 'Usuario',
  BELO_MCP: 'Belo MCP Executor',
  COMPLIANCE: 'Soporte / Compliance Belo',
}

function extractAuditRef(entry: AuditStepEntry, proposal: ProposalResponse | null): string {
  const txHashes = entry.metadata?.tx_hashes
  if (Array.isArray(txHashes) && txHashes.length > 0) return String(txHashes[0])
  if (entry.metadata?.recommended_route_id) return String(entry.metadata.recommended_route_id)
  if (entry.metadata?.review_url) return String(entry.metadata.review_url)
  if (entry.stage === 'HUMAN_DECISION' && proposal?.approval_signature) {
    return proposal.approval_signature.slice(0, 18) + '…'
  }
  return `paso-${entry.step_order}`
}

export default function Audit() {
  const { proposal_id } = useParams<{ proposal_id: string }>()
  const [proposals, setProposals] = useState<ProposalResponse[]>([])
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>(() =>
    proposal_id ? { [proposal_id]: true } : {},
  )
  const [auditByProposal, setAuditByProposal] = useState<Record<string, AuditStepEntry[]>>({})
  const [loadingAuditIds, setLoadingAuditIds] = useState<Record<string, boolean>>({})
  const [auditErrorById, setAuditErrorById] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(true)
  const [copied, setCopied] = useState('')
  const [error, setError] = useState('')
  const [pdfBusyId, setPdfBusyId] = useState('')
  const [summaryPdfBusy, setSummaryPdfBusy] = useState(false)

  const fetchProposalAudit = useCallback(async (targetId: string) => {
    setLoadingAuditIds((prev) => ({ ...prev, [targetId]: true }))
    setAuditErrorById((prev) => ({ ...prev, [targetId]: '' }))
    try {
      const auditData = await apiRequest<AuditStepEntry[]>(
        config.endpoints.proposalAudit,
        {},
        { proposal_id: targetId },
      )
      setAuditByProposal((prev) => ({
        ...prev,
        [targetId]: Array.isArray(auditData) ? auditData : [],
      }))
    } catch (e) {
      setAuditErrorById((prev) => ({
        ...prev,
        [targetId]:
          e instanceof Error
            ? e.message
            : 'No se pudo cargar el historial de auditoría para esta propuesta.',
      }))
    } finally {
      setLoadingAuditIds((prev) => ({ ...prev, [targetId]: false }))
    }
  }, [])

  async function handleDownloadAuditPdf(targetId: string) {
    setPdfBusyId(targetId)
    setError('')
    try {
      await downloadPdf(
        config.endpoints.proposalAuditPdf,
        { proposal_id: targetId },
        `belo-auditoria-${targetId.slice(0, 8)}.pdf`,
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

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')

    const activeUser = getStoredUser()
    const loadProposals = async () => {
      try {
        let list: ProposalResponse[] = []
        if (activeUser?.id) {
          const userProps = await apiRequest<ProposalResponse[]>(
            config.endpoints.userProposals,
            {},
            { user_id: activeUser.id },
          )
          list = Array.isArray(userProps) ? userProps : []
        }

        if (proposal_id && !list.some((p) => p.id === proposal_id)) {
          const current = await apiRequest<ProposalResponse>(
            config.endpoints.proposalDetail,
            {},
            { proposal_id },
          ).catch(() => null)
          if (current) {
            list = [current, ...list]
          }
        }

        if (!active) return
        setProposals(list)
      } catch (e) {
        if (active) {
          setError(
            e instanceof Error
              ? e.message
              : 'No se pudieron cargar las propuestas para la auditoría.',
          )
        }
      } finally {
        if (active) setLoading(false)
      }
    }

    void loadProposals()
    if (proposal_id) {
      setExpandedIds((prev) => ({ ...prev, [proposal_id]: true }))
      void fetchProposalAudit(proposal_id)
    }

    return () => {
      active = false
    }
  }, [proposal_id, fetchProposalAudit])

  function toggleProposal(targetId: string) {
    const nextOpen = !expandedIds[targetId]
    setExpandedIds((prev) => ({ ...prev, [targetId]: nextOpen }))
    if (nextOpen && !auditByProposal[targetId] && !loadingAuditIds[targetId]) {
      void fetchProposalAudit(targetId)
    }
  }

  return (
    <div className="subpage">
      <Link href="/proposals" className="back-link">
        <ArrowLeft size={16} /> Volver a propuestas
      </Link>
      <div className="welcome-row">
        <div>
          <div className="eyebrow">
            <span className="eyebrow-line" />
            TRANSPARENCIA TOTAL
          </div>
          <h1>
            Historial de <span>auditoría</span>
          </h1>
          <p className="subtitle">Cada paso, registrado y verificable.</p>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="button-secondary"
            disabled={summaryPdfBusy}
            onClick={() => void handleDownloadSummaryPdf()}
          >
            <Download size={14} />{' '}
            {summaryPdfBusy ? 'Generando PDF...' : 'Descargar resumen PDF'}
          </button>
          <span className="audit-secure-pill">
            <ShieldCheck size={14} /> Registro seguro
          </span>
        </div>
      </div>

      {error && (
        <div className="inline-error" role="alert">
          {error}
        </div>
      )}

      {loading ? (
        <section className="panel audit-panel">
          <div style={{ padding: '20px 0' }}>
            <div className="skeleton-line" />
            <div className="skeleton-line short" />
          </div>
        </section>
      ) : proposals.length === 0 ? (
        <section className="panel audit-panel">
          <div style={{ padding: '28px 0', textAlign: 'center', color: '#858596' }}>
            No hay propuestas disponibles para mostrar en la auditoría.
          </div>
        </section>
      ) : (
        <div style={{ display: 'grid', gap: 12 }}>
          {proposals.map((prop) => {
            const isExpanded = Boolean(expandedIds[prop.id])
            const ev = prop.normalized_event
            const statusInfo = formatProposalStatus(prop.status)
            const events = auditByProposal[prop.id] ?? []
            const isLoadingAudit = Boolean(loadingAuditIds[prop.id])
            const auditError = auditErrorById[prop.id]

            return (
              <section
                key={prop.id}
                className="panel audit-panel"
                style={{ padding: 0, overflow: 'hidden' }}
              >
                <button
                  type="button"
                  aria-expanded={isExpanded}
                  onClick={() => toggleProposal(prop.id)}
                  style={{
                    width: '100%',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 12,
                    padding: '16px 20px',
                    background: 'transparent',
                    border: 0,
                    color: 'inherit',
                    cursor: 'pointer',
                    textAlign: 'left',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}>
                    <span
                      aria-hidden="true"
                      style={{
                        fontSize: 12,
                        color: '#a3a3b5',
                        width: 16,
                        display: 'inline-flex',
                        justifyContent: 'center',
                        flexShrink: 0,
                      }}
                    >
                      {isExpanded ? '▼' : '▶'}
                    </span>
                    <div style={{ minWidth: 0 }}>
                      <div
                        style={{
                          fontWeight: 700,
                          fontSize: 14,
                          display: 'flex',
                          alignItems: 'center',
                          gap: 6,
                          flexWrap: 'wrap',
                        }}
                      >
                        <span>{formatEventTitle(ev.event_type)}</span>
                        <span style={{ color: '#858596', fontWeight: 500 }}>
                          · {ev.merchant_or_target}
                        </span>
                      </div>
                      <small style={{ color: '#858596', fontSize: 11 }}>
                        {formatDateTime(prop.created_at)} · ID {prop.id.slice(0, 8)}…
                      </small>
                    </div>
                  </div>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 10,
                      flexShrink: 0,
                      flexWrap: 'wrap',
                      justifyContent: 'flex-end',
                    }}
                  >
                    <strong style={{ fontSize: 14 }}>
                      {Number(ev.amount).toLocaleString('es-AR', { maximumFractionDigits: 2 })}{' '}
                      <small style={{ color: '#858596', fontWeight: 500 }}>{ev.from_currency}</small>
                    </strong>
                    <span className={`status-pill ${statusInfo.tone}`}>{statusInfo.label}</span>
                  </div>
                </button>

                {isExpanded && (
                  <div
                    style={{
                      borderTop: '1px solid rgba(255,255,255,0.06)',
                      padding: '18px 20px 22px',
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        justifyContent: 'space-between',
                        gap: 12,
                        flexWrap: 'wrap',
                        marginBottom: 14,
                      }}
                    >
                      <div style={{ display: 'grid', gap: 4, flex: 1, minWidth: 220 }}>
                        {prop.human_explanation && (
                          <p style={{ margin: 0, fontSize: 13 }}>{prop.human_explanation}</p>
                        )}
                        {prop.rule_evaluation_reason && (
                          <small style={{ color: '#9998a9', fontSize: 12 }}>
                            Regla: {prop.rule_evaluation_reason}
                          </small>
                        )}
                        {prop.selected_route?.description && (
                          <small style={{ color: '#9998a9', fontSize: 12 }}>
                            Ruta: {prop.selected_route.description}
                          </small>
                        )}
                      </div>
                      <button
                        type="button"
                        className="button-secondary"
                        disabled={pdfBusyId === prop.id}
                        onClick={() => void handleDownloadAuditPdf(prop.id)}
                      >
                        <FileText size={14} />{' '}
                        {pdfBusyId === prop.id ? 'Generando PDF...' : 'Descargar comprobante PDF'}
                      </button>
                    </div>

                    <div className="audit-id" style={{ marginBottom: 16 }}>
                      <span>
                        <Fingerprint size={16} /> PROPUESTA
                      </span>
                      <strong>{prop.id}</strong>
                      <button
                        type="button"
                        onClick={() => {
                          void navigator.clipboard?.writeText(prop.id)
                          setCopied(prop.id)
                        }}
                        aria-label="Copiar ID"
                      >
                        <Copy size={14} />
                        {copied === prop.id ? 'Copiado' : 'Copiar'}
                      </button>
                    </div>

                    {isLoadingAudit ? (
                      <div style={{ padding: '16px 0' }}>
                        <div className="skeleton-line" />
                        <div className="skeleton-line short" />
                      </div>
                    ) : auditError ? (
                      <div className="inline-error" role="alert">
                        {auditError}
                      </div>
                    ) : events.length === 0 ? (
                      <div style={{ padding: '20px 0', textAlign: 'center', color: '#858596' }}>
                        No hay registros de auditoría disponibles para esta propuesta.
                      </div>
                    ) : (
                      <div className="timeline">
                        {events.map((event, i) => {
                          const refText = extractAuditRef(event, prop)
                          const isCompleted =
                            i < events.length - 1 ||
                            event.stage === 'MCP_EXECUTED' ||
                            prop.status === 'REJECTED' ||
                            prop.status === 'BLOCKED_RULE'
                          return (
                            <div
                              className="timeline-item"
                              key={`${event.stage}-${event.step_order}-${i}`}
                            >
                              <span className={`timeline-marker ${isCompleted ? 'complete' : ''}`}>
                                {isCompleted ? <Check size={13} /> : <Clock3 size={13} />}
                              </span>
                              <div className="timeline-content">
                                <div className="timeline-heading">
                                  <h3>{STAGE_LABELS[event.stage] || event.stage}</h3>
                                  <time>{formatDateTime(event.created_at)}</time>
                                </div>
                                <p>{event.summary}</p>
                                <div className="timeline-meta">
                                  <span>
                                    <Activity size={13} />{' '}
                                    {ACTOR_LABELS[event.actor] || event.actor}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      void navigator.clipboard?.writeText(refText)
                                      setCopied(refText)
                                    }}
                                  >
                                    <Fingerprint size={13} />
                                    {copied === refText ? 'Copiado' : refText} <Copy size={12} />
                                  </button>
                                </div>
                              </div>
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                )}
              </section>
            )
          })}
        </div>
      )}

      <div className="audit-note">
        <ShieldCheck size={16} />
        <span>
          Los registros de auditoría son inmutables y se guardan de forma segura.
        </span>
      </div>
    </div>
  )
}
