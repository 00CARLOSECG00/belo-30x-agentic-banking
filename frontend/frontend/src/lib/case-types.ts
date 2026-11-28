/** Security case of a held operation (UC11). */
export interface ProofCheck {
  id: 'amount' | 'payee' | 'unused_file'
  label: string
  passed: boolean
  detail: string
}

export interface SecurityCase {
  proposal_id: string
  held: boolean
  risk: 'HIGH' | 'REVIEW'
  proof?: { passed: boolean; file_type: string; checks: ProofCheck[] } | null
  attempts_left: number
  ticket_id?: string | null
  ticket_status?: string | null
  can_submit_proof: boolean
  can_approve: boolean
  next_step: string
}
