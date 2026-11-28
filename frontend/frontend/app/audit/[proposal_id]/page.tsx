'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useParams } from 'next/navigation'
import { Activity, ArrowLeft, Check, Clock3, Copy, Fingerprint, ShieldCheck } from 'lucide-react'
import { config } from '@/config/env'
import { apiRequest, formatDateTime, formatProposalStatus } from '@/lib/api'
import type { AuditStepEntry, ProposalResponse } from '@/lib/types'

const STAGE_LABELS: Record<AuditStepEntry['stage'], string> = {
  EVENT_CAPTURED: 'Evento capturado',
  LLM_NORMALIZED: 'Normalización inteligente',
  ROUTE_OPTIMIZED: 'Ruta optimizada',
  RULE_EVALUATED: 'Reglas determinísticas evaluadas',
  NOTIFIED: 'Notificación y Magic Link',
  HUMAN_ROUTE_OVERRIDE: 'Cambio manual de ruta',
  HUMAN_DECISION: 'Decisión humana',
  MCP_EXECUTED: 'Ejecución en Belo MCP',
}

const ACTOR_LABELS: Record<AuditStepEntry['actor'], string> = {
  SYSTEM: 'Sistema Belo',
  LLM_AGENT: 'Agente IA',
  POLICY_ENGINE: 'Motor de Políticas',
  HUMAN: 'Usuario',
  BELO_MCP: 'Belo MCP Executor',
}

function extractAuditRef(entry: AuditStepEntry, proposal: ProposalResponse | null): string {
  const txHashes = entry.metadata?.tx_hashes
  if (Array.isArray(txHashes) && txHashes.length > 0) return String(txHashes[0])
  if (entry.metadata?.recommended_route_id) return String(entry.metadata.recommended_route_id)
  if (entry.metadata?.magic_link) return String(entry.metadata.magic_link)
  if (entry.stage === 'HUMAN_DECISION' && proposal?.approval_signature) {
    return proposal.approval_signature.slice(0, 18) + '…'
  }
  return `paso-${entry.step_order}`
}

export default function Audit() {
  const { proposal_id } = useParams<{ proposal_id: string }>()
  const [events, setEvents] = useState<AuditStepEntry[]>([])
  const [proposal, setProposal] = useState<ProposalResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [copied, setCopied] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    Promise.all([
      apiRequest<AuditStepEntry[]>(config.endpoints.proposalAudit, {}, { proposal_id }),
      apiRequest<ProposalResponse>(config.endpoints.proposalDetail, {}, { proposal_id }).catch(
        () => null,
      ),
    ])
      .then(([auditData, propData]) => {
        if (!active) return
        setEvents(Array.isArray(auditData) ? auditData : [])
        setProposal(propData)
      })
      .catch((e) => {
        if (active) {
          setError(
            e instanceof Error
              ? e.message
              : 'No se pudo cargar el historial de auditoría para esta propuesta.',
          )
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [proposal_id])

  const statusInfo = proposal ? formatProposalStatus(proposal.status) : null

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
        <span className="audit-secure-pill">
          <ShieldCheck size={14} /> {statusInfo ? statusInfo.label : 'Registro seguro'}
        </span>
      </div>

      {error && (
        <div className="inline-error" role="alert">
          {error}
        </div>
      )}

      <section className="panel audit-panel">
        <div className="audit-id">
          <span>
            <Fingerprint size={16} /> PROPUESTA
          </span>
          <strong>{proposal_id}</strong>
          <button
            onClick={() => {
              void navigator.clipboard?.writeText(proposal_id)
              setCopied(proposal_id)
            }}
            aria-label="Copiar ID"
          >
            <Copy size={14} />
            {copied === proposal_id ? 'Copiado' : 'Copiar'}
          </button>
        </div>

        {loading ? (
          <div style={{ padding: '20px 0' }}>
            <div className="skeleton-line" />
            <div className="skeleton-line short" />
          </div>
        ) : events.length === 0 ? (
          <div style={{ padding: '28px 0', textAlign: 'center', color: '#858596' }}>
            No hay registros de auditoría disponibles para esta propuesta.
          </div>
        ) : (
          <div className="timeline">
            {events.map((event, i) => {
              const refText = extractAuditRef(event, proposal)
              const isCompleted =
                i < events.length - 1 ||
                event.stage === 'MCP_EXECUTED' ||
                proposal?.status === 'REJECTED' ||
                proposal?.status === 'BLOCKED_RULE'
              return (
                <div className="timeline-item" key={`${event.stage}-${event.step_order}-${i}`}>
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
                        <Activity size={13} /> {ACTOR_LABELS[event.actor] || event.actor}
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
      </section>

      <div className="audit-note">
        <ShieldCheck size={16} />
        <span>
          Los registros de auditoría son inmutables y se guardan de forma segura.
        </span>
      </div>
    </div>
  )
}
