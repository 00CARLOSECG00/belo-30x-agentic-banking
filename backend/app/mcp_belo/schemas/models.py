"""Strict Pydantic v2 domain schemas for Belo & Twin Stablecoins agentic banking."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .exceptions import (
    McpBeloError,
    PriceFetchError,
    UnauthorizedExecutionError,
    UnsupportedRouteError,
)


def _reject_float(value: Any) -> Any:
    """Reject binary float values to enforce exact Decimal financial arithmetic."""
    if isinstance(value, float):
        raise ValueError("Float values are forbidden for financial fields; pass Decimal or str.")
    return value


class PriceQuote(BaseModel):
    """Normalized market quote for a trading pair."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pair: str = Field(..., min_length=3, description="Normalized pair identifier, e.g. 'USDT/ARS'.")
    bid: Decimal = Field(..., gt=Decimal("0"), description="Best bid price.")
    ask: Decimal = Field(..., gt=Decimal("0"), description="Best ask price.")
    mid: Decimal = Field(..., gt=Decimal("0"), description="Mid-market price ((bid + ask) / 2).")
    spread_pct: Decimal = Field(
        ...,
        ge=Decimal("0"),
        description="Percentage spread computed as ((ask - bid) / mid) * 100.",
    )
    source: Literal["belo_api", "fallback"] = Field(
        ...,
        description="Origin of the quote ('belo_api' for live API, 'fallback' for resilience data).",
    )

    @field_validator("bid", "ask", "mid", "spread_pct", mode="before")
    @classmethod
    def _ensure_no_float(cls, value: Any) -> Any:
        return _reject_float(value)


class TokenBalance(BaseModel):
    """On-chain or custodial token balance scoped by (ticker, chain)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ticker: str = Field(..., min_length=2, description="Token symbol, e.g. 'ARGt'.")
    chain: str = Field(..., min_length=2, description="Network identifier, e.g. 'arbitrum'.")
    contract_address: str = Field(
        ...,
        min_length=1,
        description="Checksummed EVM contract address or custodial identifier.",
    )
    balance_raw: int = Field(..., ge=0, description="Raw integer balance in base units (wei).")
    balance_formatted: Decimal = Field(
        ...,
        ge=Decimal("0"),
        description="Human-readable balance scaled by token decimals.",
    )

    @field_validator("balance_formatted", mode="before")
    @classmethod
    def _ensure_no_float(cls, value: Any) -> Any:
        return _reject_float(value)


class RouteStep(BaseModel):
    """Single atomic step within a proposed financial execution route."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    step_type: Literal["SWAP_CURVE", "BRIDGE_LZ", "VAULT_DEPOSIT", "DIRECT_TRANSFER"] = Field(
        ...,
        description="Category of operation performed in this step.",
    )
    protocol: str = Field(..., min_length=1, description="Protocol or venue name.")
    chain: str = Field(..., min_length=1, description="Execution network identifier.")
    from_token: str = Field(..., min_length=1, description="Input asset ticker.")
    to_token: str = Field(..., min_length=1, description="Output asset ticker.")
    estimated_fee_usd: Decimal = Field(
        ...,
        ge=Decimal("0"),
        description="Estimated gas + protocol fee in USD.",
    )
    details: dict[str, Any] = Field(
        default_factory=dict,
        description="Protocol-specific metadata (pool address, EID, slippage, calldata preview).",
    )

    @field_validator("estimated_fee_usd", mode="before")
    @classmethod
    def _ensure_no_float(cls, value: Any) -> Any:
        return _reject_float(value)


