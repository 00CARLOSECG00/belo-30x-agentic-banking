"""HTML email service for remote Magic Link approval (UC3) via EmailJS REST API.

Sends approval emails via EmailJS (https://api.emailjs.com/api/v1.0/email/send)
for BELO_INCOMING and MCP_ALERT proposals in PENDING_APPROVAL state.
When EmailJS credentials are not configured or an HTTP error occurs, logs the
Magic Links safely to console without raising errors.
"""

from __future__ import annotations

import html
import logging
from decimal import Decimal
from typing import Any, Optional

import httpx

from app.core.config import settings
from app.core.security import create_magic_link_token
from app.schemas.proposals import ProposalResponse

logger = logging.getLogger(__name__)

EMAIL_ELIGIBLE_SOURCES: frozenset[str] = frozenset({"BELO_INCOMING", "MCP_ALERT"})

_EVENT_TYPE_LABELS: dict[str, str] = {
    "PAYMENT": "Pago",
    "SAVING": "Ahorro automático",
    "INVESTMENT": "Inversión DeFi",
    "SWAP": "Conversión de activos",
    "BRIDGE": "Puente / Arbitraje cross-chain",
    "INCOME_RECEIVED": "Ingreso recibido (distribución 50/30/20)",
}

_SOURCE_LABELS: dict[str, str] = {
    "BELO_INCOMING": "Ingreso detectado por Belo MCP",
    "MCP_ALERT": "Alerta de oportunidad Belo MCP",
    "USER_PROMPT": "Solicitud directa del usuario",
}


def should_send_magic_link_email(proposal: ProposalResponse) -> bool:
    """Return True iff the proposal should trigger an email Magic Link."""
    return (
        proposal.status == "PENDING_APPROVAL"
        and proposal.normalized_event.source in EMAIL_ELIGIBLE_SOURCES
    )


def build_email_magic_links(proposal: ProposalResponse) -> dict[str, str]:
    """Generate signed short-lived JWT approve & reject URLs for a proposal."""
    base_url = (settings.FRONTEND_BASE_URL or settings.FRONTEND_URL).rstrip("/")
    approve_token = create_magic_link_token(
        proposal_id=proposal.id,
        user_id=proposal.user_id,
        action="approve",
    )
    reject_token = create_magic_link_token(
        proposal_id=proposal.id,
        user_id=proposal.user_id,
        action="reject",
    )
    return {
        "approve_token": approve_token,
        "reject_token": reject_token,
        "approve_url": f"{base_url}/magic-approve?token={approve_token}&decision=approve",
        "reject_url": f"{base_url}/magic-approve?token={reject_token}&decision=reject",
    }


def _compute_route_metrics(proposal: ProposalResponse) -> dict[str, str]:
    """Extract readable route description, fee, cost %, and savings vs alternatives."""
    route = proposal.selected_route
    if route is None:
        return {
            "route_summary": "Transferencia directa Belo",
            "fee_label": "$0.00 USD (0.00%)",
            "savings_label": "Sin comisión adicional",
        }

    fee_usd = Decimal(str(route.estimated_fee_usd))
    if fee_usd == Decimal("0") and route.steps:
        fee_usd = sum(
            (Decimal(str(step.estimated_fee_usd)) for step in route.steps),
            Decimal("0"),
        )
    cost_pct = Decimal(str(route.total_cost_pct))

    savings_label = "Ruta óptima seleccionada por Belo MCP"
    alt_fees: list[Decimal] = []
    for alt in proposal.alternative_routes:
        alt_fee = Decimal(str(alt.estimated_fee_usd))
        if alt_fee == Decimal("0") and alt.steps:
            alt_fee = sum(
                (Decimal(str(step.estimated_fee_usd)) for step in alt.steps),
                Decimal("0"),
            )
        alt_fees.append(alt_fee)

    if alt_fees:
        max_alt_fee = max(alt_fees)
        saved = max_alt_fee - fee_usd
        if saved > Decimal("0"):
            savings_label = f"Ahorro estimado de ${saved:.2f} USD frente a rutas alternativas"

    out_token = route.output_token or proposal.normalized_event.to_currency
    fee_label = (
        f"${fee_usd:.2f} USD ({cost_pct:.2f}%) · Neto estimado: "
        f"{route.estimated_output} {out_token}"
    )
    return {
        "route_summary": route.description,
        "fee_label": fee_label,
        "savings_label": savings_label,
    }


