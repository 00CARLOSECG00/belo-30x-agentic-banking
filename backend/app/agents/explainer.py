"""Human-friendly explanation agent using Groq LLM with deterministic Spanish fallback."""

from __future__ import annotations

import json
import logging
from typing import Optional

import httpx

from app.agents.event_normalizer import GROQ_CHAT_URL, strip_think_blocks
from app.core.config import settings
from app.mcp_belo.schemas.models import RouteOption
from app.schemas.events import NormalizedEvent
from app.schemas.proposals import ProposalStatus

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """Eres el asistente financiero de Belo 30x Agentic Banking.
Tu tarea es redactar una explicación clara, directa y empática en español (MÁXIMO 3 oraciones) para el usuario.
Devuelve ÚNICAMENTE un JSON con la clave "explanation".
Debes incluir:
1) Qué operación se propone o realizó.
2) Qué ruta se eligió y su costo estimado (si aplica).
3) Por qué fue auto-aprobada, requiere aprobación humana o fue bloqueada/retenida.
IMPORTANTE: Si la operación involucra vaults de Morpho o pools de Curve, aclara brevemente que el rendimiento o liquidez proviene del protocolo tercero y no de Twin."""


def _mentions_third_party_defi(
    event: NormalizedEvent,
    recommended_route: Optional[RouteOption],
) -> bool:
    target = event.merchant_or_target.lower()
    if "morpho" in target or "curve" in target or event.event_type == "INVESTMENT":
        return True
    if recommended_route is not None:
        desc = recommended_route.description.lower()
        if "morpho" in desc or "curve" in desc:
            return True
        for step in recommended_route.steps:
            proto = step.protocol.lower()
            if "morpho" in proto or "curve" in proto or step.step_type in {
                "SWAP_CURVE",
                "VAULT_DEPOSIT",
            }:
                return True
    return False


def _fallback_explanation(
    event: NormalizedEvent,
    recommended_route: Optional[RouteOption],
    status: ProposalStatus,
    policy_reason: str,
) -> str:
    """Concise, empathetic Spanish explanation (<= 3 sentences) when Groq is unavailable."""
    route_part = ""
    if recommended_route is not None:
        route_part = (
            f" Se seleccionó la ruta '{recommended_route.description}' "
            f"(costo estimado: {recommended_route.total_cost_pct}%)."
        )

    if status == "AUTO_APPROVED":
        sentence1 = (
            f"Auto-aprobamos tu operación de {event.amount} {event.from_currency} "
            f"hacia {event.merchant_or_target}.{route_part}"
        )
        sentence2 = f"Cumple con tus reglas de autonomía: {policy_reason}"
    elif status == "PENDING_APPROVAL":
        sentence1 = (
            f"Preparamos una propuesta para {event.amount} {event.from_currency} "
            f"({event.merchant_or_target}).{route_part}"
        )
        sentence2 = f"Necesitamos tu confirmación antes de ejecutar: {policy_reason}"
    elif status == "BLOCKED_RULE":
        sentence1 = (
            f"Bloqueamos la operación de {event.amount} {event.from_currency} "
            f"hacia {event.merchant_or_target} para proteger tus fondos."
        )
        sentence2 = f"Motivo de seguridad: {policy_reason}"
    elif status == "SUSPICIOUS_HOLD":
        sentence1 = (
            f"Retuvimos preventivamente la operación de {event.amount} {event.from_currency} "
            f"hacia {event.merchant_or_target} por actividad inusual."
        )
        sentence2 = f"Detalle de alerta: {policy_reason}"
    else:
        sentence1 = (
            f"Procesamos el evento de {event.amount} {event.from_currency} "
            f"para {event.merchant_or_target}.{route_part}"
        )
        sentence2 = policy_reason

    third_party_note = ""
    if _mentions_third_party_defi(event, recommended_route):
        third_party_note = (
            " Ten en cuenta que el rendimiento o liquidez proviene de protocolos "
            "terceros (Morpho/Curve) y no de Twin."
        )

    return f"{sentence1} {sentence2}{third_party_note}".strip()


async def generate_explanation(
    event: NormalizedEvent,
    recommended_route: Optional[RouteOption],
    status: ProposalStatus,
    policy_reason: str,
) -> str:
    """Generate a concise Spanish explanation (<= 3 sentences) via Groq with fallback."""
    api_key = (settings.GROQ_API_KEY or "").strip()
    if not api_key:
        return _fallback_explanation(event, recommended_route, status, policy_reason)

    involves_defi = _mentions_third_party_defi(event, recommended_route)
    route_summary = (
        {
            "route_id": recommended_route.route_id,
            "description": recommended_route.description,
            "total_cost_pct": str(recommended_route.total_cost_pct),
            "estimated_output": str(recommended_route.estimated_output),
            "protocols": [step.protocol for step in recommended_route.steps],
        }
        if recommended_route is not None
        else None
    )

    user_prompt = json.dumps(
        {
            "event": event.model_dump(mode="json"),
            "recommended_route": route_summary,
            "policy_status": status,
            "policy_reason": policy_reason,
            "must_include_third_party_disclaimer": involves_defi,
        },
        ensure_ascii=False,
    )

    payload = {
        "model": settings.GROQ_MODEL,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            response = await client.post(
                GROQ_CHAT_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            body = response.json()
            raw_content = body["choices"][0]["message"]["content"]
            parsed = json.loads(strip_think_blocks(raw_content))
            explanation = str(parsed.get("explanation", "")).strip()
            if not explanation:
                raise ValueError("Explicación vacía devuelta por Groq.")
            if involves_defi and "twin" not in explanation.lower():
                explanation = (
                    f"{explanation} (Nota: el rendimiento proviene del protocolo tercero "
                    "y no de Twin)."
                )
            return explanation
    except Exception as exc:
        logger.warning(
            "Groq explainer falló (%s); usando explicación determinística de respaldo.", exc
        )
        return _fallback_explanation(event, recommended_route, status, policy_reason)
