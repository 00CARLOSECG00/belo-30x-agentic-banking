from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


class AuditStepEntry(BaseModel):
    proposal_id: str
    user_id: str
    step_order: int
    stage: Literal[
        "EVENT_CAPTURED",
        "PROOF_SUBMITTED",
        "LLM_NORMALIZED",
        "RULE_EVALUATED",
        "ROUTE_OPTIMIZED",
        "NOTIFIED",
        "HUMAN_ROUTE_OVERRIDE",
        "HUMAN_DECISION",
        "MCP_EXECUTED",
        "ESCALATED_TO_SUPPORT",
    ]
    actor: Literal["SYSTEM", "LLM_AGENT", "AGENT", "POLICY_ENGINE", "HUMAN", "BELO_MCP", "COMPLIANCE"]
    summary: str
    metadata: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=datetime.utcnow)