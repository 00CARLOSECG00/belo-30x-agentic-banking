"""Telegram bot channel: alert with Approve/Reject buttons and long polling for the taps.

Buttons work even when the app runs on localhost, because the backend asks Telegram for
updates; nothing has to be reachable from the internet. Bot URLs carry the bot token, so
they are never logged.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.notifications.magic_link import MagicLink
from app.schemas.proposals import ProposalResponse

logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO level, and Telegram puts the bot token in the URL.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# Receives (proposal_id, "APPROVE" | "REJECT") and returns the updated proposal.
Decider = Callable[[str, str], Awaitable[ProposalResponse]]

_APPROVE = "ok"
_REJECT = "no"
_STATUS_TEXT = {
    "EXECUTED": "✅ Aprobada y ejecutada (simulación).",
    "REJECTED": "❌ Rechazada. No se movió dinero.",
}


@dataclass(frozen=True)
class _Grant:
    proposal_id: str
    expires_at: int


# One grant per alert sent; the random key travels in the button and is spent on first use.
_grants: dict[str, _Grant] = {}


def is_configured() -> bool:
    return bool(settings.TELEGRAM_BOT_TOKEN.strip() and settings.TELEGRAM_CHAT_ID.strip())


def polling_enabled() -> bool:
    # A token alone is enough to answer /start with the chat id during setup.
    return bool(settings.TELEGRAM_BOT_TOKEN.strip()) and settings.TELEGRAM_POLLING


async def call_api(method: str, payload: dict[str, Any], timeout: float = 6.0) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN.strip()}/{method}"
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        return response.json()


def _is_public_https(url: str) -> bool:
    """Telegram rejects URL buttons that point to localhost or plain HTTP."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and "." in host and not host.startswith("127.")


def _new_grant(proposal_id: str, expires_at: int) -> str:
    now = time.time()
    for key in [k for k, grant in _grants.items() if grant.expires_at <= now]:
        del _grants[key]
    key = secrets.token_urlsafe(16)
    _grants[key] = _Grant(proposal_id, expires_at)
    return key


def build_message(proposal: ProposalResponse, link: MagicLink) -> dict[str, Any]:
    """sendMessage payload. Plain text on purpose: merchant names are untrusted input."""
    event = proposal.normalized_event
    held = proposal.status == "SUSPICIOUS_HOLD"
    reason = proposal.rule_evaluation_reason
    if len(reason) > 300:
        reason = reason[:297] + "..."
    lines = [
        "🚨 Operación retenida por seguridad" if held else "🔔 Operación esperando tu aprobación",
        "",
        f"{event.event_type}: {event.amount} {event.from_currency} → {event.merchant_or_target[:80]}",
        f"Motivo: {reason}",
        "",
        f"Vence en {settings.MAGIC_LINK_TTL_MINUTES} minutos y se decide una sola vez.",
    ]
    if held:
        lines.append("Para aprobarla, adjunta un comprobante en la pantalla de revisión.")

    keyboard: list[list[dict[str, str]]] = []
    if settings.TELEGRAM_POLLING:
        key = _new_grant(proposal.id, link.expires_at)
        row = [{"text": "❌ Rechazar", "callback_data": f"{_REJECT}:{key}"}]
        # A held operation can be stopped from the chat, but approving it needs the review page.
        if not held:
            row.insert(0, {"text": "✅ Aprobar", "callback_data": f"{_APPROVE}:{key}"})
        keyboard.append(row)
    if _is_public_https(link.url):
        keyboard.append([{"text": "🔎 Abrir y revisar", "url": link.url}])
    else:
        lines += ["", f"Revisar: {link.url}"]

    payload: dict[str, Any] = {
        "chat_id": settings.TELEGRAM_CHAT_ID.strip(),
        "text": "\n".join(lines),
        "link_preview_options": {"is_disabled": True},
    }
    if keyboard:
        payload["reply_markup"] = {"inline_keyboard": keyboard}
    return payload


async def send_alert(proposal: ProposalResponse, link: MagicLink) -> None:
    await call_api("sendMessage", build_message(proposal, link))


async def _handle_button(query: dict[str, Any], decide: Decider) -> None:
    message = query.get("message") or {}
    chat_id = str((message.get("chat") or {}).get("id", ""))
    action, _, key = str(query.get("data") or "").partition(":")

    async def answer(text: str) -> None:
        await call_api(
            "answerCallbackQuery",
            {"callback_query_id": query.get("id"), "text": text[:200], "show_alert": True},
        )

    if not chat_id or chat_id != settings.TELEGRAM_CHAT_ID.strip():
        await answer("Este chat no está autorizado.")
        return
    # pop() before any await: a double tap cannot spend the same grant twice.
    grant = _grants.pop(key, None) if action in {_APPROVE, _REJECT} else None
    if grant is None or grant.expires_at <= time.time():
        await answer("Este botón venció o ya se usó. Pide un aviso nuevo desde la app.")
        return

    try:
        updated = await decide(grant.proposal_id, "APPROVE" if action == _APPROVE else "REJECT")
        outcome = _STATUS_TEXT.get(updated.status, f"Estado: {updated.status}")
    except Exception as exc:
        logger.warning("Telegram: no se pudo decidir (%s).", type(exc).__name__)
        outcome = str(getattr(exc, "detail", "") or "No se pudo registrar la decisión.")

    await answer(outcome)
    # Rewrite the alert with the result and drop the buttons.
    await call_api(
        "editMessageText",
        {
            "chat_id": chat_id,
            "message_id": message.get("message_id"),
            "text": f"{message.get('text', '')}\n\n{outcome}",
            "link_preview_options": {"is_disabled": True},
        },
    )


async def handle_update(update: dict[str, Any], decide: Decider) -> None:
    if "callback_query" in update:
        await _handle_button(update["callback_query"], decide)
        return
    message = update.get("message") or {}
    if str(message.get("text", "")).startswith("/start"):
        chat_id = (message.get("chat") or {}).get("id")
        await call_api(
            "sendMessage",
            {"chat_id": chat_id, "text": f"Tu chat id es {chat_id}. Ponlo en TELEGRAM_CHAT_ID."},
        )


async def run_polling(decide: Decider) -> None:
    """Long polling loop; runs until the application shuts down."""
    offset = 0
    logger.info("Telegram: escuchando botones de aprobación.")
    while True:
        try:
            body = await call_api(
                "getUpdates",
                {"offset": offset, "timeout": 25, "allowed_updates": ["message", "callback_query"]},
                timeout=35.0,
            )
            for update in body.get("result", []):
                offset = int(update["update_id"]) + 1
                try:
                    await handle_update(update, decide)
                except Exception as exc:
                    logger.warning("Telegram: actualización ignorada (%s).", type(exc).__name__)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Telegram: sin conexión con el bot (%s).", type(exc).__name__)
            await asyncio.sleep(5)
