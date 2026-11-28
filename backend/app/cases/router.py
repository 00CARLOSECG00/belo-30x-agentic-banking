"""HTTP endpoints of UC11. The application injects how callers are authorized."""

from __future__ import annotations

import base64
import binascii
from typing import Callable, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.audit.logger import log_step
from app.cases import security_case as cases
from app.db.repositories import get_proposal, get_proposal_audit_logs, list_user_proposals
from app.schemas.proposals import ProposalResponse
from app.support.tickets import escalate_proposal

# Raises 401/403 unless the caller owns the proposal or holds its signed link.
Authorize = Callable[
    [ProposalResponse, Optional[HTTPAuthorizationCredentials], Optional[str], str], str
]

# Base64 of MAX_PROOF_BYTES, with room for a data URL prefix.
_MAX_ENCODED = cases.MAX_PROOF_BYTES * 4 // 3 + 400_000


class ProofUpload(BaseModel):
    content_base64: str = Field(..., min_length=1, max_length=_MAX_ENCODED)


def _case_of(proposal: ProposalResponse) -> cases.SecurityCase:
    return cases.build_case(proposal, get_proposal_audit_logs(proposal.id))


def approval_block_reason(proposal: ProposalResponse) -> Optional[str]:
    """Why a held operation cannot be approved yet, or None."""
    if proposal.status != "SUSPICIOUS_HOLD":
        return None
    case = _case_of(proposal)
    return None if case.can_approve else case.next_step


def _decode(content: str) -> bytes:
    if content.startswith("data:"):
        content = content.partition(",")[2]
    try:
        data = base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="El archivo no llegó completo.") from exc
    if len(data) > cases.MAX_PROOF_BYTES:
        raise HTTPException(status_code=413, detail="El archivo supera los 4 MB.")
    return data


def build_case_router(authorize: Authorize) -> APIRouter:
    router = APIRouter(prefix="/api/proposals/{proposal_id}", tags=["security-case"])
    bearer = HTTPBearer(auto_error=False)

    def allowed_proposal(
        proposal_id: str,
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer),
        x_approval_token: Optional[str] = Header(default=None),
    ) -> ProposalResponse:
        proposal = get_proposal(proposal_id)
        if proposal is None:
            raise HTTPException(status_code=404, detail=f"Propuesta '{proposal_id}' no encontrada.")
        # Attaching a proof is a step towards approving: the link must allow that.
        authorize(proposal, credentials, x_approval_token, "APPROVE")
        return proposal

    @router.get("/case", response_model=cases.SecurityCase)
    async def read_case(proposal: ProposalResponse = Depends(allowed_proposal)) -> cases.SecurityCase:
        """State of the security case of a proposal."""
        return _case_of(proposal)

    @router.post("/proof", response_model=cases.SecurityCase)
    async def submit_proof(
        upload: ProofUpload,
        proposal: ProposalResponse = Depends(allowed_proposal),
    ) -> cases.SecurityCase:
        """UC11: attach an invoice or receipt (PNG, JPG, WEBP or PDF, up to 4 MB)."""
        case = _case_of(proposal)
        if not case.held:
            raise HTTPException(status_code=400, detail="Solo las operaciones retenidas piden comprobante.")
        if not case.can_submit_proof:
            raise HTTPException(
                status_code=429, detail="Se agotaron los intentos. Escala el caso a Soporte Belo."
            )

        data = _decode(upload.content_base64)
        file_type = cases.detect_file_type(data)
        if file_type is None:
            raise HTTPException(status_code=415, detail="Adjunta una imagen PNG, JPG o WEBP, o un PDF.")

        used_elsewhere: set[str] = set()
        for other in list_user_proposals(proposal.user_id):
            if other.id != proposal.id:
                used_elsewhere |= cases.proof_hashes(get_proposal_audit_logs(other.id))

        analysis = await cases.analyze_proof_file_with_agent(data, file_type, proposal)
        record = cases.check_proof(proposal, data, file_type, analysis, used_elsewhere)
        cases.store_proof(record, data)

        failed_reasons = [f"{c.label}: {c.detail}" for c in record.checks if not c.passed]
        log_step(
            proposal_id=proposal.id,
            user_id=proposal.user_id,
            stage=cases.PROOF_SUBMITTED,
            actor="AGENT",
            summary=(
                f"Análisis agéntico del comprobante ({file_type.upper()}, {max(1, len(data) // 1024)} KB): "
                + (
                    f"aprobado ({analysis.reasoning})."
                    if record.passed
                    else f"discrepancia detectada ({'; '.join(failed_reasons)})."
                )
            ),
            metadata=record.model_dump(mode="json", exclude={"submitted_at"}),
        )

        if not record.passed:
            escalate_proposal(
                proposal,
                user_comment=f"Escalamiento automático del agente: {'; '.join(failed_reasons)}",
                actor="AGENT",
            )

        return _case_of(proposal)

    return router
