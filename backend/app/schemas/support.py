"""Schemas for UC12: simulated escalation of high-risk operations to Belo Support."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

SupportTicketStatus = Literal["IN_REVIEW", "RESOLVED", "DISMISSED"]
SupportRiskLevel = Literal["HIGH", "MEDIUM"]


class SupportTicket(BaseModel):
    """Simulated Belo Support / Compliance review ticket.

    No external system is contacted: the ticket lives in ``audit_logs`` and is the
    demo stand-in for the "Soporte / Compliance Belo" actor of the use case diagram.
    """

    ticket_id: str = Field(..., description="Human-readable ID, e.g. BELO-SUP-3F9A1C.")
    proposal_id: str
    user_id: str
    status: SupportTicketStatus = "IN_REVIEW"
    risk_level: SupportRiskLevel
    proposal_status: str = Field(
        ...,
        description="Proposal status at the moment of escalation (e.g. SUSPICIOUS_HOLD).",
    )
    case_summary: str = Field(..., description="Spanish one-paragraph summary of the case.")
    trigger_reason: str = Field(
        ...,
        description="Deterministic policy reason that held or blocked the operation.",
    )
    user_comment: Optional[str] = Field(
        default=None,
        description="Optional note written by the user when escalating.",
    )
    sla_hours: int = Field(default=24, description="Simulated review SLA in business hours.")
    created_at: datetime


class EscalationRequest(BaseModel):
    """Payload sent when the user presses 'Escalar a Soporte Belo'."""

    user_comment: Optional[str] = Field(
        default=None,
        max_length=500,
        description="Contexto opcional que el usuario agrega para el equipo de soporte.",
    )


class EscalationResponse(BaseModel):
    """Result of an escalation attempt."""

    ticket: SupportTicket
    already_escalated: bool = Field(
        default=False,
        description="True when the proposal already had a ticket and this call was a no-op.",
    )
    message: str
