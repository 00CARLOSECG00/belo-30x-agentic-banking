"""Twin Stablecoins multi-chain token registry.

CRITICAL: Twin Stablecoin deployments are NOT deterministic across EVM chains.
For example, ``0x59863989d080B22476DB95656d0C3CC18be92214`` is ARGt on Arbitrum
and Ethereum, BRAt on Polygon, and MEXt on Base. All lookups MUST be keyed by
the ``(ticker, chain)`` tuple.
"""

from __future__ import annotations

from dataclasses import dataclass

from eth_typing import ChecksumAddress
from web3 import Web3

from ..exceptions import UnsupportedRouteError
from .networks import SUPPORTED_CHAINS

TWIN_DECIMALS: int = 18


@dataclass(frozen=True, slots=True)
class TokenInfo:
    """Metadata for a Twin Stablecoin deployment on a specific EVM network."""

    ticker: str
    chain: str
    address: ChecksumAddress
    decimals: int = TWIN_DECIMALS


_RAW_TWIN_TOKENS: dict[tuple[str, str], str] = {
    # ARGt
    ("ARGt", "arbitrum"): "0x59863989d080B22476DB95656d0C3CC18be92214",
    ("ARGt", "base"): "0xf016413834E6D1A14F3D628B11D6Ef725a6bdbDD",
    ("ARGt", "polygon"): "0x50464bE58912745447E24EB3bbDedcee10D3E056",
    ("ARGt", "ethereum"): "0x59863989d080B22476DB95656d0C3CC18be92214",
    ("ARGt", "avalanche"): "0x2E4e93eCA2E16E4989b894e188B7F7fC0175703B",
    # BRAt
    ("BRAt", "arbitrum"): "0xC4ed6Aba5373D78E160F4df39e011F078Be54df8",
    ("BRAt", "base"): "0xFEE29845569570F8e0119291dff77B7b93283aaB",
    ("BRAt", "polygon"): "0x59863989d080B22476DB95656d0C3CC18be92214",
    ("BRAt", "ethereum"): "0xFEE29845569570F8e0119291dff77B7b93283aaB",
    ("BRAt", "avalanche"): "0xC4ed6Aba5373D78E160F4df39e011F078Be54df8",
    # COLt
    ("COLt", "arbitrum"): "0xa16d5DB80A45157E0e451750B81FF0CC0b61d558",
    ("COLt", "base"): "0xD70ad085684b2A9f4B5d54D7BDB2ecA37a273216",
    ("COLt", "polygon"): "0x1EA02bA45fC146F534b371c49fBB2a4c86dce93d",
    ("COLt", "ethereum"): "0xf016413834E6D1A14F3D628B11D6Ef725a6bdbDD",
    ("COLt", "avalanche"): "0xe8dbC4680235cCAeFf48e4C0B0EaceeBb89E5e17",
    # PERt
    ("PERt", "arbitrum"): "0x899438713f62B04d6CD8e8709986F7256fB6E3d9",
    ("PERt", "base"): "0xD09ABA2969B822d66DC4Bc3bB58eE520Bcf9f0C3",
    ("PERt", "polygon"): "0x53Bd6E8Af3DA05781afC98729378424f66c9Da52",
    ("PERt", "ethereum"): "0x6d937FF125CAeb81B33EE166be50f482d61e1466",
    ("PERt", "avalanche"): "0xa16d5DB80A45157E0e451750B81FF0CC0b61d558",
    # MEXt
    ("MEXt", "arbitrum"): "0xb96aA6babCcD738d6644ADd4912fE5eFbEBF5a25",
    ("MEXt", "base"): "0x59863989d080B22476DB95656d0C3CC18be92214",
    ("MEXt", "polygon"): "0xb9A848a8E1AFf1a16A27F1AD3B66D873d5C38D62",
    ("MEXt", "ethereum"): "0x25DF36D0ec7D26EC791316167A5E949e65c9F8E5",
    ("MEXt", "avalanche"): "0x899438713f62B04d6CD8e8709986F7256fB6E3d9",
    # CHLt
    ("CHLt", "arbitrum"): "0xe8dbC4680235cCAeFf48e4C0B0EaceeBb89E5e17",
    ("CHLt", "base"): "0x95ef2370166b250e7CE3b8F236c7e7E9feD12c2e",
    ("CHLt", "polygon"): "0xfa658f62CA6cacaa769035AdBcbeD9Bf75f9f72D",
    ("CHLt", "ethereum"): "0x350fc4F9aA8Fd42db5e8a7242E80beaeD76Db7bb",
    ("CHLt", "avalanche"): "0xb96aA6babCcD738d6644ADd4912fE5eFbEBF5a25",
    # BOLt
    ("BOLt", "arbitrum"): "0x1edF5E61B6a4Fe19FEf3A695328F61aAa07728eA",
    ("BOLt", "base"): "0x1d2E8C1Fe82ab2AD8dc43eD98A2F507Dfb5b4995",
    ("BOLt", "polygon"): "0x20ECA820D3cd00ed9C9f2861Cdf6429baCD8ed55",
    ("BOLt", "ethereum"): "0x619FB742CB2B77361793DAaEBac8017642178a56",
    ("BOLt", "avalanche"): "0x1edF5E61B6a4Fe19FEf3A695328F61aAa07728eA",
}

TWIN_TOKENS: dict[tuple[str, str], TokenInfo] = {
    (ticker, chain): TokenInfo(
        ticker=ticker,
        chain=chain,
        address=Web3.to_checksum_address(address),
        decimals=TWIN_DECIMALS,
    )
    for (ticker, chain), address in _RAW_TWIN_TOKENS.items()
}

SUPPORTED_TWIN_TICKERS: frozenset[str] = frozenset(ticker for ticker, _ in TWIN_TOKENS)
_TICKER_CANONICAL_MAP: dict[str, str] = {t.upper(): t for t in SUPPORTED_TWIN_TICKERS}


def normalize_ticker(ticker: str) -> str:
    """Validate and return the canonical Twin Stablecoin ticker (e.g. ``'argt'`` -> ``'ARGt'``)."""
    key = ticker.strip().upper()
    if key not in _TICKER_CANONICAL_MAP:
        raise UnsupportedRouteError(
            f"Unsupported Twin token '{ticker}'. Supported tickers: {sorted(SUPPORTED_TWIN_TICKERS)}."
        )
    return _TICKER_CANONICAL_MAP[key]


def get_token_info(ticker: str, chain: str) -> TokenInfo:
    """Return :class:`TokenInfo` for ``(ticker, chain)`` after validating both parameters."""
    canonical_ticker = normalize_ticker(ticker)
    normalized_chain = chain.strip().lower()
    if normalized_chain not in SUPPORTED_CHAINS:
        raise UnsupportedRouteError(
            f"Unsupported chain '{chain}'. Supported chains: {sorted(SUPPORTED_CHAINS)}."
        )
    key = (canonical_ticker, normalized_chain)
    if key not in TWIN_TOKENS:
        raise UnsupportedRouteError(
            f"Token '{canonical_ticker}' is not deployed on chain '{normalized_chain}'."
        )
    return TWIN_TOKENS[key]


def get_token_address(ticker: str, chain: str) -> ChecksumAddress:
    """Return the validated EIP-55 checksummed contract address for ``(ticker, chain)``.

    Raises:
        UnsupportedRouteError: If either ``ticker`` or ``chain`` is invalid or unsupported.
    """
    return get_token_info(ticker, chain).address