def _render_email_bodies(
    proposal: ProposalResponse,
    approve_url: str,
    reject_url: str,
    recipient_name: str = "",
    allocation_breakdown: Optional[dict[str, str]] = None,
) -> tuple[str, str, str]:
    """Return (subject, plain_text_body, html_body) for the Magic Link approval email."""
    ev = proposal.normalized_event
    event_label = _EVENT_TYPE_LABELS.get(ev.event_type, ev.event_type)
    source_label = _SOURCE_LABELS.get(ev.source, ev.source)
    metrics = _compute_route_metrics(proposal)

    amount_str = f"{ev.amount} {ev.from_currency}"
    pair_str = (
        f"{ev.from_currency} → {ev.to_currency}"
        if ev.from_currency.upper() != ev.to_currency.upper()
        else ev.from_currency
    )
    chain_str = (
        f"{ev.from_chain} → {ev.to_chain}"
        if ev.from_chain.lower() != ev.to_chain.lower()
        else ev.from_chain
    )

    subject = f"[Belo] Aprobación requerida: {event_label} de {amount_str}"
    greeting = f"Hola {recipient_name}," if recipient_name else "Hola,"

    allocation_text = ""
    allocation_html = ""
    if allocation_breakdown:
        parts = [f"{k}: {v}" for k, v in allocation_breakdown.items()]
        allocation_text = "\nDistribución sugerida: " + " | ".join(parts)
        rows = "".join(
            f'<span style="display:inline-block;background:#1d1d29;border:1px solid #2e2e42;'
            f'border-radius:8px;padding:4px 10px;margin:2px 4px 2px 0;font-size:12px;color:#d6d3ff;">'
            f"{html.escape(str(k))}: <strong>{html.escape(str(v))}</strong></span>"
            for k, v in allocation_breakdown.items()
        )
        allocation_html = (
            f'<tr><td style="padding:8px 0;color:#9ca3af;font-size:13px;">Distribución</td>'
            f'<td style="padding:8px 0;text-align:right;">{rows}</td></tr>'
        )

    plain_text = (
        f"{greeting}\n\n"
        f"{source_label}\n"
        f"Operación: {event_label} ({ev.merchant_or_target})\n"
        f"Monto: {amount_str} ({pair_str} en {chain_str})\n"
        f"Ruta recomendada: {metrics['route_summary']}\n"
        f"Comisión / Neto: {metrics['fee_label']}\n"
        f"Ahorro: {metrics['savings_label']}{allocation_text}\n\n"
        f"Explicación del agente:\n{proposal.human_explanation}\n\n"
        f"APROBAR OPERACIÓN (válido {settings.MAGIC_LINK_TTL_MINUTES} min):\n{approve_url}\n\n"
        f"RECHAZAR OPERACIÓN:\n{reject_url}\n"
    )

    esc = html.escape
    html_body = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(subject)}</title>
