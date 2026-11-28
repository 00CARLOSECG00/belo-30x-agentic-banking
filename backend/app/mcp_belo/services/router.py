"""Multi-venue routing engine comparing Belo direct swaps, Curve pools, LayerZero bridge, and Morpho vaults."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from ..client.price_client import BeloPriceClient, TWIN_TO_FIAT
from ..config.networks import get_network
from ..config.protocols import (
    CURVE_ARBITRUM_POOLS,
    LAYERZERO_ARGT_BRIDGE_ADAPTERS,
    LAYERZERO_OFT_SUPPORTED_TOKEN,
    MORPHO_ARBITRUM_VAULTS,
    get_curve_pool,
    get_morpho_vault,
)
from ..config.tokens import SUPPORTED_TWIN_TICKERS, get_token_address, normalize_ticker
from ..exceptions import UnsupportedRouteError
from ..schemas.models import RouteOption, RouteStep
from .bridge import BridgeService

_HUNDRED = Decimal("100")
_PCT_QUANT = Decimal("0.0001")
_OUT_QUANT = Decimal("0.000001")
_USD_QUANT = Decimal("0.01")

# Protocol fee constants (strictly Decimal)
_CURVE_SWAP_FEE_PCT = Decimal("0.04")        # 4 bps Curve stable/FX pool fee
_ARBITRUM_GAS_USD = Decimal("0.15")          # Typical L2 swap gas on Arbitrum
_MORPHO_DEPOSIT_GAS_USD = Decimal("0.12")    # Typical L2 ERC-4626 vault deposit gas
_BELO_WITHDRAW_FEE_USD = Decimal("0.80")     # Custodial off-ramp / on-chain withdrawal fee
_BELO_INTERNAL_FEE_USD = Decimal("0.00")     # Internal Belo transfer/swap fixed fee


def _is_usd_stable(symbol: str) -> bool:
    return symbol.strip().upper() in {"USDT", "USDT0", "USDC", "USD"}


def _is_twin(symbol: str) -> bool:
    return symbol.strip().upper() in {t.upper() for t in SUPPORTED_TWIN_TICKERS}


class RoutingService:
    """Evaluates candidate execution routes and recommends the lowest net-cost path."""

    def __init__(
        self,
        price_client: BeloPriceClient | None = None,
        bridge_service: BridgeService | None = None,
    ) -> None:
        self.price_client = price_client or BeloPriceClient()
        self.bridge_service = bridge_service or BridgeService(mock_mode=True)

    async def find_routes(
        self,
        from_token: str,
        to_token: str,
        amount: Decimal,
        source_chain: str = "arbitrum",
        destination_chain: str | None = None,
        recipient_address: str = "0x000000000000000000000000000000000000dEaD",
        include_vault_deposit: bool = False,
    ) -> list[RouteOption]:
        """Compare at least 2 candidate routes and mark the lowest net-cost route as recommended.

        Supported scenarios:
        - Conversion between USD stablecoin (``USDT``/``USDT0``/``USDC``) and a Twin Stablecoin
          (e.g. ``ARGt``, ``BRAt``, ``COLt``) comparing Belo Direct vs. Curve Arbitrum pool.
        - Cross-chain movement of ``ARGt`` comparing LayerZero V2 OFT bridge vs. Belo custodial routing.
        - Optional Morpho Vault deposit appended on Arbitrum when ``include_vault_deposit=True``.
        """
        if isinstance(amount, float):
            raise TypeError("Float values are forbidden; pass Decimal.")
        if amount <= Decimal("0"):
            raise UnsupportedRouteError("Routing amount must be strictly positive.")

        src_chain = get_network(source_chain).name
        dst_chain = get_network(destination_chain or src_chain).name

        src_asset = normalize_ticker(from_token) if _is_twin(from_token) else from_token.strip().upper()
        dst_asset = normalize_ticker(to_token) if _is_twin(to_token) else to_token.strip().upper()

        # Case 1: Pure cross-chain bridge of the same Twin token
        if src_asset == dst_asset:
            if src_chain == dst_chain:
                raise UnsupportedRouteError(
                    f"Source and destination token ({src_asset}) and chain ({src_chain}) are identical."
                )
            return await self._quote_cross_chain_same_asset(
                ticker=src_asset,
                amount=amount,
                source_chain=src_chain,
                destination_chain=dst_chain,
                recipient_address=recipient_address,
            )

        # Case 2: Asset conversion (optionally followed by cross-chain ARGt bridge or Morpho deposit)
        return await self._quote_conversion_routes(
            from_token=src_asset,
            to_token=dst_asset,
            amount=amount,
            source_chain=src_chain,
            destination_chain=dst_chain,
            recipient_address=recipient_address,
            include_vault_deposit=include_vault_deposit,
        )

    async def _quote_cross_chain_same_asset(
        self,
        ticker: str,
        amount: Decimal,
        source_chain: str,
        destination_chain: str,
        recipient_address: str,
    ) -> list[RouteOption]:
        if ticker != LAYERZERO_OFT_SUPPORTED_TOKEN:
            raise UnsupportedRouteError(
                f"Cross-chain bridge is only supported for '{LAYERZERO_OFT_SUPPORTED_TOKEN}', "
                f"not '{ticker}'."
            )
        if (
            source_chain not in LAYERZERO_ARGT_BRIDGE_ADAPTERS
            or destination_chain not in LAYERZERO_ARGT_BRIDGE_ADAPTERS
        ):
            raise UnsupportedRouteError(
                f"LayerZero bridge route '{source_chain}' -> '{destination_chain}' is not supported."
            )

        # Estimate USD notional via Belo quote (USDT/ARGt)
        quote = await self.price_client.get_price(f"USDT/{ticker}")
        notional_usd = (amount / quote.mid).quantize(_USD_QUANT, rounding=ROUND_HALF_UP)
        if notional_usd <= Decimal("0"):
            notional_usd = Decimal("0.01")

        lz_quote = await self.bridge_service.quote_send(
            ticker=ticker,
            source_chain=source_chain,
            destination_chain=destination_chain,
            recipient_address=recipient_address,
            amount=amount,
        )
        lz_fee_usd = Decimal(str(lz_quote["estimated_fee_usd"]))
        lz_cost_pct = ((lz_fee_usd / notional_usd) * _HUNDRED).quantize(
            _PCT_QUANT, rounding=ROUND_HALF_UP
        )

        # Route 1: Direct LayerZero V2 OFT bridge
        lz_route = RouteOption(
            route_id=f"lz_oft_{ticker}_{source_chain}_to_{destination_chain}",
            description=(
                f"Bridge {amount} {ticker} directly from {source_chain} to {destination_chain} "
                f"via LayerZero V2 OFT"
            ),
            steps=[
                RouteStep(
                    step_type="BRIDGE_LZ",
                    protocol="LayerZero V2 OFT",
                    chain=source_chain,
                    from_token=ticker,
                    to_token=ticker,
                    estimated_fee_usd=lz_fee_usd,
                    details={
                        "destination_chain": destination_chain,
                        "destination_eid": lz_quote["destination_eid"],
                        "source_adapter": lz_quote["source_adapter"],
                        "native_fee_wei": lz_quote["native_fee_wei"],
                        "recipient": recipient_address,
                    },
                )
            ],
            total_cost_pct=lz_cost_pct,
            estimated_output=amount.quantize(_OUT_QUANT, rounding=ROUND_HALF_UP),
            is_recommended=False,
        )

        # Route 2: Custodial Belo relay (deposit on source_chain -> withdraw on destination_chain)
        belo_relay_fee_usd = (_BELO_WITHDRAW_FEE_USD + _ARBITRUM_GAS_USD).quantize(
            _USD_QUANT, rounding=ROUND_HALF_UP
        )
        belo_relay_cost_pct = ((belo_relay_fee_usd / notional_usd) * _HUNDRED).quantize(
            _PCT_QUANT, rounding=ROUND_HALF_UP
        )
        belo_output = max(
            Decimal("0"),
            (amount - (belo_relay_fee_usd * quote.mid)).quantize(_OUT_QUANT, rounding=ROUND_HALF_UP),
        )
        belo_route = RouteOption(
            route_id=f"belo_custodial_relay_{ticker}_{source_chain}_to_{destination_chain}",
            description=(
                f"Route {amount} {ticker} from {source_chain} to {destination_chain} via Belo custodial hub"
            ),
            steps=[
                RouteStep(
                    step_type="DIRECT_TRANSFER",
                    protocol="Belo Custodial",
                    chain=source_chain,
                    from_token=ticker,
                    to_token=ticker,
                    estimated_fee_usd=belo_relay_fee_usd,
                    details={
                        "destination_chain": destination_chain,
                        "recipient": recipient_address,
                        "settlement": "custodial_withdraw",
                    },
                )
            ],
            total_cost_pct=belo_relay_cost_pct,
            estimated_output=belo_output,
            is_recommended=False,
        )

        return self._mark_recommended([lz_route, belo_route])

    async def _quote_conversion_routes(
        self,
        from_token: str,
        to_token: str,
        amount: Decimal,
        source_chain: str,
        destination_chain: str,
        recipient_address: str,
        include_vault_deposit: bool,
    ) -> list[RouteOption]:
        pair = f"{from_token}/{to_token}"
        quote = await self.price_client.get_price(pair)

        # Estimate USD notional of input amount
        if _is_usd_stable(from_token):
            notional_usd = amount
        elif _is_usd_stable(to_token):
            notional_usd = amount * quote.mid
        else:
            usd_quote = await self.price_client.get_price(f"{from_token}/USDT")
            notional_usd = amount * usd_quote.mid

        if notional_usd <= Decimal("0"):
            notional_usd = Decimal("0.01")

        needs_bridge = source_chain != destination_chain
        if needs_bridge and to_token != LAYERZERO_OFT_SUPPORTED_TOKEN:
            raise UnsupportedRouteError(
                f"Cross-chain settlement to '{destination_chain}' requires bridging '{to_token}', "
                f"but LayerZero V2 OFT is only active for '{LAYERZERO_OFT_SUPPORTED_TOKEN}'."
            )

        candidates: list[RouteOption] = []

        # --- Candidate A: Belo Direct Swap (custodial liquidity) ---
        # Execution at Belo bid price (effectively paying half-spread vs mid).
        belo_half_spread_pct = (quote.spread_pct / Decimal("2")).quantize(
            _PCT_QUANT, rounding=ROUND_HALF_UP
        )
        belo_fixed_fee_usd = _BELO_WITHDRAW_FEE_USD if needs_bridge else _BELO_INTERNAL_FEE_USD
        belo_fixed_pct = ((belo_fixed_fee_usd / notional_usd) * _HUNDRED).quantize(
            _PCT_QUANT, rounding=ROUND_HALF_UP
        )
        belo_total_cost_pct = (belo_half_spread_pct + belo_fixed_pct).quantize(
            _PCT_QUANT, rounding=ROUND_HALF_UP
        )
        belo_gross_output = amount * quote.bid
        belo_fee_in_out_asset = (
            (belo_fixed_fee_usd * quote.mid) if _is_usd_stable(from_token) else belo_fixed_fee_usd
        )
        belo_net_output = max(
            Decimal("0"),
            (belo_gross_output - belo_fee_in_out_asset).quantize(_OUT_QUANT, rounding=ROUND_HALF_UP),
        )

        belo_steps: list[RouteStep] = [
            RouteStep(
                step_type="DIRECT_TRANSFER",
                protocol="Belo App Liquidity",
                chain="belo_custodial",
                from_token=from_token,
                to_token=to_token,
                estimated_fee_usd=belo_fixed_fee_usd,
                details={
                    "pair": quote.pair,
                    "execution_rate": str(quote.bid),
                    "mid_rate": str(quote.mid),
                    "spread_pct": str(quote.spread_pct),
                    "price_source": quote.source,
                    "destination_chain": destination_chain,
                },
            )
        ]

        candidates.append(
            RouteOption(
                route_id=f"belo_direct_{from_token}_to_{to_token}_{destination_chain}",
                description=(
                    f"Direct conversion {from_token} -> {to_token} via Belo liquidity "
                    f"(source: {quote.source})"
                ),
                steps=belo_steps,
                total_cost_pct=belo_total_cost_pct,
                estimated_output=belo_net_output,
                is_recommended=False,
            )
        )

        # --- Candidate B: Curve Pool on Arbitrum (+ optional LayerZero ARGt bridge / Morpho Vault) ---
        twin_leg: str | None = None
        if _is_twin(to_token) and _is_usd_stable(from_token):
            twin_leg = to_token
        elif _is_twin(from_token) and _is_usd_stable(to_token):
            twin_leg = from_token

        if twin_leg is not None and twin_leg in CURVE_ARBITRUM_POOLS:
            pool_address = get_curve_pool(twin_leg, "arbitrum")
            twin_address = get_token_address(twin_leg, "arbitrum")

            curve_steps: list[RouteStep] = [
                RouteStep(
                    step_type="SWAP_CURVE",
                    protocol="Curve Finance (Arbitrum)",
                    chain="arbitrum",
                    from_token=from_token,
                    to_token=to_token,
                    estimated_fee_usd=_ARBITRUM_GAS_USD,
                    details={
                        "pool_address": str(pool_address),
                        "twin_token_address": str(twin_address),
                        "pool_pair": f"{twin_leg}/USDT0",
                        "pool_fee_pct": str(_CURVE_SWAP_FEE_PCT),
                        "reference_mid_rate": str(quote.mid),
                    },
                )
            ]

            total_fee_usd = _ARBITRUM_GAS_USD
            total_pct = _CURVE_SWAP_FEE_PCT + (
                (_ARBITRUM_GAS_USD / notional_usd) * _HUNDRED
            )

            curve_output_before_bridge = amount * quote.mid * (
                Decimal("1") - (_CURVE_SWAP_FEE_PCT / _HUNDRED)
            )

            # Optional LayerZero V2 OFT bridge step if destination chain != arbitrum
            if destination_chain != "arbitrum" and to_token == LAYERZERO_OFT_SUPPORTED_TOKEN:
                lz_quote = await self.bridge_service.quote_send(
                    ticker=to_token,
                    source_chain="arbitrum",
                    destination_chain=destination_chain,
                    recipient_address=recipient_address,
                    amount=curve_output_before_bridge.quantize(_OUT_QUANT, rounding=ROUND_HALF_UP),
                )
                lz_fee_usd = Decimal(str(lz_quote["estimated_fee_usd"]))
                total_fee_usd += lz_fee_usd
                total_pct += (lz_fee_usd / notional_usd) * _HUNDRED
                curve_steps.append(
                    RouteStep(
                        step_type="BRIDGE_LZ",
                        protocol="LayerZero V2 OFT",
                        chain="arbitrum",
                        from_token=to_token,
                        to_token=to_token,
                        estimated_fee_usd=lz_fee_usd,
                        details={
                            "destination_chain": destination_chain,
                            "destination_eid": lz_quote["destination_eid"],
                            "source_adapter": lz_quote["source_adapter"],
                            "native_fee_wei": lz_quote["native_fee_wei"],
                            "recipient": recipient_address,
                        },
                    )
                )

            # Optional Morpho Vault deposit on Arbitrum
            if (
                include_vault_deposit
                and destination_chain == "arbitrum"
                and to_token in MORPHO_ARBITRUM_VAULTS
            ):
                vault_address = get_morpho_vault(to_token, "arbitrum")
                total_fee_usd += _MORPHO_DEPOSIT_GAS_USD
                total_pct += (_MORPHO_DEPOSIT_GAS_USD / notional_usd) * _HUNDRED
                curve_steps.append(
                    RouteStep(
                        step_type="VAULT_DEPOSIT",
                        protocol="Morpho Vault (Arbitrum)",
                        chain="arbitrum",
                        from_token=to_token,
                        to_token=f"m{to_token}",
                        estimated_fee_usd=_MORPHO_DEPOSIT_GAS_USD,
                        details={
                            "vault_address": str(vault_address),
                            "underlying_token": str(get_token_address(to_token, "arbitrum")),
                            "third_party_protocol": True,
                        },
                    )
                )

            curve_total_cost_pct = total_pct.quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)
            curve_net_output = curve_output_before_bridge.quantize(
                _OUT_QUANT, rounding=ROUND_HALF_UP
            )

            desc = f"On-chain swap {from_token} -> {to_token} via Curve {twin_leg}/USDT0 on Arbitrum"
            if destination_chain != "arbitrum":
                desc += f" + LayerZero V2 bridge to {destination_chain}"
            if include_vault_deposit and destination_chain == "arbitrum":
                desc += " + Morpho Vault deposit"

            candidates.append(
                RouteOption(
                    route_id=f"curve_arb_{from_token}_to_{to_token}_{destination_chain}",
                    description=desc,
                    steps=curve_steps,
                    total_cost_pct=curve_total_cost_pct,
                    estimated_output=curve_net_output,
                    is_recommended=False,
                )
            )
        else:
            # Twin-to-Twin conversion via two-hop Curve Arbitrum (from_token -> USDT0 -> to_token)
            if _is_twin(from_token) and _is_twin(to_token):
                pool_in = get_curve_pool(from_token, "arbitrum")
                pool_out = get_curve_pool(to_token, "arbitrum")
                two_hop_fee_pct = _CURVE_SWAP_FEE_PCT * Decimal("2")
                two_hop_gas_usd = _ARBITRUM_GAS_USD * Decimal("2")
                total_pct = (
                    two_hop_fee_pct + ((two_hop_gas_usd / notional_usd) * _HUNDRED)
                ).quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)
                est_out = (
                    amount * quote.mid * (Decimal("1") - (two_hop_fee_pct / _HUNDRED))
                ).quantize(_OUT_QUANT, rounding=ROUND_HALF_UP)
                candidates.append(
                    RouteOption(
                        route_id=f"curve_arb_2hop_{from_token}_to_{to_token}",
                        description=(
                            f"Two-hop Curve swap on Arbitrum: {from_token} -> USDT0 -> {to_token}"
                        ),
                        steps=[
                            RouteStep(
                                step_type="SWAP_CURVE",
                                protocol="Curve Finance (Arbitrum)",
                                chain="arbitrum",
                                from_token=from_token,
                                to_token="USDT0",
                                estimated_fee_usd=_ARBITRUM_GAS_USD,
                                details={"pool_address": str(pool_in)},
                            ),
                            RouteStep(
                                step_type="SWAP_CURVE",
                                protocol="Curve Finance (Arbitrum)",
                                chain="arbitrum",
                                from_token="USDT0",
                                to_token=to_token,
                                estimated_fee_usd=_ARBITRUM_GAS_USD,
                                details={"pool_address": str(pool_out)},
                            ),
                        ],
                        total_cost_pct=total_pct,
                        estimated_output=est_out,
                        is_recommended=False,
                    )
                )

        if len(candidates) < 2:
            raise UnsupportedRouteError(
                f"Unable to construct at least 2 candidate routes for {from_token} -> {to_token}."
            )

        return self._mark_recommended(candidates)

    @staticmethod
    def _mark_recommended(options: list[RouteOption]) -> list[RouteOption]:
        """Mark the single lowest net-cost route as ``is_recommended=True``."""
        best = min(options, key=lambda opt: (opt.total_cost_pct, -opt.estimated_output))
        return [
            opt.model_copy(update={"is_recommended": opt.route_id == best.route_id})
            for opt in options
        ]
