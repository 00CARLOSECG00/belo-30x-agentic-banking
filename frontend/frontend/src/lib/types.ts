export interface UserSessionInfo {
  id: string
  belotag: string
  full_name: string
  email: string
  created_at?: string | null
}

export interface AllocationRule {
  enabled: boolean
  liquidity_pct: number | string
  savings_pct: number | string
  investment_pct: number | string
}

export interface UserRuleConfig {
  max_single_tx_usd: number | string
  monthly_budget_usd: number | string
  min_reserve_balance_usd: number | string
  auto_approve_recurring_under_usd: number | string
  require_approval_for_swaps: boolean
  require_approval_for_investments: boolean
  require_approval_for_bridges: boolean
  allowed_merchants: string[]
  allowed_chains: string[]
  income_allocation: AllocationRule
  notify_on_blocked: boolean
  notify_on_pending_approval: boolean
  notification_channel: 'EMAIL_MAGIC_LINK' | 'WEB_AND_MOBILE_LINK' | 'WEB_ONLY'
  anomaly_threshold_multiplier: number | string
}

export interface AssetBalance {
  ticker: string
  name: string
  chain: string
  balance: number | string
  usd_rate: number | string
  usd_value: number | string
}

export interface UserBalancesResponse {
  user_id: string
  total_usd: number | string
  total_ars: number | string
  ars_per_usd: number | string
  assets: AssetBalance[]
  updated_at: string
}

export interface AuthResponse {
  access_token: string
  token_type: string
  user: UserSessionInfo
  rules: UserRuleConfig
  balances?: UserBalancesResponse | null
}

export interface SessionMeResponse {
  user: UserSessionInfo
  rules: UserRuleConfig
  balances?: UserBalancesResponse | null
}

export interface HealthResponse {
  status: string
  service: string
  persistence: string
  groq_model: string
  dry_run: boolean
  mock_mode: boolean
  scenarios: Record<string, string>
}

export type EventSource = 'USER_PROMPT' | 'BELO_INCOMING' | 'MCP_ALERT'
export type EventType =
  | 'PAYMENT'
  | 'SAVING'
  | 'INVESTMENT'
  | 'SWAP'
  | 'BRIDGE'
  | 'INCOME_RECEIVED'
  | 'BELOTAG_TRANSFER'
  | 'PIX_PAYMENT'
export type EventCategory = 'SUBSCRIPTION' | 'SERVICES' | 'SAVINGS' | 'DEFI_YIELD' | 'TRANSFER' | 'INCOME' | 'OTHER'

export interface NormalizedEvent {
  source: EventSource
  event_type: EventType
  amount: string | number
  from_currency: string
  to_currency: string
  from_chain: string
  to_chain: string
  merchant_or_target: string
  belotag?: string | null
  pix_key?: string | null
  address_type?: string | null
  category: EventCategory
  is_recurring: boolean
  confidence_score: string | number
}

export interface RouteStep {
  step_type: 'SWAP_CURVE' | 'BRIDGE_LZ' | 'VAULT_DEPOSIT' | 'DIRECT_TRANSFER'
  protocol: string
  chain: string
  from_token: string
  to_token: string
  estimated_fee_usd: string | number
  details: Record<string, unknown>
}

export interface RouteOption {
  route_id: string
  description: string
  steps: RouteStep[]
  total_cost_pct: string | number
  estimated_output: string | number
  is_recommended: boolean
  network?: string
  estimated_fee_usd?: string | number
  estimated_time_seconds?: number
  estimated_time_label?: string
  output_token?: string
}

export interface ExecutionReceipt {
  proposal_id: string
  status: 'EXECUTED' | 'SIMULATED' | 'REJECTED_UNAPPROVED'
  tx_hashes: string[]
  executed_steps: Record<string, unknown>[]
  belo_approval_url?: string | null
  belo_status?: string | null
  timestamp: string
}

export type ProposalStatus =
  | 'AUTO_APPROVED'
  | 'PENDING_APPROVAL'
  | 'HUMAN_APPROVED'
  | 'REJECTED'
  | 'BLOCKED_RULE'
  | 'SUSPICIOUS_HOLD'
  | 'EXECUTED'
  | 'FAILED'

export interface ProposalResponse {
  id: string
  user_id: string
  normalized_event: NormalizedEvent
  selected_route?: RouteOption | null
  alternative_routes: RouteOption[]
  candidate_routes?: RouteOption[]
  status: ProposalStatus
  approval_mode?: 'AUTO_RULE' | 'HUMAN_APPROVED' | null
  human_explanation: string
  rule_evaluation_reason: string
  approval_signature?: string | null
  execution_receipt?: ExecutionReceipt | null
  created_at: string
  resolved_at?: string | null
  // Only in GET /api/proposals/{id}
  review_url?: string
  approval_access?: 'session' | 'magic_link' | 'none'
  link_expires_at?: string | null
}

export interface MagicLinkResponse {
  url: string
  expires_at: string
  ttl_minutes: number
}

export interface AlertResponse {
  channels: Record<string, 'sent' | 'failed' | 'skipped' | 'not_configured'>
}

export interface ProcessEventResponse {
  proposal: ProposalResponse
  notification: {
    title?: string
    body?: string
    magic_link?: string
    priority?: string
    channel?: string
    [key: string]: unknown
  }
  allocation_breakdown?: Record<string, string> | null
}

export interface AuditStepEntry {
  proposal_id: string
  user_id: string
  step_order: number
  stage:
    | 'EVENT_CAPTURED'
    | 'PROOF_SUBMITTED'
    | 'LLM_NORMALIZED'
    | 'RULE_EVALUATED'
    | 'ROUTE_OPTIMIZED'
    | 'NOTIFIED'
    | 'HUMAN_ROUTE_OVERRIDE'
    | 'HUMAN_DECISION'
    | 'MCP_EXECUTED'
    | 'ESCALATED_TO_SUPPORT'
  actor: 'SYSTEM' | 'LLM_AGENT' | 'AGENT' | 'POLICY_ENGINE' | 'HUMAN' | 'BELO_MCP' | 'COMPLIANCE'
  summary: string
  metadata: Record<string, unknown>
  created_at: string
}

export type SupportTicketStatus = 'IN_REVIEW' | 'RESOLVED' | 'DISMISSED'

export interface SupportTicket {
  ticket_id: string
  proposal_id: string
  user_id: string
  status: SupportTicketStatus
  risk_level: 'HIGH' | 'MEDIUM'
  proposal_status: string
  case_summary: string
  trigger_reason: string
  user_comment?: string | null
  sla_hours: number
  created_at: string
}

export interface EscalationResponse {
  ticket: SupportTicket
  already_escalated: boolean
  message: string
}

export interface BeloLiveBalance {
  currencyCode: string
  name: string
  available: number
  yield_rate?: number | null
}

export interface BeloLiveTransaction {
  id: string
  type: string
  status: string
  amount: string | number
  currency: string
  createdAt: string
}

export interface BeloLiveAccountResponse {
  connected: boolean
  balances: BeloLiveBalance[]
  recent_transactions: BeloLiveTransaction[]
}
