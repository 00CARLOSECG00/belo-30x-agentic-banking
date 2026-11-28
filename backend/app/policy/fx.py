"""Conversión a USD para que el Policy Engine compare montos en la misma unidad.

Los límites de UserRuleConfig están en USD, pero los eventos llegan en su moneda
original (ARGt, COLt, MEXt, USDT...). Este módulo obtiene, ANTES de evaluar, la tasa
"1 unidad de la moneda = X USD". La evaluación sigue siendo síncrona y determinista:
el motor solo recibe un número.
"""

from __future__ import annotations

import logging
from decimal import Decimal, ROUND_HALF_UP
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:  # import perezoso: el motor de reglas no debe arrastrar web3/httpx
    from app.mcp_belo.client.price_client import BeloPriceClient

logger = logging.getLogger(__name__)

USD_PEGGED: frozenset[str] = frozenset({"USD", "USDT", "USDT0", "USDC"})
_RATE_QUANT = Decimal("0.0000000001")
_USD_QUANT = Decimal("0.01")

_price_client: Optional["BeloPriceClient"] = None


def _default_client() -> "BeloPriceClient":
    global _price_client
    if _price_client is None:
        from app.mcp_belo.client.price_client import BeloPriceClient

        _price_client = BeloPriceClient()
    return _price_client


def is_usd_pegged(currency: str) -> bool:
    return currency.strip().upper() in USD_PEGGED


async def get_usd_rate(currency: str, client: Optional["BeloPriceClient"] = None) -> Optional[Decimal]:
    """Devuelve cuántos USD vale 1 unidad de ``currency`` (precio mid), o None si no hay precio."""
    if is_usd_pegged(currency):
        return Decimal("1")
    price_client = client or _default_client()
    try:
        quote = await price_client.get_price(f"{currency.strip()}/USDT")
    except Exception as exc:
        logger.warning("Sin precio USD para %s (%s); el motor pedirá aprobación humana.", currency, exc)
        return None
    if quote.mid <= 0:
        return None
    return quote.mid.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)


def to_usd(amount: Decimal, usd_rate: Optional[Decimal]) -> Optional[Decimal]:
    if usd_rate is None:
        return None
    return (amount * usd_rate).quantize(_USD_QUANT, rounding=ROUND_HALF_UP)


def format_amount(amount: Decimal, currency: str, amount_usd: Optional[Decimal]) -> str:
    """'1000 COLt (≈ 0.23 USD)' o '120 USDT' si ya está en dólares."""
    if amount_usd is None or is_usd_pegged(currency):
        return f"{amount} {currency}"
    return f"{amount} {currency} (≈ {amount_usd} USD)"
