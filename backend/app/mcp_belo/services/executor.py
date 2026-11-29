"""Single write entrypoint enforcing mandatory approval gates before any MCP or Web3 execution."""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from ..client.mcp_client import BeloMCPClient
from ..exceptions import McpBeloError, UnauthorizedExecutionError
from ..schemas.models import ExecutionReceipt, RouteOption, RouteStep, ValidatedApproval
from .bridge import BridgeService

_ALLOWED_APPROVERS: frozenset[str] = frozenset({"AUTO_RULE", "HUMAN_APPROVED"})
_DISALLOWED_BURN_ADDRESSES: frozenset[str] = frozenset(
    {
        "0x000000000000000000000000000000000000dead",
        "0x0000000000000000000000000000000000000000",
    }
)
_CHAIN_TO_BELO_ADDRESS_TYPE: dict[str, str] = {
    "polygon": "POLYGON",
    "arbitrum": "ARBITRUM_ONE",
    "arbitrum_one": "ARBITRUM_ONE",
    "ethereum": "ETHEREUM",
    "base": "BASE",
    "solana": "SOLANA",
    "tron": "TRON",
    "bsc": "BSC",
    "optimism": "OPTIMISM",
    "avalanche": "AVALANCHE",
    "bitcoin": "BITCOIN",
}


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class ExecutorService:
    """Authoritative execution gateway for all state-changing Belo MCP and Web3 actions.

    Every write operation MUST supply a :class:`ValidatedApproval` with
    ``approved_by`` in ``{"AUTO_RULE", "HUMAN_APPROVED"}`` and a non-empty
    ``signature_hash``. Unauthorized calls fail fast with
    :class:`UnauthorizedExecutionError` before touching any external client.
    """

    def __init__(
        self,
        mcp_client: BeloMCPClient | None = None,
        bridge_service: BridgeService | None = None,
        dry_run: bool | None = None,
        mock_mode: bool | None = None,
    ) -> None:
        self.mcp_client = mcp_client or BeloMCPClient()
        self.mock_mode = (
            self.mcp_client.mock_mode
            if mock_mode is None
            else mock_mode
        )
        self.dry_run = (
            _parse_bool_env("DRY_RUN", default=True)
            if dry_run is None
            else dry_run
        )
        self.bridge_service = bridge_service or BridgeService(mock_mode=self.mock_mode)

    @staticmethod
    def validate_approval(proposal_id: str, approval: ValidatedApproval | None) -> ValidatedApproval:
        """Strictly validate ``approval`` prior to touching MCP or Web3.

        Raises:
            UnauthorizedExecutionError: If approval is missing, malformed, has an invalid
                authority, blank signature hash, or mismatched ``proposal_id``.
        """
        if approval is None:
            raise UnauthorizedExecutionError(
                f"Execution blocked for proposal '{proposal_id}': missing ValidatedApproval."
            )
        if not isinstance(approval, ValidatedApproval):
            raise UnauthorizedExecutionError(
                f"Execution blocked for proposal '{proposal_id}': expected ValidatedApproval, "
                f"got {type(approval).__name__}."
            )
        if approval.approved_by not in _ALLOWED_APPROVERS:
            raise UnauthorizedExecutionError(
                f"Execution blocked for proposal '{proposal_id}': unsupported approver "
                f"'{approval.approved_by}'."
            )
        if not approval.signature_hash or not approval.signature_hash.strip():
            raise UnauthorizedExecutionError(
                f"Execution blocked for proposal '{proposal_id}': signature_hash is empty."
            )
        if approval.proposal_id != proposal_id:
            raise UnauthorizedExecutionError(
                f"Execution blocked: approval.proposal_id ('{approval.proposal_id}') does not "
                f"match proposal_id ('{proposal_id}')."
            )
        return approval

    async def execute_route(
        self,
        proposal_id: str,
        route: RouteOption,
        amount: Decimal,
        approval: ValidatedApproval | None,
        sender_address: str = "0x000000000000000000000000000000000000dEaD",
        recipient_address: str | None = None,
        force_simulation: bool = False,
    ) -> ExecutionReceipt:
        """Execute (or simulate) a vetted :class:`RouteOption` after verifying approval.

        Args:
            proposal_id: Unique proposal identifier matching ``approval.proposal_id``.
            route: Selected :class:`RouteOption` from :class:`RoutingService`.
            amount: Input amount as ``Decimal``.
            approval: Mandatory :class:`ValidatedApproval` proving policy or human sign-off.
            sender_address: Source EVM wallet address (also used as LayerZero refund address).
            recipient_address: Optional destination EVM address (defaults to ``sender_address``).
            force_simulation: When True, always run locally in sandbox mode without calling Belo MCP.

        Raises:
            UnauthorizedExecutionError: If ``approval`` is missing or invalid.
        """
        # Security gate: ALWAYS runs before any I/O or client invocation.
        validated = self.validate_approval(proposal_id, approval)

        if isinstance(amount, float):
            raise TypeError("Float values are forbidden; pass Decimal.")

        target_recipient = recipient_address or sender_address
        is_simulation = force_simulation or self.dry_run or self.mock_mode
        active_mcp_client = BeloMCPClient(mock_mode=True) if is_simulation else self.mcp_client
        tx_hashes: list[str] = []
        executed_steps: list[dict[str, Any]] = []
        belo_approval_url: str | None = None
        belo_status: str | None = None
        now = datetime.now(timezone.utc)

        for idx, step in enumerate(route.steps, start=1):
            step_result = await self._execute_step(
                proposal_id=proposal_id,
                step_index=idx,
                step=step,
                amount=amount,
                sender_address=sender_address,
                recipient_address=target_recipient,
                approval=validated,
                is_simulation=is_simulation,
                mcp_client=active_mcp_client,
            )
            tx_hashes.extend(step_result["tx_hashes"])
            executed_steps.append(step_result["audit_entry"])
            if step_result.get("belo_approval_url"):
                belo_approval_url = str(step_result["belo_approval_url"])
            if step_result.get("belo_status"):
                belo_status = str(step_result["belo_status"])

        return ExecutionReceipt(
            proposal_id=proposal_id,
            status="SIMULATED" if is_simulation else "EXECUTED",
            tx_hashes=tx_hashes,
            executed_steps=executed_steps,
            belo_approval_url=belo_approval_url,
            belo_status=belo_status,
            timestamp=now,
        )

    async def _execute_step(
        self,
        proposal_id: str,
        step_index: int,
        step: RouteStep,
        amount: Decimal,
        sender_address: str,
        recipient_address: str,
        approval: ValidatedApproval,
        is_simulation: bool,
        mcp_client: BeloMCPClient | None = None,
    ) -> dict[str, Any]:
        """Execute or simulate an individual :class:`RouteStep`."""
        step_hashes: list[str] = []
        extra_trace: dict[str, Any] = {}
        belo_approval_url: str | None = None
        belo_status: str | None = None
        active_mcp = mcp_client or self.mcp_client

        if step.step_type == "DIRECT_TRANSFER":
            details = step.details if isinstance(step.details, dict) else {}
            event_type = str(details.get("event_type") or "").upper()
            belotag = details.get("belotag")
            pix_key = details.get("pix_key")
            address_type = details.get("address_type")
            merchant_or_target = str(details.get("merchant_or_target") or "")

            if event_type == "BELOTAG_TRANSFER" or belotag:
                clean_tag = str(belotag or merchant_or_target).lstrip("@$").strip()
                mcp_result = await active_mcp.execute_transfer(
                    address=clean_tag,
                    address_type="BELOTAG",
                    amount=amount,
                    currency=step.from_token,
                )
            elif event_type == "PIX_PAYMENT" or pix_key:
                clean_pix = str(pix_key or merchant_or_target).strip()
                mcp_result = await active_mcp.execute_pix_payout(
                    pix_key=clean_pix,
                    brl_amount=amount,
                )
            else:
                normalized_recipient = (recipient_address or "").strip()
                is_burn = normalized_recipient.lower() in _DISALLOWED_BURN_ADDRESSES
                has_external_address = bool(normalized_recipient) and not is_burn
                if step.from_token != step.to_token and not has_external_address:
                    mcp_result = await active_mcp.execute_swap(
                        from_token=step.from_token,
                        to_token=step.to_token,
                        amount=amount,
                    )
                else:
                    if not is_simulation and (not normalized_recipient or is_burn):
                        raise McpBeloError("Dirección burn no permitida en modo en vivo")
                    mapped_network = str(
                        address_type
                        or _CHAIN_TO_BELO_ADDRESS_TYPE.get(step.chain.lower(), "ARBITRUM_ONE")
                    )
                    mcp_result = await active_mcp.execute_transfer(
                        address=normalized_recipient,
                        address_type=mapped_network,
                        amount=amount,
                        currency=step.from_token,
                    )

            tx_hash = str(
                mcp_result.get("tx_hash")
                or mcp_result.get("tx_id")
                or self._deterministic_sim_hash(proposal_id, step_index, "belo_mcp")
            )
            step_hashes.append(tx_hash)
            belo_approval_url = mcp_result.get("belo_approval_url")
            belo_status = mcp_result.get("status")
            if belo_status == "AWAITING_BELO_APPROVAL":
                extra_trace["belo_status"] = "AWAITING_BELO_APPROVAL"
                if belo_approval_url:
                    extra_trace["belo_approval_url"] = str(belo_approval_url)
            elif belo_status:
                extra_trace["belo_status"] = str(belo_status)
            extra_trace["mcp_response"] = mcp_result

        elif step.step_type == "BRIDGE_LZ":
            dst_chain = str(step.details.get("destination_chain", "base"))
            bridge_plan = await self.bridge_service.prepare_bridge_sequence(
                ticker=step.from_token,
                source_chain=step.chain,
                destination_chain=dst_chain,
                recipient_address=recipient_address,
                refund_address=sender_address,
                amount=amount,
            )
            approve_hash = self._deterministic_sim_hash(proposal_id, step_index, "erc20_approve")
            send_hash = self._deterministic_sim_hash(proposal_id, step_index, "lz_oft_send")
            step_hashes.extend([approve_hash, send_hash])
            extra_trace["bridge_transactions"] = [
                {
                    "sequence": tx["sequence"],
                    "action": tx["action"],
                    "to": tx["to"],
                    "value": tx["value"],
                    "summary": tx["summary"],
                }
                for tx in bridge_plan["transactions"]
            ]

        elif step.step_type in {"SWAP_CURVE", "VAULT_DEPOSIT"}:
            tx_hash = self._deterministic_sim_hash(proposal_id, step_index, step.step_type.lower())
            step_hashes.append(tx_hash)
            extra_trace["protocol_details"] = step.details

        audit_entry: dict[str, Any] = {
            "step_index": step_index,
            "step_type": step.step_type,
            "protocol": step.protocol,
            "chain": step.chain,
            "from_token": step.from_token,
            "to_token": step.to_token,
            "estimated_fee_usd": str(step.estimated_fee_usd),
            "mode": "SIMULATED" if is_simulation else "LIVE",
            "approved_by": approval.approved_by,
            "approval_signature": approval.signature_hash,
            "tx_hashes": step_hashes,
            **extra_trace,
        }
        return {
            "tx_hashes": step_hashes,
            "audit_entry": audit_entry,
            "belo_approval_url": belo_approval_url,
            "belo_status": belo_status,
        }

    @staticmethod
    def _deterministic_sim_hash(proposal_id: str, step_index: int, action: str) -> str:
        digest = hashlib.sha256(f"{proposal_id}:{step_index}:{action}".encode("utf-8")).hexdigest()
        return f"0x{digest}"


