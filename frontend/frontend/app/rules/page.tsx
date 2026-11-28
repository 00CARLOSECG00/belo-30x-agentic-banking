'use client'

import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import {
  BadgeCheck,
  Check,
  CircleDollarSign,
  Globe2,
  LoaderCircle,
  Plus,
  Save,
  ShieldCheck,
  Sparkles,
  Wallet,
  X,
} from 'lucide-react'
import { config } from '@/config/env'
import { apiRequest, getStoredUser } from '@/lib/api'
import type { UserRuleConfig } from '@/lib/types'

const ALL_CHAINS = ['arbitrum', 'base', 'polygon', 'ethereum', 'avalanche']

const INITIAL_RULES: UserRuleConfig = {
  max_single_tx_usd: 150,
  monthly_budget_usd: 1200,
  min_reserve_balance_usd: 100,
  auto_approve_recurring_under_usd: 50,
  require_approval_for_swaps: true,
  require_approval_for_investments: true,
  require_approval_for_bridges: true,
  allowed_merchants: ['AWS', 'Netflix', 'Spotify', 'BelotagTrusted'],
  allowed_chains: ['arbitrum', 'base', 'polygon'],
  income_allocation: {
    enabled: true,
    liquidity_pct: 50,
    savings_pct: 30,
    investment_pct: 20,
  },
  notify_on_blocked: true,
  notify_on_pending_approval: true,
  notification_channel: 'EMAIL_MAGIC_LINK',
  anomaly_threshold_multiplier: 3,
}

