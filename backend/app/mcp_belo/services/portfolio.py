"""Read-only portfolio service for balances, live quotes, and DeFi protocol availability."""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import Any

from web3 import AsyncHTTPProvider, AsyncWeb3, Web3

from ..abis.erc20 import ERC20_ABI
from ..client.mcp_client import BeloMCPClient
from ..client.price_client import BeloPriceClient
from ..config.networks import get_network
from ..config.protocols import (
    CURVE_ARBITRUM_POOLS,
    LAYERZERO_ARGT_BRIDGE_ADAPTERS,
    LAYERZERO_OFT_SUPPORTED_TOKEN,
    MORPHO_ARBITRUM_VAULTS,
)
from ..config.tokens import TWIN_DECIMALS, get_token_info, normalize_ticker
from ..schemas.models import PriceQuote, TokenBalance

logger = logging.getLogger(__name__)

_WEI_SCALE = Decimal(10) ** TWIN_DECIMALS


class PortfolioService:
    """Read-only aggregation layer for Twin Stablecoins on-chain and Belo custodial state."""

    def __init__(
        self,
        price_client: BeloPriceClient | None = None,
        mcp_client: BeloMCPClient | None = None,
    ) -> None:
        self.price_client = price_client or BeloPriceClient()
        self.mcp_client = mcp_client or BeloMCPClient()

    async def get_onchain_balance(
        self,
        ticker: str,
        chain: str,
        wallet_address: str,
        use_mock_fallback: bool = True,
    ) -> TokenBalance:
        """Query an ERC-20 Twin Stablecoin balance scoped by ``(ticker, chain)`` via Web3."""
        token = get_token_info(ticker, chain)
        network = get_network(token.chain)
        checksum_wallet = Web3.to_checksum_address(wallet_address)

        try:
            w3 = AsyncWeb3(AsyncHTTPProvider(network.rpc_url))
            contract = w3.eth.contract(address=token.address, abi=ERC20_ABI)
            balance_raw = int(await contract.functions.balanceOf(checksum_wallet).call())
        except Exception as exc:
            if not use_mock_fallback:
                raise
            logger.warning(
                "RPC balanceOf failed for (%s, %s) on %s (%s); returning 0 fallback.",
                token.ticker,
                token.chain,
                network.rpc_url,
                exc,
            )
            balance_raw = 0

        balance_formatted = Decimal(balance_raw) / _WEI_SCALE
        return TokenBalance(
            ticker=token.ticker,
            chain=token.chain,
            contract_address=str(token.address),
            balance_raw=balance_raw,
            balance_formatted=balance_formatted,
        )

    async def get_mcp_balances(self) -> list[TokenBalance]:
        """Fetch custodial and linked balances exposed by the Belo MCP server."""
        raw_balances = await self.mcp_client.get_balances()
        results: list[TokenBalance] = []
        for entry in raw_balances:
            ticker = str(entry.get("currency", "")).strip()
            chain = str(entry.get("chain", "belo_custodial")).strip().lower()
            raw_amount = str(entry.get("available", "0"))
            try:
                formatted = Decimal(raw_amount)
            except InvalidOperation:
                formatted = Decimal("0")

            contract_address = "belo_custodial"
            try:
                token_info = get_token_info(ticker, chain)
                contract_address = str(token_info.address)
                ticker = token_info.ticker
            except Exception:
                pass

            balance_raw = int((formatted * _WEI_SCALE).to_integral_value())
            results.append(
                TokenBalance(
                    ticker=ticker,
                    chain=chain,
                    contract_address=contract_address,
                    balance_raw=max(balance_raw, 0),
                    balance_formatted=max(formatted, Decimal("0")),
                )
            )
        return results

    async def get_quote(self, pair: str, force_refresh: bool = False) -> PriceQuote:
        """Fetch the latest normalized :class:`PriceQuote` from Belo."""
        return await self.price_client.get_price(pair, force_refresh=force_refresh)

    def get_protocol_availability(self, ticker: str, chain: str) -> dict[str, Any]:
        """Inspect Curve, Morpho, and LayerZero V2 OFT availability for ``(ticker, chain)``."""
        token = get_token_info(ticker, chain)
        network = get_network(token.chain)

        curve_pool = (
            str(CURVE_ARBITRUM_POOLS[token.ticker])
            if token.chain == "arbitrum" and token.ticker in CURVE_ARBITRUM_POOLS
            else None
        )
        morpho_vault = (
            str(MORPHO_ARBITRUM_VAULTS[token.ticker])
            if token.chain == "arbitrum" and token.ticker in MORPHO_ARBITRUM_VAULTS
            else None
        )
        bridge_adapter = (
            str(LAYERZERO_ARGT_BRIDGE_ADAPTERS[token.chain])
            if token.ticker == LAYERZERO_OFT_SUPPORTED_TOKEN
            and token.chain in LAYERZERO_ARGT_BRIDGE_ADAPTERS
            else None
        )

        return {
            "ticker": token.ticker,
            "chain": token.chain,
            "chain_id": network.chain_id,
            "token_address": str(token.address),
            "decimals": token.decimals,
            "curve_pool_usdt0": curve_pool,
            "morpho_vault": morpho_vault,
            "layerzero_oft_adapter": bridge_adapter,
            "layerzero_eid": network.layerzero_eid,
            "bridge_supported_destinations": (
                sorted(c for c in LAYERZERO_ARGT_BRIDGE_ADAPTERS if c != token.chain)
                if bridge_adapter is not None
                else []
            ),
        }
