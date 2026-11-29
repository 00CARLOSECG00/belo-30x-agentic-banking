"""Asynchronous client for the Belo Model Context Protocol (MCP) server."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx

from ...core.config import get_settings
from ..exceptions import McpBeloError

logger = logging.getLogger(__name__)

_DEFAULT_MCP_URL = "https://b2b.belo.app/mcp"
_BIFROST_TOKEN_URL = "https://bifrost.belo.app/oauth/token"
_PROTOCOL_VERSION = "2025-03-26"
_CLIENT_INFO = {"name": "belo-30x", "version": "1.0.0"}
_BIFROST_URL_RE = re.compile(r"https://bifrost\.belo\.app/oauth/consent/[^\s\"']+")
_URL_RE = re.compile(r"https://[^\s\"'<>)\]]+")
_CANONICAL_BELO_CURRENCY: dict[str, str] = {
    "COP": "COLt",
    "COL": "COLt",
    "COLT": "COLt",
    "ARS": "ARGt",
    "ARG": "ARGt",
    "ARGT": "ARGt",
    "BRL": "BRAt",
    "BRA": "BRAt",
    "BRAT": "BRAt",
    "MXN": "MEXt",
    "MEX": "MEXt",
    "MEXT": "MEXt",
    "CLP": "CHLt",
    "CHL": "CHLt",
    "CHLT": "CHLt",
    "BOB": "BOLt",
    "BOL": "BOLt",
    "BOLT": "BOLt",
    "PEN": "PERt",
    "PER": "PERt",
    "PERT": "PERt",
}


def _canonical_belo_currency(code: str) -> str:
    """Map fiat/alias currency codes to official Belo MCP token codes."""
    cleaned = str(code or "").strip()
    if not cleaned:
        return cleaned
    return _CANONICAL_BELO_CURRENCY.get(cleaned.upper(), cleaned)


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
        "name": "belo_preview_transfer",
        "description": "Preview an internal ($belotag) or on-chain transfer in Belo.",
        "inputSchema": {
            "type": "object",
            "required": ["address", "addressType", "quoteAmount", "currency", "quoteCurrency"],
            "properties": {
                "address": {"type": "string"},
                "addressType": {"type": "string"},
                "quoteAmount": {"type": "string"},
                "currency": {"type": "string"},
                "quoteCurrency": {"type": "string"},
            },
        },
    },
    {
        "name": "belo_confirm_transfer",
        "description": "Confirm a previously previewed Belo transfer.",
        "inputSchema": {
            "type": "object",
            "required": ["transactionId"],
            "properties": {"transactionId": {"type": "string"}},
        },
    },
    {
        "name": "belo_preview_pix_payout",
        "description": "Preview a PIX payout in BRL.",
        "inputSchema": {
            "type": "object",
            "required": ["address", "amount"],
            "properties": {"address": {"type": "string"}, "amount": {"type": "string"}},
        },
    },
    {
        "name": "belo_confirm_pix_payout",
        "description": "Confirm a previously previewed PIX payout.",
        "inputSchema": {
            "type": "object",
            "required": ["transactionId"],
            "properties": {"transactionId": {"type": "string"}},
        },
    },
    {
        "name": "belo_preview_swap",
        "description": "Preview a direct currency swap via Belo liquidity.",
        "inputSchema": {
            "type": "object",
            "required": ["pairCode", "quoteAmount", "quoteCurrency", "type"],
            "properties": {
                "pairCode": {"type": "string"},
                "quoteAmount": {"type": "string"},
                "quoteCurrency": {"type": "string"},
                "type": {"type": "string"},
            },
        },
    },
    {
        "name": "belo_confirm_swap",
        "description": "Confirm a previously previewed currency swap.",
        "inputSchema": {
            "type": "object",
            "required": ["transactionId"],
            "properties": {"transactionId": {"type": "string"}},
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
        self.refresh_token: str = (settings.BELO_MCP_REFRESH_TOKEN or "").strip()
        self.client_id: str = (settings.BELO_MCP_CLIENT_ID or "").strip()
        if mock_mode is None:
            self.mock_mode = _parse_bool_env("MOCK_MODE", default=not bool(self.api_key))
        else:
            self.mock_mode = mock_mode
        if api_key is None and not self.mock_mode:
            self._load_persisted_oauth_tokens()
        self._timeout = timeout_seconds
        self._session_id: str | None = None
        self._protocol_version: str | None = None
        self._initialized = False
        self._init_lock = asyncio.Lock()
        self._refresh_lock = asyncio.Lock()
        self._http_client: httpx.AsyncClient | None = None

    def _load_persisted_oauth_tokens(self) -> None:
        """Load rotated Belo OAuth tokens from Supabase ``app_secrets`` as fallback if available."""
        try:
            from ...db.session import get_supabase_client

            supabase_client = get_supabase_client()
            if supabase_client is None:
                return
            resp = (
                supabase_client.table("app_secrets")
                .select("key, value")
                .in_("key", ["BELO_MCP_API_KEY", "BELO_MCP_REFRESH_TOKEN"])
                .execute()
            )
            rows = getattr(resp, "data", None) or []
            stored: dict[str, str] = {}
            for row in rows:
                if isinstance(row, dict):
                    k = str(row.get("key") or "").strip()
                    v = str(row.get("value") or "").strip()
                    if k and v:
                        stored[k] = v
            if stored.get("BELO_MCP_API_KEY"):
                self.api_key = stored["BELO_MCP_API_KEY"]
                os.environ["BELO_MCP_API_KEY"] = self.api_key
            if stored.get("BELO_MCP_REFRESH_TOKEN"):
                self.refresh_token = stored["BELO_MCP_REFRESH_TOKEN"]
                os.environ["BELO_MCP_REFRESH_TOKEN"] = self.refresh_token
        except Exception as exc:
            logger.debug("No se pudieron leer tokens OAuth desde app_secrets: %s", exc)

    def _persist_oauth_tokens(self) -> None:
        """Silently persist rotated OAuth tokens to Supabase ``app_secrets`` if available."""
        try:
            from ...db.session import get_supabase_client

            supabase_client = get_supabase_client()
            if supabase_client is None:
                return
            rows: list[dict[str, str]] = []
            if self.api_key:
                rows.append({"key": "BELO_MCP_API_KEY", "value": self.api_key})
            if self.refresh_token:
                rows.append({"key": "BELO_MCP_REFRESH_TOKEN", "value": self.refresh_token})
            if not rows:
                return
            supabase_client.table("app_secrets").upsert(rows, on_conflict="key").execute()
        except Exception as exc:
            logger.debug("No se pudieron persistir tokens OAuth en app_secrets: %s", exc)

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

    async def _refresh_access_token(self, *, failed_token: str | None = None) -> bool:
        """Refresh the Belo MCP OAuth access token via Bifrost when an HTTP 401 occurs."""
        async with self._refresh_lock:
            if failed_token is not None and self.api_key and self.api_key != failed_token:
                return True
            if not self.refresh_token or not self.client_id:
                logger.warning(
                    "Belo MCP devolvió HTTP 401 pero faltan BELO_MCP_REFRESH_TOKEN o BELO_MCP_CLIENT_ID."
                )
                return False
            try:
                client = await self._http()
                response = await client.post(
                    _BIFROST_TOKEN_URL,
                    data={
                        "grant_type": "refresh_token",
                        "client_id": self.client_id,
                        "refresh_token": self.refresh_token,
                    },
                    headers={"Accept": "application/json"},
                )
                response.raise_for_status()
                payload = response.json()
            except Exception as exc:
                logger.warning("No se pudo refrescar el token OAuth de Belo MCP: %s", exc)
                return False

            if not isinstance(payload, dict):
                return False
            new_access_token = str(payload.get("access_token") or "").strip()
            if not new_access_token:
                logger.warning("Belo OAuth refresh respondió sin access_token.")
                return False

            self.api_key = new_access_token
            os.environ["BELO_MCP_API_KEY"] = new_access_token
            new_refresh_token = str(payload.get("refresh_token") or "").strip()
            if new_refresh_token:
                self.refresh_token = new_refresh_token
                os.environ["BELO_MCP_REFRESH_TOKEN"] = new_refresh_token
            self._persist_oauth_tokens()
            self._session_id = None
            self._initialized = False
            logger.info("Token OAuth de Belo MCP refrescado exitosamente en memoria.")
            return True

    async def _post_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        notification: bool = False,
        _retry_on_401: bool = True,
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

        token_used = self.api_key
        try:
            client = await self._http()
            response = await client.post(
                self.mcp_url,
                json=payload,
                headers=self._build_headers(),
            )
            if response.status_code == 401 and _retry_on_401:
                if await self._refresh_access_token(failed_token=token_used):
                    if method != "initialize":
                        await self._ensure_initialized()
                    return await self._post_rpc(
                        method,
                        params,
                        notification=notification,
                        _retry_on_401=False,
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

    @staticmethod
    def _extract_list_from_tool_response(
        raw_response: dict[str, Any],
        candidate_keys: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        """Extract a list of dicts from structuredContent, JSON text content, or flat keys."""
        unwrapped = BeloMCPClient._unwrap_tool_result(raw_response)
        for container in (unwrapped, raw_response):
            if isinstance(container, list):
                return [item for item in container if isinstance(item, dict)]
            if isinstance(container, dict):
                for key in candidate_keys:
                    val = container.get(key)
                    if isinstance(val, list):
                        return [item for item in val if isinstance(item, dict)]
        content = raw_response.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    raw_text = str(item.get("text") or "").strip()
                    if raw_text.startswith("["):
                        try:
                            parsed = json.loads(raw_text)
                            if isinstance(parsed, list):
                                return [row for row in parsed if isinstance(row, dict)]
                        except json.JSONDecodeError:
                            pass
        return []

    @staticmethod
    def _to_float(value: Any, default: float = 0.0) -> float:
        if value is None or value == "":
            return default
        try:
            return float(Decimal(str(value).strip()))
        except Exception:
            return default

    async def get_live_account_summary(self) -> dict[str, Any]:
        """Fetch live balances and last 5 transactions from Belo B2B MCP."""
        if self.mock_mode:
            return {"connected": False, "balances": [], "recent_transactions": []}

        primary_codes = {"COLT", "USDT", "USDC", "ARGT"}
        try:
            balances_raw = await self.call_tool("belo_get_balances", {})
            if self._is_tool_error(balances_raw):
                raise McpBeloError(self._extract_error_message(balances_raw))
            raw_balances = self._extract_list_from_tool_response(
                balances_raw, ("balances", "data", "items", "accounts")
            )

            clean_balances: list[dict[str, Any]] = []
            for row in raw_balances:
                currency_code = str(
                    row.get("currencyCode")
                    or row.get("currency")
                    or row.get("code")
                    or row.get("symbol")
                    or ""
                ).strip()
                if not currency_code:
                    continue
                available = self._to_float(
                    row.get("available")
                    if row.get("available") is not None
                    else row.get("balance", row.get("amount", 0.0))
                )
                if available <= 0 and currency_code.upper() not in primary_codes:
                    continue
                name = str(
                    row.get("name") or row.get("currencyName") or currency_code
                ).strip()
                raw_yield = (
                    row.get("yield_rate")
                    if row.get("yield_rate") is not None
                    else row.get("yieldRate", row.get("apy", row.get("annualYield")))
                )
                yield_rate = (
                    self._to_float(raw_yield, default=0.0)
                    if raw_yield is not None and str(raw_yield).strip() != ""
                    else None
                )
                clean_balances.append(
                    {
                        "currencyCode": currency_code,
                        "name": name,
                        "available": available,
                        "yield_rate": yield_rate,
                    }
                )

            clean_balances.sort(
                key=lambda b: (
                    0 if b["available"] > 0 else 1,
                    -b["available"],
                    b["currencyCode"],
                )
            )

            raw_txs: list[dict[str, Any]] = []
            try:
                tx_raw = await self.call_tool("belo_list_transactions", {"limit": 5})
                if not self._is_tool_error(tx_raw):
                    raw_txs = self._extract_list_from_tool_response(
                        tx_raw, ("transactions", "movements", "data", "items")
                    )
            except Exception as tx_exc:
                logger.warning("belo_list_transactions falló (%s); intentando belo_get_movements.", tx_exc)
                try:
                    mov_raw = await self.call_tool("belo_get_movements", {"limit": 5})
                    if not self._is_tool_error(mov_raw):
                        raw_txs = self._extract_list_from_tool_response(
                            mov_raw, ("movements", "transactions", "data", "items")
                        )
                except Exception:
                    raw_txs = []

            recent_transactions: list[dict[str, Any]] = []
            for tx in raw_txs[:5]:
                tx_id = str(
                    tx.get("id")
                    or tx.get("transactionId")
                    or tx.get("movement_id")
                    or tx.get("referenceId")
                    or ""
                ).strip()
                tx_type = str(
                    tx.get("type") or tx.get("operationType") or "TRANSACTION"
                ).strip()
                tx_status = str(tx.get("status") or "COMPLETED").strip()
                raw_amount = (
                    tx.get("amount")
                    if tx.get("amount") is not None
                    else tx.get("quoteAmount", tx.get("value", "0"))
                )
                currency = str(
                    tx.get("currency")
                    or tx.get("currencyCode")
                    or tx.get("quoteCurrency")
                    or ""
                ).strip()
                created_at = str(
                    tx.get("createdAt")
                    or tx.get("created_at")
                    or tx.get("timestamp")
                    or ""
                ).strip()
                recent_transactions.append(
                    {
                        "id": tx_id,
                        "type": tx_type,
                        "status": tx_status,
                        "amount": str(raw_amount) if raw_amount is not None else "0",
                        "currency": currency,
                        "createdAt": created_at,
                    }
                )

            return {
                "connected": True,
                "balances": clean_balances,
                "recent_transactions": recent_transactions,
            }
        except Exception as exc:
            logger.warning("No se pudo obtener resumen en vivo de Belo MCP: %s", exc)
            return {"connected": False, "balances": [], "recent_transactions": []}

    async def execute_operation(
        self,
        operation: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a state-changing Belo MCP operation (must only be called by ``ExecutorService``)."""
        return await self.call_tool(operation, payload)

    @staticmethod
    def _extract_text_from_response(response: dict[str, Any]) -> str:
        """Collect all text blocks from an MCP ``tools/call`` response."""
        content = response.get("content")
        if not isinstance(content, list):
            return ""
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = str(item.get("text") or "").strip()
                if text:
                    parts.append(text)
        return "\n".join(parts)

    @staticmethod
    def _unwrap_tool_result(response: dict[str, Any]) -> dict[str, Any]:
        """Normalize MCP ``tools/call`` responses (flat dict, structuredContent, or JSON text content)."""
        if isinstance(response.get("structuredContent"), dict):
            return response["structuredContent"]
        content = response.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    raw_text = str(item.get("text") or "").strip()
                    if raw_text.startswith("{"):
                        try:
                            parsed = json.loads(raw_text)
                            if isinstance(parsed, dict):
                                return parsed
                        except json.JSONDecodeError:
                            pass
        return response

    @classmethod
    def _is_tool_error(
        cls, raw_response: dict[str, Any], unwrapped: dict[str, Any] | None = None
    ) -> bool:
        return bool(raw_response.get("isError")) or bool((unwrapped or {}).get("isError"))

    @classmethod
    def _extract_error_message(
        cls, raw_response: dict[str, Any], unwrapped: dict[str, Any] | None = None
    ) -> str:
        payload = unwrapped if unwrapped is not None else raw_response
        for candidate in (payload, raw_response):
            if isinstance(candidate, dict):
                for key in ("error", "message", "detail"):
                    val = candidate.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        raw_text = cls._extract_text_from_response(raw_response)
        if raw_text:
            return raw_text
        return json.dumps(payload, ensure_ascii=False)

    @staticmethod
    def _extract_tx_id(raw_response: dict[str, Any], unwrapped: dict[str, Any]) -> str:
        structured = raw_response.get("structuredContent")
        candidates: list[Any] = [
            structured.get("id") if isinstance(structured, dict) else None,
            unwrapped.get("id"),
            unwrapped.get("transactionId"),
            unwrapped.get("reference_id"),
        ]
        for candidate in candidates:
            if candidate is not None and str(candidate).strip():
                return str(candidate).strip()
        return ""

    @classmethod
    def _extract_approval_url(
        cls,
        confirm: dict[str, Any],
        preview: dict[str, Any],
        raw_confirm: dict[str, Any] | None = None,
    ) -> str | None:
        raw_text = cls._extract_text_from_response(raw_confirm or {})
        serialized_confirm = json.dumps(confirm, ensure_ascii=False)
        serialized_raw = json.dumps(raw_confirm, ensure_ascii=False) if raw_confirm else ""
        for source_text in (raw_text, serialized_confirm, serialized_raw):
            if not source_text:
                continue
            bifrost_match = _BIFROST_URL_RE.search(source_text)
            if bifrost_match:
                return bifrost_match.group(0).rstrip(".,;:)")

        approval_url = (
            confirm.get("approvalUrl")
            or confirm.get("confirmationUrl")
            or confirm.get("belo_approval_url")
            or confirm.get("approval_url")
            or confirm.get("url")
            or preview.get("approvalUrl")
        )
        if approval_url:
            return str(approval_url)

        for source_text in (raw_text, serialized_confirm):
            if not source_text:
                continue
            match = _URL_RE.search(source_text)
            if match:
                return match.group(0).rstrip(".,;:")
        return None

    @classmethod
    def _is_approval_required(
        cls,
        raw_confirm: dict[str, Any],
        confirm: dict[str, Any],
        preview: dict[str, Any],
    ) -> bool:
        raw_text = cls._extract_text_from_response(raw_confirm)
        combined = " ".join(
            [
                raw_text,
                json.dumps(confirm, ensure_ascii=False),
                json.dumps(raw_confirm, ensure_ascii=False),
            ]
        )
        if "approval_required" in combined.lower():
            return True
        return bool(_BIFROST_URL_RE.search(combined))

    @classmethod
    def _normalize_confirm_status(
        cls,
        confirm: dict[str, Any],
        preview: dict[str, Any],
        is_mock: bool,
        raw_confirm: dict[str, Any] | None = None,
    ) -> tuple[str, str | None]:
        approval_url = cls._extract_approval_url(confirm, preview, raw_confirm)
        raw_text = cls._extract_text_from_response(raw_confirm or {})
        raw_status = str(confirm.get("status") or "").strip().lower()
        if (
            raw_status == "awaiting_approval"
            or "awaiting_approval" in raw_text.lower()
            or "approval_required" in raw_text.lower()
            or bool(approval_url)
        ):
            return "AWAITING_BELO_APPROVAL", approval_url
        if is_mock or raw_status == "simulated":
            return "SIMULATED", None
        return "EXECUTED", None

    def _resolve_confirm_step(
        self,
        confirm_raw: dict[str, Any],
        preview: dict[str, Any],
    ) -> tuple[str, str | None, dict[str, Any]]:
        confirm = self._unwrap_tool_result(confirm_raw)
        if self._is_tool_error(confirm_raw, confirm):
            if self._is_approval_required(confirm_raw, confirm, preview):
                approval_url = self._extract_approval_url(confirm, preview, confirm_raw)
                return "AWAITING_BELO_APPROVAL", approval_url, confirm
            raise McpBeloError(self._extract_error_message(confirm_raw, confirm))
        status, approval_url = self._normalize_confirm_status(
            confirm, preview, self.mock_mode, raw_confirm=confirm_raw
        )
        return status, approval_url, confirm

    async def execute_transfer(
        self,
        address: str,
        address_type: str,
        amount: float | Decimal,
        currency: str,
    ) -> dict[str, Any]:
        """2-step Belo MCP transfer: ``belo_preview_transfer`` -> ``belo_confirm_transfer``."""
        currency_c = _canonical_belo_currency(currency)
        amount_str = f"{Decimal(str(amount)):.2f}"
        preview_raw = await self.call_tool(
            "belo_preview_transfer",
            {
                "address": address,
                "addressType": address_type,
                "quoteAmount": amount_str,
                "currency": currency_c,
                "quoteCurrency": currency_c,
            },
        )
        preview = self._unwrap_tool_result(preview_raw)
        if self._is_tool_error(preview_raw, preview):
            raise McpBeloError(self._extract_error_message(preview_raw, preview))
        tx_id = self._extract_tx_id(preview_raw, preview)
        if not tx_id:
            raise McpBeloError(
                f"belo_preview_transfer no devolvió id de transacción: "
                f"{self._extract_error_message(preview_raw, preview)}"
            )

        confirm_tool = "belo_confirm_transfer"
        confirm_raw = await self.call_tool(confirm_tool, {"transactionId": tx_id})
        status, approval_url, confirm = self._resolve_confirm_step(confirm_raw, preview)

        return {
            "status": status,
            "tx_id": tx_id,
            "tx_hash": confirm.get("txHash") or confirm.get("tx_hash"),
            "belo_approval_url": approval_url,
            "confirm_tool": confirm_tool,
            "fee": preview.get("fee"),
            "debits": preview.get("debits"),
            "exchangeRate": preview.get("exchangeRate"),
            "preview": preview,
            "confirm": confirm,
        }

    async def execute_pix_payout(
        self,
        pix_key: str,
        brl_amount: float | Decimal,
    ) -> dict[str, Any]:
        """2-step Belo MCP PIX payout: ``belo_preview_pix_payout`` -> ``belo_confirm_pix_payout``."""
        amount_str = f"{Decimal(str(brl_amount)):.2f}"
        preview_raw = await self.call_tool(
            "belo_preview_pix_payout",
            {
                "address": pix_key,
                "amount": amount_str,
            },
        )
        preview = self._unwrap_tool_result(preview_raw)
        if self._is_tool_error(preview_raw, preview):
            raise McpBeloError(self._extract_error_message(preview_raw, preview))
        tx_id = self._extract_tx_id(preview_raw, preview)
        if not tx_id:
            raise McpBeloError(
                f"belo_preview_pix_payout no devolvió id de transacción: "
                f"{self._extract_error_message(preview_raw, preview)}"
            )

        confirm_tool = "belo_confirm_pix_payout"
        confirm_raw = await self.call_tool(confirm_tool, {"transactionId": tx_id})
        status, approval_url, confirm = self._resolve_confirm_step(confirm_raw, preview)

        return {
            "status": status,
            "tx_id": tx_id,
            "tx_hash": confirm.get("txHash") or confirm.get("tx_hash"),
            "belo_approval_url": approval_url,
            "confirm_tool": confirm_tool,
            "recipientName": preview.get("recipientName") or confirm.get("recipientName"),
            "debits": preview.get("debits"),
            "preview": preview,
            "confirm": confirm,
        }

    async def execute_swap(
        self,
        from_token: str,
        to_token: str,
        amount: float | Decimal,
    ) -> dict[str, Any]:
        """2-step Belo MCP swap: ``belo_preview_swap`` -> ``belo_confirm_swap``."""
        from_c = _canonical_belo_currency(from_token)
        to_c = _canonical_belo_currency(to_token)
        amount_str = f"{Decimal(str(amount)):.2f}"
        preview_raw = await self.call_tool(
            "belo_preview_swap",
            {
                "pairCode": f"{from_c}/{to_c}",
                "quoteAmount": amount_str,
                "quoteCurrency": from_c,
                "type": "SELL",
            },
        )
        preview = self._unwrap_tool_result(preview_raw)
        if self._is_tool_error(preview_raw, preview):
            raise McpBeloError(self._extract_error_message(preview_raw, preview))
        tx_id = self._extract_tx_id(preview_raw, preview)
        if not tx_id:
            raise McpBeloError(
                f"belo_preview_swap no devolvió id de transacción: "
                f"{self._extract_error_message(preview_raw, preview)}"
            )

        # Confirm immediately within the 60s quote window without blocking on mobile approval.
        confirm_tool = "belo_confirm_swap"
        confirm_raw = await self.call_tool(confirm_tool, {"transactionId": tx_id})
        status, approval_url, confirm = self._resolve_confirm_step(confirm_raw, preview)

        return {
            "status": status,
            "tx_id": tx_id,
            "tx_hash": confirm.get("txHash") or confirm.get("tx_hash"),
            "belo_approval_url": approval_url,
            "confirm_tool": confirm_tool,
            "fee": preview.get("fee"),
            "debits": preview.get("debits"),
            "exchangeRate": preview.get("exchangeRate"),
            "preview": preview,
            "confirm": confirm,
        }

    async def wait_for_approval(
        self,
        confirm_tool: str,
        tx_id: str,
        *,
        max_attempts: int = 12,
        delay_seconds: float = 5.0,
    ) -> dict[str, Any]:
        """Poll Belo MCP confirm tool with ``waitForApproval=True`` until finalized."""
        for attempt in range(1, max_attempts + 1):
            try:
                confirm_raw = await self.call_tool(
                    confirm_tool,
                    {"transactionId": tx_id, "waitForApproval": True},
                )
            except McpBeloError as exc:
                if "timed out" in str(exc).lower() or "timeout" in str(exc).lower():
                    if attempt < max_attempts:
                        await asyncio.sleep(delay_seconds)
                        continue
                raise

            status, _, confirm = self._resolve_confirm_step(confirm_raw, {})
            if status != "AWAITING_BELO_APPROVAL":
                return {
                    "status": status,
                    "tx_id": tx_id,
                    "tx_hash": confirm.get("txHash") or confirm.get("tx_hash"),
                    "confirm_tool": confirm_tool,
                    "confirm": confirm,
                }
            if attempt < max_attempts:
                await asyncio.sleep(delay_seconds)

        raise McpBeloError(
            f"{confirm_tool} ({tx_id}) sigue pendiente de aprobación en Belo tras {max_attempts} intentos."
        )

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

        digest = hashlib.sha256(f"{tool_name}:{arguments}:{now_iso}".encode("utf-8")).hexdigest()
        if tool_name.startswith("belo_preview_"):
            return {
                "mock": True,
                "tool": tool_name,
                "id": f"belo_prev_{digest[:12]}",
                "fee": "0.00",
                "debits": [{"currency": arguments.get("currency") or arguments.get("quoteCurrency") or "BRL", "amount": arguments.get("quoteAmount") or arguments.get("amount") or "0.00"}],
                "exchangeRate": "1.0",
                "recipientName": "Destinatario Simulado" if tool_name == "belo_preview_pix_payout" else None,
                "arguments": arguments,
                "timestamp": now_iso,
            }

        if tool_name.startswith("belo_confirm_"):
            tx_id = str(arguments.get("transactionId") or f"belo_sim_{digest[:12]}")
            return {
                "mock": True,
                "tool": tool_name,
                "id": tx_id,
                "status": "SIMULATED",
                "tx_hash": f"0x{digest}",
                "timestamp": now_iso,
            }

        # Generic simulated write operation
        amount_str = str(arguments.get("amount") or arguments.get("quoteAmount") or "0")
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
