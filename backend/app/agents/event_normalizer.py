"""Event normalizer agent using Groq LLM (with Qwen <think> stripping) and heuristic fallback."""

from __future__ import annotations

import json
import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.core.config import settings
from app.schemas.events import NormalizedEvent, RawEventInput

logger = logging.getLogger(__name__)

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", flags=re.IGNORECASE)

_VALID_EVENT_TYPES = {
    "PAYMENT",
    "SAVING",
    "INVESTMENT",
    "SWAP",
    "BRIDGE",
    "INCOME_RECEIVED",
    "BELOTAG_TRANSFER",
    "PIX_PAYMENT",
}
_VALID_CATEGORIES = {
    "SUBSCRIPTION",
    "SERVICES",
    "SAVINGS",
    "DEFI_YIELD",
    "TRANSFER",
    "INCOME",
    "OTHER",
}
_CHAIN_TO_BELO_ADDRESS_TYPE = {
    "polygon": "POLYGON",
    "arbitrum": "ARBITRUM_ONE",
    "arbitrum_one": "ARBITRUM_ONE",
    "ethereum": "ETHEREUM",
    "base": "BASE",
    "solana": "SOLANA",
    "tron": "TRON",
    "bsc": "BSC",
    "optimism": "OPTIMISM",
    "avalanche": "AVALANCHE",
    "bitcoin": "BITCOIN",
}
_KNOWN_CHAINS = ("arbitrum", "base", "polygon", "ethereum", "avalanche")
_KNOWN_CURRENCIES = {
    "usdt": "USDT",
    "usdt0": "USDT0",
    "usdc": "USDC",
    "usd": "USDT",
    "dolares": "USDT",
    "dólares": "USDT",
    "argt": "ARGt",
    "brat": "BRAt",
    "colt": "COLt",
    "mext": "MEXt",
    "pert": "PERt",
    "chlt": "CHLt",
    "bolt": "BOLt",
    "ars": "ARS",
    "brl": "BRL",
    "reales": "BRL",
}

_SYSTEM_PROMPT = """Eres un normalizador financiero estricto para Belo & Twin Stablecoins.
Recibes un evento crudo (texto en español o JSON de alerta MCP/Belo) y debes devolver ÚNICAMENTE un objeto JSON válido con estas claves:
- "source": uno de ["USER_PROMPT", "BELO_INCOMING", "MCP_ALERT"]
- "event_type": uno de ["PAYMENT", "SAVING", "INVESTMENT", "SWAP", "BRIDGE", "INCOME_RECEIVED", "BELOTAG_TRANSFER", "PIX_PAYMENT"]
- "amount": número o string decimal estrictamente mayor a 0 (ej: "35.00")
- "from_currency": moneda/token origen (ej: "USDT", "USDC", "ARGt", "MEXt", "COLt", "ARS", "BRL")
- "to_currency": moneda/token destino (ej: "USDT", "ARGt", "BRAt", "BRL")
- "from_chain": red origen en minúsculas ("arbitrum", "base", "polygon", "ethereum", "avalanche"). Default: "arbitrum"
- "to_chain": red destino en minúsculas. Default: igual a from_chain
- "merchant_or_target": comercio, $belotag, llave PIX, pool Curve o vault Morpho
- "belotag": string | null (si envía a un @belotag o $belotag, el tag limpio SIN el @ o $ inicial; si no, null)
- "pix_key": string | null (si es pago PIX, la llave CPF/CNPJ/email/teléfono/EVP o QR PIX; si no, null)
- "address_type": string | null (enum de Belo MCP: "BELOTAG", "EMAIL", "POLYGON", "ARBITRUM_ONE", "ETHEREUM", "BASE", "SOLANA", "TRON", "BSC", "OPTIMISM", "AVALANCHE", "BITCOIN", "CVU", "CBU", "ALIAS")
- "category": uno de ["SUBSCRIPTION", "SERVICES", "SAVINGS", "DEFI_YIELD", "TRANSFER", "INCOME", "OTHER"]
- "is_recurring": booleano (true si es suscripción o cobro recurrente mensual)
- "confidence_score": decimal entre 0 y 1 (ej: "0.95")

Reglas:
- Si el usuario menciona enviar a un @belotag, $belotag o tag de Belo -> event_type="BELOTAG_TRANSFER", belotag sin el @/$ inicial, address_type="BELOTAG".
- Si el usuario menciona pagar por PIX, llave PIX o BRL -> event_type="PIX_PAYMENT", pix_key con la llave/QR y from_currency="BRL" (y to_currency="BRL").
- Mapea redes blockchain a los enums exactos de Belo en address_type (polygon -> "POLYGON", arbitrum -> "ARBITRUM_ONE", ethereum -> "ETHEREUM", base -> "BASE", solana -> "SOLANA", tron -> "TRON").
- Si el usuario dice "me llegaron", "recibí", "ingreso", "cobré", usa event_type="INCOME_RECEIVED" y category="INCOME".
- Si es un puente entre redes distintas (ej. Arbitrum -> Base), usa event_type="BRIDGE" (o "SWAP" si también cambia moneda).
- Si menciona Morpho o yield/rendimiento/inversión, usa event_type="INVESTMENT" y category="DEFI_YIELD".
- Responde SOLO con JSON válido, sin explicaciones adicionales."""


