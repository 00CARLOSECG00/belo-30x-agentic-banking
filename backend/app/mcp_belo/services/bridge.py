"""LayerZero V2 OFT bridge service for cross-chain ARGt transfers."""

from __future__ import annotations

import logging
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from typing import Any

from web3 import AsyncHTTPProvider, AsyncWeb3, Web3

from ..abis.bridge_adapter import TWIN_BRIDGE_ADAPTER_ABI
from ..abis.erc20 import ERC20_ABI
from ..config.networks import get_network
from ..config.protocols import LAYERZERO_OFT_SUPPORTED_TOKEN, get_bridge_adapter
from ..config.tokens import TWIN_DECIMALS, get_token_address, normalize_ticker
from ..exceptions import UnsupportedRouteError

logger = logging.getLogger(__name__)

_WEI_FACTOR = Decimal(10) ** TWIN_DECIMALS
_BPS_DIVISOR = Decimal("10000")

# Conservative fallback LayerZero V2 native messaging fees in native token wei
# when RPC quoteSend is unavailable or running in offline mock mode.
_FALLBACK_NATIVE_FEE_WEI: dict[str, int] = {
    "arbitrum": 180_000_000_000_000,   # 0.00018 ETH (~$0.60)
    "base": 150_000_000_000_000,       # 0.00015 ETH (~$0.50)
    "polygon": 1_500_000_000_000_000_000,  # 1.5 POL (~$0.65)
    "ethereum": 1_200_000_000_000_000, # 0.0012 ETH (~$4.00)
}

_FALLBACK_NATIVE_USD_PRICE: dict[str, Decimal] = {
    "ETH": Decimal("3400.00"),
    "POL": Decimal("0.45"),
    "AVAX": Decimal("38.00"),
}


def address_to_bytes32(evm_address: str) -> bytes:
    """Convert an EVM address (``0x...``) to a left zero-padded 32-byte value."""
    checksum = Web3.to_checksum_address(evm_address)
    hex_body = checksum[2:].lower()
    padded_hex = hex_body.rjust(64, "0")
    return bytes.fromhex(padded_hex)


def amount_to_wei_18(amount: Decimal) -> int:
    """Convert a positive ``Decimal`` token amount into 18-decimal base units (wei)."""
    if isinstance(amount, float):
        raise TypeError("Float values are forbidden; provide Decimal.")
    if amount <= Decimal("0"):
        raise ValueError("Bridge amount must be strictly greater than zero.")
    return int((amount * _WEI_FACTOR).to_integral_value(rounding=ROUND_DOWN))