async def _run_quick_demo() -> None:
    """Quick end-to-end verification: Belo prices, route comparison, and approval guard."""
    from ..client.price_client import BeloPriceClient
    from .router import RoutingService

    price_client = BeloPriceClient()
    router = RoutingService(price_client=price_client)
    executor = ExecutorService(dry_run=True, mock_mode=True)

    print("=== 1. Belo Price Quote (USDT/ARS) ===")
    quote = await price_client.get_price("USDT/ARS")
    print(quote.model_dump_json(indent=2))

    print("\n=== 2. Route Comparison (1000 USDT -> ARGt on Arbitrum -> Base) ===")
    routes = await router.find_routes(
        from_token="USDT",
        to_token="ARGt",
        amount=Decimal("1000"),
        source_chain="arbitrum",
        destination_chain="base",
        recipient_address="0x1111111111111111111111111111111111111111",
    )
    recommended = next(r for r in routes if r.is_recommended)
    for r in routes:
        marker = "[RECOMMENDED]" if r.is_recommended else "[CANDIDATE]  "
        print(
            f"{marker} {r.route_id} | cost={r.total_cost_pct}% | "
            f"est_output={r.estimated_output} | steps={len(r.steps)}"
        )

    print("\n=== 3. Executor Guardrail Test (No Approval) ===")
    try:
        await executor.execute_route(
            proposal_id="prop-demo-001",
            route=recommended,
            amount=Decimal("1000"),
            approval=None,
        )
    except UnauthorizedExecutionError as exc:
        print(f"Blocked as expected: {exc}")

    print("\n=== 4. Executor Simulated Run (Human Approved) ===")
    approval = ValidatedApproval(
        proposal_id="prop-demo-001",
        approved_by="HUMAN_APPROVED",
        approved_at=datetime.now(timezone.utc),
        signature_hash="0x9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    )
    receipt = await executor.execute_route(
        proposal_id="prop-demo-001",
        route=recommended,
        amount=Decimal("1000"),
        approval=approval,
        sender_address="0x1111111111111111111111111111111111111111",
    )
    print(receipt.model_dump_json(indent=2))


if __name__ == "__main__":
    import asyncio

    asyncio.run(_run_quick_demo())
