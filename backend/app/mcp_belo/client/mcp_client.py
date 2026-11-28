"""Asynchronous client for the Belo Model Context Protocol (MCP) server."""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx

from ..exceptions import McpBeloError


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


_MOCK_TOOLS: list[dict[str, Any]] = [
    {
        "name": "belo_get_balances",
        "description": "Retrieve custodial balances across fiat and crypto assets in Belo.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "belo_get_movements",
        "description": "List recent account movements and settlement records.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 20},
                "currency": {"type": "string"},
            },
        },
    },
    {
        "name": "belo_swap",
        "description": "Execute a direct currency conversion via Belo liquidity.",
        "inputSchema": {
            "type": "object",
            "required": ["from_currency", "to_currency", "amount"],
            "properties": {
                "from_currency": {"type": "string"},
                "to_currency": {"type": "string"},
                "amount": {"type": "string"},
            },
        },
    },
    {
        "name": "belo_withdraw_onchain",
        "description": "Withdraw supported assets from Belo to an EVM destination address.",
        "inputSchema": {
            "type": "object",
            "required": ["currency", "network", "address", "amount"],
            "properties": {
                "currency": {"type": "string"},
                "network": {"type": "string"},
                "address": {"type": "string"},
                "amount": {"type": "string"},
            },
        },
    },
]

_MOCK_BALANCES: list[dict[str, Any]] = [
    {"currency": "USDT", "available": "2500.00", "locked": "0.00", "chain": "belo_custodial"},
    {"currency": "USDC", "available": "1200.00", "locked": "0.00", "chain": "belo_custodial"},
    {"currency": "ARS", "available": "850000.00", "locked": "0.00", "chain": "belo_custodial"},
    {"currency": "ARGt", "available": "420000.00", "locked": "0.00", "chain": "arbitrum"},
    {"currency": "BRAt", "available": "1500.00", "locked": "0.00", "chain": "arbitrum"},
    {"currency": "COLt", "available": "3200000.00", "locked": "0.00", "chain": "arbitrum"},
]

_MOCK_MOVEMENTS: list[dict[str, Any]] = [
    {
        "movement_id": "mov_demo_001",
        "type": "DEPOSIT",
        "currency": "USDT",
        "amount": "1500.00",
        "status": "COMPLETED",
        "created_at": "2026-11-27T18:30:00Z",
    },
    {
        "movement_id": "mov_demo_002",
        "type": "SWAP",
        "currency": "ARS",
        "amount": "600000.00",
        "status": "COMPLETED",
        "created_at": "2026-11-27T20:15:00Z",
    },
]


class BeloMCPClient:
    """Async JSON-RPC 2.0 client for the Belo MCP server with deterministic mock mode."""

    def __init__(
        self,
        mcp_url: str | None = None,
        api_key: str | None = None,
        mock_mode: bool | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.mcp_url: str = mcp_url or os.getenv("BELO_MCP_URL", "https://mcp.belo.app/mcp")
        self.api_key: str | None = api_key if api_key is not None else os.getenv("BELO_MCP_API_KEY")
        if mock_mode is None:
            self.mock_mode = _parse_bool_env("MOCK_MODE", default=not bool(self.api_key))
        else:
            self.mock_mode = mock_mode
        self._timeout = timeout_seconds

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def _rpc_request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": method,
            "params": params or {},
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    self.mcp_url,
                    json=payload,
                    headers=self._build_headers(),
                )
                response.raise_for_status()
                body = response.json()
        except httpx.HTTPError as exc:
            raise McpBeloError(f"MCP transport error calling '{method}': {exc}") from exc

        if "error" in body and body["error"] is not None:
            raise McpBeloError(f"MCP server returned error for '{method}': {body['error']}")
        return body.get("result", {})

    async def list_tools(self) -> list[dict[str, Any]]:
        """List available tools exposed by the Belo MCP server."""
        if self.mock_mode:
            return list(_MOCK_TOOLS)
        result = await self._rpc_request("tools/list")
        tools = result.get("tools", [])
        return tools if isinstance(tools, list) else []

    async def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Invoke a named MCP tool with structured JSON arguments."""
        args = arguments or {}
        if self.mock_mode:
            return self._mock_call_tool(tool_name, args)
        return await self._rpc_request(
            "tools/call",
            params={"name": tool_name, "arguments": args},
        )

    async def get_balances(self) -> list[dict[str, Any]]:
        """Retrieve custodial balances via the Belo MCP server."""
        response = await self.call_tool("belo_get_balances", {})
        balances = response.get("balances", [])
        return balances if isinstance(balances, list) else []

    async def get_movements(
        self,
        limit: int = 20,
        currency: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve recent account movements via the Belo MCP server."""
        args: dict[str, Any] = {"limit": limit}
        if currency:
            args["currency"] = currency
        response = await self.call_tool("belo_get_movements", args)
        movements = response.get("movements", [])
        return movements if isinstance(movements, list) else []

    async def execute_operation(
        self,
        operation: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a state-changing Belo MCP operation (must only be called by ``ExecutorService``)."""
        return await self.call_tool(operation, payload)

    @staticmethod
    def _mock_call_tool(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        if tool_name == "belo_get_balances":
            return {"mock": True, "timestamp": now_iso, "balances": list(_MOCK_BALANCES)}

        if tool_name == "belo_get_movements":
            currency = arguments.get("currency")
            limit = int(arguments.get("limit", 20))
            rows = [
                m
                for m in _MOCK_MOVEMENTS
                if currency is None or m["currency"].upper() == str(currency).upper()
            ]
            return {"mock": True, "timestamp": now_iso, "movements": rows[:limit]}

        # Generic simulated write operation (e.g. belo_swap, belo_withdraw_onchain)
        digest = hashlib.sha256(f"{tool_name}:{arguments}:{now_iso}".encode("utf-8")).hexdigest()
        amount_str = str(arguments.get("amount", "0"))
        try:
            Decimal(amount_str)
        except Exception:
            amount_str = "0"

        return {
            "mock": True,
            "tool": tool_name,
            "status": "SIMULATED",
            "reference_id": f"belo_sim_{digest[:16]}",
            "tx_hash": f"0x{digest}",
            "amount": amount_str,
            "arguments": arguments,
            "timestamp": now_iso,
        }
