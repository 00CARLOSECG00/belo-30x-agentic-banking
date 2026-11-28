"""Pydantic schemas for real-time user asset balances."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pydantic import BaseModel, Field


class AssetBalance(BaseModel):
    """Single token balance for a user on a given network."""

    ticker: str
    name: str
    chain: str
    balance: Decimal = Field(default=Decimal("0"))
    usd_rate: Decimal = Field(default=Decimal("1"))
    usd_value: Decimal = Field(default=Decimal("0"))


class UserBalancesResponse(BaseModel):
    """Aggregated portfolio balances for a user."""

    user_id: str
    total_usd: Decimal = Field(default=Decimal("0"))
    total_ars: Decimal = Field(default=Decimal("0"))
    ars_per_usd: Decimal = Field(default=Decimal("1200.00"))
    assets: list[AssetBalance] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
