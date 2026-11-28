'use client'

import { useState } from 'react'
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Circle,
  Clock3,
  Layers,
  Sparkles,
  XCircle,
} from 'lucide-react'
import { computeRouteFeeUsd } from '@/lib/api'
import type { ProposalResponse, RouteOption } from '@/lib/types'

function getCandidateRoutes(proposal: ProposalResponse): RouteOption[] {
  const source =
    Array.isArray(proposal.candidate_routes) && proposal.candidate_routes.length > 0
      ? proposal.candidate_routes
      : [
          ...(proposal.selected_route ? [proposal.selected_route] : []),
          ...(Array.isArray(proposal.alternative_routes) ? proposal.alternative_routes : []),
        ]

  const seen = new Set<string>()
  const unique: RouteOption[] = []
  for (const route of source) {
    if (!route?.route_id || seen.has(route.route_id)) continue
    seen.add(route.route_id)
    unique.push(route)
  }

  return unique.sort((a, b) => {
    const aRec = a.is_recommended || a.route_id === proposal.selected_route?.route_id ? 0 : 1
    const bRec = b.is_recommended || b.route_id === proposal.selected_route?.route_id ? 0 : 1
    if (aRec !== bRec) return aRec - bRec
    return Number(a.total_cost_pct ?? 0) - Number(b.total_cost_pct ?? 0)
  })
}

export function getRouteNetwork(route: RouteOption, fallbackChain: string): string {
  if (route.network) return route.network
  const chains: string[] = []
  for (const step of route.steps ?? []) {
    if (step.chain && !chains.includes(step.chain)) chains.push(step.chain)
    const dest = step.details?.destination_chain
    if (typeof dest === 'string' && dest && !chains.includes(dest)) chains.push(dest)
  }
  return chains.length > 0 ? chains.join(' → ') : fallbackChain
}

export function getRouteTimeLabel(route: RouteOption): string {
  if (route.estimated_time_label) return route.estimated_time_label
  let sec = route.estimated_time_seconds ?? 0
  if (!sec) {
    for (const step of route.steps ?? []) {
      if (step.step_type === 'BRIDGE_LZ') sec += 45
      else if (step.step_type === 'SWAP_CURVE') sec += 12
      else if (step.step_type === 'VAULT_DEPOSIT') sec += 10
      else sec += 5
    }
  }
  return sec < 60 ? `~${sec || 5} seg` : `~${Math.max(1, Math.round(sec / 60))} min`
}

export function getRouteFeeUsd(route: RouteOption): number {
  if (route.estimated_fee_usd !== undefined && route.estimated_fee_usd !== null) {
    return Number(route.estimated_fee_usd)
  }
  return computeRouteFeeUsd(route)
}

export function getRouteProtocolTitle(route: RouteOption): string {
  const protocols = (route.steps ?? []).map((s) => s.protocol).filter(Boolean)
  if (protocols.length > 0) return protocols.join(' + ')
  return route.route_id
}

export function getOutputToken(route: RouteOption, fallbackToken: string): string {
  if (route.output_token) return route.output_token
  const lastStep = route.steps?.[route.steps.length - 1]
  return lastStep?.to_token || fallbackToken
}

