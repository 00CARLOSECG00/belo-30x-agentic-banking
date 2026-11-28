"""External delivery of approval alerts (UC10): Telegram bot and generic webhook.

Only the account named in ALERT_BELOTAG is notified outside the app: the channels belong to
whoever configures the server, and the link they receive can approve an operation.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx

from app.core.config import settings
from app.notifications import telegram
from app.notifications.magic_link import ACTIONABLE_STATUSES, MagicLink
from app.schemas.proposals import ProposalResponse
from app.schemas.rules import UserRuleConfig

logger = logging.getLogger(__name__)

SENT = "sent"
FAILED = "failed"
SKIPPED = "skipped"
NOT_CONFIGURED = "not_configured"

CHANNEL_LABELS = {"telegram": "Telegram", "webhook": "Webhook"}
RESULT_LABELS = {
    SENT: "enviado",
    FAILED: "falló",
    SKIPPED: "omitido",
    NOT_CONFIGURED: "sin configurar",
}


def _belotag_key(belotag: str) -> str:
    return belotag.strip().lstrip("$").lower()


def channels_status() -> dict[str, bool]:
    has_owner = bool(_belotag_key(settings.ALERT_BELOTAG))
    return {
        "telegram": has_owner and telegram.is_configured(),
        "webhook": has_owner and bool(settings.ALERT_WEBHOOK_URL.strip()),
    }


def wants_external_alert(proposal: ProposalResponse, rules: UserRuleConfig) -> bool:
    """Pending and held operations alert, unless the user's rules keep alerts in the web app."""
    if proposal.status not in ACTIONABLE_STATUSES:
        return False
    if rules.notification_channel == "WEB_ONLY":
        return False
    return proposal.status == "SUSPICIOUS_HOLD" or rules.notify_on_pending_approval


async def send_webhook(proposal: ProposalResponse, link: MagicLink, belotag: str) -> None:
    event = proposal.normalized_event
    payload = {
        "type": "proposal.requires_action",
        "proposal_id": proposal.id,
        "belotag": belotag,
        "status": proposal.status,
        "event_type": event.event_type,
        "amount": str(event.amount),
        "currency": event.from_currency,
        "target": event.merchant_or_target,
        "reason": proposal.rule_evaluation_reason,
        "message": proposal.human_explanation,
        "magic_link": link.url,
        "expires_at": datetime.fromtimestamp(link.expires_at, timezone.utc).isoformat(),
    }
    async with httpx.AsyncClient(timeout=6.0) as client:
        response = await client.post(settings.ALERT_WEBHOOK_URL.strip(), json=payload)
        response.raise_for_status()


async def deliver_alert(
    proposal: ProposalResponse,
    rules: UserRuleConfig,
    link: MagicLink,
    belotag: str,
) -> dict[str, str]:
    """Send the alert to every configured channel. A failing channel never breaks the pipeline."""
    configured = channels_status()
    allowed = wants_external_alert(proposal, rules) and _belotag_key(belotag) == _belotag_key(
        settings.ALERT_BELOTAG
    )
    senders = {
        "telegram": lambda: telegram.send_alert(proposal, link),
        "webhook": lambda: send_webhook(proposal, link, belotag),
    }

    results: dict[str, str] = {}
    for name, send in senders.items():
        if not configured[name]:
            results[name] = NOT_CONFIGURED
        elif not allowed:
            results[name] = SKIPPED
        else:
            try:
                await send()
                results[name] = SENT
            except Exception as exc:
                # The exception text may include the bot token or the webhook secret.
                logger.warning("Alerta por %s falló (%s).", name, type(exc).__name__)
                results[name] = FAILED
    return results


def describe_delivery(results: dict[str, str]) -> str:
    return ", ".join(f"{CHANNEL_LABELS[k]}: {RESULT_LABELS[v]}" for k, v in results.items())
