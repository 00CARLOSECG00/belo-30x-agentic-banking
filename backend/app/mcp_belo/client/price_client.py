"""Asynchronous price client for the public Belo API with TTL caching and fallback."""

from __future__ import annotations

import asyncio
import logging
import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

import httpx

from ..exceptions import PriceFetchError
from ..schemas.models import PriceQuote

logger = logging.getLogger(__name__)

BELO_PUBLIC_PRICE_URL = "https://api.belo.app/public/price"
DEFAULT_CACHE_TTL_SECONDS = 15

# Mapping from Twin Stablecoin tickers to their underlying LATAM fiat currency codes.
TWIN_TO_FIAT: dict[str, str] = {
    "ARGt": "ARS",
    "BRAt": "BRL",
    "COLt": "COP",
    "PERt": "PEN",
    "MEXt": "MXN",
    "CHLt": "CLP",
    "BOLt": "BOB",
}

# Realistic fallback quotes (bid, ask) used when Belo API is unreachable or times out.
_FALLBACK_QUOTES: dict[str, tuple[Decimal, Decimal]] = {
    "USDT/ARS": (Decimal("1192.00"), Decimal("1208.00")),
    "USDC/ARS": (Decimal("1191.50"), Decimal("1207.50")),
    "USDT/BRL": (Decimal("5.76"), Decimal("5.84")),
    "USDT/COP": (Decimal("4320.00"), Decimal("4390.00")),
    "USDT/PEN": (Decimal("3.73"), Decimal("3.79")),
    "USDT/MXN": (Decimal("20.15"), Decimal("20.45")),
    "USDT/CLP": (Decimal("968.00"), Decimal("984.00")),
    "USDT/BOB": (Decimal("10.40"), Decimal("10.70")),
    "BTC/USDT": (Decimal("94800.00"), Decimal("95200.00")),
    "ETH/USDT": (Decimal("3385.00"), Decimal("3415.00")),
}

_PCT_QUANT = Decimal("0.0001")
_PRICE_QUANT = Decimal("0.00000001")


def _build_quote(pair: str, bid: Decimal, ask: Decimal, source: str) -> PriceQuote:
    """Compute mid and spread_pct using exact Decimal arithmetic."""
    if bid <= Decimal("0") or ask <= Decimal("0"):
        raise PriceFetchError(f"Non-positive bid/ask for pair '{pair}': bid={bid}, ask={ask}.")
    if ask < bid:
        bid, ask = ask, bid
    mid = ((bid + ask) / Decimal("2")).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
    spread_pct = (((ask - bid) / mid) * Decimal("100")).quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)
    return PriceQuote(
        pair=pair,
        bid=bid,
        ask=ask,
        mid=mid,
        spread_pct=spread_pct,
        source=source,  # type: ignore[arg-type]
    )


def _normalize_pair(pair: str) -> str:
    """Normalize pair strings such as ``'usdt_ars'`` or ``'USDT-ARS'`` into ``'USDT/ARS'``."""
    cleaned = pair.strip().replace("-", "/").replace("_", "/")
    parts = [p.strip() for p in cleaned.split("/") if p.strip()]
    if len(parts) != 2:
        raise PriceFetchError(f"Invalid pair format '{pair}'. Expected 'BASE/QUOTE'.")
    base, quote = parts
    # Preserve Twin suffix casing if present, otherwise uppercase.
    base_norm = _canonical_asset(base)
    quote_norm = _canonical_asset(quote)
    return f"{base_norm}/{quote_norm}"


def _canonical_asset(symbol: str) -> str:
    upper = symbol.upper()
    for twin in TWIN_TO_FIAT:
        if upper == twin.upper():
            return twin
    return upper