class RouteOption(BaseModel):
    """Candidate end-to-end route evaluated by the routing engine."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    route_id: str = Field(..., min_length=1, description="Unique identifier for the route option.")
    description: str = Field(..., min_length=1, description="Human-readable route summary.")
    steps: list[RouteStep] = Field(..., min_length=1, description="Ordered sequence of route steps.")
    total_cost_pct: Decimal = Field(
        ...,
        ge=Decimal("0"),
        description="All-in percentage cost (spread + protocol fees + gas + bridge fee).",
    )
    estimated_output: Decimal = Field(
        ...,
        ge=Decimal("0"),
        description="Estimated net output amount in destination asset units.",
    )
    is_recommended: bool = Field(
        default=False,
        description="True for the lowest net-cost route among evaluated options.",
    )
    network: str = Field(
        default="",
        description="Primary execution network or cross-chain path (e.g. 'arbitrum' or 'arbitrum -> base').",
    )
    estimated_fee_usd: Decimal = Field(
        default=Decimal("0.00"),
        ge=Decimal("0"),
        description="Aggregated gas + protocol fee across all steps in USD.",
    )
    estimated_time_seconds: int = Field(
        default=0,
        ge=0,
        description="Estimated end-to-end settlement time in seconds.",
    )
    estimated_time_label: str = Field(
        default="",
        description="Human-readable settlement time estimate (e.g. '~12 seg').",
    )
    output_token: str = Field(
        default="",
        description="Final destination token ticker.",
    )

    @field_validator("total_cost_pct", "estimated_output", "estimated_fee_usd", mode="before")
    @classmethod
    def _ensure_no_float(cls, value: Any) -> Any:
        return _reject_float(value)

    @model_validator(mode="after")
    def _populate_summary_fields(self) -> "RouteOption":
        if not self.network and self.steps:
            chains: list[str] = []
            for step in self.steps:
                if step.chain and step.chain not in chains:
                    chains.append(step.chain)
                dest = step.details.get("destination_chain") if isinstance(step.details, dict) else None
                if isinstance(dest, str) and dest and dest not in chains:
                    chains.append(dest)
            object.__setattr__(self, "network", " -> ".join(chains) if chains else self.steps[0].chain)

        if self.estimated_fee_usd == Decimal("0.00") and self.steps:
            total_fee = sum((step.estimated_fee_usd for step in self.steps), Decimal("0.00"))
            object.__setattr__(self, "estimated_fee_usd", total_fee.quantize(Decimal("0.01")))

        if self.estimated_time_seconds == 0 and self.steps:
            total_sec = 0
            for step in self.steps:
                if step.step_type == "BRIDGE_LZ":
                    total_sec += 45
                elif step.step_type == "SWAP_CURVE":
                    total_sec += 12
                elif step.step_type == "VAULT_DEPOSIT":
                    total_sec += 10
                else:
                    settlement = step.details.get("settlement") if isinstance(step.details, dict) else None
                    total_sec += 180 if settlement == "custodial_withdraw" else 5
            object.__setattr__(self, "estimated_time_seconds", total_sec)

        if not self.estimated_time_label:
            sec = self.estimated_time_seconds
            if sec < 60:
                label = f"~{sec} seg"
            else:
                mins = max(1, round(sec / 60))
                label = f"~{mins} min"
            object.__setattr__(self, "estimated_time_label", label)

        if not self.output_token and self.steps:
            object.__setattr__(self, "output_token", self.steps[-1].to_token)

        return self


class ValidatedApproval(BaseModel):
    """Cryptographically signed or rule-validated execution approval."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    proposal_id: str = Field(..., min_length=1, description="Identifier of the approved proposal.")
    approved_by: Literal["AUTO_RULE", "HUMAN_APPROVED"] = Field(
        ...,
        description="Approval authority: policy engine ('AUTO_RULE') or human ('HUMAN_APPROVED').",
    )
    approved_at: datetime = Field(..., description="UTC timestamp when approval was granted.")
    signature_hash: str = Field(
        ...,
        min_length=1,
        description="Non-empty cryptographic signature or audit hash attesting approval.",
    )

    @field_validator("proposal_id", "signature_hash")
    @classmethod
    def _must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Field must not be empty or whitespace.")
        return value.strip()


class ExecutionReceipt(BaseModel):
    """Immutable audit receipt produced by the execution layer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    proposal_id: str = Field(..., min_length=1, description="Proposal identifier.")
    status: Literal["EXECUTED", "SIMULATED", "REJECTED_UNAPPROVED"] = Field(
        ...,
        description="Final execution status.",
    )
    tx_hashes: list[str] = Field(
        default_factory=list,
        description="On-chain transaction hashes or simulated tx references.",
    )
    executed_steps: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Per-step execution trace for compliance and auditing.",
    )
    belo_approval_url: str | None = Field(
        default=None,
        description="Optional Belo app approval URL when transaction awaits user confirmation in Belo.",
    )
    belo_status: str | None = Field(
        default=None,
        description="Optional granular Belo MCP status (e.g. 'EXECUTED', 'AWAITING_BELO_APPROVAL').",
    )
    timestamp: datetime = Field(..., description="UTC timestamp of execution completion.")


__all__ = [
    "ExecutionReceipt",
    "McpBeloError",
    "PriceFetchError",
    "PriceQuote",
    "RouteOption",
    "RouteStep",
    "TokenBalance",
    "UnauthorizedExecutionError",
    "UnsupportedRouteError",
    "ValidatedApproval",
]