def strip_think_blocks(text: str) -> str:
    """Remove Qwen <think>...</think> reasoning blocks and markdown fences before JSON parsing."""
    cleaned = _THINK_TAG_RE.sub("", text).strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    return cleaned


def _coerce_decimal(value: Any, default: Decimal) -> Decimal:
    try:
        dec = Decimal(str(value).replace(",", ".").strip())
        return dec if dec > Decimal("0") else default
    except (InvalidOperation, ValueError, TypeError):
        return default


def _normalize_currency(raw: str, default: str = "USDT") -> str:
    key = raw.strip().lower()
    return _KNOWN_CURRENCIES.get(key, raw.strip().upper() or default)


def _normalize_from_dict(raw_event: RawEventInput, data: dict[str, Any]) -> NormalizedEvent:
    """Normalize a structured dict payload (from Groq JSON or MCP/Belo webhook)."""
    event_type = str(data.get("event_type", "PAYMENT")).upper()
    if event_type not in _VALID_EVENT_TYPES:
        event_type = "PAYMENT"

    category = str(data.get("category", "OTHER")).upper()
    if category not in _VALID_CATEGORIES:
        category = "OTHER"

    from_currency = _normalize_currency(str(data.get("from_currency") or "USDT"))
    to_currency = _normalize_currency(str(data.get("to_currency") or from_currency), default=from_currency)
    from_chain = str(data.get("from_chain") or "arbitrum").strip().lower()
    to_chain = str(data.get("to_chain") or from_chain).strip().lower()
    merchant = str(data.get("merchant_or_target") or "Comercio Externo").strip()
    amount = _coerce_decimal(data.get("amount"), Decimal("10.00"))

    confidence_raw = data.get("confidence_score", "0.90")
    try:
        confidence = Decimal(str(confidence_raw))
        if confidence < Decimal("0") or confidence > Decimal("1"):
            confidence = Decimal("0.90")
    except (InvalidOperation, ValueError):
        confidence = Decimal("0.90")

    belotag_raw = data.get("belotag")
    belotag = str(belotag_raw).strip().lstrip("@$") if belotag_raw else None
    if belotag == "":
        belotag = None
    pix_raw = data.get("pix_key")
    pix_key = str(pix_raw).strip() if pix_raw else None
    if pix_key == "":
        pix_key = None
    addr_type_raw = data.get("address_type")
    address_type = str(addr_type_raw).strip().upper() if addr_type_raw else None

    if event_type == "BELOTAG_TRANSFER":
        if not belotag and merchant:
            belotag = merchant.lstrip("@$").strip()
        if belotag and not merchant.startswith("@"):
            merchant = f"@{belotag}"
        address_type = address_type or "BELOTAG"
    elif event_type == "PIX_PAYMENT":
        if not pix_key and merchant:
            pix_key = merchant
        if not address_type:
            address_type = "PIX"
    elif not address_type:
        address_type = _CHAIN_TO_BELO_ADDRESS_TYPE.get(to_chain)

    return NormalizedEvent(
        source=raw_event.source,
        event_type=event_type,  # type: ignore[arg-type]
        amount=amount,
        from_currency=from_currency,
        to_currency=to_currency,
        from_chain=from_chain,
        to_chain=to_chain,
        merchant_or_target=merchant,
        belotag=belotag,
        pix_key=pix_key,
        address_type=address_type,
        category=category,  # type: ignore[arg-type]
        is_recurring=bool(data.get("is_recurring", False)),
        confidence_score=confidence,
    )


