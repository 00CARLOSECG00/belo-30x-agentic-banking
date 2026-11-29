'use client'

import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useCallback, useEffect, useState } from 'react'
import {
  ArrowDownLeft,
  ArrowRight,
  ArrowUpRight,
  BadgeCheck,
  ChevronRight,
  CircleHelp,
  Clock3,
  Copy,
  Download,
  ExternalLink,
  FileText,
  Fingerprint,
  LockKeyhole,
  Plus,
  RefreshCw,
  Send,
  Shield,
  Sparkles,
  TrendingUp,
  Wallet,
  Zap,
} from 'lucide-react'
import { QRCodeSVG } from 'qrcode.react'
import { alertEndpoints } from '@/config/alert-endpoints'
import { config } from '@/config/env'
import {
  apiRequest,
  computeRouteFeeUsd,
  downloadPdf,
  type ExecutionMode,
  formatEventTitle,
  formatTargetDisplay,
  formatProposalStatus,
  formatRelativeTime,
  getExecutionMode,
  getStoredBalances,
  getStoredUser,
  isActionableStatus,
  isDemoTarget,
  setExecutionMode as persistExecutionMode,
} from '@/lib/api'
import type {
  AlertResponse,
  BeloLiveAccountResponse,
  MagicLinkResponse,
  ProcessEventResponse,
  ProposalResponse,
  RouteOption,
  UserBalancesResponse,
  UserRuleConfig,
  UserSessionInfo,
} from '@/lib/types'
import { CHECK_ALERTS, PROPOSALS_CHANGED } from './alert-center'
import { TokenIcon } from './app-shell'
import {
  getOutputToken,
  getRouteFeeUsd,
  getRouteProtocolTitle,
  getRouteTimeLabel,
  RouteComparison,
} from './route-comparison'

const scenarios = [
  { id: 'income_800_usdt', label: 'Recibí $800 USDT', icon: ArrowDownLeft },
  { id: 'subscription_aws_35', label: 'AWS · $35', icon: ArrowUpRight },
  { id: 'over_limit_300', label: 'Compra $300', icon: Shield },
  { id: 'arbitrage_spike_argt', label: 'Oportunidad ARGt', icon: TrendingUp },
]

