"""Structured step-by-step audit trail logger for compliance and demo reporting."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from app.db.repositories import append_audit_log, get_proposal_audit_logs
from app.schemas.audit import AuditStepEntry

AuditStage = Literal[
    "EVENT_CAPTURED",
    "PROOF_SUBMITTED",
    "LLM_NORMALIZED",
    "RULE_EVALUATED",
    "ROUTE_OPTIMIZED",
    "NOTIFIED",
    "HUMAN_ROUTE_OVERRIDE",
    "HUMAN_DECISION",
    "MCP_EXECUTED",
    "ESCALATED_TO_SUPPORT",
]

AuditActor = Literal[
    "SYSTEM", "LLM_AGENT", "AGENT", "POLICY_ENGINE", "HUMAN", "BELO_MCP", "COMPLIANCE"
]


def log_step(
    proposal_id: str,
    user_id: str,
    stage: AuditStage,
    actor: AuditActor,
    summary: str,
    metadata: dict[str, Any] | None = None,
) -> AuditStepEntry:
    """Auto-increment step_order and persist an AuditStepEntry with UTC timestamp."""
    existing_logs = get_proposal_audit_logs(proposal_id)
    next_order = (max((item.step_order for item in existing_logs), default=0)) + 1

    entry = AuditStepEntry(
        proposal_id=proposal_id,
        user_id=user_id,
        step_order=next_order,
        stage=stage,
        actor=actor,
        summary=summary,
        metadata=metadata or {},
        created_at=datetime.now(timezone.utc),
    )
    return append_audit_log(entry)
