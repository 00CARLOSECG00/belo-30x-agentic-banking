from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator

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
    candidate_routes: list[RouteOption] = Field(default_factory=list)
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

    @model_validator(mode="after")
    def _ensure_candidate_routes(self) -> "ProposalResponse":
        if not self.candidate_routes:
            merged: list[RouteOption] = []
            seen: set[str] = set()
            if self.selected_route is not None:
                merged.append(self.selected_route)
                seen.add(self.selected_route.route_id)
            for alt in self.alternative_routes:
                if alt.route_id not in seen:
                    merged.append(alt)
                    seen.add(alt.route_id)
            self.candidate_routes = merged
        return self


class HumanDecisionRequest(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    decided_via: Literal["WEB_UI", "MOBILE_LINK", "TELEGRAM", "EMAIL_MAGIC_LINK"] = "WEB_UI"
    user_comment: Optional[str] = None
    selected_route_id: Optional[str] = Field(
        default=None,
        description="ID opcional de una ruta alternativa de candidate_routes elegida manualmente por el usuario.",
    )
    execution_mode: Optional[Literal["live", "simulation"]] = Field(
        default=None,
        description="Modo de ejecución opcional: 'live' (Belo MCP) o 'simulation' (sandbox local).",
    )


class MagicDecisionRequest(BaseModel):
    token: str = Field(..., min_length=10, description="JWT firmado recibido en el Magic Link.")
    decision: Optional[Literal["approve", "reject", "APPROVE", "REJECT"]] = Field(
        default=None,
        description="Decisión solicitada ('approve' o 'reject'). Si se omite, se toma del token.",
    )


class MagicDecisionResponse(BaseModel):
    status: Literal["EXECUTED", "REJECTED", "ALREADY_DECIDED"]
    already_decided: bool = False
    decision: Literal["APPROVE", "REJECT"]
    message: str
    proposal: ProposalResponse