export function Dashboard() {
  const router = useRouter()
  const [user, setUser] = useState<UserSessionInfo | null>(() => getStoredUser())
  const [balances, setBalances] = useState<UserBalancesResponse | null>(() => getStoredBalances())
  const [rules, setRules] = useState<UserRuleConfig | null>(null)
  const [proposals, setProposals] = useState<ProposalResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState('')
  const [notice, setNotice] = useState('')
  const [qr, setQr] = useState<string | null>(null)
  const [hideBalance, setHideBalance] = useState(false)
  const [pdfBusy, setPdfBusy] = useState(false)
  const [liveAccount, setLiveAccount] = useState<BeloLiveAccountResponse | null>(null)
  const [liveLoading, setLiveLoading] = useState(false)
  const [activityTab, setActivityTab] = useState<'proposals' | 'belo_live'>('proposals')
  const [executionMode, setExecutionModeState] = useState<ExecutionMode>('live')

  useEffect(() => {
    setExecutionModeState(getExecutionMode())
  }, [])

  function toggleExecutionMode() {
    const next: ExecutionMode = executionMode === 'live' ? 'simulation' : 'live'
    setExecutionModeState(next)
    persistExecutionMode(next)
    setNotice(
      next === 'simulation'
        ? 'Modo Simulación (Sandbox) activo: las aprobaciones se ejecutarán localmente sin llamar a Belo MCP.'
        : 'Modo En vivo (Belo MCP) activo: las aprobaciones se enviarán a Belo B2B MCP.',
    )
  }

  const refreshLiveAccount = useCallback(async () => {
    setLiveLoading(true)
    try {
      const live = await apiRequest<BeloLiveAccountResponse>(config.endpoints.beloLiveAccount)
      setLiveAccount(live)
    } catch {
      setLiveAccount({ connected: false, balances: [], recent_transactions: [] })
    } finally {
      setLiveLoading(false)
    }
  }, [])

  async function handleDownloadSummaryPdf() {
    const activeUser = user ?? getStoredUser()
    if (!activeUser?.id) return
    setPdfBusy(true)
    setNotice('')
    try {
      await downloadPdf(
        config.endpoints.userSummaryPdf,
        { user_id: activeUser.id },
        `belo-resumen-${activeUser.belotag.replace('$', '')}.pdf`,
      )
    } catch (e) {
      setNotice(e instanceof Error ? e.message : 'No se pudo generar el resumen PDF.')
    } finally {
      setPdfBusy(false)
    }
  }

  const refreshBalances = useCallback(async (userId: string) => {
    try {
      const fresh = await apiRequest<UserBalancesResponse>(
        config.endpoints.userBalances,
        {},
        { user_id: userId },
      )
      setBalances(fresh)
      localStorage.setItem('balances', JSON.stringify(fresh))
    } catch {
      // Keep current balances if transient error
    }
  }, [])

  const loadData = useCallback(async () => {
    const activeUser = getStoredUser()
    if (!activeUser?.id) {
      router.replace('/login')
      return
    }
    setUser(activeUser)
    setLoading(true)
    setLoadError('')
    try {
      const [fetchedBalances, fetchedRules, fetchedProposals] = await Promise.all([
        apiRequest<UserBalancesResponse>(
          config.endpoints.userBalances,
          {},
          { user_id: activeUser.id },
        ),
        apiRequest<UserRuleConfig>(config.endpoints.userRules, {}, { user_id: activeUser.id }),
        apiRequest<ProposalResponse[]>(
          config.endpoints.userProposals,
          {},
          { user_id: activeUser.id },
        ),
      ])
      setBalances(fetchedBalances)
      localStorage.setItem('balances', JSON.stringify(fetchedBalances))
      setRules(fetchedRules)
      setProposals(Array.isArray(fetchedProposals) ? fetchedProposals : [])
    } catch (e) {
      setLoadError(
        e instanceof Error
          ? e.message
          : 'No se pudo sincronizar con el backend. Revisá que FastAPI esté activo.',
      )
    } finally {
      setLoading(false)
    }
  }, [router])

  useEffect(() => {
    void loadData()
    void refreshLiveAccount()
  }, [loadData, refreshLiveAccount])

  // Refresh without the loading state when something changes elsewhere (Telegram, magic link).
  useEffect(() => {
    async function refresh() {
      const activeUser = getStoredUser()
      if (!activeUser?.id) return
      void refreshBalances(activeUser.id)
      try {
        const fresh = await apiRequest<ProposalResponse[]>(
          config.endpoints.userProposals,
          {},
          { user_id: activeUser.id },
        )
        if (Array.isArray(fresh)) setProposals(fresh)
      } catch {
        // Keep the current list if the request fails.
      }
    }
    const run = () => void refresh()
    window.addEventListener(PROPOSALS_CHANGED, run)
    return () => window.removeEventListener(PROPOSALS_CHANGED, run)
  }, [refreshBalances])

  async function processEvent(scenario?: string) {
    const activeUser = user ?? getStoredUser()
    if (!activeUser?.id) {
      router.replace('/login')
      return
    }
    setBusy(scenario || 'event')
    setNotice('')
    try {
      const result = scenario
        ? await apiRequest<ProcessEventResponse>(
            config.endpoints.eventsSimulate,
            { method: 'POST' },
            { scenario_name: scenario },
            { user_id: activeUser.id },
          )
        : await apiRequest<ProcessEventResponse>(config.endpoints.eventsProcess, {
            method: 'POST',
            body: JSON.stringify({
              user_id: activeUser.id,
              source: 'USER_PROMPT',
              raw_payload: text.trim(),
            }),
          })

      const created = result.proposal
      setProposals((prev) => [created, ...prev.filter((item) => item.id !== created.id)])
      await refreshBalances(activeUser.id)
      setNotice(
        result.notification?.title
          ? `${result.notification.title}: ${created.human_explanation}`
          : created.human_explanation || 'Evento procesado correctamente.',
      )
      setText('')
      window.dispatchEvent(new Event(CHECK_ALERTS))
    } catch (e) {
      setNotice(
        e instanceof Error
          ? e.message
          : 'No se pudo conectar con el backend. Revisá tu conexión.',
      )
    } finally {
      setBusy('')
    }
  }

  const actionableProposals = proposals.filter((p) => isActionableStatus(p.status))
  const recentProposals =
    actionableProposals.length > 0 ? actionableProposals : proposals.slice(0, 5)

  const executedSpendUsd = proposals
    .filter(
      (p) =>
        p.status === 'EXECUTED' && p.normalized_event.event_type !== 'INCOME_RECEIVED',
    )
    .reduce((acc, p) => acc + Number(p.normalized_event.amount || 0), 0)

  const monthlyBudget = Number(rules?.monthly_budget_usd ?? 1200)
  const budgetPct = Math.min(100, Math.round((executedSpendUsd / Math.max(monthlyBudget, 1)) * 100))

  const totalArs = Number(balances?.total_ars ?? 0)
  const totalUsd = Number(balances?.total_usd ?? 0)
  const [arsInt, arsDec] = totalArs
    .toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    .split(',')

  const todayLabel = new Date()
    .toLocaleDateString('es-AR', {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
    })
    .toUpperCase()

  const handle = user?.belotag || ''

  return (
    <div className="dashboard-page">
      <div className="welcome-row">
        <div>
          <div className="eyebrow">
            <span className="eyebrow-line" />
            {todayLabel}
          </div>
          <h1>
            Hola, <span>{handle}</span> <Sparkles size={22} />
          </h1>
          <p className="subtitle">Tu dinero, tus reglas. Todo bajo control.</p>
        </div>
        <button
          className="button-secondary"
          onClick={() => {
            void navigator.clipboard?.writeText(handle)
            setNotice(`Tu alias ${handle} se copió al portapapeles.`)
          }}
        >
          <Copy size={15} /> Copiar alias
        </button>
      </div>

      {loadError && (
        <div className="inline-error" role="alert">
          {loadError}
        </div>
      )}

      <section className="balance-card">
        <div className="balance-top">
          <div>
            <span className="muted-label">Tu balance total</span>
            <button
              className="privacy-toggle"
              aria-label="Ocultar balance"
              onClick={() => setHideBalance((v) => !v)}
            >
              <Fingerprint size={17} />
            </button>
          </div>
          <span className="balance-status">
            <span /> {balances ? 'Sincronizado' : 'Cargando'}
          </span>
        </div>
        <div className="balance-amount">
          {hideBalance ? (
            '$ •••••••'
          ) : (
            <>
              $ {arsInt}
              <span>,{arsDec ?? '00'}</span>
              <small>ARS</small>
            </>
          )}
        </div>
        <div className="balance-foot">
          <span>
            <TrendingUp size={15} />{' '}
            {hideBalance
              ? '≈ $ •••• USD'
              : `≈ $ ${totalUsd.toLocaleString('es-AR', {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                })} USD`}{' '}
            <small>actualizado en tiempo real</small>
          </span>
          <div className="balance-actions">
            <button onClick={() => void processEvent('income_800_usdt')} disabled={!!busy}>
              <ArrowDownLeft size={16} /> Recibir
            </button>
            <Link href="/proposals" className="button-secondary">
              <Send size={15} /> Propuestas
            </Link>
          </div>
        </div>
        <div className="balance-glow" />
      </section>

      <section
        aria-label="Saldo real en vivo de Belo B2B MCP"
        style={{
          marginTop: 12,
          marginBottom: 16,
          padding: '12px 16px',
          borderRadius: 16,
          border: liveAccount?.connected
            ? '1px solid rgba(34, 197, 94, 0.35)'
            : '1px solid rgba(255, 255, 255, 0.08)',
          background: liveAccount?.connected
            ? 'linear-gradient(135deg, rgba(20, 83, 45, 0.22), rgba(17, 24, 39, 0.72))'
            : 'rgba(255, 255, 255, 0.03)',
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
        }}
      >
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '4px 10px',
              borderRadius: 999,
              fontSize: 11,
              fontWeight: 700,
              letterSpacing: '0.02em',
              background: liveAccount?.connected
                ? 'rgba(34, 197, 94, 0.18)'
                : 'rgba(148, 163, 184, 0.14)',
              color: liveAccount?.connected ? '#4ade80' : '#94a3b8',
              border: liveAccount?.connected
                ? '1px solid rgba(74, 222, 128, 0.35)'
                : '1px solid rgba(148, 163, 184, 0.2)',
            }}
          >
            <span
              style={{
                width: 7,
                height: 7,
                borderRadius: '50%',
                background: liveAccount?.connected ? '#22c55e' : '#94a3b8',
              }}
            />
            En vivo · Belo B2B MCP
          </span>

          {liveLoading && !liveAccount ? (
            <span style={{ fontSize: 12, color: '#94a3b8' }}>Consultando cuenta real…</span>
          ) : liveAccount?.connected ? (
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
              {liveAccount.balances.length > 0 ? (
                liveAccount.balances.map((b, idx) => {
                  const formatted = hideBalance
                    ? '••••'
                    : b.available.toLocaleString('es-AR', {
                        minimumFractionDigits: b.available >= 1000 ? 0 : 2,
                        maximumFractionDigits: 2,
                      })
                  const apyPct =
                    typeof b.yield_rate === 'number' && b.yield_rate > 0
                      ? b.yield_rate <= 1
                        ? b.yield_rate * 100
                        : b.yield_rate
                      : null
                  return (
                    <span
                      key={b.currencyCode}
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 5,
                        fontSize: 13,
                        color: '#f8fafc',
                        fontWeight: 600,
                      }}
                    >
                      {idx > 0 && <span style={{ color: '#64748b', marginRight: 3 }}>·</span>}
                      <span>
                        {formatted} {b.currencyCode}
                      </span>
                      {apyPct !== null && (
                        <small
                          style={{
                            fontSize: 11,
                            color: '#4ade80',
                            background: 'rgba(34, 197, 94, 0.14)',
                            padding: '1px 6px',
                            borderRadius: 999,
                            fontWeight: 600,
                          }}
                        >
                          {apyPct.toFixed(1)}% APY
                        </small>
                      )}
                    </span>
                  )
                })
              ) : (
                <span style={{ fontSize: 12, color: '#cbd5e1' }}>
                  Conectado sin saldos disponibles reportados.
                </span>
              )}
            </div>
          ) : (
            <span style={{ fontSize: 12, color: '#94a3b8' }}>
              Modo Demo/Sandbox activo (conecta Belo MCP en vivo para ver saldos reales).
            </span>
          )}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            onClick={toggleExecutionMode}
            title="Alternar entorno de ejecución al aprobar propuestas"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '6px 11px',
              borderRadius: 999,
              fontSize: 11,
              fontWeight: 700,
              cursor: 'pointer',
              border:
                executionMode === 'live'
                  ? '1px solid rgba(74, 222, 128, 0.4)'
                  : '1px solid rgba(250, 204, 21, 0.45)',
              background:
                executionMode === 'live'
                  ? 'rgba(34, 197, 94, 0.16)'
                  : 'rgba(234, 179, 8, 0.16)',
              color: executionMode === 'live' ? '#4ade80' : '#facc15',
            }}
          >
            <span
              style={{
                width: 7,
                height: 7,
                borderRadius: '50%',
                background: executionMode === 'live' ? '#22c55e' : '#eab308',
              }}
            />
            {executionMode === 'live' ? 'En vivo (Belo MCP)' : 'Simulación (Sandbox)'}
          </button>

          <button
            type="button"
            className="button-secondary"
            disabled={liveLoading}
            onClick={() => void refreshLiveAccount()}
            title="Actualizar saldo real de Belo MCP"
            style={{ padding: '6px 10px', fontSize: 12 }}
          >
            <RefreshCw
              size={13}
              style={liveLoading ? { animation: 'spin 1s linear infinite' } : undefined}
            />{' '}
            {liveLoading ? 'Actualizando…' : '↻'}
          </button>
        </div>
      </section>

      <section className="asset-grid" aria-label="Tus activos">
        {loading && !balances ? (
          <div className="asset-card">
            <div className="skeleton-line" style={{ width: '100%' }} />
            <div className="skeleton-line short" />
          </div>
        ) : (
          (balances?.assets ?? []).map((asset) => {
            const amountNum = Number(asset.balance)
            const usdNum = Number(asset.usd_value)
            const isArsToken = asset.ticker.toUpperCase() === 'ARGT' || asset.ticker.toUpperCase() === 'ARS'
            return (
              <div className="asset-card" key={`${asset.ticker}-${asset.chain}`}>
                <div className="asset-header">
                  <TokenIcon ticker={asset.ticker} chain={asset.chain} />
                  <span className="asset-change positive">
                    ≈ ${usdNum.toLocaleString('es-AR', { maximumFractionDigits: 2 })} USD
                  </span>
                </div>
                <strong>{asset.ticker}</strong>
                <small>
                  {asset.name} · {asset.chain[0].toUpperCase() + asset.chain.slice(1)}
                </small>
                <div className="asset-value">
                  {hideBalance
                    ? '••••'
                    : isArsToken
                      ? `$ ${amountNum.toLocaleString('es-AR', { maximumFractionDigits: 0 })}`
                      : `$ ${amountNum.toLocaleString('es-AR', {
                          minimumFractionDigits: 2,
                          maximumFractionDigits: 2,
                        })}`}
                  <span> {isArsToken ? 'ARS' : 'USD'}</span>
                </div>
              </div>
            )
          })
        )}
        <Link href="/rules" className="add-asset">
          <span>
            <Plus size={20} />
          </span>
          <strong>Configurar redes</strong>
          <small>{rules?.allowed_chains.join(' · ') || 'arbitrum · base · polygon'}</small>
        </Link>
      </section>

      <div className="dashboard-grid">
        <section className="panel event-panel">
          <div className="panel-heading">
            <div>
              <div className="section-kicker">
                <Zap size={13} /> ASISTENTE INTELIGENTE
              </div>
              <h2>¿Qué pasó con tu dinero?</h2>
              <p>Contanos en lenguaje natural y aplicamos tus reglas.</p>
            </div>
            <span className="ai-mark">
              <Sparkles size={18} />
            </span>
          </div>
          <form
            className="event-input"
            onSubmit={(e) => {
              e.preventDefault()
              if (text.trim()) void processEvent()
            }}
          >
            <input
              aria-label="Describe un evento"
              placeholder="Ej: Me pagaron 800 USDT de un cliente..."
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
            <button aria-label="Procesar evento" disabled={!text.trim() || !!busy}>
              <ArrowRight size={17} />
            </button>
          </form>
          <div className="quick-label">PROBAR UNA SIMULACIÓN</div>
          <div className="scenario-grid">
            {scenarios.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                className="scenario-chip"
                disabled={!!busy}
                onClick={() => void processEvent(id)}
              >
                <Icon size={15} />
                {busy === id ? 'Enviando…' : label}
              </button>
            ))}
          </div>
          {notice && (
            <div className="toast-message" role="status">
              {notice}
            </div>
          )}
        </section>

        <section className="panel rules-summary">
          <div className="panel-heading">
            <div>
              <div className="section-kicker">
                <Shield size={13} /> TU TRANQUILIDAD
              </div>
              <h2>Reglas activas</h2>
            </div>
            <Link href="/rules" className="text-link">
              Ver todas <ChevronRight size={14} />
            </Link>
          </div>
          {loading && !rules ? (
            <div className="skeleton-line" />
          ) : (
            <>
              <div className="rule-row">
                <span className="rule-icon purple">
                  <LockKeyhole size={17} />
                </span>
                <div>
                  <strong>Límite por operación</strong>
                  <small>Hasta ${Number(rules?.max_single_tx_usd ?? 150).toFixed(2)} USD</small>
                </div>
                <span className="switch on" />
              </div>
              <div className="rule-row">
                <span className="rule-icon green">
                  <Wallet size={17} />
                </span>
                <div>
                  <strong>Presupuesto mensual</strong>
                  <small>
                    ${executedSpendUsd.toFixed(2)} de ${monthlyBudget.toFixed(2)} USD
                  </small>
                </div>
                <span className="switch on" />
              </div>
              <div className="rule-row">
                <span className="rule-icon yellow">
                  <BadgeCheck size={17} />
                </span>
                <div>
                  <strong>Comercios confiables</strong>
                  <small>{rules?.allowed_merchants.length ?? 0} comercios aprobados</small>
                </div>
                <span className="switch on" />
              </div>
              <div className="rule-progress">
                <span style={{ width: `${budgetPct}%` }} />
              </div>
              <div className="rule-progress-caption">
                <span>Presupuesto usado</span>
                <b>{budgetPct}%</b>
              </div>
            </>
          )}
        </section>
      </div>

      <section className="panel proposals-panel">
        <div className="panel-heading">
          <div>
            <div className="section-kicker">
              <Clock3 size={13} />{' '}
              {actionableProposals.length > 0 ? 'REQUIEREN TU ATENCIÓN' : 'ACTIVIDAD RECIENTE'}
            </div>
            <h2>
              {actionableProposals.length > 0 ? 'Propuestas pendientes' : 'Últimas propuestas'}{' '}
              <span className="count-badge">{actionableProposals.length}</span>
            </h2>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <div
              role="tablist"
              aria-label="Vista de actividad"
              style={{
                display: 'inline-flex',
                padding: 3,
                borderRadius: 10,
                background: 'rgba(255, 255, 255, 0.05)',
                border: '1px solid rgba(255, 255, 255, 0.08)',
                gap: 4,
              }}
            >
              <button
                type="button"
                role="tab"
                aria-selected={activityTab === 'proposals'}
                onClick={() => setActivityTab('proposals')}
                style={{
                  padding: '5px 10px',
                  borderRadius: 7,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: 12,
                  fontWeight: 600,
                  background: activityTab === 'proposals' ? 'rgba(139, 92, 246, 0.25)' : 'transparent',
                  color: activityTab === 'proposals' ? '#f8fafc' : '#94a3b8',
                }}
              >
                Propuestas
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activityTab === 'belo_live'}
                onClick={() => setActivityTab('belo_live')}
                style={{
                  padding: '5px 10px',
                  borderRadius: 7,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: 12,
                  fontWeight: 600,
                  background: activityTab === 'belo_live' ? 'rgba(34, 197, 94, 0.2)' : 'transparent',
                  color: activityTab === 'belo_live' ? '#4ade80' : '#94a3b8',
                }}
              >
                Belo MCP ({liveAccount?.recent_transactions.length ?? 0})
              </button>
            </div>
            <button
              type="button"
              className="button-secondary"
              disabled={pdfBusy}
              onClick={() => void handleDownloadSummaryPdf()}
            >
              <Download size={14} /> {pdfBusy ? 'Generando PDF...' : 'Descargar resumen PDF'}
            </button>
            <Link href="/proposals" className="text-link">
              Ver todas <ChevronRight size={14} />
            </Link>
          </div>
        </div>

        {activityTab === 'belo_live' ? (
          <div className="proposal-list">
            {liveLoading && !liveAccount ? (
              <div className="skeleton-line" />
            ) : !liveAccount?.connected ? (
              <div className="empty-state" style={{ padding: '24px 0', textAlign: 'center' }}>
                <strong>Belo B2B MCP no está conectado en vivo</strong>
                <p style={{ color: '#858596', fontSize: 11, marginTop: 6 }}>
                  Desactiva MOCK_MODE y configura tus credenciales OAuth de Belo MCP para ver las
                  transacciones reales de tu cuenta.
                </p>
              </div>
            ) : liveAccount.recent_transactions.length === 0 ? (
              <div className="empty-state" style={{ padding: '24px 0', textAlign: 'center' }}>
                <strong>Sin movimientos recientes en Belo</strong>
                <p style={{ color: '#858596', fontSize: 11, marginTop: 6 }}>
                  Las últimas transacciones reales de tu cuenta Belo aparecerán aquí.
                </p>
              </div>
            ) : (
              liveAccount.recent_transactions.map((tx, idx) => (
                <div
                  key={tx.id || `${tx.type}-${idx}`}
                  className="proposal-row"
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 12,
                    padding: '12px 14px',
                  }}
                >
                  <div>
                    <strong style={{ fontSize: 13 }}>
                      {tx.type} {tx.currency ? `· ${tx.currency}` : ''}
                    </strong>
                    <div style={{ fontSize: 11, color: '#94a3b8', marginTop: 2 }}>
                      {tx.id ? `ID: ${tx.id.slice(0, 14)}${tx.id.length > 14 ? '…' : ''}` : 'Belo MCP'}
                      {tx.createdAt ? ` · ${formatRelativeTime(tx.createdAt)}` : ''}
                    </div>
                  </div>
                  <div style={{ textAlign: 'right' }}>
                    <div style={{ fontWeight: 700, fontSize: 13 }}>
                      {hideBalance ? '••••' : `${tx.amount} ${tx.currency}`}
                    </div>
                    <span
                      style={{
                        display: 'inline-block',
                        marginTop: 2,
                        fontSize: 10,
                        fontWeight: 700,
                        padding: '2px 7px',
                        borderRadius: 999,
                        background: 'rgba(34, 197, 94, 0.14)',
                        color: '#4ade80',
                      }}
                    >
                      {tx.status}
                    </span>
                  </div>
                </div>
              ))
            )}
          </div>
        ) : (
          <div className="proposal-list">
            {loading ? (
              <div className="skeleton-line" />
            ) : recentProposals.length === 0 ? (
              <div className="empty-state" style={{ padding: '24px 0', textAlign: 'center' }}>
                <strong>Todavía no hay propuestas</strong>
                <p style={{ color: '#858596', fontSize: 11, marginTop: 6 }}>
                  Probá una simulación o describí un evento arriba para ver el motor agéntico en acción.
                </p>
              </div>
            ) : (
              recentProposals.map((p) => (
                <ProposalRow
                  key={p.id}
                  proposal={p}
                  executionMode={executionMode}
                  onQr={() => setQr(p.id)}
                  onDecided={(updated) => {
                    setProposals((prev) =>
                      prev.map((item) => (item.id === updated.id ? updated : item)),
                    )
                    if (user?.id) void refreshBalances(user.id)
                    window.dispatchEvent(new Event(CHECK_ALERTS))
                  }}
                  onNotice={setNotice}
                />
              ))
            )}
          </div>
        )}
      </section>

      <div className="security-footer">
        <span>
          <Shield size={14} /> Tus fondos siempre bajo tu control.
        </span>
        <span>
          <CircleHelp size={14} /> ¿Necesitás ayuda?
        </span>
      </div>

      {qr && <MagicLinkModal key={qr} proposalId={qr} onClose={() => setQr(null)} />}
    </div>
  )
}

