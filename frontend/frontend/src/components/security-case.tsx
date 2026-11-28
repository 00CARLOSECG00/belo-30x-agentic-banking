'use client'

import { useEffect, useRef, useState } from 'react'
import { CheckCircle2, FileUp, XCircle } from 'lucide-react'
import { apiRequest } from '@/lib/api'
import type { SecurityCase } from '@/lib/case-types'
import './security-case.css'

const CASE_PATH = '/api/proposals/{proposal_id}/case'
const PROOF_PATH = '/api/proposals/{proposal_id}/proof'
const MAX_BYTES = 4 * 1024 * 1024
const ACCEPTED = 'image/png,image/jpeg,image/webp,application/pdf'

type StepState = 'done' | 'failed' | 'current' | 'waiting'

function readAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(new Error('No se pudo leer el archivo.'))
    reader.readAsDataURL(file)
  })
}

function steps(item: SecurityCase): { label: string; state: StepState }[] {
  const proof: StepState = item.proof
    ? item.proof.passed
      ? 'done'
      : 'failed'
    : item.can_submit_proof
      ? 'current'
      : 'waiting'
  return [
    { label: 'Retenida', state: 'done' },
    { label: 'Comprobante', state: proof },
    { label: 'Tu decisión', state: item.can_approve ? 'current' : 'waiting' },
  ]
}

/** UC11: what a held operation still needs before it can be approved. */
export function SecurityCasePanel({
  proposalId,
  linkValue,
  onChange,
}: {
  proposalId: string
  linkValue: string
  onChange: (item: SecurityCase) => void
}) {
  const [item, setItem] = useState<SecurityCase | null>(null)
  const [uploading, setUploading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const notify = useRef(onChange)
  notify.current = onChange

  useEffect(() => {
    let active = true
    apiRequest<SecurityCase>(
      CASE_PATH,
      { headers: linkValue ? { 'X-Approval-Token': linkValue } : {} },
      { proposal_id: proposalId },
    )
      .then((next) => {
        if (!active) return
        setItem(next)
        notify.current(next)
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : 'No se pudo cargar el caso.')
      })
    return () => {
      active = false
    }
  }, [proposalId, linkValue])

  async function submitProof(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    const file = form.get('file')
    if (!(file instanceof File) || file.size === 0) {
      setError('Elegí un archivo.')
      return
    }
    if (file.size > MAX_BYTES) {
      setError('El archivo supera los 4 MB.')
      return
    }
    setBusy(true)
    setError('')
    try {
      const headers: Record<string, string> = linkValue ? { 'X-Approval-Token': linkValue } : {}
      const next = await apiRequest<SecurityCase>(
        PROOF_PATH,
        {
          method: 'POST',
          headers,
          body: JSON.stringify({
            content_base64: await readAsDataUrl(file),
            amount: String(form.get('amount') ?? '').replace(',', '.'),
            payee: String(form.get('payee') ?? ''),
          }),
        },
        { proposal_id: proposalId },
      )
      setItem(next)
      notify.current(next)
      setUploading(false)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo enviar el comprobante.')
    } finally {
      setBusy(false)
    }
  }

  if (!item) {
    return error ? (
      <p className="approval-error" role="alert">
        {error}
      </p>
    ) : null
  }

  return (
    <section className="case-panel" aria-label="Caso de seguridad">
      <ol className="case-steps">
        {steps(item).map((step) => (
          <li key={step.label} className={step.state}>
            {step.label}
          </li>
        ))}
      </ol>
      <p className="case-next" role="status">
        {item.next_step}
      </p>

      {item.proof && (
        <ul className="case-checks">
          {item.proof.checks.map((check) => (
            <li key={check.id} className={check.passed ? 'passed' : 'failed'}>
              {check.passed ? <CheckCircle2 size={14} /> : <XCircle size={14} />}
              <div>
                <strong>{check.label}</strong>
                <small>{check.detail}</small>
              </div>
            </li>
          ))}
        </ul>
      )}

      <div className="case-actions">
        {item.can_submit_proof && (
          <button type="button" className="button-secondary" onClick={() => setUploading(true)}>
            <FileUp size={14} /> {item.proof ? 'Cambiar comprobante' : 'Adjuntar comprobante'}
          </button>
        )}
      </div>

      {uploading && (
        <div className="modal-backdrop" role="presentation" onClick={() => setUploading(false)}>
          <div
            className="qr-modal case-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="proof-title"
            onClick={(e) => e.stopPropagation()}
          >
            <button className="modal-close" onClick={() => setUploading(false)} aria-label="Cerrar">
              ×
            </button>
            <span className="qr-icon">
              <FileUp size={22} />
            </span>
            <h2 id="proof-title">Adjuntá el comprobante</h2>
            <p>Foto o PDF de la factura (hasta 4 MB) y los datos que figuran en ella.</p>
            <form className="auth-form" onSubmit={(e) => void submitProof(e)}>
              <label>
                Archivo
                <input type="file" name="file" accept={ACCEPTED} required />
              </label>
              <label>
                Monto de la factura
                <input name="amount" inputMode="decimal" placeholder="0.00" required />
              </label>
              <label>
                A quién se le paga
                <input name="payee" placeholder="Nombre o $belotag" maxLength={120} required />
              </label>
              <button className="approve-button auth-submit" disabled={busy}>
                {busy ? 'Revisando…' : 'Enviar y revisar'}
              </button>
            </form>
            {error && (
              <p className="approval-error" role="alert">
                {error}
              </p>
            )}
            <small>
              Comprobamos que los datos coincidan y que el archivo no se haya usado antes. No
              verificamos que el documento sea auténtico.
            </small>
          </div>
        </div>
      )}
    </section>
  )
}
