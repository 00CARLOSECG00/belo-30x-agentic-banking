"""Self-contained in-app alerts and mobile Magic Link generator (no external bots)."""

from __future__ import annotations

from typing import Any, Literal

from app.core.config import settings
from app.schemas.proposals import ProposalResponse, ProposalStatus
from app.schemas.rules import UserRuleConfig

NotificationPriority = Literal["LOW", "MEDIUM", "HIGH"]


def build_magic_link(proposal_id: str) -> str:
    """Generate the mobile approval Magic Link URL for a proposal."""
    base_url = (settings.FRONTEND_BASE_URL or settings.FRONTEND_URL).rstrip("/")
    return f"{base_url}/approve/{proposal_id}"


def _priority_for_status(status: ProposalStatus) -> NotificationPriority:
    if status in {"SUSPICIOUS_HOLD", "BLOCKED_RULE", "FAILED"}:
        return "HIGH"
    if status == "PENDING_APPROVAL":
        return "MEDIUM"
    return "LOW"


def _title_for_status(status: ProposalStatus) -> str:
    titles: dict[str, str] = {
        "PENDING_APPROVAL": "Aprobación requerida en Belo 30x",
        "AUTO_APPROVED": "Operación auto-aprobada por tus reglas",
        "EXECUTED": "Operación ejecutada correctamente",
        "BLOCKED_RULE": "Operación bloqueada por política de seguridad",
        "SUSPICIOUS_HOLD": "Alerta de seguridad: operación retenida",
        "REJECTED": "Operación rechazada",
        "FAILED": "Error al ejecutar operación",
    }
    return titles.get(status, "Actualización de propuesta")


def dispatch_notification(
    proposal: ProposalResponse,
    rules: UserRuleConfig,
) -> dict[str, Any]:
    """Build a self-contained in-app notification payload with mobile Magic Link."""
    magic_link = build_magic_link(proposal.id)
    priority = _priority_for_status(proposal.status)

    should_alert = True
    if proposal.status == "BLOCKED_RULE" and not rules.notify_on_blocked:
        should_alert = False
    elif proposal.status == "PENDING_APPROVAL" and not rules.notify_on_pending_approval:
        should_alert = False

    return {
        "in_app_alert": should_alert,
        "proposal_id": proposal.id,
        "status": proposal.status,
        "channel": rules.notification_channel,
        "priority": priority,
        "magic_link": magic_link,
        "title": _title_for_status(proposal.status),
        "message": proposal.human_explanation,
        "requires_action": proposal.status in {"PENDING_APPROVAL", "SUSPICIOUS_HOLD"},
    }
