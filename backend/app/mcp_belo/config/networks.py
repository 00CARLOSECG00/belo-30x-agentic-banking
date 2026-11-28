"""Supported EVM network definitions and RPC configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass

from ..exceptions import UnsupportedRouteError


@dataclass(frozen=True, slots=True)
class NetworkConfig:
    """Immutable metadata for a supported EVM network."""

    name: str
    chain_id: int
    rpc_url: str
    layerzero_eid: int | None
    native_symbol: str


NETWORKS: dict[str, NetworkConfig] = {
    "arbitrum": NetworkConfig(
        name="arbitrum",
        chain_id=42161,
        rpc_url=os.getenv("ARBITRUM_RPC_URL", "https://arb1.arbitrum.io/rpc"),
        layerzero_eid=30110,
        native_symbol="ETH",
    ),
    "base": NetworkConfig(
        name="base",
        chain_id=8453,
        rpc_url=os.getenv("BASE_RPC_URL", "https://mainnet.base.org"),
        layerzero_eid=30184,
        native_symbol="ETH",
    ),
    "polygon": NetworkConfig(
        name="polygon",
        chain_id=137,
        rpc_url=os.getenv("POLYGON_RPC_URL", "https://polygon-rpc.com"),
        layerzero_eid=30109,
        native_symbol="POL",
    ),
    "ethereum": NetworkConfig(
        name="ethereum",
        chain_id=1,
        rpc_url=os.getenv("ETHEREUM_RPC_URL", "https://eth.llamarpc.com"),
        layerzero_eid=30101,
        native_symbol="ETH",
    ),
    "avalanche": NetworkConfig(
        name="avalanche",
        chain_id=43114,
        rpc_url=os.getenv("AVALANCHE_RPC_URL", "https://api.avax.network/ext/bc/C/rpc"),
        layerzero_eid=None,
        native_symbol="AVAX",
    ),
}

SUPPORTED_CHAINS: frozenset[str] = frozenset(NETWORKS.keys())


def get_network(chain: str) -> NetworkConfig:
    """Return the :class:`NetworkConfig` for ``chain`` (case-insensitive).

    Raises:
        UnsupportedRouteError: If ``chain`` is not a supported network.
    """
    normalized = chain.strip().lower()
    if normalized not in NETWORKS:
        raise UnsupportedRouteError(
            f"Unsupported network '{chain}'. Supported chains: {sorted(SUPPORTED_CHAINS)}."
        )
    return NETWORKS[normalized]
