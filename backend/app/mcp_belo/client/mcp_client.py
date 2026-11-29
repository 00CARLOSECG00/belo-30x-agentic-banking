"""Asynchronous client for the Belo Model Context Protocol (MCP) server."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx

from ...core.config import get_settings
from ..exceptions import McpBeloError

_DEFAULT_MCP_URL = "https://b2b.belo.app/mcp"
_PROTOCOL_VERSION = "2025-03-26"
_CLIENT_INFO = {"name": "belo-30x", "version": "1.0.0"}


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _normalize_mcp_url(url: str | None) -> str:
    value = (url or "").strip()
    if not value:
        return _DEFAULT_MCP_URL
    if value.startswith("//"):
        return f"https:{value}"
    return value


def _parse_sse_jsonrpc(raw: str, request_id: str | None) -> dict[str, Any]:
    """Extract the JSON-RPC object from a Streamable HTTP ``text/event-stream`` body."""
    messages: list[dict[str, Any]] = []
    data_lines: list[str] = []

    def flush() -> None:
        if not data_lines:
            return
        payload = "\n".join(data_lines).strip()
        data_lines.clear()
        if not payload or payload == "[DONE]":
            return
        parsed = json.loads(payload)
        if isinstance(parsed, dict):
            messages.append(parsed)

    for line in raw.splitlines():
        if line == "":
            flush()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    flush()

    if request_id is not None:
        for message in messages:
            if str(message.get("id")) == request_id:
                return message
    for message in messages:
        if "result" in message or "error" in message:
            return message
    if messages:
        return messages[-1]
    raise McpBeloError("MCP server returned an empty event stream")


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
        settings = get_settings()
        self.mcp_url: str = _normalize_mcp_url(mcp_url or settings.BELO_MCP_URL)
        if api_key is None:
            resolved_key = settings.BELO_MCP_API_KEY or ""
        else:
            resolved_key = api_key
        self.api_key: str = resolved_key.strip()
        if mock_mode is None:
            self.mock_mode = _parse_bool_env("MOCK_MODE", default=not bool(self.api_key))
        else:
            self.mock_mode = mock_mode
        self._timeout = timeout_seconds
        self._session_id: str | None = None
        self._protocol_version: str | None = None
        self._initialized = False
        self._init_lock = asyncio.Lock()
        self._http_client: httpx.AsyncClient | None = None

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        if self._protocol_version:
            headers["MCP-Protocol-Version"] = self._protocol_version
        return headers

    def _capture_session(self, response: httpx.Response) -> None:
        session_id = response.headers.get("mcp-session-id")
        if session_id and session_id.strip():
            self._session_id = session_id.strip()

    def _decode_rpc_body(self, response: httpx.Response, request_id: str | None) -> dict[str, Any]:
        raw = response.text
        if not raw.strip():
            return {}
        content_type = response.headers.get("content-type", "").lower()
        if "text/event-stream" in content_type or raw.lstrip().startswith(("data:", "event:")):
            return _parse_sse_jsonrpc(raw, request_id)
        try:
            body = response.json()
        except json.JSONDecodeError:
            if "data:" in raw:
                return _parse_sse_jsonrpc(raw, request_id)
            raise
        if not isinstance(body, dict):
            raise McpBeloError("MCP server returned a non-object JSON-RPC payload")
        return body

    async def _http(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=self._timeout)
        return self._http_client

    async def _post_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        notification: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        request_id: str | None = None
        if params:
            payload["params"] = params
        if notification:
            payload.pop("id", None)
        else:
            request_id = str(uuid.uuid4())
            payload["id"] = request_id
            payload.setdefault("params", {})

        try:
            client = await self._http()
            response = await client.post(
                self.mcp_url,
                json=payload,
                headers=self._build_headers(),
            )
            self._capture_session(response)
            if notification and response.status_code in {202, 204}:
                return {}
            response.raise_for_status()
            if notification and not response.text.strip():
                return {}
            try:
                body = self._decode_rpc_body(response, request_id)
            except McpBeloError:
                if notification:
                    return {}
                raise
            if notification:
                if body.get("error"):
                    raise McpBeloError(
                        f"MCP server returned error for '{method}': {body['error']}"
                    )
                return {}
        except McpBeloError:
            raise
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:500].strip()
            suffix = f": {detail}" if detail else ""
            raise McpBeloError(
                f"MCP transport error calling '{method}': HTTP {exc.response.status_code}{suffix}"
            ) from exc
        except httpx.HTTPError as exc:
            raise McpBeloError(f"MCP transport error calling '{method}': {exc}") from exc
        except json.JSONDecodeError as exc:
            raise McpBeloError(f"MCP server returned invalid JSON for '{method}': {exc}") from exc

        if "error" in body and body["error"] is not None:
            raise McpBeloError(f"MCP server returned error for '{method}': {body['error']}")
        result = body.get("result", {})
        return result if isinstance(result, dict) else {"value": result}

    async def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            result = await self._post_rpc(
                "initialize",
                {
                    "protocolVersion": _PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": _CLIENT_INFO,
                },
            )
            negotiated = result.get("protocolVersion")
            self._protocol_version = (
                negotiated.strip()
                if isinstance(negotiated, str) and negotiated.strip()
                else _PROTOCOL_VERSION
            )
            await self._post_rpc("notifications/initialized", notification=True)
            self._initialized = True

    async def _rpc_request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        await self._ensure_initialized()
        return await self._post_rpc(method, params)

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