def _heuristic_fallback(raw_event: RawEventInput) -> NormalizedEvent:
    """Deterministic heuristic parser used when Groq is unavailable, slow, or invalid."""
    if isinstance(raw_event.raw_payload, dict):
        payload = raw_event.raw_payload
        if "amount" in payload and ("event_type" in payload or "merchant_or_target" in payload):
            return _normalize_from_dict(raw_event, payload)
        text = json.dumps(payload, ensure_ascii=False)
    else:
        text = str(raw_event.raw_payload)

    lower = text.lower()

    # Extract amount
    amount = Decimal("50.00")
    amount_match = re.search(
        r"(?:us\$|\$)?\s*(\d+(?:[.,]\d+)?)\s*(?:usdt0?|usdc|usd|argt|brat|colt|mext|pert|chlt|bolt|ars|dólares|dolares)?",
        lower,
    )
    if amount_match:
        amount = _coerce_decimal(amount_match.group(1), Decimal("50.00"))

    # Extract currencies
    found_currencies: list[str] = []
    for token_pattern, canonical in [
        (r"\busdt0\b", "USDT0"),
        (r"\busdt\b", "USDT"),
        (r"\busdc\b", "USDC"),
        (r"\bargt\b", "ARGt"),
        (r"\bbrat\b", "BRAt"),
        (r"\bcolt\b", "COLt"),
        (r"\bmext\b", "MEXt"),
        (r"\bpert\b", "PERt"),
        (r"\bchlt\b", "CHLt"),
        (r"\bbolt\b", "BOLt"),
        (r"\bars\b", "ARS"),
        (r"\bbrl\b|\breales\b", "BRL"),
        (r"\busd\b|\bd[oó]lares\b", "USDT"),
    ]:
        if re.search(token_pattern, lower) and canonical not in found_currencies:
            found_currencies.append(canonical)

    from_currency = found_currencies[0] if found_currencies else "USDT"
    to_currency = found_currencies[1] if len(found_currencies) > 1 else from_currency

    # Extract chains in order of appearance
    chain_hits: list[tuple[int, str]] = []
    for chain in _KNOWN_CHAINS:
        idx = lower.find(chain)
        if idx != -1:
            chain_hits.append((idx, chain))
    chain_hits.sort(key=lambda item: item[0])
    from_chain = chain_hits[0][1] if chain_hits else "arbitrum"
    to_chain = chain_hits[1][1] if len(chain_hits) > 1 else from_chain

    # Detect recurring
    is_recurring = any(
        kw in lower
        for kw in ("recurrente", "suscripci", "mensual", "renovaci", "subscription", "recurring")
    )

    # Detect merchant / target
    belotag_val: str | None = None
    pix_val: str | None = None
    address_type_val: str | None = _CHAIN_TO_BELO_ADDRESS_TYPE.get(to_chain)

    merchant = "Comercio Externo"
    for known_merchant in ("AWS", "Netflix", "Spotify", "BelotagTrusted"):
        if known_merchant.lower() in lower:
            merchant = known_merchant
            break
    else:
        belotag_match = re.search(r"([@$][a-zA-Z0-9_.-]+)", text)
        if belotag_match:
            merchant = belotag_match.group(1)
            belotag_val = merchant.lstrip("@$")
        elif "morpho" in lower:
            merchant = "Morpho Vault"
        elif "curve" in lower and ("layerzero" in lower or from_chain != to_chain):
            merchant = "Curve + LayerZero"
        elif "curve" in lower:
            merchant = "Curve Finance"
        elif any(kw in lower for kw in ("cliente", "salario", "sueldo", "freelance", "belo")):
            merchant = "Ingreso Belo"

    # Detect event_type & category
    if raw_event.source == "BELO_INCOMING" or any(
        kw in lower for kw in ("llegaron", "recibí", "recibi", "ingreso", "cobré", "cobre", "deposit")
    ):
        event_type = "INCOME_RECEIVED"
        category = "INCOME"
    elif "pix" in lower:
        event_type = "PIX_PAYMENT"
        category = "TRANSFER"
        pix_match = re.search(r"(?:pix[:\s]+)([a-zA-Z0-9@._+-]+)", text, flags=re.IGNORECASE)
        pix_val = pix_match.group(1) if pix_match else merchant
        merchant = pix_val
        from_currency = "BRL"
        to_currency = "BRL"
        address_type_val = "PIX"
    elif belotag_val is not None:
        event_type = "BELOTAG_TRANSFER"
        category = "TRANSFER"
        address_type_val = "BELOTAG"
    elif any(kw in lower for kw in ("morpho", "vault", "invert", "rendimiento", "yield", "apy")):
        event_type = "INVESTMENT"
        category = "DEFI_YIELD"
    elif from_chain != to_chain or any(kw in lower for kw in ("bridge", "puente", "arbitraje", "spread", "layerzero")):
        event_type = "BRIDGE" if from_currency == to_currency else "SWAP"
        if from_chain != to_chain and from_currency == to_currency:
            event_type = "BRIDGE"
        elif from_chain != to_chain and "spread" in lower:
            event_type = "BRIDGE"
        category = "DEFI_YIELD" if ("spread" in lower or "arbitraje" in lower) else "TRANSFER"
    elif from_currency != to_currency or any(kw in lower for kw in ("cambia", "swap", "convert")):
        event_type = "SWAP"
        category = "TRANSFER"
    elif any(kw in lower for kw in ("ahorr", "saving", "reserva")):
        event_type = "SAVING"
        category = "SAVINGS"
    else:
        event_type = "PAYMENT"
        category = "SUBSCRIPTION" if (is_recurring or merchant in {"AWS", "Netflix", "Spotify"}) else "SERVICES"

    return NormalizedEvent(
        source=raw_event.source,
        event_type=event_type,  # type: ignore[arg-type]
        amount=amount,
        from_currency=from_currency,
        to_currency=to_currency,
        from_chain=from_chain,
        to_chain=to_chain,
        merchant_or_target=merchant,
        belotag=belotag_val,
        pix_key=pix_val,
        address_type=address_type_val,
        category=category,  # type: ignore[arg-type]
        is_recurring=is_recurring,
        confidence_score=Decimal("0.82"),
    )


