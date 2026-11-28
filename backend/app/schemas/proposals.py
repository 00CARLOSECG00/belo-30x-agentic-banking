from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional
from pydantic import BaseModel, Field

from app.mcp_belo.schemas.models import RouteOption, ExecutionReceipt
from .events import NormalizedEvent


ProposalStatus = Literal[
    "AUTO_APPROVED",
    "PENDING_APPROVAL",
    "HUMAN_APPROVED",
    "REJECTED",
    "BLOCKED_RULE",
    "SUSPICIOUS_HOLD",
    "EXECUTED",
    "FAILED",
]


class ProposalCreate(BaseModel):
    user_id: str
    normalized_event: NormalizedEvent
    selected_route: Optional[RouteOption] = None
    alternative_routes: list[RouteOption] = Field(default_factory=list)
    status: ProposalStatus
    approval_mode: Optional[Literal["AUTO_RULE", "HUMAN_APPROVED"]] = None
    human_explanation: str
    rule_evaluation_reason: str


class ProposalResponse(ProposalCreate):
    id: str
    approval_signature: Optional[str] = None
    execution_receipt: Optional[ExecutionReceipt] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None


class HumanDecisionRequest(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    decided_via: Literal["WEB_UI", "MOBILE_LINK", "TELEGRAM"] = "WEB_UI"
    user_comment: Optional[str] = None