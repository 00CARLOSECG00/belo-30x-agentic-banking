"""Deterministic + heuristic anomaly detection for financial events."""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from app.schemas.events import NormalizedEvent
from app.schemas.rules import UserRuleConfig

_BASELINE_TX_USD = Decimal("150.00")
_KNOWN_EVM_CHAINS: frozenset[str] = frozenset(
    {"arbitrum", "base", "polygon", "ethereum", "avalanche", "belo_custodial"}
)
_TRUSTED_DEFI_KEYWORDS: tuple[str, ...] = (
    "curve",
    "morpho",
    "layerzero",
    "belo",
    "twin",
)
_HIGH_RISK_KEYWORDS: tuple[str, ...] = (
    "mixer",
    "tornado",
    "phishing",
    "scam",
    "unverified_drainer",
    "desconocido_sospechoso",
    "sospechoso",
    "fraude",
    "ransom",
)

_TRANSFER_EVENT_TYPES: frozenset[str] = frozenset({"BELOTAG_TRANSFER", "PIX_PAYMENT"})


def _normalize_recipient(value: Optional[str]) -> str:
    return (value or "").strip().lstrip("$@").lower()


def detect_anomaly(
    event: NormalizedEvent,
    rules: UserRuleConfig,
    amount_usd: Optional[Decimal] = None,
) -> tuple[bool, str]:
    """Evaluate whether a NormalizedEvent exhibits suspicious/anomalous behavior.

    ``amount_usd`` es el monto ya convertido a USD. Si es None (sin precio), se omiten
    las reglas por monto y solo aplican las de destino/red/confianza.

    Returns:
        (is_suspicious, reason): ``reason`` is empty when not suspicious.
    """
    # Incoming funds are not outgoing spend anomalies.
    if event.event_type == "INCOME_RECEIVED":
        return False, ""

    merchant_lower = event.merchant_or_target.strip().lower()
    allowed_merchants_lower = {m.strip().lower() for m in rules.allowed_merchants if m.strip()}
    allowed_recipients_norm = {
        _normalize_recipient(m) for m in rules.allowed_merchants if _normalize_recipient(m)
    }
    allowed_chains_lower = {c.strip().lower() for c in rules.allowed_chains}

    # 1. Explicit high-risk / malicious target indicators
    if any(kw in merchant_lower for kw in _HIGH_RISK_KEYWORDS):
        return (
            True,
            f"Retención preventiva: el destino '{event.merchant_or_target}' presenta "
            "indicadores de alto riesgo o comercio potencialmente fraudulento.",
        )

    # 1b. Outgoing transfer to a recipient NOT in trusted_recipients / whitelist -> SUSPICIOUS_HOLD
    is_transfer = event.event_type in _TRANSFER_EVENT_TYPES or (
        event.event_type == "PAYMENT" and event.category == "TRANSFER"
    )
    if is_transfer:
        recipient_candidates = {
            norm
            for norm in (
                _normalize_recipient(event.merchant_or_target),
                _normalize_recipient(event.belotag),
                _normalize_recipient(event.pix_key),
            )
            if norm
        }
        is_whitelisted_recipient = bool(recipient_candidates & allowed_recipients_norm)
        if not is_whitelisted_recipient:
            return (
                True,
                f"Retención preventiva: transferencia hacia '{event.merchant_or_target}' "
                "fuera de tu lista de destinatarios confiables (whitelist). "
                "Requiere validación de comprobante por OCR antes de habilitar la aprobación.",
            )

    # 2. Extreme amount exceeding anomaly threshold (multiplier * 150 USD baseline)
    anomaly_limit = rules.anomaly_threshold_multiplier * _BASELINE_TX_USD
    if amount_usd is not None and amount_usd > anomaly_limit:
        return (
            True,
            f"Retención por anomalía: el monto ({event.amount} {event.from_currency} ≈ {amount_usd} USD) supera "
            f"el umbral de seguridad de {anomaly_limit:.2f} USD "
            f"({rules.anomaly_threshold_multiplier}x el monto base de 150 USD).",
        )

    # 3. Completely unrecognized network or disallowed chain combined with high amount
    from_chain = event.from_chain.strip().lower()
    to_chain = event.to_chain.strip().lower()
    if from_chain not in _KNOWN_EVM_CHAINS or to_chain not in _KNOWN_EVM_CHAINS:
        return (
            True,
            f"Retención por anomalía: la red solicitada ({from_chain} -> {to_chain}) "
            "no es reconocida y no está permitida en tu configuración.",
        )

    if (
        from_chain not in allowed_chains_lower or to_chain not in allowed_chains_lower
    ) and amount_usd is not None and amount_usd > rules.max_single_tx_usd:
        return (
            True,
            f"Retención por anomalía: operación elevada ({event.amount} {event.from_currency}) "
            f"en una red no permitida ({from_chain} -> {to_chain}).",
        )

    # 4. Unknown merchant with elevated amount (> 2x max_single_tx_usd)
    is_known_merchant = merchant_lower in allowed_merchants_lower or any(
        kw in merchant_lower for kw in _TRUSTED_DEFI_KEYWORDS
    )
    elevated_unknown_threshold = rules.max_single_tx_usd * Decimal("2")
    if (
        not is_known_merchant
        and amount_usd is not None
        and amount_usd > elevated_unknown_threshold
    ):
        return (
            True,
            f"Retención por anomalía: comercio desconocido '{event.merchant_or_target}' "
            f"con monto elevado ({event.amount} {event.from_currency}, superior a "
            f"{elevated_unknown_threshold:.2f} USD).",
        )

    # 5. Very low extraction confidence on outgoing movement
    if event.confidence_score < Decimal("0.40"):
        return (
            True,
            "Retención por baja confianza en la interpretación del evento "
            f"(score={event.confidence_score}). Requiere verificación manual.",
        )

    return False, ""
