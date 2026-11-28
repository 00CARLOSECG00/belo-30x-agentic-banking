'use client'

import { Suspense, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import {
  ArrowRight,
  Check,
  Clock3,
  Fingerprint,
  Info,
  LockKeyhole,
  ShieldCheck,
  X,
} from 'lucide-react'
import { config } from '@/config/env'
import { ApiError, apiRequest } from '@/lib/api'
import type { ProposalResponse } from '@/lib/types'

interface MagicDecisionResponse {
  status: 'EXECUTED' | 'REJECTED' | 'ALREADY_DECIDED'
  already_decided: boolean
  decision: 'APPROVE' | 'REJECT'
  message: string
  proposal: ProposalResponse
}

type ViewState =
  | { kind: 'loading' }
  | {
      kind: 'done'
      tone: 'done' | 'cancel' | 'info'
      title: string
      message: string
      proposalId?: string
      txHash?: string
    }
  | { kind: 'error'; title: string; message: string; expired?: boolean }

function MagicApproveContent() {
  const searchParams = useSearchParams()
  const token = (searchParams.get('token') ?? '').trim()
  const rawDecision = (searchParams.get('decision') ?? '').trim().toLowerCase()
  const decision = rawDecision === 'approve' || rawDecision === 'reject' ? rawDecision : undefined

  const [state, setState] = useState<ViewState>({ kind: 'loading' })
  const executedRef = useRef<string | null>(null)

  useEffect(() => {
    if (!token) {
      setState({
        kind: 'error',
        title: 'Enlace incompleto',
        message: 'Falta el token de aprobación en la URL. Abrí el enlace completo desde tu correo.',
      })
      return
    }

    const requestKey = `${token}:${decision ?? ''}`
    if (executedRef.current === requestKey) return
    executedRef.current = requestKey

    let active = true
    setState({ kind: 'loading' })

    const endpoint = `${config.apiBaseUrl.replace(/\/$/, '')}/api/proposals/magic-decision`
    apiRequest<MagicDecisionResponse>(endpoint.replace(config.apiBaseUrl.replace(/\/$/, ''), ''), {
      method: 'POST',
      body: JSON.stringify(decision ? { token, decision } : { token }),
    })
      .then((res) => {
        if (!active) return
        const txHash = res.proposal?.execution_receipt?.tx_hashes?.[0]
        if (res.status === 'ALREADY_DECIDED' || res.already_decided) {
          setState({
            kind: 'done',
            tone: 'info',
            title: 'Operación ya procesada',
            message: res.message || 'Esta operación ya fue decidida anteriormente.',
            proposalId: res.proposal?.id,
            txHash,
          })
          return
        }
        if (res.status === 'EXECUTED') {
          setState({
            kind: 'done',
            tone: 'done',
            title: 'Operación aprobada y ejecutada',
            message: res.message || 'Tu operación fue aprobada y ejecutada correctamente.',
            proposalId: res.proposal?.id,
            txHash,
          })
          return
        }
        setState({
          kind: 'done',
          tone: 'cancel',
          title: 'Operación rechazada',
          message: res.message || 'La operación fue rechazada. No se movieron fondos.',
          proposalId: res.proposal?.id,
        })
      })
      .catch((err) => {
        if (!active) return
        if (err instanceof ApiError && err.status === 410) {
          setState({
            kind: 'error',
            expired: true,
            title: 'Enlace expirado',
            message:
              err.message ||
              'Este enlace mágico venció. Ingresá a Propuestas en Belo para revisar la operación.',
          })
          return
        }
        setState({
          kind: 'error',
          title: 'No se pudo procesar el enlace',
          message:
            err instanceof Error
              ? err.message
              : 'Ocurrió un error al validar tu enlace mágico.',
        })
      })

    return () => {
      active = false
    }
  }, [token, decision])

  return (
    <div className="approval-page">
      <div className="approval-card">
        <div className="approval-brand">
          <span className="brand-mark">b.</span>
          <span>belo</span>
        </div>
        <div className="approval-verified">
          <ShieldCheck size={14} /> MAGIC LINK · DECISIÓN POR CORREO
        </div>

        {state.kind === 'loading' ? (
          <div className="approval-result">
            <span className="result-icon">
              <Clock3 size={27} />
            </span>
            <h1>Procesando tu decisión…</h1>
            <p>Estamos validando tu enlace firmado de forma segura.</p>
          </div>
        ) : state.kind === 'error' ? (
          <div className="approval-result">
            <span className="result-icon cancel">
              {state.expired ? <Clock3 size={27} /> : <X size={27} />}
            </span>
            <h1>{state.title}</h1>
            <p>{state.message}</p>
            <Link href="/proposals" className="approve-button">
              Ir a propuestas <ArrowRight size={16} />
            </Link>
          </div>
        ) : (
          <div className="approval-result">
            <span className={`result-icon ${state.tone === 'cancel' ? 'cancel' : 'done'}`}>
              {state.tone === 'done' ? (
                <Check size={27} />
              ) : state.tone === 'cancel' ? (
                <X size={27} />
              ) : (
                <Info size={27} />
              )}
            </span>
            <h1>{state.title}</h1>
            <p>{state.message}</p>
            {state.txHash && (
              <p>
                Referencia: <code>{state.txHash.slice(0, 18)}…</code>
              </p>
            )}
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', justifyContent: 'center' }}>
              {state.proposalId && (
                <Link href={`/audit/${state.proposalId}`} className="button-secondary">
                  Ver auditoría
                </Link>
              )}
              <Link href="/proposals" className="approve-button">
                Ir a propuestas <ArrowRight size={16} />
              </Link>
            </div>
          </div>
        )}

        <div className="approval-safe">
          <LockKeyhole size={13} /> Enlace firmado criptográficamente de un solo uso.
        </div>
      </div>
      <div className="approval-footer">
        <Fingerprint size={14} /> Hecho para moverte libre.
      </div>
    </div>
  )
}

export default function MagicApprovePage() {
  return (
    <Suspense
      fallback={
        <div className="approval-page">
          <div className="approval-card">
            <div className="approval-result">
              <span className="result-icon">
                <Clock3 size={27} />
              </span>
              <h1>Cargando enlace…</h1>
            </div>
          </div>
        </div>
      }
    >
      <MagicApproveContent />
    </Suspense>
  )
}