async def normalize_event(raw_event: RawEventInput) -> NormalizedEvent:
    """Normalize a RawEventInput into a validated NormalizedEvent using Groq LLM with fallback."""
    # If caller already passed a complete structured dict (e.g. simulator or MCP webhook),
    # still let Groq enrich free text, but fast-path fully structured dicts if Groq key is absent.
    api_key = (settings.GROQ_API_KEY or "").strip()
    if not api_key:
        logger.info("GROQ_API_KEY no configurada; usando normalizador heurístico de respaldo.")
        return _heuristic_fallback(raw_event)

    user_content = (
        json.dumps(raw_event.raw_payload, ensure_ascii=False)
        if isinstance(raw_event.raw_payload, dict)
        else str(raw_event.raw_payload)
    )
    prompt = (
        f"Fuente del evento: {raw_event.source}\n"
        f"Contenido crudo: {user_content}\n"
        "Devuelve el objeto JSON normalizado."
    )

    payload = {
        "model": settings.GROQ_MODEL,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    }

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            response = await client.post(
                GROQ_CHAT_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            body = response.json()
            raw_content = body["choices"][0]["message"]["content"]
            cleaned_json = strip_think_blocks(raw_content)
            parsed = json.loads(cleaned_json)
            if not isinstance(parsed, dict):
                raise ValueError("La respuesta de Groq no es un objeto JSON.")
            return _normalize_from_dict(raw_event, parsed)
    except Exception as exc:
        logger.warning(
            "Groq event_normalizer falló (%s); usando parser heurístico de respaldo.", exc
        )
        return _heuristic_fallback(raw_event)
