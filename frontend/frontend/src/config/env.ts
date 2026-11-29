const resolveAppBaseUrl = (): string => {
  const configured = process.env.NEXT_PUBLIC_APP_BASE_URL?.trim()
  if (configured) return configured.replace(/\/$/, '')
  if (typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin.replace(/\/$/, '')
  }
  return 'http://localhost:3000'
}

export const config = {
  apiBaseUrl: (process.env.NEXT_PUBLIC_API_BASE_URL ?? 'http://localhost:8000').replace(/\/$/, ''),
  get appBaseUrl(): string {
    return resolveAppBaseUrl()
  },
  endpoints: {
    health: process.env.NEXT_PUBLIC_API_HEALTH ?? '/health',
    authRegister: process.env.NEXT_PUBLIC_API_AUTH_REGISTER ?? '/api/auth/register',
    authLogin: process.env.NEXT_PUBLIC_API_AUTH_LOGIN ?? '/api/auth/login',
    authMe: process.env.NEXT_PUBLIC_API_AUTH_ME ?? '/api/auth/me',
    usersOnboard: process.env.NEXT_PUBLIC_API_USERS_ONBOARD ?? '/api/users/onboard',
    userBalances: process.env.NEXT_PUBLIC_API_USER_BALANCES ?? '/api/users/{user_id}/balances',
    userRules: process.env.NEXT_PUBLIC_API_USER_RULES ?? '/api/users/{user_id}/rules',
    eventsProcess: process.env.NEXT_PUBLIC_API_EVENTS_PROCESS ?? '/api/events/process',
    eventsSimulate:
      process.env.NEXT_PUBLIC_API_EVENTS_SIMULATE ?? '/api/events/simulate/{scenario_name}',
    userProposals: process.env.NEXT_PUBLIC_API_USER_PROPOSALS ?? '/api/users/{user_id}/proposals',
    proposalDetail: process.env.NEXT_PUBLIC_API_PROPOSAL_DETAIL ?? '/api/proposals/{proposal_id}',
    proposalDecide:
      process.env.NEXT_PUBLIC_API_PROPOSAL_DECIDE ?? '/api/proposals/{proposal_id}/decide',
    proposalAudit:
      process.env.NEXT_PUBLIC_API_PROPOSAL_AUDIT ?? '/api/proposals/{proposal_id}/audit',
    proposalEscalate:
      process.env.NEXT_PUBLIC_API_PROPOSAL_ESCALATE ?? '/api/proposals/{proposal_id}/escalate',
    proposalSupportTicket:
      process.env.NEXT_PUBLIC_API_PROPOSAL_SUPPORT_TICKET ??
      '/api/proposals/{proposal_id}/support-ticket',
    proposalAuditPdf:
      process.env.NEXT_PUBLIC_API_PROPOSAL_AUDIT_PDF ?? '/api/proposals/{proposal_id}/audit-pdf',
    userSummaryPdf:
      process.env.NEXT_PUBLIC_API_USER_SUMMARY_PDF ?? '/api/users/{user_id}/reports/summary-pdf',
    supportChat: process.env.NEXT_PUBLIC_API_SUPPORT_CHAT ?? '/api/support/chat',
    beloLiveAccount: process.env.NEXT_PUBLIC_API_BELO_LIVE_ACCOUNT ?? '/api/belo/live-account',
  },
  assets: {
    tokens: process.env.NEXT_PUBLIC_ASSETS_TOKENS_PATH ?? '/assets/tokens',
    chains: process.env.NEXT_PUBLIC_ASSETS_CHAINS_PATH ?? '/assets/chains',
  },
} as const