</head>
<body style="margin:0;padding:0;background-color:#0b0b0f;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#f3f4f6;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#0b0b0f;padding:28px 14px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:580px;background-color:#13131c;border:1px solid #262638;border-radius:18px;overflow:hidden;">
          <tr>
            <td style="padding:26px 28px 18px;border-bottom:1px solid #222234;">
              <div style="font-size:20px;font-weight:800;letter-spacing:-0.4px;color:#ffffff;">
                belo<span style="color:#8b5cf6;">●</span>
                <span style="font-size:12px;font-weight:600;color:#a78bfa;margin-left:8px;vertical-align:middle;">AGENTIC BANKING</span>
              </div>
              <div style="margin-top:12px;display:inline-block;background:#1f1936;border:1px solid #4c1d95;color:#c4b5fd;font-size:12px;font-weight:600;padding:4px 10px;border-radius:999px;">
                {esc(source_label)}
              </div>
              <h1 style="margin:14px 0 6px;font-size:22px;line-height:1.3;color:#ffffff;">
                Aprobación requerida para tu operación
              </h1>
              <p style="margin:0;font-size:14px;color:#9ca3af;">
                {esc(greeting)} tu agente financiero detectó una operación que requiere tu confirmación remota antes de ejecutarse.
              </p>
            </td>
          </tr>

          <tr>
            <td style="padding:22px 28px;">
              <div style="background:#191926;border:1px solid #2a2a3e;border-radius:14px;padding:18px 20px;margin-bottom:18px;">
                <div style="font-size:12px;text-transform:uppercase;letter-spacing:0.06em;color:#9ca3af;margin-bottom:6px;">
                  {esc(event_label)}
                </div>
                <div style="font-size:28px;font-weight:800;color:#ffffff;margin-bottom:4px;">
                  {esc(amount_str)}
                </div>
                <div style="font-size:13px;color:#c4b5fd;">
                  {esc(ev.merchant_or_target)} · {esc(pair_str)} · {esc(chain_str)}
                </div>
              </div>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-bottom:18px;">
                <tr>
                  <td style="padding:8px 0;color:#9ca3af;font-size:13px;border-bottom:1px solid #222234;">Ruta óptima recomendada</td>
                  <td style="padding:8px 0;text-align:right;color:#f3f4f6;font-size:13px;font-weight:600;border-bottom:1px solid #222234;">{esc(metrics['route_summary'])}</td>
                </tr>
                <tr>
                  <td style="padding:8px 0;color:#9ca3af;font-size:13px;border-bottom:1px solid #222234;">Comisión y neto</td>
                  <td style="padding:8px 0;text-align:right;color:#f3f4f6;font-size:13px;font-weight:600;border-bottom:1px solid #222234;">{esc(metrics['fee_label'])}</td>
                </tr>
                <tr>
                  <td style="padding:8px 0;color:#9ca3af;font-size:13px;border-bottom:1px solid #222234;">Eficiencia / Ahorro</td>
                  <td style="padding:8px 0;text-align:right;color:#34d399;font-size:13px;font-weight:600;border-bottom:1px solid #222234;">{esc(metrics['savings_label'])}</td>
                </tr>
                {allocation_html}
              </table>

              <div style="background:#141824;border-left:3px solid #8b5cf6;border-radius:8px;padding:14px 16px;margin-bottom:24px;">
                <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.06em;color:#a78bfa;font-weight:700;margin-bottom:6px;">
                  Explicación del agente
                </div>
                <p style="margin:0;font-size:14px;line-height:1.55;color:#e5e7eb;">
                  {esc(proposal.human_explanation)}
                </p>
              </div>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  <td align="center" style="padding-bottom:12px;">
                    <a href="{esc(approve_url)}"
                       style="display:block;width:100%;box-sizing:border-box;text-align:center;background:#7c3aed;color:#ffffff;text-decoration:none;font-weight:700;font-size:15px;padding:14px 20px;border-radius:12px;">
                      ✓ Aprobar operación
                    </a>
                  </td>
                </tr>
                <tr>
                  <td align="center">
                    <a href="{esc(reject_url)}"
                       style="display:block;width:100%;box-sizing:border-box;text-align:center;background:#1f1926;border:1px solid #ef4444;color:#fca5a5;text-decoration:none;font-weight:700;font-size:14px;padding:12px 20px;border-radius:12px;">
                      ✕ Rechazar operación
                    </a>
                  </td>
                </tr>
              </table>

              <p style="margin:20px 0 0;font-size:12px;line-height:1.5;color:#6b7280;text-align:center;">
                Este enlace mágico está firmado criptográficamente, es de un solo uso y expira en
                <strong>{settings.MAGIC_LINK_TTL_MINUTES} minutos</strong>.<br />
                ID de propuesta: <code>{esc(proposal.id)}</code>
              </p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""
    return subject, plain_text, html_body


