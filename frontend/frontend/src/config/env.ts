const env = (key: string, fallback: string) => process.env[key] ?? fallback

export const config = {
  apiBaseUrl: env('NEXT_PUBLIC_API_BASE_URL', 'http://localhost:8000'),
  appBaseUrl: env('NEXT_PUBLIC_APP_BASE_URL', 'http://localhost:3000'),
  endpoints: {
    health: env('NEXT_PUBLIC_API_HEALTH', '/health'),
    authRegister: env('NEXT_PUBLIC_API_AUTH_REGISTER', '/api/auth/register'),
    authLogin: env('NEXT_PUBLIC_API_AUTH_LOGIN', '/api/auth/login'),
    authMe: env('NEXT_PUBLIC_API_AUTH_ME', '/api/auth/me'),
    usersOnboard: env('NEXT_PUBLIC_API_USERS_ONBOARD', '/api/users/onboard'),
    userBalances: env('NEXT_PUBLIC_API_USER_BALANCES', '/api/users/{user_id}/balances'),
    userRules: env('NEXT_PUBLIC_API_USER_RULES', '/api/users/{user_id}/rules'),
    eventsProcess: env('NEXT_PUBLIC_API_EVENTS_PROCESS', '/api/events/process'),
    eventsSimulate: env('NEXT_PUBLIC_API_EVENTS_SIMULATE', '/api/events/simulate/{scenario_name}'),
    userProposals: env('NEXT_PUBLIC_API_USER_PROPOSALS', '/api/users/{user_id}/proposals'),
    proposalDetail: env('NEXT_PUBLIC_API_PROPOSAL_DETAIL', '/api/proposals/{proposal_id}'),
    proposalDecide: env('NEXT_PUBLIC_API_PROPOSAL_DECIDE', '/api/proposals/{proposal_id}/decide'),
    proposalAudit: env('NEXT_PUBLIC_API_PROPOSAL_AUDIT', '/api/proposals/{proposal_id}/audit'),
    proposalEscalate: env(
      'NEXT_PUBLIC_API_PROPOSAL_ESCALATE',
      '/api/proposals/{proposal_id}/escalate',
    ),
    proposalSupportTicket: env(
      'NEXT_PUBLIC_API_PROPOSAL_SUPPORT_TICKET',
      '/api/proposals/{proposal_id}/support-ticket',
    ),
    proposalAuditPdf: env(
      'NEXT_PUBLIC_API_PROPOSAL_AUDIT_PDF',
      '/api/proposals/{proposal_id}/audit-pdf',
    ),
    userSummaryPdf: env(
      'NEXT_PUBLIC_API_USER_SUMMARY_PDF',
      '/api/users/{user_id}/reports/summary-pdf',
    ),
    supportChat: env('NEXT_PUBLIC_API_SUPPORT_CHAT', '/api/support/chat'),
  },
  assets: {
    tokens: env('NEXT_PUBLIC_ASSETS_TOKENS_PATH', '/assets/tokens'),
    chains: env('NEXT_PUBLIC_ASSETS_CHAINS_PATH', '/assets/chains'),
  },
} as const
