"""Custom domain exceptions for the Belo & Twin Stablecoins MCP module."""

from __future__ import annotations


class McpBeloError(Exception):
    """Base exception for all errors raised by the ``mcp_belo`` package."""


class UnsupportedRouteError(McpBeloError):
    """Raised when a requested token, network, bridge, or swap route is unsupported."""


class UnauthorizedExecutionError(McpBeloError):
    """Raised when an execution is attempted without a valid approval artifact."""


class PriceFetchError(McpBeloError):
    """Raised when market price data cannot be retrieved or parsed."""