class BeloPriceClient:
    """Async client for ``https://api.belo.app/public/price`` with 15s in-memory cache."""

    def __init__(
        self,
        base_url: str = BELO_PUBLIC_PRICE_URL,
        cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
        timeout_seconds: float = 8.0,
        allow_fallback: bool = True,
    ) -> None:
        self._base_url = base_url
        self._cache_ttl = cache_ttl_seconds
        self._timeout = timeout_seconds
        self._allow_fallback = allow_fallback
        self._cache: dict[str, PriceQuote] = {}
        self._cache_expires_at: float = 0.0
        self._lock = asyncio.Lock()

    def clear_cache(self) -> None:
        """Invalidate the in-memory price cache."""
        self._cache.clear()
        self._cache_expires_at = 0.0

    async def get_all_prices(self, force_refresh: bool = False) -> dict[str, PriceQuote]:
        """Return all available price quotes, refreshing the cache when expired."""
        now = time.monotonic()
        if not force_refresh and self._cache and now < self._cache_expires_at:
            return dict(self._cache)

        async with self._lock:
            now = time.monotonic()
            if not force_refresh and self._cache and now < self._cache_expires_at:
                return dict(self._cache)

            try:
                quotes = await self._fetch_from_belo_api()
            except Exception as exc:
                if not self._allow_fallback:
                    raise PriceFetchError(f"Failed to fetch prices from Belo API: {exc}") from exc
                logger.warning("Belo price API unavailable (%s); serving fallback quotes.", exc)
                quotes = self._build_fallback_quotes()

            self._cache = quotes
            self._cache_expires_at = time.monotonic() + self._cache_ttl
            return dict(self._cache)

    async def get_price(self, pair: str, force_refresh: bool = False) -> PriceQuote:
        """Return a :class:`PriceQuote` for ``pair``.

        Supports both direct Belo pairs (e.g. ``'USDT/ARS'``), Twin Stablecoin aliases
        (e.g. ``'USDT/ARGt'`` mapped to ``'USDT/ARS'``), and inverted pairs (e.g. ``'ARGt/USDT'``).
        """
        normalized = _normalize_pair(pair)
        quotes = await self.get_all_prices(force_refresh=force_refresh)

        # 1. Direct hit
        if normalized in quotes:
            return quotes[normalized]

        base, quote = normalized.split("/")

        # 2. Map Twin ticker(s) to underlying fiat code
        fiat_base = TWIN_TO_FIAT.get(base, base)
        fiat_quote = TWIN_TO_FIAT.get(quote, quote)
        fiat_pair = f"{fiat_base}/{fiat_quote}"
        if fiat_pair in quotes:
            q = quotes[fiat_pair]
            return _build_quote(normalized, q.bid, q.ask, q.source)

        # 3. Inverted pair (e.g. ARS/USDT or ARGt/USDT from USDT/ARS)
        inverted_fiat_pair = f"{fiat_quote}/{fiat_base}"
        if inverted_fiat_pair in quotes:
            q = quotes[inverted_fiat_pair]
            inv_bid = (Decimal("1") / q.ask).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
            inv_ask = (Decimal("1") / q.bid).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
            return _build_quote(normalized, inv_bid, inv_ask, q.source)

        # 4. Cross-rate via USDT (e.g. ARGt/BRAt via USDT/ARS and USDT/BRL)
        usdt_base = f"USDT/{fiat_base}"
        usdt_quote = f"USDT/{fiat_quote}"
        if usdt_base in quotes and usdt_quote in quotes:
            q_base = quotes[usdt_base]
            q_quote = quotes[usdt_quote]
            # Selling 1 base -> USDT at 1/q_base.ask -> quote at q_quote.bid
            cross_bid = (q_quote.bid / q_base.ask).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
            cross_ask = (q_quote.ask / q_base.bid).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
            source = "belo_api" if (q_base.source == "belo_api" and q_quote.source == "belo_api") else "fallback"
            return _build_quote(normalized, cross_bid, cross_ask, source)

        # 5. Fallback catalog check if live API didn't include a regional LATAM pair
        if self._allow_fallback:
            fallback = self._build_fallback_quotes()
            if fiat_pair in fallback:
                q = fallback[fiat_pair]
                return _build_quote(normalized, q.bid, q.ask, "fallback")
            if inverted_fiat_pair in fallback:
                q = fallback[inverted_fiat_pair]
                inv_bid = (Decimal("1") / q.ask).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
                inv_ask = (Decimal("1") / q.bid).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
                return _build_quote(normalized, inv_bid, inv_ask, "fallback")
            if usdt_base in fallback and usdt_quote in fallback:
                q_base = fallback[usdt_base]
                q_quote = fallback[usdt_quote]
                cross_bid = (q_quote.bid / q_base.ask).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
                cross_ask = (q_quote.ask / q_base.bid).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
                return _build_quote(normalized, cross_bid, cross_ask, "fallback")

        raise PriceFetchError(f"No price quote available for pair '{pair}'.")

    async def _fetch_from_belo_api(self) -> dict[str, PriceQuote]:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(self._base_url)
            response.raise_for_status()
            payload = response.json()

        if not isinstance(payload, list):
            raise PriceFetchError("Unexpected Belo price API payload format; expected JSON list.")

        parsed: dict[str, PriceQuote] = {}
        for item in payload:
            if not isinstance(item, dict):
                continue
            raw_pair = item.get("pairCode") or item.get("pair")
            raw_bid = item.get("bid")
            raw_ask = item.get("ask")
            if not raw_pair or raw_bid is None or raw_ask is None:
                continue
            try:
                norm_pair = _normalize_pair(str(raw_pair))
                bid = Decimal(str(raw_bid))
                ask = Decimal(str(raw_ask))
                if bid <= Decimal("0") or ask <= Decimal("0"):
                    continue
                parsed[norm_pair] = _build_quote(norm_pair, bid, ask, source="belo_api")
            except (InvalidOperation, PriceFetchError, ValueError):
                continue

        if not parsed:
            raise PriceFetchError("Belo price API returned zero parseable quotes.")
        return parsed

    @staticmethod
    def _build_fallback_quotes() -> dict[str, PriceQuote]:
        return {
            pair: _build_quote(pair, bid, ask, source="fallback")
            for pair, (bid, ask) in _FALLBACK_QUOTES.items()
        }
