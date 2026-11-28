"""Signed, expiring magic links to decide one pending proposal without a session (UC3).

A link carries ``<expiry>.<signature>``: an HMAC-SHA256 over the proposal, its owner and the
expiry. Nothing is stored: a link stops working when it expires or as soon as the proposal
leaves an actionable status, so it can be used only once.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
from typing import NamedTuple, Optional

from app.core.config import Settings, settings

logger = logging.getLogger(__name__)

ACTIONABLE_STATUSES: frozenset[str] = frozenset({"PENDING_APPROVAL", "SUSPICIOUS_HOLD"})

# Domain separation: links are not signed with the same derived key as sessions.
_CONTEXT = b"belo-magic-link-v1"


class MagicLinkError(ValueError):
    """The link is malformed, forged, issued for another proposal or expired."""


class MagicLink(NamedTuple):
    url: str
    expires_at: int  # Unix seconds


def _signature(proposal_id: str, user_id: str, expires_at: int) -> str:
    if settings.APP_SECRET_KEY == Settings.model_fields["APP_SECRET_KEY"].default:
        logger.warning(
            "APP_SECRET_KEY usa el valor público por defecto: cualquiera podría falsificar "
            "enlaces de aprobación. Define un valor propio antes de publicar."
        )
    derived = hmac.new(settings.APP_SECRET_KEY.encode("utf-8"), _CONTEXT, hashlib.sha256).digest()
    message = f"{proposal_id}\n{user_id}\n{expires_at}".encode("utf-8")
    digest = hmac.new(derived, message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def create_magic_token(
    proposal_id: str,
    user_id: str,
    now: Optional[float] = None,
) -> tuple[str, int]:
    """Return the signed value for one proposal of one user, and when it expires."""
    issued_at = time.time() if now is None else now
    expires_at = int(issued_at) + max(1, settings.MAGIC_LINK_TTL_MINUTES) * 60
    return f"{expires_at}.{_signature(proposal_id, user_id, expires_at)}", expires_at


def verify_magic_token(
    value: str,
    proposal_id: str,
    user_id: str,
    now: Optional[float] = None,
) -> int:
    """Return the expiry of a valid link or raise :class:`MagicLinkError`."""
    expiry_text, _, received = (value or "").strip().partition(".")
    if not (expiry_text.isascii() and expiry_text.isdigit() and received):
        raise MagicLinkError("El enlace de aprobación no es válido.")
    expires_at = int(expiry_text)
    expected = _signature(proposal_id, user_id, expires_at)
    if not hmac.compare_digest(received.encode("utf-8"), expected.encode("ascii")):
        raise MagicLinkError("El enlace de aprobación no es válido.")
    if (time.time() if now is None else now) >= expires_at:
        raise MagicLinkError("El enlace de aprobación venció. Pide uno nuevo.")
    return expires_at


def build_review_url(proposal_id: str) -> str:
    """Unsigned address of the review page: deciding there needs a session. Safe to log."""
    return f"{settings.FRONTEND_URL.rstrip('/')}/approve/{proposal_id}"


def build_magic_link(proposal_id: str, user_id: str) -> MagicLink:
    """Signed link. The signature travels in the fragment, which browsers never send to servers."""
    value, expires_at = create_magic_token(proposal_id, user_id)
    return MagicLink(f"{build_review_url(proposal_id)}#t={value}", expires_at)
