"""UC12: build and read simulated Belo Support tickets.

Tickets are persisted as an ``ESCALATED_TO_SUPPORT`` entry in ``audit_logs`` instead of a
dedicated table, so the whole flow works unchanged against Supabase and the in-memory
fallback, and the ticket shows up automatically in the audit trail and the audit PDF.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Optional

from app.audit.logger import AuditActor, log_step
from app.db.repositories import get_proposal_audit_logs
from app.schemas.proposals import ProposalResponse
from app.schemas.support import SupportRiskLevel, SupportTicket

ESCALATION_STAGE = "ESCALATED_TO_SUPPORT"
_TICKET_METADATA_KEY = "support_ticket"

# Statuses where "el riesgo persiste" and escalation to a human reviewer makes sense.
ESCALATABLE_STATUSES: frozenset[str] = frozenset(
    {"SUSPICIOUS_HOLD", "BLOCKED_RULE", "FAILED"}
)

_RISK_BY_STATUS: dict[str, SupportRiskLevel] = {
    "SUSPICIOUS_HOLD": "HIGH",
    "BLOCKED_RULE": "MEDIUM",
    "FAILED": "MEDIUM",
}

_STATUS_LABELS: dict[str, str] = {
    "SUSPICIOUS_HOLD": "retenida por seguridad",
    "BLOCKED_RULE": "bloqueada por una regla",
    "FAILED": "fallida durante la ejecución",
}


def build_ticket_id(proposal_id: str) -> str:
    """Derive a stable, human-readable ticket ID from the proposal ID.

    Deterministic on purpose: re-escalating the same proposal yields the same ID,
    which keeps the endpoint idempotent without an extra table.
    """
    digest = hashlib.sha256(proposal_id.encode("utf-8")).hexdigest()
    return f"BELO-SUP-{digest[:6].upper()}"


def build_case_summary(proposal: ProposalResponse, user_comment: Optional[str] = None) -> str:
    """Compose the Spanish case summary handed to the simulated reviewer."""
    event = proposal.normalized_event
    status_label = _STATUS_LABELS.get(proposal.status, proposal.status)
    route_label = (
        proposal.selected_route.description
        if proposal.selected_route is not None
        else "sin ruta asignada"
    )
    summary = (
        f"Operación {event.event_type} por {event.amount} {event.from_currency} "
        f"hacia '{event.merchant_or_target}' ({event.from_chain} -> {event.to_chain}), "
        f"{status_label} por el motor de políticas. "
        f"Motivo registrado: {proposal.rule_evaluation_reason} "
        f"Ruta evaluada: {route_label}."
    )
    if user_comment:
        summary += f" Comentario del usuario: {user_comment}"
    return summary


def build_ticket(
    proposal: ProposalResponse,
    user_comment: Optional[str] = None,
) -> SupportTicket:
    """Create the simulated support ticket for a proposal whose risk persists."""
    return SupportTicket(
        ticket_id=build_ticket_id(proposal.id),
        proposal_id=proposal.id,
        user_id=proposal.user_id,
        status="IN_REVIEW",
        risk_level=_RISK_BY_STATUS.get(proposal.status, "MEDIUM"),
        proposal_status=proposal.status,
        case_summary=build_case_summary(proposal, user_comment),
        trigger_reason=proposal.rule_evaluation_reason,
        user_comment=user_comment,
        sla_hours=24,
        created_at=datetime.now(timezone.utc),
    )


def ticket_to_metadata(ticket: SupportTicket) -> dict:
    """Wrap a ticket into the audit-log metadata envelope."""
    return {_TICKET_METADATA_KEY: ticket.model_dump(mode="json")}


def get_support_ticket(proposal_id: str) -> Optional[SupportTicket]:
    """Return the existing support ticket for a proposal, or ``None`` if never escalated."""
    for entry in reversed(get_proposal_audit_logs(proposal_id)):
        if entry.stage != ESCALATION_STAGE:
            continue
        payload = (entry.metadata or {}).get(_TICKET_METADATA_KEY)
        if isinstance(payload, dict):
            return SupportTicket.model_validate(payload)
    return None


def escalate_proposal(
    proposal: ProposalResponse,
    *,
    user_comment: Optional[str] = None,
    actor: AuditActor = "COMPLIANCE",
) -> tuple[SupportTicket, bool]:
    """Create and persist a Belo Support ticket if one does not already exist.

    Returns ``(ticket, already_escalated)``.
    """
    existing = get_support_ticket(proposal.id)
    if existing is not None:
        return existing, True

    ticket = build_ticket(proposal, user_comment=user_comment)
    log_step(
        proposal_id=proposal.id,
        user_id=proposal.user_id,
        stage=ESCALATION_STAGE,
        actor=actor,
        summary=(
            f"Ticket {ticket.ticket_id} abierto en Soporte Belo (riesgo {ticket.risk_level}, "
            f"estado {ticket.status}). {ticket.case_summary}"
        ),
        metadata=ticket_to_metadata(ticket),
    )
    return ticket, False
