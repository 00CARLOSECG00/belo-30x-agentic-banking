import type { SupportTicket } from './types'

/** Security case of a held operation (UC11). */
export interface ProofCheck {
  id: 'receipt' | 'amount' | 'payee' | 'unused_file' | 'risk'
  label: string
  passed: boolean
  detail: string
}

export interface SecurityCase {
  proposal_id: string
  held: boolean
  risk: 'HIGH' | 'REVIEW'
  proof?: {
    passed: boolean
    file_type: string
    detected_amount?: number | null
    detected_currency?: string | null
    detected_merchant?: string | null
    reasoning?: string | null
    checks: ProofCheck[]
  } | null
  attempts_left: number
  ticket_id?: string | null
  ticket_status?: string | null
  ticket?: SupportTicket | null
  can_submit_proof: boolean
  can_approve: boolean
  next_step: string
}