class BridgeService:
    """Builds and quotes LayerZero V2 OFT bridge operations for ``ARGt``."""

    def __init__(self, mock_mode: bool = True) -> None:
        self.mock_mode = mock_mode

    @staticmethod
    def _encode_contract_call(contract: Any, fn_name: str, args: list[Any]) -> str:
        """Encode ABI calldata compatibly across web3.py v6 (encodeABI) and v7+ (encode_abi)."""
        if hasattr(contract, "encode_abi"):
            return str(contract.encode_abi(fn_name, args=args))
        return str(contract.encodeABI(fn_name=fn_name, args=args))

    def validate_bridge_route(
        self,
        ticker: str,
        source_chain: str,
        destination_chain: str,
    ) -> tuple[str, str, str]:
        """Validate that ``ticker`` is ``ARGt`` and both chains support LayerZero V2 OFT.

        Raises:
            UnsupportedRouteError: If token is not ``ARGt``, chains match, or either chain
                lacks a LayerZero EID / OFT bridge adapter.
        """
        canonical = normalize_ticker(ticker)
        if canonical != LAYERZERO_OFT_SUPPORTED_TOKEN:
            raise UnsupportedRouteError(
                f"Bridge is only active for '{LAYERZERO_OFT_SUPPORTED_TOKEN}', not '{canonical}'."
            )

        src = source_chain.strip().lower()
        dst = destination_chain.strip().lower()
        if src == dst:
            raise UnsupportedRouteError(
                f"Source and destination chains must differ for bridging (both '{src}')."
            )

        src_net = get_network(src)
        dst_net = get_network(dst)
        if src_net.layerzero_eid is None or dst_net.layerzero_eid is None:
            raise UnsupportedRouteError(
                f"LayerZero EID not configured for route '{src}' -> '{dst}'."
            )

        # Validate bridge adapters exist on both sides
        get_bridge_adapter(canonical, src)
        get_bridge_adapter(canonical, dst)
        return canonical, src, dst

    def build_send_param(
        self,
        destination_chain: str,
        recipient_address: str,
        amount: Decimal,
        slippage_bps: int = 50,
    ) -> dict[str, Any]:
        """Construct the exact LayerZero V2 OFT ``_sendParam`` tuple structure."""
        if slippage_bps < 0 or slippage_bps > 1000:
            raise ValueError("slippage_bps must be between 0 and 1000 (0% - 10%).")

        dst_net = get_network(destination_chain)
        if dst_net.layerzero_eid is None:
            raise UnsupportedRouteError(
                f"Destination chain '{destination_chain}' has no LayerZero EID."
            )

        amount_ld = amount_to_wei_18(amount)
        min_factor = (_BPS_DIVISOR - Decimal(slippage_bps)) / _BPS_DIVISOR
        min_amount_ld = int((Decimal(amount_ld) * min_factor).to_integral_value(rounding=ROUND_DOWN))

        return {
            "dstEid": dst_net.layerzero_eid,
            "to": address_to_bytes32(recipient_address),
            "amountLD": amount_ld,
            "minAmountLD": min_amount_ld,
            "extraOptions": b"",
            "composeMsg": b"",
            "oftCmd": b"",
        }

    async def quote_send(
        self,
        ticker: str,
        source_chain: str,
        destination_chain: str,
        recipient_address: str,
        amount: Decimal,
        slippage_bps: int = 50,
    ) -> dict[str, Any]:
        """Estimate LayerZero V2 ``nativeFee`` and ``lzTokenFee`` via ``quoteSend``."""
        canonical, src, dst = self.validate_bridge_route(ticker, source_chain, destination_chain)
        src_net = get_network(src)
        adapter_address = get_bridge_adapter(canonical, src)
        send_param = self.build_send_param(dst, recipient_address, amount, slippage_bps=slippage_bps)

        native_fee_wei: int
        lz_token_fee_wei: int = 0
        quote_source: str = "fallback_estimate"

        if not self.mock_mode:
            try:
                w3 = AsyncWeb3(AsyncHTTPProvider(src_net.rpc_url))
                contract = w3.eth.contract(address=adapter_address, abi=TWIN_BRIDGE_ADAPTER_ABI)
                fee_tuple = await contract.functions.quoteSend(send_param, False).call()
                native_fee_wei = int(fee_tuple[0])
                lz_token_fee_wei = int(fee_tuple[1])
                quote_source = "onchain_quoteSend"
            except Exception as exc:
                logger.warning(
                    "quoteSend RPC call failed on %s (%s); using fallback fee estimate.",
                    src,
                    exc,
                )
                native_fee_wei = _FALLBACK_NATIVE_FEE_WEI.get(src, 200_000_000_000_000)
        else:
            native_fee_wei = _FALLBACK_NATIVE_FEE_WEI.get(src, 200_000_000_000_000)

        native_fee_formatted = Decimal(native_fee_wei) / _WEI_FACTOR
        native_usd_price = _FALLBACK_NATIVE_USD_PRICE.get(src_net.native_symbol, Decimal("1.00"))
        estimated_fee_usd = (native_fee_formatted * native_usd_price).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        return {
            "ticker": canonical,
            "source_chain": src,
            "destination_chain": dst,
            "source_adapter": str(adapter_address),
            "destination_eid": send_param["dstEid"],
            "native_fee_wei": native_fee_wei,
            "lz_token_fee_wei": lz_token_fee_wei,
            "native_symbol": src_net.native_symbol,
            "native_fee_formatted": native_fee_formatted,
            "estimated_fee_usd": estimated_fee_usd,
            "quote_source": quote_source,
            "send_param": {
                **send_param,
                "to_hex": "0x" + send_param["to"].hex(),
            },
        }

    async def prepare_bridge_sequence(
        self,
        ticker: str,
        source_chain: str,
        destination_chain: str,
        recipient_address: str,
        refund_address: str,
        amount: Decimal,
        slippage_bps: int = 50,
    ) -> dict[str, Any]:
        """Prepare the full two-transaction ``approve -> send`` sequence for ``ARGt`` bridging."""
        canonical, src, dst = self.validate_bridge_route(ticker, source_chain, destination_chain)
        token_address = get_token_address(canonical, src)
        adapter_address = get_bridge_adapter(canonical, src)
        checksum_refund = Web3.to_checksum_address(refund_address)

        quote = await self.quote_send(
            ticker=canonical,
            source_chain=src,
            destination_chain=dst,
            recipient_address=recipient_address,
            amount=amount,
            slippage_bps=slippage_bps,
        )
        send_param = self.build_send_param(dst, recipient_address, amount, slippage_bps=slippage_bps)
        fee_struct = {
            "nativeFee": quote["native_fee_wei"],
            "lzTokenFee": quote["lz_token_fee_wei"],
        }

        # Use an offline Web3 instance solely to encode ABI calldata without touching RPC.
        offline_w3 = Web3()
        erc20_contract = offline_w3.eth.contract(address=token_address, abi=ERC20_ABI)
        adapter_contract = offline_w3.eth.contract(
            address=adapter_address, abi=TWIN_BRIDGE_ADAPTER_ABI
        )

        approve_data = self._encode_contract_call(
            erc20_contract, "approve", [adapter_address, send_param["amountLD"]]
        )
        send_data = self._encode_contract_call(
            adapter_contract, "send", [send_param, fee_struct, checksum_refund]
        )

        return {
            "protocol": "LayerZero V2 OFT",
            "ticker": canonical,
            "source_chain": src,
            "destination_chain": dst,
            "quote": quote,
            "transactions": [
                {
                    "sequence": 1,
                    "action": "approve",
                    "to": str(token_address),
                    "value": 0,
                    "data": approve_data,
                    "summary": f"Approve {adapter_address} to spend {amount} {canonical} on {src}",
                },
                {
                    "sequence": 2,
                    "action": "send",
                    "to": str(adapter_address),
                    "value": quote["native_fee_wei"],
                    "data": send_data,
                    "summary": (
                        f"Bridge {amount} {canonical} from {src} to {dst} "
                        f"(dstEid={send_param['dstEid']})"
                    ),
                },
            ],
        }
