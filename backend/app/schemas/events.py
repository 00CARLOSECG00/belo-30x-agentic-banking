from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional
from pydantic import BaseModel, Field


class RawEventInput(BaseModel):
    user_id: str
    source: Literal["USER_PROMPT", "BELO_INCOMING", "MCP_ALERT"]
    raw_payload: str | dict  
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class NormalizedEvent(BaseModel):
    source: Literal["USER_PROMPT", "BELO_INCOMING", "MCP_ALERT"]
    event_type: Literal["PAYMENT", "SAVING", "INVESTMENT", "SWAP", "BRIDGE", "INCOME_RECEIVED"]
    amount: Decimal = Field(..., gt=0, description="Monto de la operación")
    from_currency: str = Field(..., description="Ej: USDT, USDC, ARGt, MEXt, COLt, ARS")
    to_currency: str = Field(..., description="Moneda o token destino")
    from_chain: str = Field(default="arbitrum")
    to_chain: str = Field(default="arbitrum")
    merchant_or_target: str = Field(..., description="Comercio, $belotag, pool Curve o vault Morpho")
    category: Literal["SUBSCRIPTION", "SERVICES", "SAVINGS", "DEFI_YIELD", "TRANSFER", "INCOME", "OTHER"] = "OTHER"
    is_recurring: bool = False
    confidence_score: Decimal = Field(default=Decimal("1.0"), ge=0, le=1)