def send_magic_link_email(
    proposal: ProposalResponse,
    recipient_email: str,
    recipient_name: str = "",
    allocation_breakdown: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Send a Magic Link approval email via EmailJS REST API, or log links to console."""
    links = build_email_magic_links(proposal)
    approve_url = links["approve_url"]
    reject_url = links["reject_url"]
    subject, _plain_text, html_body = _render_email_bodies(
        proposal=proposal,
        approve_url=approve_url,
        reject_url=reject_url,
        recipient_name=recipient_name,
        allocation_breakdown=allocation_breakdown,
    )

    service_id = (settings.EMAILJS_SERVICE_ID or "").strip()
    template_id = (settings.EMAILJS_TEMPLATE_ID or "").strip()
    public_key = (settings.EMAILJS_PUBLIC_KEY or "").strip()
    private_key = (settings.EMAILJS_PRIVATE_KEY or "").strip()
    target_email = (recipient_email or "").strip()

    if not target_email:
        logger.warning(
            "[MAGIC LINK EMAIL] El usuario %s no tiene email registrado. "
            "APROBAR: %s | RECHAZAR: %s",
            proposal.user_id,
            approve_url,
            reject_url,
        )
        return {
            "sent": False,
            "mode": "console_fallback",
            "recipient": "",
            "approve_url": approve_url,
            "reject_url": reject_url,
            "reason": "El usuario no tiene un correo electrónico registrado.",
        }

    if not service_id or not template_id or not public_key or not private_key:
        logger.info(
            "\n"
            "================ [MAGIC LINK EMAIL - MODO CONSOLA (EmailJS no configurado)] ================\n"
            "Para:      %s\n"
            "Asunto:    %s\n"
            "Propuesta: %s (source=%s)\n"
            "APROBAR:   %s\n"
            "RECHAZAR:  %s\n"
            "============================================================================================",
            target_email,
            subject,
            proposal.id,
            proposal.normalized_event.source,
            approve_url,
            reject_url,
        )
        return {
            "sent": False,
            "mode": "console_fallback",
            "recipient": target_email,
            "approve_url": approve_url,
            "reject_url": reject_url,
            "reason": "Credenciales de EmailJS no configuradas; Magic Links registrados en consola.",
        }

    payload = {
        "service_id": service_id,
        "template_id": template_id,
        "user_id": public_key,
        "accessToken": private_key,
        "template_params": {
            "to_email": target_email,
            "subject": subject,
            "html_body": html_body,
        },
    }

    try:
        response = httpx.post(
            "https://api.emailjs.com/api/v1.0/email/send",
            headers={"Content-Type": "application/json"},
            json=payload,
            timeout=15.0,
        )
        if response.status_code == 200:
            logger.info(
                "[MAGIC LINK EMAIL] Correo enviado correctamente vía EmailJS a %s "
                "para propuesta %s (source=%s).",
                target_email,
                proposal.id,
                proposal.normalized_event.source,
            )
            return {
                "sent": True,
                "mode": "emailjs",
                "recipient": target_email,
                "approve_url": approve_url,
                "reject_url": reject_url,
                "reason": f"Correo enviado exitosamente vía EmailJS a {target_email}.",
            }

        err_body = (response.text or "")[:300]
        logger.error(
            "[MAGIC LINK EMAIL] Error HTTP de EmailJS (%s) enviando a %s: %s. "
            "Magic Links de respaldo -> APROBAR: %s | RECHAZAR: %s",
            response.status_code,
            target_email,
            err_body,
            approve_url,
            reject_url,
        )
        return {
            "sent": False,
            "mode": "emailjs_error_fallback",
            "recipient": target_email,
            "approve_url": approve_url,
            "reject_url": reject_url,
            "reason": f"Error de EmailJS ({response.status_code}: {err_body}); Magic Links registrados en consola.",
        }
    except Exception as exc:
        logger.exception(
            "[MAGIC LINK EMAIL] Error conectando con EmailJS para %s (%s). "
            "Magic Links de respaldo -> APROBAR: %s | RECHAZAR: %s",
            target_email,
            exc,
            approve_url,
            reject_url,
        )
        return {
            "sent": False,
            "mode": "emailjs_error_fallback",
            "recipient": target_email,
            "approve_url": approve_url,
            "reject_url": reject_url,
            "reason": f"No se pudo enviar vía EmailJS ({exc}); Magic Links registrados en consola.",
        }
