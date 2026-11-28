"""Approval links for alerts and the QR code (UC10), built on the signed token of UC3.

There is a single token system: ``app.core.security``. The alerts carry it in the URL
fragment and the review page sends it back in the X-Approval-Token header.
"""

from __future__ import annotations

import logging
from typing import NamedTuple, Optional

from app.core.config import Settings, settings
from app.core.security import MagicTokenError, create_magic_link_token, verify_magic_link_token

logger = logging.getLogger(__name__)

ACTIONABLE_STATUSES: frozenset[str] = frozenset({"PENDING_APPROVAL", "SUSPICIOUS_HOLD"})


class MagicLinkError(ValueError):
    """The link is malformed, forged, expired or not meant for this proposal or action."""


class MagicLink(NamedTuple):
    url: str
    expires_at: int  # Unix seconds


def uses_example_key() -> bool:
    key = settings.APP_SECRET_KEY.strip()
    return not key or key == Settings.model_fields["APP_SECRET_KEY"].default or key.startswith("cambia")


def create_magic_token(proposal_id: str, user_id: str) -> tuple[str, int]:
    """Return the signed value that allows deciding one proposal, and when it expires."""
    if uses_example_key():
        logger.warning(
            "APP_SECRET_KEY usa un valor de ejemplo: cualquiera podría falsificar enlaces de "
            "aprobación. Define un valor propio, largo y aleatorio, antes de publicar."
        )
    value = create_magic_link_token(proposal_id=proposal_id, user_id=user_id, action="decide")
    return value, int(verify_magic_link_token(value)["exp"])


def verify_magic_token(
    value: str,
    proposal_id: str,
    user_id: str,
    decision: Optional[str] = None,
) -> int:
    """Return the expiry of a link valid for this proposal and decision."""
    try:
        claims = verify_magic_link_token(value)
    except MagicTokenError as exc:
        raise MagicLinkError(str(exc)) from exc
    if claims["proposal_id"] != proposal_id or claims["user_id"] != user_id:
        raise MagicLinkError("El enlace mágico no corresponde a esta propuesta.")
    if decision and claims["action"] not in {"decide", decision.lower()}:
        raise MagicLinkError("El enlace mágico no permite esa decisión.")
    return int(claims["exp"])


def build_review_url(proposal_id: str) -> str:
    """Unsigned address of the review page: deciding there needs a session. Safe to log."""
    base = (settings.FRONTEND_BASE_URL or settings.FRONTEND_URL).rstrip("/")
    return f"{base}/approve/{proposal_id}"


def build_magic_link(proposal_id: str, user_id: str) -> MagicLink:
    """Signed link. The token travels in the fragment, which browsers never send to servers."""
    value, expires_at = create_magic_token(proposal_id, user_id)
    return MagicLink(f"{build_review_url(proposal_id)}#t={value}", expires_at)
