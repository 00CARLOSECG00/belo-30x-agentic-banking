"""100% deterministic financial policy engine in pure Python.

Security decisions are NEVER delegated to an LLM.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.agents.anomaly_detector import detect_anomaly
from app.schemas.events import NormalizedEvent
from app.schemas.proposals import ProposalStatus
from app.schemas.rules import UserRuleConfig

_CENT = Decimal("0.01")
_HUNDRED = Decimal("100")


class PolicyDecision(BaseModel):
    """Deterministic output of PolicyEngine.evaluate()."""

    status: ProposalStatus
    approval_mode: Optional[Literal["AUTO_RULE", "HUMAN_APPROVED"]] = None
    reason: str
    allocation_breakdown: Optional[dict[str, str]] = Field(
        default=None,
        description="Calculated income split when INCOME_RECEIVED triggers allocation.",
    )


class PolicyEngine:
    """Evaluates a NormalizedEvent against UserRuleConfig in strict deterministic order."""

    @staticmethod
    def evaluate(event: NormalizedEvent, rules: UserRuleConfig) -> PolicyDecision:
        """Apply hard financial guardrails in strict priority order."""
        # 1. Anomaly detection -> SUSPICIOUS_HOLD
        is_suspicious, anomaly_reason = detect_anomaly(event, rules)
        if is_suspicious:
            return PolicyDecision(
                status="SUSPICIOUS_HOLD",
                approval_mode=None,
                reason=anomaly_reason,
            )

        # 2. Hard single-transaction limit (applies to outgoing operations, not incoming deposits)
        if event.event_type != "INCOME_RECEIVED" and event.amount > rules.max_single_tx_usd:
            return PolicyDecision(
                status="BLOCKED_RULE",
                approval_mode=None,
                reason=(
                    f"Operación bloqueada: el monto de {event.amount} {event.from_currency} "
                    f"supera tu límite máximo por transacción de {rules.max_single_tx_usd} USD."
                ),
            )

        # 3. Allowed chains allowlist
        allowed_chains = {chain.strip().lower() for chain in rules.allowed_chains}
        from_chain = event.from_chain.strip().lower()
        to_chain = event.to_chain.strip().lower()
        if from_chain not in allowed_chains or to_chain not in allowed_chains:
            return PolicyDecision(
                status="BLOCKED_RULE",
                approval_mode=None,
                reason=(
                    f"Operación bloqueada: la ruta de redes '{from_chain}' -> '{to_chain}' "
                    f"incluye una red fuera de tus chains permitidas ({sorted(allowed_chains)})."
                ),
            )

        # 4. Incoming funds allocation rule -> PENDING_APPROVAL with calculated breakdown
        if event.event_type == "INCOME_RECEIVED" and rules.income_allocation.enabled:
            alloc = rules.income_allocation
            liquidity_amt = (event.amount * alloc.liquidity_pct / _HUNDRED).quantize(
                _CENT, rounding=ROUND_HALF_UP
            )
            savings_amt = (event.amount * alloc.savings_pct / _HUNDRED).quantize(
                _CENT, rounding=ROUND_HALF_UP
            )
            investment_amt = (event.amount * alloc.investment_pct / _HUNDRED).quantize(
                _CENT, rounding=ROUND_HALF_UP
            )
            breakdown = {
                "currency": event.from_currency,
                "total": str(event.amount),
                "liquidity_pct": str(alloc.liquidity_pct),
                "liquidity_amount": str(liquidity_amt),
                "savings_pct": str(alloc.savings_pct),
                "savings_amount": str(savings_amt),
                "investment_pct": str(alloc.investment_pct),
                "investment_amount": str(investment_amt),
            }
            return PolicyDecision(
                status="PENDING_APPROVAL",
                approval_mode=None,
                reason=(
                    f"Ingreso de {event.amount} {event.from_currency} detectado. "
                    f"Distribución propuesta ({alloc.liquidity_pct}% liquidez: {liquidity_amt}, "
                    f"{alloc.savings_pct}% ahorro: {savings_amt}, "
                    f"{alloc.investment_pct}% inversión Morpho: {investment_amt} {event.from_currency}). "
                    "Requiere aprobación humana para ejecutar."
                ),
                allocation_breakdown=breakdown,
            )

        # 5. Recurring payment within auto-approve cap & trusted merchant allowlist -> AUTO_APPROVED
        allowed_merchants = {m.strip().lower() for m in rules.allowed_merchants}
        if (
            event.is_recurring
            and event.amount <= rules.auto_approve_recurring_under_usd
            and event.merchant_or_target.strip().lower() in allowed_merchants
        ):
            return PolicyDecision(
                status="AUTO_APPROVED",
                approval_mode="AUTO_RULE",
                reason=(
                    f"Auto-aprobado por regla determinística: pago recurrente a comercio confiable "
                    f"'{event.merchant_or_target}' ({event.amount} {event.from_currency} <= "
                    f"tope automático de {rules.auto_approve_recurring_under_usd} USD)."
                ),
            )

        # 6. Explicit human-approval flags for SWAP, INVESTMENT, BRIDGE
        if event.event_type == "SWAP" and rules.require_approval_for_swaps:
            return PolicyDecision(
                status="PENDING_APPROVAL",
                approval_mode=None,
                reason=(
                    "Tu política exige aprobación humana para operaciones de SWAP "
                    f"({event.from_currency} -> {event.to_currency})."
                ),
            )
        if event.event_type == "INVESTMENT" and rules.require_approval_for_investments:
            return PolicyDecision(
                status="PENDING_APPROVAL",
                approval_mode=None,
                reason=(
                    "Tu política exige aprobación humana para operaciones de inversión "
                    f"(DeFi / vaults) hacia {event.merchant_or_target}."
                ),
            )
        if event.event_type == "BRIDGE" and rules.require_approval_for_bridges:
            return PolicyDecision(
                status="PENDING_APPROVAL",
                approval_mode=None,
                reason=(
                    "Tu política exige aprobación humana para operaciones cross-chain BRIDGE "
                    f"({from_chain} -> {to_chain})."
                ),
            )

        # 7. Default for non-recurring operations within limits -> PENDING_APPROVAL
        return PolicyDecision(
            status="PENDING_APPROVAL",
            approval_mode=None,
            reason=(
                f"Operación dentro de límites ({event.amount} {event.from_currency} <= "
                f"{rules.max_single_tx_usd} USD), pero no es recurrente pre-autorizada; "
                "requiere confirmación humana."
            ),
        )
