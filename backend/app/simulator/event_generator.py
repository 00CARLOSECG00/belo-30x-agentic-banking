"""Pre-configured demo scenarios for Belo 30x Agentic Banking."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.schemas.events import RawEventInput

SCENARIOS: dict[str, dict[str, Any]] = {
    "income_800_usdt": {
        "description": "Ingreso de 800 USDT recibido en Belo (propone distribución 50/30/20).",
        "source": "BELO_INCOMING",
        "raw_payload": {
            "event_type": "INCOME_RECEIVED",
            "amount": "800.00",
            "from_currency": "USDT",
            "to_currency": "USDT",
            "from_chain": "arbitrum",
            "to_chain": "arbitrum",
            "merchant_or_target": "Pago Freelance Cliente",
            "category": "INCOME",
            "is_recurring": False,
            "confidence_score": "1.0",
            "note": "Me llegaron 800 USDT de un cliente en Belo. Aplicar regla 50/30/20.",
        },
    },
    "subscription_aws_35": {
        "description": "Cobro recurrente de 35 USDT a AWS (se auto-aprueba por regla).",
        "source": "USER_PROMPT",
        "raw_payload": {
            "event_type": "PAYMENT",
            "amount": "35.00",
            "from_currency": "USDT",
            "to_currency": "USDT",
            "from_chain": "arbitrum",
            "to_chain": "arbitrum",
            "merchant_or_target": "AWS",
            "category": "SUBSCRIPTION",
            "is_recurring": True,
            "confidence_score": "0.99",
            "note": "Cobro mensual recurrente de 35 USDT de AWS en Arbitrum.",
        },
    },
    "over_limit_300": {
        "description": "Compra de 300 USDT en comercio externo (bloqueada por superar tope de 150 USD).",
        "source": "USER_PROMPT",
        "raw_payload": {
            "event_type": "PAYMENT",
            "amount": "300.00",
            "from_currency": "USDT",
            "to_currency": "USDT",
            "from_chain": "arbitrum",
            "to_chain": "arbitrum",
            "merchant_or_target": "ElectroStore Externo",
            "category": "SERVICES",
            "is_recurring": False,
            "confidence_score": "0.97",
            "note": "Compra puntual de 300 USDT en ElectroStore Externo en Arbitrum.",
        },
    },
    "arbitrage_spike_argt": {
        "description": (
            "Alerta del MCP por spread favorable en ARGt Arbitrum -> Base "
            "(propone ruta óptima Curve + LayerZero y pide aprobación humana)."
        ),
        "source": "MCP_ALERT",
        "raw_payload": {
            "event_type": "BRIDGE",
            "amount": "120.00",
            "from_currency": "USDT",
            "to_currency": "ARGt",
            "from_chain": "arbitrum",
            "to_chain": "base",
            "merchant_or_target": "Curve + LayerZero",
            "category": "DEFI_YIELD",
            "is_recurring": False,
            "confidence_score": "0.98",
            "spread_bps": 145,
            "note": (
                "Alerta MCP: spread favorable detectado para convertir 120 USDT a ARGt "
                "en Curve Arbitrum y puentear vía LayerZero V2 OFT hacia Base."
            ),
        },
    },
}


def list_scenarios() -> dict[str, str]:
    """Return available scenario names and their descriptions."""
    return {name: cfg["description"] for name, cfg in SCENARIOS.items()}


def build_scenario_event(scenario_name: str, user_id: str) -> RawEventInput:
    """Create a RawEventInput for the requested demo scenario."""
    scenario = SCENARIOS.get(scenario_name)
    if scenario is None:
        available = ", ".join(sorted(SCENARIOS.keys()))
        raise KeyError(
            f"Escenario '{scenario_name}' no encontrado. Escenarios disponibles: {available}."
        )
    return RawEventInput(
        user_id=user_id,
        source=scenario["source"],
        raw_payload=dict(scenario["raw_payload"]),
        timestamp=datetime.now(timezone.utc),
    )