export function RouteComparison({
  proposal,
  defaultExpanded = false,
  selectable = false,
  selectedRouteId,
  onSelectRoute,
}: {
  proposal: ProposalResponse
  defaultExpanded?: boolean
  selectable?: boolean
  selectedRouteId?: string
  onSelectRoute?: (route: RouteOption) => void
}) {
  const [expanded, setExpanded] = useState(defaultExpanded)
  const routes = getCandidateRoutes(proposal)

  if (routes.length === 0) return null

  const recommended =
    routes.find(
      (r) => r.is_recommended || r.route_id === proposal.selected_route?.route_id,
    ) ?? routes[0]
  const runnerUp = routes.find((r) => r.route_id !== recommended.route_id)
  const activeRouteId = selectedRouteId || recommended.route_id
  const isOverridden = selectable && activeRouteId !== recommended.route_id

  const recCostPct = Number(recommended.total_cost_pct ?? 0)
  const runnerUpCostPct = runnerUp ? Number(runnerUp.total_cost_pct ?? 0) : 0
  const savedPct = Math.max(0, runnerUpCostPct - recCostPct)

  const recFeeUsd = getRouteFeeUsd(recommended)
  const runnerUpFeeUsd = runnerUp ? getRouteFeeUsd(runnerUp) : 0
  const savedFeeUsd = Math.max(0, runnerUpFeeUsd - recFeeUsd)

  const recOutput = Number(recommended.estimated_output ?? 0)
  const runnerUpOutput = runnerUp ? Number(runnerUp.estimated_output ?? 0) : 0
  const extraOutput = Math.max(0, recOutput - runnerUpOutput)
  const outToken = getOutputToken(recommended, proposal.normalized_event.to_currency)

  const hasSavings = Boolean(
    runnerUp && (savedPct > 0.0001 || savedFeeUsd > 0.001 || extraOutput > 0.001),
  )

  return (
    <div className="route-compare">
      <button
        type="button"
        className="route-compare-toggle"
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
      >
        <span className="route-compare-title">
          <Layers size={13} />
          Comparativa de rutas evaluadas ({routes.length})
        </span>
        {isOverridden ? (
          <span className="route-override-pill">Ruta alternativa seleccionada</span>
        ) : (
          hasSavings && (
            <span className="route-savings-pill">
              <Sparkles size={11} />
              Ahorro{' '}
              {savedPct > 0.001
                ? `${savedPct.toFixed(2)}%`
                : `$${savedFeeUsd.toFixed(2)} USD`}
              {extraOutput > 0.01
                ? ` · +${extraOutput.toLocaleString('es-AR', { maximumFractionDigits: 2 })} ${outToken}`
                : ''}
            </span>
          )
        )}
        <span className="route-compare-chevron">
          {expanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
        </span>
      </button>

      {expanded && (
        <div className="route-compare-body">
          {runnerUp && hasSavings && (
            <div className="route-savings-banner">
              <Sparkles size={14} />
              <span>
                La ruta óptima recomendada (<b>{getRouteProtocolTitle(recommended)}</b>) ahorra{' '}
                <b>
                  {savedPct > 0.001
                    ? `${savedPct.toFixed(2)}%`
                    : `$${savedFeeUsd.toFixed(2)} USD`}
                </b>
                {extraOutput > 0.01 && (
                  <>
                    {' '}
                    (+
                    <b>
                      {extraOutput.toLocaleString('es-AR', { maximumFractionDigits: 2 })}{' '}
                      {outToken}
                    </b>{' '}
                    netos)
                  </>
                )}{' '}
                frente a la 2.ª mejor opción ({getRouteProtocolTitle(runnerUp)}).
                {selectable && ' Podés elegir otra ruta si preferís.'}
              </span>
            </div>
          )}

          <div className="route-compare-table-wrap">
            <table className="route-compare-table">
              <thead>
                <tr>
                  <th>Ruta / Protocolo</th>
                  <th>Red</th>
                  <th>Comisión</th>
                  <th>Tiempo est.</th>
                  <th>Monto neto</th>
                  <th>{selectable ? 'Selección' : 'Estado'}</th>
                </tr>
              </thead>
              <tbody>
                {routes.map((route) => {
                  const isRec = route.route_id === recommended.route_id
                  const isSelected = route.route_id === activeRouteId
                  const feeUsd = getRouteFeeUsd(route)
                  const costPct = Number(route.total_cost_pct ?? 0)
                  const netOut = Number(route.estimated_output ?? 0)
                  const token = getOutputToken(route, proposal.normalized_event.to_currency)
                  const network = getRouteNetwork(route, proposal.normalized_event.from_chain)
                  const timeLabel = getRouteTimeLabel(route)

                  const rowClass = selectable
                    ? isSelected
                      ? 'route-row-selected'
                      : 'route-row-discarded'
                    : isRec
                      ? 'route-row-recommended'
                      : 'route-row-discarded'

                  return (
                    <tr key={route.route_id} className={rowClass}>
                      <td>
                        <strong>
                          {getRouteProtocolTitle(route)}{' '}
                          {isRec && (
                            <span className="route-optimal-tag">Óptima</span>
                          )}
                        </strong>
                        <small>{route.description}</small>
                      </td>
                      <td>
                        <span className="route-network-badge">{network}</span>
                      </td>
                      <td className="mono-cell">
                        <div>${feeUsd.toFixed(2)} USD</div>
                        <small>{costPct.toFixed(2)}% total</small>
                      </td>
                      <td className="mono-cell">
                        <span className="route-time-cell">
                          <Clock3 size={11} /> {timeLabel}
                        </span>
                      </td>
                      <td className="mono-cell">
                        <strong>
                          {netOut.toLocaleString('es-AR', { maximumFractionDigits: 2 })} {token}
                        </strong>
                      </td>
                      <td>
                        {selectable ? (
                          <button
                            type="button"
                            className={`route-select-btn ${isSelected ? 'active' : ''}`}
                            aria-pressed={isSelected}
                            onClick={() => onSelectRoute?.(route)}
                          >
                            {isSelected ? (
                              <>
                                <CheckCircle2 size={12} /> Seleccionada
                              </>
                            ) : (
                              <>
                                <Circle size={12} /> Usar esta ruta
                              </>
                            )}
                          </button>
                        ) : isRec ? (
                          <span className="route-state-badge recommended">
                            <CheckCircle2 size={12} /> Recomendada
                          </span>
                        ) : (
                          <span className="route-state-badge discarded">
                            <XCircle size={12} /> Descartada
                          </span>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
