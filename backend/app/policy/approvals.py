"""HMAC-SHA256 approval signature generation compatible with mcp_belo ExecutorService."""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone
from typing import Literal

from app.core.config import settings
from app.mcp_belo.schemas.models import ValidatedApproval


def compute_approval_signature(
    proposal_id: str,
    approved_by: Literal["AUTO_RULE", "HUMAN_APPROVED"],
    secret_key: str | None = None,
) -> str:
    """Compute a deterministic HMAC-SHA256 hex signature for a proposal approval."""
    key = (secret_key or settings.APP_SECRET_KEY).encode("utf-8")
    message = f"{proposal_id}:{approved_by}".encode("utf-8")
    digest = hmac.new(key, message, hashlib.sha256).hexdigest()
    return f"hmac-sha256:{digest}"


def create_validated_approval(
    proposal_id: str,
    approved_by: Literal["AUTO_RULE", "HUMAN_APPROVED"],
) -> ValidatedApproval:
    """Build a signed ValidatedApproval accepted by app.mcp_belo.services.executor."""
    signature_hash = compute_approval_signature(
        proposal_id=proposal_id,
        approved_by=approved_by,
    )
    return ValidatedApproval(
        proposal_id=proposal_id,
        approved_by=approved_by,
        approved_at=datetime.now(timezone.utc),
        signature_hash=signature_hash,
    )


def verify_approval_signature(approval: ValidatedApproval) -> bool:
    """Constant-time verification of a ValidatedApproval's HMAC-SHA256 signature."""
    expected = compute_approval_signature(
        proposal_id=approval.proposal_id,
        approved_by=approval.approved_by,
    )
    return hmac.compare_digest(expected, approval.signature_hash)