const CHANNEL_NAMES: Record<string, string> = { telegram: 'Telegram', webhook: 'Webhook' }
const DELIVERY_NAMES: Record<string, string> = {
  sent: 'enviado',
  failed: 'falló',
  skipped: 'omitido por tus reglas',
  not_configured: 'sin configurar',
}

function MagicLinkModal({ proposalId, onClose }: { proposalId: string; onClose: () => void }) {
  const [link, setLink] = useState<MagicLinkResponse | null>(null)
  const [message, setMessage] = useState('')
  const [sending, setSending] = useState(false)

  useEffect(() => {
    let active = true
    apiRequest<MagicLinkResponse>(
      alertEndpoints.magicLink,
      { method: 'POST' },
      { proposal_id: proposalId },
    )
      .then((issued) => {
        if (active) setLink(issued)
      })
      .catch((e) => {
        if (active) setMessage(e instanceof Error ? e.message : 'No se pudo crear el enlace.')
      })
    return () => {
      active = false
    }
  }, [proposalId])

  async function sendAlert() {
    setSending(true)
    setMessage('')
    try {
      const result = await apiRequest<AlertResponse>(
        alertEndpoints.notify,
        { method: 'POST' },
        { proposal_id: proposalId },
      )
      setMessage(
        Object.entries(result.channels)
          .map(([name, state]) => `${CHANNEL_NAMES[name] ?? name}: ${DELIVERY_NAMES[state] ?? state}`)
          .join(' · '),
      )
    } catch (e) {
      setMessage(e instanceof Error ? e.message : 'No se pudo enviar el aviso.')
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="modal-backdrop" role="presentation" onClick={onClose}>
      <div
        className="qr-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="qr-title"
        onClick={(e) => e.stopPropagation()}
      >
        <button className="modal-close" onClick={onClose} aria-label="Cerrar">
          ×
        </button>
        <span className="qr-icon">
          <Fingerprint size={23} />
        </span>
        <h2 id="qr-title">Aprobá desde tu celular</h2>
        <p>Escaneá este código para aprobar o rechazar sin iniciar sesión.</p>
        <div className="qr-code">
          {link ? (
            <QRCodeSVG
              value={link.url}
              size={172}
              bgColor="#fff"
              fgColor="#11111a"
              level="M"
              includeMargin
            />
          ) : (
            <div className="qr-placeholder">Creando enlace…</div>
          )}
        </div>
        <small>
          {link
            ? `Vence en ${link.ttl_minutes} minutos y sirve para una sola decisión`
            : 'El enlace es privado y de un solo uso'}
        </small>
        <button
          type="button"
          className="button-secondary"
          disabled={sending}
          onClick={() => void sendAlert()}
        >
          <Send size={14} /> {sending ? 'Enviando…' : 'Enviar aviso externo'}
        </button>
        {message && (
          <div className="toast-message" role="status">
            {message}
          </div>
        )}
        {link && (
          <a className="text-link" href={link.url} target="_blank" rel="noreferrer">
            Abrir enlace de aprobación <ExternalLink size={14} />
          </a>
        )}
      </div>
    </div>
  )
}

function ProposalRow({
  proposal: p,
  executionMode,
  onQr,
  onDecided,
  onNotice,
}: {
  proposal: ProposalResponse
  executionMode: ExecutionMode
  onQr: () => void
  onDecided: (updated: ProposalResponse) => void
  onNotice: (s: string) => void
}) {
  const [busy, setBusy] = useState(false)
  const [pdfBusy, setPdfBusy] = useState(false)
  const [chosenRoute, setChosenRoute] = useState<RouteOption | null>(p.selected_route ?? null)
  const ev = p.normalized_event
  const statusInfo = formatProposalStatus(p.status)
  const actionable = isActionableStatus(p.status)
  const effectiveMode: ExecutionMode =
    executionMode === 'simulation' || isDemoTarget(ev) ? 'simulation' : 'live'
  const activeRoute = chosenRoute ?? p.selected_route ?? null
  const feeUsd = activeRoute ? getRouteFeeUsd(activeRoute) : computeRouteFeeUsd(p.selected_route)
  const routeLabel = activeRoute ? getRouteProtocolTitle(activeRoute) : ev.to_chain
  const timeLabel = activeRoute ? getRouteTimeLabel(activeRoute) : null
  const netOut = activeRoute ? Number(activeRoute.estimated_output ?? 0) : null
  const outToken = activeRoute ? getOutputToken(activeRoute, ev.to_currency) : ev.to_currency
  const isCustomRoute = Boolean(
    activeRoute && p.selected_route && activeRoute.route_id !== p.selected_route.route_id,
  )

  async function decide(decision: 'APPROVE' | 'REJECT') {
    setBusy(true)
    try {
      const payload: Record<string, unknown> = {
        decision,
        decided_via: 'WEB_UI',
        execution_mode: executionMode,
      }
      if (decision === 'APPROVE' && activeRoute?.route_id) {
        payload.selected_route_id = activeRoute.route_id
      }
      const updated = await apiRequest<ProposalResponse>(
        config.endpoints.proposalDecide,
        {
          method: 'POST',
          body: JSON.stringify(payload),
        },
        { proposal_id: p.id },
      )
      onDecided(updated)
      onNotice(
        decision === 'APPROVE'
          ? isCustomRoute
            ? `Propuesta aprobada con ruta alternativa (${routeLabel}). Tu balance fue actualizado.`
            : 'Propuesta aprobada y ejecutada con éxito. Tu balance fue actualizado.'
          : 'Propuesta rechazada.',
      )
    } catch (e) {
      onNotice(e instanceof Error ? e.message : 'No se pudo decidir la propuesta.')
    } finally {
      setBusy(false)
    }
  }

  async function handleDownloadAuditPdf() {
    setPdfBusy(true)
    try {
      await downloadPdf(
        config.endpoints.proposalAuditPdf,
        { proposal_id: p.id },
        `belo-auditoria-${p.id.slice(0, 8)}.pdf`,
      )
    } catch (e) {
      onNotice(e instanceof Error ? e.message : 'No se pudo generar el comprobante PDF.')
    } finally {
      setPdfBusy(false)
    }
  }

  return (
    <div className="proposal-card-wrap">
      <article className="proposal-row">
        <TokenIcon ticker={ev.from_currency} chain={ev.from_chain} />
        <div className="proposal-info">
          <strong>
            {formatEventTitle(ev.event_type)} <span>· {formatTargetDisplay(ev)}</span>{' '}
            {actionable && (
              <span
                style={{
                  display: 'inline-block',
                  marginLeft: 6,
                  padding: '2px 7px',
                  borderRadius: 999,
                  fontSize: 10,
                  fontWeight: 700,
                  verticalAlign: 'middle',
                  background:
                    effectiveMode === 'live'
                      ? 'rgba(34, 197, 94, 0.14)'
                      : 'rgba(234, 179, 8, 0.16)',
                  color: effectiveMode === 'live' ? '#4ade80' : '#facc15',
                  border:
                    effectiveMode === 'live'
                      ? '1px solid rgba(74, 222, 128, 0.3)'
                      : '1px solid rgba(250, 204, 21, 0.35)',
                }}
              >
                {effectiveMode === 'live' ? 'En vivo' : 'Simulación'}
              </span>
            )}
          </strong>
          <small>{p.human_explanation || p.rule_evaluation_reason}</small>
          <div className="proposal-route">
            <span>
              <span className="route-dot" />{' '}
              {isCustomRoute ? 'Ruta elegida' : 'Ruta sugerida'}{' '}
              <b>
                {routeLabel} · ${feeUsd.toFixed(2)}
                {timeLabel ? ` · ${timeLabel}` : ''}
              </b>
            </span>
            {activeRoute && (
              <span className="route-direct">
                Costo {Number(activeRoute.total_cost_pct).toFixed(2)}%
                {netOut !== null
                  ? ` · Neto ${netOut.toLocaleString('es-AR', { maximumFractionDigits: 2 })} ${outToken}`
                  : ''}
              </span>
            )}
          </div>
        </div>
        <div className="proposal-amount">
          <strong>
            {Number(ev.amount).toLocaleString('es-AR', { maximumFractionDigits: 2 })}{' '}
            <small>{ev.from_currency}</small>
          </strong>
          <span>{formatRelativeTime(p.created_at)}</span>
        </div>
        {actionable ? (
          <div className="proposal-actions">
            <button
              className="icon-button qr-button"
              onClick={onQr}
              aria-label="Mostrar código QR"
            >
              <Fingerprint size={17} />
            </button>
            <button
              type="button"
              className="button-secondary"
              disabled={pdfBusy}
              onClick={() => void handleDownloadAuditPdf()}
              title="Descargar comprobante PDF"
            >
              <FileText size={14} /> {pdfBusy ? 'Generando PDF...' : 'Descargar comprobante PDF'}
            </button>
            <button
              className="reject-button"
              disabled={busy}
              onClick={() => void decide('REJECT')}
            >
              Rechazar
            </button>
            {p.status === 'SUSPICIOUS_HOLD' ? (
              <Link href={`/approve/${p.id}`} className="approve-button">
                Revisar caso
              </Link>
            ) : (
              <button
                className="approve-button"
                disabled={busy}
                onClick={() => void decide('APPROVE')}
              >
                {busy ? '…' : 'Aprobar'}
              </button>
            )}
          </div>
        ) : (
          <div className="proposal-actions">
            <span className={`status-pill ${statusInfo.tone}`}>{statusInfo.label}</span>
            <button
              type="button"
              className="button-secondary"
              disabled={pdfBusy}
              onClick={() => void handleDownloadAuditPdf()}
              title="Descargar comprobante PDF"
            >
              <FileText size={14} /> {pdfBusy ? 'Generando PDF...' : 'Descargar comprobante PDF'}
            </button>
          </div>
        )}
        <Link href={`/audit/${p.id}`} className="audit-link" aria-label="Ver auditoría">
          <ChevronRight size={17} />
        </Link>
      </article>
      <RouteComparison
        proposal={p}
        selectable={actionable}
        selectedRouteId={activeRoute?.route_id}
        onSelectRoute={setChosenRoute}
      />
    </div>
  )
}
