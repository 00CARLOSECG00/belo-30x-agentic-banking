"""UC11: what a held operation needs before a person can approve it.

The case is rebuilt from the audit trail, so it needs no new tables. Every check is
deterministic: it compares what the person declares with the operation and spots a reused
file. It does NOT verify that a document is authentic.

Escalation to support is UC12. This module only reads the ticket that UC12 records.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Literal, Optional

from pydantic import BaseModel

from app.agents import anomaly_detector
from app.core.config import settings
from app.schemas.audit import AuditStepEntry
from app.schemas.proposals import ProposalResponse

PROOF_SUBMITTED = "PROOF_SUBMITTED"
# Stage and metadata written by UC12 when it opens a support ticket.
SUPPORT_STAGE = "ESCALATED_TO_SUPPORT"
SUPPORT_KEY = "support_ticket"

MAX_PROOF_BYTES = 4 * 1024 * 1024
MAX_PROOF_ATTEMPTS = 5

_DEFAULT_PROOFS_DIR = Path(__file__).resolve().parents[2] / "var" / "proofs"
_AMOUNT_TOLERANCE = Decimal("0.01")


class ProofCheck(BaseModel):
    id: Literal["amount", "payee", "unused_file"]
    label: str
    passed: bool
    detail: str


class ProofRecord(BaseModel):
    sha256: str
    file_type: str
    size_bytes: int
    declared_amount: str
    declared_payee: str
    passed: bool
    checks: list[ProofCheck]
    submitted_at: Optional[datetime] = None


class SecurityCase(BaseModel):
    proposal_id: str
    held: bool
    risk: Literal["HIGH", "REVIEW"]
    proof: Optional[ProofRecord] = None
    attempts_left: int
    ticket_id: Optional[str] = None
    ticket_status: Optional[str] = None
    can_submit_proof: bool
    can_approve: bool
    next_step: str


def risk_level(proposal: ProposalResponse) -> Literal["HIGH", "REVIEW"]:
    """HIGH for destinations flagged as malicious: a document alone cannot release them."""
    target = proposal.normalized_event.merchant_or_target.strip().lower()
    flagged = any(word in target for word in anomaly_detector._HIGH_RISK_KEYWORDS)
    return "HIGH" if flagged else "REVIEW"


def detect_file_type(data: bytes) -> Optional[str]:
    """Identify the file by its content; the name and declared type are not trusted."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _plain_name(value: str) -> str:
    return re.sub(r"[\W_]+", "", value.casefold())


def check_proof(
    proposal: ProposalResponse,
    data: bytes,
    file_type: str,
    amount: Decimal,
    payee: str,
    used_elsewhere: set[str],
) -> ProofRecord:
    event = proposal.normalized_event
    digest = hashlib.sha256(data).hexdigest()
    wanted = _plain_name(event.merchant_or_target)
    unused = digest not in used_elsewhere

    checks = [
        ProofCheck(
            id="amount",
            label="Monto",
            passed=abs(amount - event.amount) <= _AMOUNT_TOLERANCE,
            detail=f"Declarado {amount}; la operación es de {event.amount} {event.from_currency}.",
        ),
        ProofCheck(
            id="payee",
            label="Destinatario",
            passed=bool(wanted) and wanted in _plain_name(payee),
            detail=f"Declarado '{payee}'; el destino es '{event.merchant_or_target}'.",
        ),
        ProofCheck(
            id="unused_file",
            label="Archivo sin uso anterior",
            passed=unused,
            detail=(
                "No se había presentado en otra operación."
                if unused
                else "Este mismo archivo ya se presentó en otra operación."
            ),
        ),
    ]
    return ProofRecord(
        sha256=digest,
        file_type=file_type,
        size_bytes=len(data),
        declared_amount=str(amount),
        declared_payee=payee,
        passed=all(check.passed for check in checks),
        checks=checks,
    )


def store_proof(record: ProofRecord, data: bytes) -> None:
    """Keep the file under a name derived from its content, never from user input."""
    folder = Path(settings.PROOFS_DIR) if settings.PROOFS_DIR else _DEFAULT_PROOFS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{record.sha256}.{record.file_type}").write_bytes(data)


def proof_hashes(logs: Iterable[AuditStepEntry]) -> set[str]:
    return {
        str(entry.metadata.get("sha256"))
        for entry in logs
        if entry.stage == PROOF_SUBMITTED and entry.metadata.get("sha256")
    }


def build_case(proposal: ProposalResponse, logs: Iterable[AuditStepEntry]) -> SecurityCase:
    proof: Optional[ProofRecord] = None
    ticket: dict = {}
    attempts = 0
    for entry in sorted(logs, key=lambda item: item.step_order):
        if entry.stage == PROOF_SUBMITTED:
            attempts += 1
            proof = ProofRecord.model_validate({**entry.metadata, "submitted_at": entry.created_at})
        elif entry.stage == SUPPORT_STAGE:
            ticket = entry.metadata.get(SUPPORT_KEY) or ticket

    held = proposal.status == "SUSPICIOUS_HOLD"
    risk = risk_level(proposal)
    attempts_left = max(0, MAX_PROOF_ATTEMPTS - attempts)
    status = ticket.get("status")
    resolved = status == "RESOLVED"
    in_review = status == "IN_REVIEW"
    verified = proof is not None and proof.passed
    can_approve = held and not in_review and (resolved or (risk == "REVIEW" and verified))

    if not held:
        next_step = "La operación ya no está retenida."
    elif in_review:
        next_step = f"Soporte Belo está revisando el ticket {ticket.get('ticket_id', '')}."
    elif can_approve:
        next_step = (
            "Soporte Belo resolvió el caso. Ahora decides tú."
            if resolved
            else "El comprobante coincide. Ya puedes decidir."
        )
    elif risk == "HIGH":
        next_step = (
            "El destino es de alto riesgo: un comprobante no basta. "
            "Escala el caso a Soporte Belo o rechaza la operación."
        )
    elif proof is None:
        next_step = "Adjunta un comprobante o factura para poder aprobar."
    else:
        next_step = "El comprobante no coincide. Corrígelo o escala el caso a Soporte Belo."

    return SecurityCase(
        proposal_id=proposal.id,
        held=held,
        risk=risk,
        proof=proof,
        attempts_left=attempts_left,
        ticket_id=ticket.get("ticket_id"),
        ticket_status=status,
        can_submit_proof=held and attempts_left > 0,
        can_approve=can_approve,
        next_step=next_step,
    )
