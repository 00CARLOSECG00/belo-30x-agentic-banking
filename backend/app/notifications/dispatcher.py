"""In-app alert payload for a proposal; external delivery lives in ``channels``."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from app.notifications.magic_link import (
    ACTIONABLE_STATUSES,
    MagicLink,
    build_magic_link,
    build_review_url,
)
from app.schemas.proposals import ProposalResponse, ProposalStatus
from app.schemas.rules import UserRuleConfig

NotificationPriority = Literal["LOW", "MEDIUM", "HIGH"]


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


def magic_link_for(proposal: ProposalResponse) -> Optional[MagicLink]:
    """A signed link exists only while the proposal still waits for a decision."""
    if proposal.status not in ACTIONABLE_STATUSES:
        return None
    return build_magic_link(proposal.id, proposal.user_id)


def dispatch_notification(
    proposal: ProposalResponse,
    rules: UserRuleConfig,
    link: Optional[MagicLink] = None,
) -> dict[str, Any]:
    """Build the in-app notification. Return it only to the owner: it may carry a signed link."""
    link = link or magic_link_for(proposal)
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
        "magic_link": link.url if link else build_review_url(proposal.id),
        "link_expires_at": (
            datetime.fromtimestamp(link.expires_at, timezone.utc).isoformat() if link else None
        ),
        "title": _title_for_status(proposal.status),
        "message": proposal.human_explanation,
        "requires_action": proposal.status in ACTIONABLE_STATUSES,
    }
