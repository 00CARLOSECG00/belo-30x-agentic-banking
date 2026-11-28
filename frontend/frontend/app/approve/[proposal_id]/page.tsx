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
  ShieldCheck,
  X,
} from 'lucide-react'
import { config } from '@/config/env'
import {
  apiRequest,
  computeRouteFeeUsd,
  formatEventTitle,
  formatProposalStatus,
  isActionableStatus,
} from '@/lib/api'
import type { ProposalResponse } from '@/lib/types'
import { TokenIcon } from '@/components/app-shell'

export default function Approve() {
  const { proposal_id } = useParams<{ proposal_id: string }>()
  const [proposal, setProposal] = useState<ProposalResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [resultMessage, setResultMessage] = useState('')
  const [resultTone, setResultTone] = useState<'done' | 'cancel'>('done')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    apiRequest<ProposalResponse>(config.endpoints.proposalDetail, {}, { proposal_id })
      .then((data) => {
        if (!active) return
        setProposal(data)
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
  }, [proposal_id])

  async function decide(decision: 'APPROVE' | 'REJECT') {
    setBusy(true)
    setError('')
    try {
      const updated = await apiRequest<ProposalResponse>(
        config.endpoints.proposalDecide,
        { method: 'POST', body: JSON.stringify({ decision, decided_via: 'MOBILE_LINK' }) },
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
  const feeUsd = computeRouteFeeUsd(proposal?.selected_route)
  const routeLabel =
    proposal?.selected_route?.description ||
    proposal?.selected_route?.steps?.[0]?.protocol ||
    ev?.to_chain ||
    'Belo Direct'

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
          <ShieldCheck size={14} /> APROBACIÓN SEGURA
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
                ? `Tx: ${proposal.execution_receipt.tx_hashes[0]}`
                : 'Tu decisión quedó registrada en el historial de auditoría.'}
            </p>
            <div style={{ display: 'flex', gap: 10 }}>
              <Link href={`/audit/${proposal.id}`} className="button-secondary">
                Ver auditoría
              </Link>
              <Link href="/" className="approve-button">
                Volver a belo <ArrowRight size={16} />
              </Link>
            </div>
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
            <div className="approval-amount">
              <TokenIcon ticker={ev.from_currency} chain={ev.from_chain} />
              <strong>
                {Number(ev.amount).toLocaleString('es-AR', { maximumFractionDigits: 2 })}{' '}
                <small>{ev.from_currency}</small>
              </strong>
              <span>{ev.merchant_or_target}</span>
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
              <span>Ruta sugerida</span>
              <strong>
                {routeLabel}{' '}
                <small>
                  · tarifa estimada ${feeUsd.toFixed(2)}
                </small>
              </strong>
            </div>
            <div className="approval-warning">
              <Clock3 size={16} />
              <span>
                Tu aprobación humana es obligatoria para firmar y ejecutar esta operación en Belo MCP.
              </span>
            </div>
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
                disabled={busy}
                onClick={() => void decide('APPROVE')}
              >
                {busy ? 'Procesando…' : 'Aprobar operación'} <ArrowRight size={16} />
              </button>
            </div>
            {error && (
              <p className="approval-error" role="alert">
                {error}
              </p>
            )}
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
