"""DeFi protocol registries: Curve pools, Morpho vaults, and LayerZero V2 OFT adapters."""

from __future__ import annotations

from eth_typing import ChecksumAddress
from web3 import Web3

from ..exceptions import UnsupportedRouteError
from .tokens import normalize_ticker

# Curve pools on Arbitrum paired against USDT0.
CURVE_ARBITRUM_POOLS: dict[str, ChecksumAddress] = {
    "ARGt": Web3.to_checksum_address("0x356d349da9add7efb56a35fab939a2c6d852f853"),
    "BRAt": Web3.to_checksum_address("0xeef48df5f1c509cd9730774b4e8a4464626ef8d5"),
    "COLt": Web3.to_checksum_address("0x7d2dffa9e903b8377c96196da424c7965b06bcc3"),
    "PERt": Web3.to_checksum_address("0x41af8cc0811dd07f167752b821cf5b11dba7ca85"),
    "MEXt": Web3.to_checksum_address("0x6edbf3ada7b6d9524c3248955538d573aae449cf"),
    "CHLt": Web3.to_checksum_address("0xa087f05ecd245476d7844f6eab28d98724696ac2"),
    "BOLt": Web3.to_checksum_address("0x9c7809c813bcc67e288c56d5ce5e0225996bfcd2"),
}

# Morpho Vaults on Arbitrum (third-party yield protocol).
MORPHO_ARBITRUM_VAULTS: dict[str, ChecksumAddress] = {
    "ARGt": Web3.to_checksum_address("0x9Dd3F844747AB78d616BF76DB92756E17A064aDD"),
    "BRAt": Web3.to_checksum_address("0x207396cbe2f6f50670eaa69584c9f723924c7fe9"),
    "COLt": Web3.to_checksum_address("0x596FD4C6cAb1aeBCe2a847773Ca87F24349D0c56"),
    "PERt": Web3.to_checksum_address("0x5eD1aeFACb3B6CCC3F924B1d8915754Ed780266F"),
    "MEXt": Web3.to_checksum_address("0x3046bc254bD2269eC5C3478692be619441Bb11A5"),
    "CHLt": Web3.to_checksum_address("0xb5cd19e8e884e8e0e6dD8eDF54C172BD865A7BAd"),
    "BOLt": Web3.to_checksum_address("0x8dE92AFea0266A67c451b5AD1318bc0A9d834a7E"),
}

# LayerZero V2 OFT Bridge Adapters — active exclusively for ARGt.
LAYERZERO_OFT_SUPPORTED_TOKEN: str = "ARGt"

LAYERZERO_ARGT_BRIDGE_ADAPTERS: dict[str, ChecksumAddress] = {
    "arbitrum": Web3.to_checksum_address("0x4821FBf47B261F0D52Ba0F941CF67b8648f82691"),
    "base": Web3.to_checksum_address("0xe80Af1d12426dB4394b147e04f179a38e7C5Dfe7"),
    "polygon": Web3.to_checksum_address("0xD70ad085684b2A9f4B5d54D7BDB2ecA37a273216"),
    "ethereum": Web3.to_checksum_address("0x5Eaa8760c3290eb78A2BE5E33b6696bE42e47DD9"),
}


def get_curve_pool(ticker: str, chain: str = "arbitrum") -> ChecksumAddress:
    """Return the Curve ``<TOKEN>/USDT0`` pool address on Arbitrum."""
    normalized_chain = chain.strip().lower()
    if normalized_chain != "arbitrum":
        raise UnsupportedRouteError(
            f"Curve Twin pools are only deployed on 'arbitrum', not '{chain}'."
        )
    canonical = normalize_ticker(ticker)
    if canonical not in CURVE_ARBITRUM_POOLS:
        raise UnsupportedRouteError(f"No Curve pool registered for '{canonical}'.")
    return CURVE_ARBITRUM_POOLS[canonical]


def get_morpho_vault(ticker: str, chain: str = "arbitrum") -> ChecksumAddress:
    """Return the third-party Morpho Vault address on Arbitrum."""
    normalized_chain = chain.strip().lower()
    if normalized_chain != "arbitrum":
        raise UnsupportedRouteError(
            f"Morpho Twin vaults are only deployed on 'arbitrum', not '{chain}'."
        )
    canonical = normalize_ticker(ticker)
    if canonical not in MORPHO_ARBITRUM_VAULTS:
        raise UnsupportedRouteError(f"No Morpho vault registered for '{canonical}'.")
    return MORPHO_ARBITRUM_VAULTS[canonical]


def get_bridge_adapter(ticker: str, chain: str) -> ChecksumAddress:
    """Return the LayerZero V2 OFT bridge adapter for ``ARGt`` on ``chain``."""
    canonical = normalize_ticker(ticker)
    if canonical != LAYERZERO_OFT_SUPPORTED_TOKEN:
        raise UnsupportedRouteError(
            f"LayerZero V2 OFT bridge is currently active only for '{LAYERZERO_OFT_SUPPORTED_TOKEN}', "
            f"not '{canonical}'."
        )
    normalized_chain = chain.strip().lower()
    if normalized_chain not in LAYERZERO_ARGT_BRIDGE_ADAPTERS:
        raise UnsupportedRouteError(
            f"No LayerZero V2 OFT adapter for '{canonical}' on '{chain}'. "
            f"Supported bridge chains: {sorted(LAYERZERO_ARGT_BRIDGE_ADAPTERS.keys())}."
        )
    return LAYERZERO_ARGT_BRIDGE_ADAPTERS[normalized_chain]