export default function Rules() {
  const router = useRouter()
  const [rules, setRules] = useState<UserRuleConfig>(INITIAL_RULES)
  const [userId, setUserId] = useState<string>('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [newMerchant, setNewMerchant] = useState('')

  useEffect(() => {
    let active = true
    async function load() {
      const activeUser = getStoredUser()
      if (!activeUser?.id) {
        router.replace('/login')
        return
      }
      setLoading(true)
      setError('')
      try {
        setUserId(activeUser.id)
        const remote = await apiRequest<UserRuleConfig>(
          config.endpoints.userRules,
          {},
          { user_id: activeUser.id },
        )
        if (active) setRules(remote)
      } catch (e) {
        if (active) {
          setError(
            e instanceof Error
              ? e.message
              : 'No se pudieron cargar tus reglas desde el backend.',
          )
        }
      } finally {
        if (active) setLoading(false)
      }
    }
    void load()
    return () => {
      active = false
    }
  }, [router])

  const liquidityPct = Number(rules.income_allocation.liquidity_pct) || 0
  const savingsPct = Number(rules.income_allocation.savings_pct) || 0
  const investmentPct = Number(rules.income_allocation.investment_pct) || 0
  const totalPct = liquidityPct + savingsPct + investmentPct

  async function save() {
    setError('')
    setNotice('')
    if (rules.income_allocation.enabled && totalPct !== 100) {
      setError(`La distribución de ingresos debe sumar exactamente 100% (actual: ${totalPct}%).`)
      return
    }
    const targetUserId = userId || getStoredUser()?.id
    if (!targetUserId) {
      router.replace('/login')
      return
    }
    setBusy(true)
    try {
      setUserId(targetUserId)
      const payload: UserRuleConfig = {
        ...rules,
        max_single_tx_usd: Number(rules.max_single_tx_usd),
        monthly_budget_usd: Number(rules.monthly_budget_usd),
        min_reserve_balance_usd: Number(rules.min_reserve_balance_usd),
        auto_approve_recurring_under_usd: Number(rules.auto_approve_recurring_under_usd),
        anomaly_threshold_multiplier: Number(rules.anomaly_threshold_multiplier),
        income_allocation: {
          enabled: rules.income_allocation.enabled,
          liquidity_pct: liquidityPct,
          savings_pct: savingsPct,
          investment_pct: investmentPct,
        },
      }
      const saved = await apiRequest<UserRuleConfig>(
        config.endpoints.userRules,
        { method: 'PUT', body: JSON.stringify(payload) },
        { user_id: targetUserId },
      )
      setRules(saved)
      localStorage.setItem('rules', JSON.stringify(saved))
      setNotice('Tus reglas determinísticas se guardaron correctamente.')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudieron guardar las reglas.')
    } finally {
      setBusy(false)
    }
  }

  function addMerchant() {
    const trimmed = newMerchant.trim()
    if (!trimmed) return
    if (!rules.allowed_merchants.includes(trimmed)) {
      setRules({ ...rules, allowed_merchants: [...rules.allowed_merchants, trimmed] })
    }
    setNewMerchant('')
  }

  function removeMerchant(name: string) {
    setRules({
      ...rules,
      allowed_merchants: rules.allowed_merchants.filter((m) => m !== name),
    })
  }

  if (loading) {
    return (
      <div className="subpage">
        <div className="skeleton-panel">
          <div className="skeleton-line" />
          <div className="skeleton-line short" />
          <div className="skeleton-card" />
        </div>
      </div>
    )
  }

  return (
    <div className="subpage">
      <div className="welcome-row">
        <div>
          <div className="eyebrow">
            <span className="eyebrow-line" />
            CONTROL PERSONAL
          </div>
          <h1>
            Tus <span>reglas</span>
          </h1>
          <p className="subtitle">
            Motor 100% determinístico: el agente nunca puede saltarse tus límites.
          </p>
        </div>
        <button
          className="approve-button save-button"
          onClick={() => void save()}
          disabled={busy}
        >
          {busy ? <LoaderCircle size={16} /> : <Save size={16} />} Guardar cambios
        </button>
      </div>

      {error && (
        <div className="inline-error" role="alert">
          {error}
        </div>
      )}
      {notice && (
        <div className="toast-message" role="status">
          {notice}
        </div>
      )}

      <div className="rules-layout">
        <section className="panel rule-form">
          <div className="panel-heading">
            <div>
              <div className="section-kicker">
                <CircleDollarSign size={13} /> LÍMITES Y PRESUPUESTO
              </div>
              <h2>Tu plata, tus límites</h2>
            </div>
            <span className="rule-icon purple">
              <Wallet size={18} />
            </span>
          </div>

          <label className="form-label">
            Tope por transacción
            <span>Máximo que se puede mover por operación sin bloqueo</span>
            <div className="currency-input">
              <span>$</span>
              <input
                type="number"
                min="1"
                step="1"
                value={Number(rules.max_single_tx_usd)}
                onChange={(e) =>
                  setRules({ ...rules, max_single_tx_usd: Number(e.target.value) })
                }
              />
              <b>USD</b>
            </div>
          </label>

          <label className="form-label">
            Presupuesto mensual
            <span>Tu límite de gastos del mes</span>
            <div className="currency-input">
              <span>$</span>
              <input
                type="number"
                min="1"
                step="10"
                value={Number(rules.monthly_budget_usd)}
                onChange={(e) =>
                  setRules({ ...rules, monthly_budget_usd: Number(e.target.value) })
                }
              />
              <b>USD / mes</b>
            </div>
          </label>

          <label className="form-label">
            Reserva mínima protegida
            <span>Saldo que el agente nunca compromete</span>
            <div className="currency-input">
              <span>$</span>
              <input
                type="number"
                min="0"
                step="10"
                value={Number(rules.min_reserve_balance_usd)}
                onChange={(e) =>
                  setRules({ ...rules, min_reserve_balance_usd: Number(e.target.value) })
                }
              />
              <b>USD</b>
            </div>
          </label>

          <label className="form-label">
            Auto-aprobar recurrentes hasta
            <span>Pagos recurrentes en comercios confiables debajo de este monto</span>
            <div className="currency-input">
              <span>$</span>
              <input
                type="number"
                min="0"
                step="5"
                value={Number(rules.auto_approve_recurring_under_usd)}
                onChange={(e) =>
                  setRules({
                    ...rules,
                    auto_approve_recurring_under_usd: Number(e.target.value),
                  })
                }
              />
              <b>USD</b>
            </div>
          </label>

          <div className="rule-toggle-row">
            <span className="rule-icon green">
              <BadgeCheck size={17} />
            </span>
            <div>
              <strong>Pedir aprobación para swaps</strong>
              <small>Requiere tu confirmación antes de convertir activos</small>
            </div>
            <button
              type="button"
              className={`switch ${rules.require_approval_for_swaps ? 'on' : ''}`}
              aria-label="Alternar aprobación para swaps"
              onClick={() =>
                setRules({
                  ...rules,
                  require_approval_for_swaps: !rules.require_approval_for_swaps,
                })
              }
            />
          </div>

          <div className="rule-toggle-row">
            <span className="rule-icon purple">
              <Sparkles size={17} />
            </span>
            <div>
              <strong>Pedir aprobación para inversiones y bridges</strong>
              <small>Requiere aprobación humana para Morpho Vaults y LayerZero</small>
            </div>
            <button
              type="button"
              className={`switch ${
                rules.require_approval_for_investments && rules.require_approval_for_bridges
                  ? 'on'
                  : ''
              }`}
              aria-label="Alternar aprobación para inversiones y bridges"
              onClick={() => {
                const next = !(
                  rules.require_approval_for_investments && rules.require_approval_for_bridges
                )
                setRules({
                  ...rules,
                  require_approval_for_investments: next,
                  require_approval_for_bridges: next,
                })
              }}
            />
          </div>

          <label className="form-label" style={{ marginTop: 14 }}>
            Multiplicador de detección de anomalías
            <span>Retiene operaciones que superen este múltiplo del monto base (150 USD)</span>
            <div className="currency-input">
              <span>×</span>
              <input
                type="number"
                min="1.1"
                step="0.5"
                value={Number(rules.anomaly_threshold_multiplier)}
                onChange={(e) =>
                  setRules({
                    ...rules,
                    anomaly_threshold_multiplier: Number(e.target.value),
                  })
                }
              />
              <b>x</b>
            </div>
          </label>

          <label className="form-label">
            Canal de notificaciones
            <span>Medio preferido para alertas y Magic Links</span>
            <select
              className="currency-input"
              style={{ width: '100%', padding: '10px 12px', color: 'inherit', background: 'rgba(255,255,255,0.03)' }}
              value={rules.notification_channel}
              onChange={(e) =>
                setRules({
                  ...rules,
                  notification_channel: e.target.value as UserRuleConfig['notification_channel'],
                })
              }
            >
              <option value="EMAIL_MAGIC_LINK">Email Magic Link + Web</option>
              <option value="WEB_AND_MOBILE_LINK">Web y enlace móvil</option>
              <option value="WEB_ONLY">Solo en la app Web</option>
            </select>
          </label>

          <div className="rule-toggle-row">
            <span className="rule-icon green">
              <ShieldCheck size={17} />
            </span>
            <div>
              <strong>Notificar aprobaciones pendientes</strong>
              <small>Envía alerta cuando una operación requiere tu confirmación</small>
            </div>
            <button
              type="button"
              className={`switch ${rules.notify_on_pending_approval ? 'on' : ''}`}
              aria-label="Alternar notificación en aprobaciones pendientes"
              onClick={() =>
                setRules({
                  ...rules,
                  notify_on_pending_approval: !rules.notify_on_pending_approval,
                })
              }
            />
          </div>

          <div className="rule-toggle-row">
            <span className="rule-icon purple">
              <ShieldCheck size={17} />
            </span>
            <div>
              <strong>Notificar operaciones bloqueadas</strong>
              <small>Avisa cuando una regla detiene un gasto o red no permitida</small>
            </div>
            <button
              type="button"
              className={`switch ${rules.notify_on_blocked ? 'on' : ''}`}
              aria-label="Alternar notificación en operaciones bloqueadas"
              onClick={() =>
                setRules({
                  ...rules,
                  notify_on_blocked: !rules.notify_on_blocked,
                })
              }
            />
          </div>
        </section>

        <section className="panel rule-form">
          <div className="panel-heading">
            <div>
              <div className="section-kicker">
                <Sparkles size={13} /> DISTRIBUCIÓN AUTOMÁTICA
              </div>
              <h2>Cuando recibís ingresos</h2>
            </div>
            <button
              type="button"
              className={`switch ${rules.income_allocation.enabled ? 'on' : ''}`}
              aria-label="Alternar distribución de ingresos"
              onClick={() =>
                setRules({
                  ...rules,
                  income_allocation: {
                    ...rules.income_allocation,
                    enabled: !rules.income_allocation.enabled,
                  },
                })
              }
            />
          </div>
          <p>
            Elegí qué proporción asignar a liquidez, ahorro e inversión. Debe sumar 100%.
          </p>

          <label className="distribution-row">
            <span className="asset-bullet usdt">L</span>
            <strong>Liquidez</strong>
            <input
              type="range"
              min="0"
              max="100"
              value={liquidityPct}
              onChange={(e) =>
                setRules({
                  ...rules,
                  income_allocation: {
                    ...rules.income_allocation,
                    liquidity_pct: Number(e.target.value),
                  },
                })
              }
            />
            <input
              className="percent-input"
              type="number"
              min="0"
              max="100"
              aria-label="Porcentaje de liquidez"
              value={liquidityPct}
              onChange={(e) =>
                setRules({
                  ...rules,
                  income_allocation: {
                    ...rules.income_allocation,
                    liquidity_pct: Number(e.target.value),
                  },
                })
              }
            />
            <span>%</span>
          </label>

          <label className="distribution-row">
            <span className="asset-bullet usdc">A</span>
            <strong>Ahorro</strong>
            <input
              type="range"
              min="0"
              max="100"
              value={savingsPct}
              onChange={(e) =>
                setRules({
                  ...rules,
                  income_allocation: {
                    ...rules.income_allocation,
                    savings_pct: Number(e.target.value),
                  },
                })
              }
            />
            <input
              className="percent-input"
              type="number"
              min="0"
              max="100"
              aria-label="Porcentaje de ahorro"
              value={savingsPct}
              onChange={(e) =>
                setRules({
                  ...rules,
                  income_allocation: {
                    ...rules.income_allocation,
                    savings_pct: Number(e.target.value),
                  },
                })
              }
            />
            <span>%</span>
          </label>

          <label className="distribution-row">
            <span className="asset-bullet argt">I</span>
            <strong>Inversión</strong>
            <input
              type="range"
              min="0"
              max="100"
              value={investmentPct}
              onChange={(e) =>
                setRules({
                  ...rules,
                  income_allocation: {
                    ...rules.income_allocation,
                    investment_pct: Number(e.target.value),
                  },
                })
              }
            />
            <input
              className="percent-input"
              type="number"
              min="0"
              max="100"
              aria-label="Porcentaje de inversión"
              value={investmentPct}
              onChange={(e) =>
                setRules({
                  ...rules,
                  income_allocation: {
                    ...rules.income_allocation,
                    investment_pct: Number(e.target.value),
                  },
                })
              }
            />
            <span>%</span>
          </label>

          <div className={`allocation-total ${totalPct === 100 ? 'valid' : 'invalid'}`}>
            {totalPct === 100 ? <Check size={15} /> : <span />}
            Distribución total <b>{totalPct}%</b>
          </div>
        </section>

        <section className="panel rule-form networks">
          <div className="panel-heading">
            <div>
              <div className="section-kicker">
                <Globe2 size={13} /> REDES PERMITIDAS
              </div>
              <h2>Elegí tus redes</h2>
            </div>
          </div>
          <p>Solo movemos tus activos en redes que vos elegís.</p>
          <div className="chain-options">
            {ALL_CHAINS.map((chain, i) => {
              const selected = rules.allowed_chains.includes(chain)
              return (
                <button
                  type="button"
                  key={chain}
                  className={`chain-chip ${selected ? 'chosen' : ''}`}
                  onClick={() =>
                    setRules({
                      ...rules,
                      allowed_chains: selected
                        ? rules.allowed_chains.filter((c) => c !== chain)
                        : [...rules.allowed_chains, chain],
                    })
                  }
                >
                  {selected && <Check size={14} />}
                  <span className={`chain-dot c${i}`} />
                  {chain[0].toUpperCase() + chain.slice(1)}
                </button>
              )
            })}
          </div>
        </section>

        <section className="panel rule-form networks">
          <div className="panel-heading">
            <div>
              <div className="section-kicker">
                <ShieldCheck size={13} /> LISTA DE CONFIANZA
              </div>
              <h2>Comercios confiables</h2>
            </div>
          </div>
          <p>Los pagos a estos comercios siguen tus reglas automáticamente.</p>
          <div className="merchant-list">
            {rules.allowed_merchants.map((merchant) => (
              <span key={merchant} className="merchant-chip">
                <Check size={13} />
                {merchant}
                <button
                  type="button"
                  aria-label={`Quitar ${merchant}`}
                  onClick={() => removeMerchant(merchant)}
                  style={{ background: 'none', border: 0, padding: 0, display: 'grid' }}
                >
                  <X size={12} />
                </button>
              </span>
            ))}
          </div>
          <div className="quick-auth" style={{ marginTop: 14 }}>
            <input
              value={newMerchant}
              onChange={(e) => setNewMerchant(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  addMerchant()
                }
              }}
              placeholder="Ej: Mercado Libre"
              aria-label="Nuevo comercio confiable"
            />
            <button type="button" className="add-merchant" onClick={addMerchant}>
              <Plus size={14} /> Agregar
            </button>
          </div>
        </section>
      </div>
    </div>
  )
}
