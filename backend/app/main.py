"""FastAPI application entrypoint for Belo 30x Agentic Banking."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.agents.event_normalizer import GROQ_CHAT_URL, normalize_event, strip_think_blocks
from app.agents.explainer import generate_explanation
from app.audit.logger import log_step
from app.cases.router import approval_block_reason, build_case_router
from app.core.config import settings
from app.core.security import (
    MagicTokenError,
    MagicTokenExpiredError,
    create_access_token,
    hash_password,
    verify_access_token,
    verify_magic_link_token,
    verify_password,
)
from app.db.repositories import (
    UserAlreadyExistsError,
    apply_proposal_to_balances,
    create_or_get_user,
    create_proposal,
    create_registered_user,
    get_proposal,
    get_proposal_audit_logs,
    get_user_balances,
    get_user_by_belotag_or_email,
    get_user_by_id,
    get_user_rules,
    initialize_user_balances,
    list_user_proposals,
    sanitize_user,
    update_proposal_selected_route,
    update_proposal_status,
    upsert_user_rules,
    user_has_password,
)
from app.db.session import get_supabase_last_error, is_memory_fallback
from app.mcp_belo.client.price_client import BeloPriceClient
from app.mcp_belo.exceptions import UnauthorizedExecutionError, UnsupportedRouteError
from app.mcp_belo.schemas.models import ExecutionReceipt, RouteOption, RouteStep
from app.mcp_belo.services.executor import ExecutorService
from app.mcp_belo.services.router import RoutingService
from app.notifications import telegram
from app.notifications.channels import channels_status, deliver_alert, describe_delivery
from app.notifications.dispatcher import dispatch_notification, magic_link_for
from app.notifications.email_service import (
    send_magic_link_email,
    should_send_magic_link_email,
)
from app.notifications.magic_link import (
    ACTIONABLE_STATUSES,
    MagicLinkError,
    build_review_url,
    verify_magic_token,
)
from app.policy.approvals import create_validated_approval
from app.policy.engine import OUTFLOW_EVENT_TYPES, PolicyContext, PolicyDecision, PolicyEngine
from app.policy.fx import get_usd_rate
from app.reports.pdf_generator import (
    generate_proposal_audit_pdf,
    generate_user_summary_pdf,
)
from app.schemas.audit import AuditStepEntry
from app.schemas.auth import (
    AuthResponse,
    LoginRequest,
    RegisterRequest,
    SessionMeResponse,
    UserSessionInfo,
)
from app.schemas.balances import UserBalancesResponse
from app.schemas.events import NormalizedEvent, RawEventInput
from app.schemas.proposals import (
    HumanDecisionRequest,
    MagicDecisionRequest,
    MagicDecisionResponse,
    ProposalCreate,
    ProposalResponse,
)
from app.schemas.rules import UserRuleConfig
from app.schemas.support import EscalationRequest, EscalationResponse, SupportTicket
from app.simulator.event_generator import build_scenario_event, list_scenarios
from app.support.tickets import (
    ESCALATABLE_STATUSES,
    build_ticket,
    escalate_proposal,
    get_support_ticket,
    ticket_to_metadata,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    """Listen to the Telegram approval buttons while the API is running."""
    poller = (
        asyncio.create_task(telegram.run_polling(_decide_from_telegram))
        if telegram.polling_enabled()
        else None
    )
    yield
    if poller is not None:
        poller.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await poller


app = FastAPI(
    lifespan=lifespan,
    title="Belo 30x Agentic Banking API",
    description=(
        "Backend agéntico con motor de políticas 100% determinístico, ruteo Curve/LayerZero/Morpho "
        "y aprobaciones web + Magic Links móviles."
    ),
    version="1.0.0",
)

_cors_origins = list(
    dict.fromkeys(
        origin
        for origin in (
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            settings.APP_BASE_URL.strip().rstrip("/"),
            settings.FRONTEND_URL.strip().rstrip("/"),
            settings.FRONTEND_BASE_URL.strip().rstrip("/"),
        )
        if origin
    )
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|https://.*\.vercel\.app)$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

routing_service = RoutingService()
executor_service = ExecutorService(dry_run=settings.DRY_RUN, mock_mode=settings.MOCK_MODE)
bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> UserSessionInfo:
    """Validate Bearer session token and return the sanitized active user."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Autenticación requerida. Envía el header Authorization: Bearer <token>.",
        )

    try:
        claims = verify_access_token(credentials.credentials)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    user = get_user_by_id(str(claims["sub"]))
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="La sesión ya no es válida porque el usuario no existe.",
        )
    return UserSessionInfo.model_validate(sanitize_user(user))


def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> Optional[UserSessionInfo]:
    """Validate the session only when a Bearer token is sent.

    Approval surfaces reached through a Magic Link have no session, so endpoints shared
    between the web app and the mobile link accept anonymous callers, but still reject a
    token that is present and invalid.
    """
    if credentials is None:
        return None
    return get_current_user(credentials)


class UserOnboardRequest(BaseModel):
    """Payload to create or retrieve a user by $belotag."""

    belotag: str = Field(..., min_length=2, description="Ej: $carlos o carlos")
    full_name: str = Field(default="")
    email: str = Field(default="")


class UserOnboardResponse(BaseModel):
    access_token: str = ""
    token_type: str = "bearer"
    user: dict[str, Any]
    rules: UserRuleConfig


class ProcessEventResponse(BaseModel):
    proposal: ProposalResponse
    notification: dict[str, Any]
    allocation_breakdown: Optional[dict[str, str]] = None


class MagicLinkResponse(BaseModel):
    url: str
    expires_at: datetime
    ttl_minutes: int


class AlertResponse(BaseModel):
    channels: dict[str, str]


async def _send_alert(
    proposal: ProposalResponse,
    rules: UserRuleConfig,
    email: Optional[dict[str, Any]] = None,
    email_delivery: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Notify in-app and outside it, and record the delivery in the audit trail (UC10)."""
    link = magic_link_for(proposal)
    notification = dispatch_notification(proposal, rules, link)
    if link is not None:
        user = get_user_by_id(proposal.user_id) or {}
        notification["channels"] = await deliver_alert(
            proposal, rules, link, str(user.get("belotag", ""))
        )

    summary = "Alerta en la app"
    if email_delivery is not None:
        summary += (
            f", Magic Link por correo ({email_delivery['mode']}) "
            f"para {email_delivery['recipient'] or 'consola'}"
        )
    if notification.get("channels"):
        summary += f" y envío externo ({describe_delivery(notification['channels'])})"
    metadata = {
        # The audit trail is readable by others: store the unsigned address only.
        "magic_link": build_review_url(proposal.id),
        "review_url": build_review_url(proposal.id),
        "link_expires_at": notification["link_expires_at"],
        "priority": notification["priority"],
        "channel": notification["channel"],
        "event_source": proposal.normalized_event.source,
        "external": notification.get("channels", {}),
    }
    if email is not None:
        notification["email_magic_link"] = email
        metadata["email_magic_link"] = email
    log_step(
        proposal_id=proposal.id,
        user_id=proposal.user_id,
        stage="NOTIFIED",
        actor="SYSTEM",
        summary=f"{summary}.",
        metadata=metadata,
    )
    return notification


def _optional_user(
    credentials: Optional[HTTPAuthorizationCredentials],
) -> Optional[UserSessionInfo]:
    """Return the session user, or None when there is no valid session."""
    try:
        return get_current_user(credentials)
    except HTTPException:
        return None


def _require_owner(user_id: str, current_user: UserSessionInfo) -> None:
    if current_user.id != user_id:
        raise HTTPException(
            status_code=403, detail="Tu sesión no tiene permiso sobre esta cuenta."
        )


def _owned_actionable_proposal(proposal_id: str, current_user: UserSessionInfo) -> ProposalResponse:
    proposal = get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=404, detail=f"Propuesta '{proposal_id}' no encontrada."
        )
    _require_owner(proposal.user_id, current_user)
    if proposal.status not in ACTIONABLE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"La propuesta ya no espera una decisión (estado '{proposal.status}').",
        )
    return proposal


# Sources that machines emit on their own (MCP server, Belo notifications).
_AUTONOMOUS_SOURCES: frozenset[str] = frozenset({"BELO_INCOMING", "MCP_ALERT"})


def _authorize_event(
    source: str,
    user_id: str,
    credentials: Optional[HTTPAuthorizationCredentials],
) -> bool:
    """Return True when the caller is the signed-in owner.

    Autonomous events may arrive without a session, so that UC3 can ask for approval by
    email, but they never execute on their own and the caller never receives a signed link.
    """
    if credentials is not None:
        _require_owner(user_id, get_current_user(credentials))
        return True
    if source not in _AUTONOMOUS_SOURCES:
        raise HTTPException(
            status_code=401,
            detail="Autenticación requerida. Envía el header Authorization: Bearer <token>.",
        )
    if get_user_by_id(user_id) is None:
        raise HTTPException(status_code=404, detail="El usuario del evento no existe.")
    return False


def _build_direct_fallback_routes(event: NormalizedEvent) -> tuple[RouteOption, list[RouteOption]]:
    """Construct a direct Belo custodial transfer route plus an on-chain comparison alternative."""
    direct = RouteOption(
        route_id=f"belo_direct_{event.from_currency.lower()}_{event.from_chain}",
        description=(
            f"Transferencia directa de {event.amount} {event.from_currency} "
            f"hacia {event.merchant_or_target} en {event.from_chain}"
        ),
        steps=[
            RouteStep(
                step_type="DIRECT_TRANSFER",
                protocol="Belo App Liquidity",
                chain=event.from_chain,
                from_token=event.from_currency,
                to_token=event.to_currency,
                estimated_fee_usd=Decimal("0.00"),
                details={
                    "event_type": event.event_type,
                    "merchant_or_target": event.merchant_or_target,
                    "belotag": event.belotag,
                    "pix_key": event.pix_key,
                    "address_type": event.address_type,
                    "destination_chain": event.to_chain,
                    "category": event.category,
                },
            )
        ],
        total_cost_pct=Decimal("0.0000"),
        estimated_output=event.amount,
        is_recommended=True,
        network=event.from_chain,
        estimated_fee_usd=Decimal("0.00"),
        estimated_time_seconds=5,
        estimated_time_label="~5 seg",
        output_token=event.to_currency,
    )

    onchain_fee = Decimal("0.35")
    onchain_pct = (
        ((onchain_fee / event.amount) * Decimal("100")).quantize(Decimal("0.0001"))
        if event.amount > Decimal("0")
        else Decimal("0.2500")
    )
    onchain_output = max(Decimal("0.00"), (event.amount - onchain_fee).quantize(Decimal("0.01")))
    onchain_alt = RouteOption(
        route_id=f"onchain_standard_{event.from_currency.lower()}_{event.from_chain}",
        description=(
            f"Transferencia on-chain estándar de {event.amount} {event.from_currency} "
            f"en {event.from_chain} (gas de red)"
        ),
        steps=[
            RouteStep(
                step_type="DIRECT_TRANSFER",
                protocol="Transferencia On-Chain ERC-20",
                chain=event.from_chain,
                from_token=event.from_currency,
                to_token=event.to_currency,
                estimated_fee_usd=onchain_fee,
                details={
                    "event_type": event.event_type,
                    "merchant_or_target": event.merchant_or_target,
                    "belotag": event.belotag,
                    "pix_key": event.pix_key,
                    "address_type": event.address_type,
                    "destination_chain": event.to_chain,
                    "settlement": "onchain_erc20",
                },
            )
        ],
        total_cost_pct=onchain_pct,
        estimated_output=onchain_output,
        is_recommended=False,
        network=event.from_chain,
        estimated_fee_usd=onchain_fee,
        estimated_time_seconds=18,
        estimated_time_label="~18 seg",
        output_token=event.to_currency,
    )
    return direct, [onchain_alt]


def _build_direct_fallback_route(event: NormalizedEvent) -> RouteOption:
    """Return only the recommended direct route."""
    return _build_direct_fallback_routes(event)[0]


async def _compute_routes_for_event(
    event: NormalizedEvent,
    rules: UserRuleConfig,
) -> tuple[Optional[RouteOption], list[RouteOption]]:
    """Compute recommended and alternative routes using mcp_belo RoutingService."""
    try:
        # For incoming funds with allocation enabled, quote the investment slice into Morpho Vault.
        if event.event_type == "INCOME_RECEIVED" and rules.income_allocation.enabled:
            inv_amount = (
                event.amount * rules.income_allocation.investment_pct / Decimal("100")
            ).quantize(Decimal("0.01"))
            if inv_amount > Decimal("0"):
                routes = await routing_service.find_routes(
                    from_token=event.from_currency,
                    to_token="ARGt",
                    amount=inv_amount,
                    source_chain="arbitrum",
                    destination_chain="arbitrum",
                    include_vault_deposit=True,
                )
                recommended = next((r for r in routes if r.is_recommended), routes[0])
                alternatives = [r for r in routes if r.route_id != recommended.route_id]
                return recommended, alternatives

        # Multi-asset or cross-chain routes evaluated by mcp_belo RoutingService
        if (
            event.from_currency.upper() != event.to_currency.upper()
            or event.from_chain.lower() != event.to_chain.lower()
        ):
            routes = await routing_service.find_routes(
                from_token=event.from_currency,
                to_token=event.to_currency,
                amount=event.amount,
                source_chain=event.from_chain,
                destination_chain=event.to_chain,
                include_vault_deposit=(event.event_type == "INVESTMENT"),
            )
            recommended = next((r for r in routes if r.is_recommended), routes[0])
            alternatives = [r for r in routes if r.route_id != recommended.route_id]
            return recommended, alternatives
    except UnsupportedRouteError as exc:
        logger.info("Ruta multi-venue no aplicable (%s); usando ruta directa Belo.", exc)
    except Exception as exc:
        logger.warning("Error consultando RoutingService (%s); usando ruta directa Belo.", exc)

    return _build_direct_fallback_routes(event)


_SPENT_STATUSES = {"AUTO_APPROVED", "HUMAN_APPROVED", "EXECUTED"}


async def _build_policy_context(user_id: str) -> PolicyContext:
    """Gasto del mes (USD) y saldo actual (USD) para las reglas acumuladas del Policy Engine.

    Si algo falla devuelve None en ese campo y el motor omite la regla correspondiente.
    """
    balance_usd = None
    try:
        balance_usd = get_user_balances(user_id).total_usd
    except Exception as exc:
        logger.warning("No pude leer saldos de %s para la reserva mínima (%s).", user_id, exc)

    month_spent_usd = None
    try:
        now = datetime.now(timezone.utc)
        rates: dict[str, Decimal | None] = {}
        total = Decimal("0")
        for proposal in list_user_proposals(user_id):
            created = proposal.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            event = proposal.normalized_event
            if (
                proposal.status not in _SPENT_STATUSES
                or event.event_type not in OUTFLOW_EVENT_TYPES
                or (created.year, created.month) != (now.year, now.month)
            ):
                continue
            currency = event.from_currency
            if currency not in rates:
                rates[currency] = await get_usd_rate(currency)
            rate = rates[currency]
            if rate is None:
                # Sin precio no se puede sumar con certeza: se omite la regla de presupuesto.
                raise ValueError(f"sin precio USD para {currency}")
            total += event.amount * rate
        month_spent_usd = total.quantize(Decimal("0.01"))
    except Exception as exc:
        logger.warning("No pude calcular el gasto del mes de %s (%s).", user_id, exc)

    return PolicyContext(month_spent_usd=month_spent_usd, balance_usd=balance_usd)


async def _process_event_pipeline(
    raw_event: RawEventInput,
    by_owner: bool = True,
) -> ProcessEventResponse:
    """Full end-to-end agentic pipeline: normalize -> route -> policy -> explain -> persist -> auto-execute."""
    rules = get_user_rules(raw_event.user_id)

    # 1. Normalize with Groq (with heuristic fallback)
    normalized = await normalize_event(raw_event)

    # 2. Compute optimal routes via mcp_belo
    recommended_route, alternative_routes = await _compute_routes_for_event(normalized, rules)

    # 3. Deterministic policy evaluation (NEVER delegated to LLM)
    usd_rate = await get_usd_rate(normalized.from_currency)
    policy_context = await _build_policy_context(raw_event.user_id)
    decision: PolicyDecision = PolicyEngine.evaluate(
        normalized, rules, usd_rate=usd_rate, context=policy_context
    )

    # Events received without a session never execute on their own.
    if not by_owner and decision.status == "AUTO_APPROVED":
        decision = decision.model_copy(
            update={
                "status": "PENDING_APPROVAL",
                "approval_mode": None,
                "reason": "Evento recibido sin sesión: requiere tu confirmación. " + decision.reason,
            }
        )

    # 4. Human-friendly Spanish explanation
    explanation = await generate_explanation(
        event=normalized,
        recommended_route=recommended_route,
        status=decision.status,
        policy_reason=decision.reason,
    )

    # 5. Persist proposal
    candidate_routes = ([recommended_route] if recommended_route is not None else []) + list(
        alternative_routes
    )
    proposal = create_proposal(
        ProposalCreate(
            user_id=raw_event.user_id,
            normalized_event=normalized,
            selected_route=recommended_route,
            alternative_routes=alternative_routes,
            candidate_routes=candidate_routes,
            status=decision.status,
            approval_mode=decision.approval_mode,
            human_explanation=explanation,
            rule_evaluation_reason=decision.reason,
        )
    )

    # 6. Write immutable audit trail
    log_step(
        proposal_id=proposal.id,
        user_id=raw_event.user_id,
        stage="EVENT_CAPTURED",
        actor="SYSTEM",
        summary=f"Evento capturado desde {raw_event.source}.",
        metadata={"source": raw_event.source, "raw_payload": raw_event.raw_payload},
    )
    log_step(
        proposal_id=proposal.id,
        user_id=raw_event.user_id,
        stage="LLM_NORMALIZED",
        actor="LLM_AGENT",
        summary=(
            f"Normalizado como {normalized.event_type}: {normalized.amount} "
            f"{normalized.from_currency} -> {normalized.to_currency} ({normalized.merchant_or_target})."
        ),
        metadata=normalized.model_dump(mode="json"),
    )
    if recommended_route is not None:
        log_step(
            proposal_id=proposal.id,
            user_id=raw_event.user_id,
            stage="ROUTE_OPTIMIZED",
            actor="BELO_MCP",
            summary=(
                f"Ruta recomendada: {recommended_route.route_id} "
                f"(costo {recommended_route.total_cost_pct}%)."
            ),
            metadata={
                "recommended_route_id": recommended_route.route_id,
                "alternative_count": len(alternative_routes),
                "total_cost_pct": str(recommended_route.total_cost_pct),
            },
        )
    log_step(
        proposal_id=proposal.id,
        user_id=raw_event.user_id,
        stage="RULE_EVALUATED",
        actor="POLICY_ENGINE",
        summary=f"Decisión determinística: {decision.status}. {decision.reason}",
        metadata={
            "status": decision.status,
            "approval_mode": decision.approval_mode,
            "allocation_breakdown": decision.allocation_breakdown,
        },
    )

    # 7a. Optional Email Magic Link (UC3)
    email_delivery: Optional[dict[str, Any]] = None
    if should_send_magic_link_email(proposal):
        user_record = get_user_by_id(raw_event.user_id)
        recipient_email = str(user_record.get("email") or "") if user_record else ""
        recipient_name = str(user_record.get("full_name") or "") if user_record else ""
        email_delivery = await asyncio.to_thread(
            send_magic_link_email,
            proposal,
            recipient_email,
            recipient_name,
            decision.allocation_breakdown,
        )
        email_info = {
            "triggered": True,
            "sent": email_delivery["sent"],
            "mode": email_delivery["mode"],
            "recipient": email_delivery["recipient"],
            "reason": email_delivery["reason"],
        }
    else:
        email_info = {
            "triggered": False,
            "sent": False,
            "mode": "in_app_only",
            "recipient": "",
            "reason": (
                "Evento originado desde USER_PROMPT: aprobación únicamente in-app."
                if normalized.source == "USER_PROMPT"
                else f"No requiere correo en estado {proposal.status}."
            ),
        }

    # 7b. In-app notification + external alerts (UC10), one audit step for all of them
    notification = await _send_alert(
        proposal, rules, email=email_info, email_delivery=email_delivery
    )

    # 8. Immediate execution if AUTO_APPROVED by deterministic policy
    if decision.status == "AUTO_APPROVED":
        approval = create_validated_approval(
            proposal_id=proposal.id,
            approved_by="AUTO_RULE",
        )
        route_to_execute = recommended_route or _build_direct_fallback_route(normalized)
        receipt = await executor_service.execute_route(
            proposal_id=proposal.id,
            route=route_to_execute,
            amount=normalized.amount,
            approval=approval,
        )
        proposal = _finalize_or_schedule_belo_approval(
            proposal_id=proposal.id,
            user_id=raw_event.user_id,
            approval_mode="AUTO_RULE",
            signature=approval.signature_hash,
            receipt=receipt,
            selected_route=None,
            automatic=True,
        )
        notification = dispatch_notification(proposal, rules)

    if not by_owner:
        # Whoever sent the event is not proven to be the owner: no signed link for them.
        notification = {
            **notification,
            "magic_link": build_review_url(proposal.id),
            "link_expires_at": None,
        }

    return ProcessEventResponse(
        proposal=proposal,
        notification=notification,
        allocation_breakdown=decision.allocation_breakdown,
    )


_background_tasks: set[asyncio.Task[Any]] = set()


def _mcp_audit_summary(receipt: ExecutionReceipt, *, automatic: bool) -> str:
    """Build a clear audit_logs summary for Belo MCP execution or pending app approval."""
    hashes = ", ".join(receipt.tx_hashes)
    if receipt.belo_status == "AWAITING_BELO_APPROVAL":
        url_hint = f" URL de aprobación: {receipt.belo_approval_url}." if receipt.belo_approval_url else ""
        return (
            f"Operación enviada a Belo; espera confirmación final en la app de Belo "
            f"(AWAITING_BELO_APPROVAL).{url_hint} Referencias: {hashes}."
        )
    if receipt.belo_status == "EXECUTED" or receipt.status == "EXECUTED":
        prefix = "Ejecución automática confirmada en Belo" if automatic else "Propuesta confirmada y ejecutada en Belo tras aprobación humana"
        return f"{prefix} ({receipt.status}). Tx hashes: {hashes}."
    prefix = "Ejecución automática completada" if automatic else "Propuesta ejecutada tras aprobación humana"
    return f"{prefix} ({receipt.status}). Tx hashes: {hashes}."


def _extract_pending_belo_confirm(receipt: ExecutionReceipt) -> tuple[str, str] | None:
    """Extract ``(confirm_tool, tx_id)`` from an ``ExecutionReceipt`` awaiting Belo approval."""
    for step in receipt.executed_steps:
        if not isinstance(step, dict):
            continue
        mcp_resp = step.get("mcp_response")
        if not isinstance(mcp_resp, dict):
            continue
        if mcp_resp.get("status") == "AWAITING_BELO_APPROVAL":
            confirm_tool = str(mcp_resp.get("confirm_tool") or "").strip()
            tx_id = str(mcp_resp.get("tx_id") or "").strip()
            if confirm_tool and tx_id:
                return confirm_tool, tx_id
    return None


async def _poll_belo_approval(
    *,
    proposal_id: str,
    user_id: str,
    approval_mode: Literal["AUTO_RULE", "HUMAN_APPROVED"],
    signature: str,
    receipt: ExecutionReceipt,
    selected_route: Optional[RouteOption],
    confirm_tool: str,
    tx_id: str,
) -> None:
    """Background task that waits for Belo B2B approval and marks the proposal EXECUTED."""
    try:
        confirm_result = await executor_service.mcp_client.wait_for_approval(confirm_tool, tx_id)
        new_hash = confirm_result.get("tx_hash")
        tx_hashes = list(receipt.tx_hashes)
        if new_hash and str(new_hash) not in tx_hashes:
            tx_hashes.append(str(new_hash))
        final_receipt = ExecutionReceipt(
            proposal_id=receipt.proposal_id,
            status="EXECUTED",
            tx_hashes=tx_hashes,
            executed_steps=receipt.executed_steps,
            belo_approval_url=receipt.belo_approval_url,
            belo_status="EXECUTED",
            timestamp=datetime.now(timezone.utc),
        )
        updated = update_proposal_status(
            proposal_id=proposal_id,
            status="EXECUTED",
            approval_mode=approval_mode,
            signature=signature,
            receipt=final_receipt,
            selected_route=selected_route,
        )
        apply_proposal_to_balances(user_id, updated)
        log_step(
            proposal_id=proposal_id,
            user_id=user_id,
            stage="MCP_EXECUTED",
            actor="BELO_MCP",
            summary="Confirmación completada en Belo B2B",
            metadata=final_receipt.model_dump(mode="json"),
        )
    except Exception as exc:
        logger.warning("Error esperando confirmación en Belo B2B para %s: %s", proposal_id, exc)
        update_proposal_status(proposal_id=proposal_id, status="FAILED")
        log_step(
            proposal_id=proposal_id,
            user_id=user_id,
            stage="MCP_EXECUTED",
            actor="BELO_MCP",
            summary=f"Error o expiración esperando confirmación en Belo B2B: {exc}",
            metadata={"tx_id": tx_id, "confirm_tool": confirm_tool, "error": str(exc)},
        )


def _is_demo_recipient(event: NormalizedEvent) -> bool:
    """Return True if the target recipient is explicitly prefixed as a sandbox demo target."""
    for candidate in (event.merchant_or_target, event.belotag, event.pix_key):
        cleaned = (candidate or "").strip().lower()
        if cleaned.startswith(("demo_", "@demo_", "$demo_")):
            return True
    return False


def _finalize_or_schedule_belo_approval(
    *,
    proposal_id: str,
    user_id: str,
    approval_mode: Literal["AUTO_RULE", "HUMAN_APPROVED"],
    signature: str,
    receipt: ExecutionReceipt,
    selected_route: Optional[RouteOption],
    automatic: bool,
    execution_mode: Optional[str] = None,
) -> ProposalResponse:
    """Persist either EXECUTED immediately or PENDING_APPROVAL + background Belo polling."""
    audit_metadata = receipt.model_dump(mode="json")
    if execution_mode:
        audit_metadata["execution_mode"] = execution_mode

    if receipt.belo_status == "AWAITING_BELO_APPROVAL" and receipt.belo_approval_url:
        updated = update_proposal_status(
            proposal_id=proposal_id,
            status="PENDING_APPROVAL",
            approval_mode=approval_mode,
            signature=signature,
            receipt=receipt,
            selected_route=selected_route,
        )
        log_step(
            proposal_id=proposal_id,
            user_id=user_id,
            stage="MCP_EXECUTED",
            actor="BELO_MCP",
            summary=_mcp_audit_summary(receipt, automatic=automatic),
            metadata=audit_metadata,
        )
        pending_target = _extract_pending_belo_confirm(receipt)
        if pending_target is not None:
            confirm_tool, tx_id = pending_target
            task = asyncio.create_task(
                _poll_belo_approval(
                    proposal_id=proposal_id,
                    user_id=user_id,
                    approval_mode=approval_mode,
                    signature=signature,
                    receipt=receipt,
                    selected_route=selected_route,
                    confirm_tool=confirm_tool,
                    tx_id=tx_id,
                )
            )
            _background_tasks.add(task)
            task.add_done_callback(_background_tasks.discard)
        return updated

    updated = update_proposal_status(
        proposal_id=proposal_id,
        status="EXECUTED",
        approval_mode=approval_mode,
        signature=signature,
        receipt=receipt,
        selected_route=selected_route,
    )
    apply_proposal_to_balances(user_id, updated)
    log_step(
        proposal_id=proposal_id,
        user_id=user_id,
        stage="MCP_EXECUTED",
        actor="BELO_MCP",
        summary=_mcp_audit_summary(receipt, automatic=automatic),
        metadata=audit_metadata,
    )
    return updated


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Liveness and runtime configuration summary."""
    fallback = is_memory_fallback()
    return {
        "status": "ok",
        "service": "belo-30x-agentic-banking",
        "persistence": "memory_fallback" if fallback else "supabase",
        "persistence_error": get_supabase_last_error() if fallback else None,
        "groq_model": settings.GROQ_MODEL,
        "dry_run": settings.DRY_RUN,
        "mock_mode": settings.MOCK_MODE,
        "scenarios": list_scenarios(),
        "alert_channels": channels_status(),
    }


@app.get("/api/belo/live-account")
async def get_belo_live_account() -> dict[str, Any]:
    """Return live balances and recent transactions from Belo B2B MCP without failing the UI."""
    if settings.MOCK_MODE:
        return {"connected": False, "balances": [], "recent_transactions": []}
    try:
        return await executor_service.mcp_client.get_live_account_summary()
    except Exception as exc:
        logger.warning("Error consultando /api/belo/live-account: %s", exc)
        return {"connected": False, "balances": [], "recent_transactions": []}


@app.post("/api/auth/register", response_model=AuthResponse, status_code=201)
async def register_user(payload: RegisterRequest) -> AuthResponse:
    """Register a new user with hashed password/PIN and return a signed bearer token."""
    try:
        password_hash = hash_password(payload.password)
        user = create_registered_user(
            belotag=payload.belotag,
            email=payload.email,
            password_hash=password_hash,
            full_name=payload.full_name,
        )
        user_info = UserSessionInfo.model_validate(sanitize_user(user))
        rules = get_user_rules(user_info.id)
        balances = initialize_user_balances(user_info.id)
        access_token = create_access_token(user_id=user_info.id, belotag=user_info.belotag)
        return AuthResponse(
            access_token=access_token,
            user=user_info,
            rules=rules,
            balances=balances,
        )
    except UserAlreadyExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Error durante el registro de usuario")
        raise HTTPException(
            status_code=500, detail=f"No se pudo completar el registro: {exc}"
        ) from exc


@app.post("/api/auth/login", response_model=AuthResponse)
async def login_user(payload: LoginRequest) -> AuthResponse:
    """Authenticate by $belotag or email and return a signed bearer session token."""
    identifier = (payload.identifier or "").strip()
    user_record = get_user_by_belotag_or_email(identifier, include_password_hash=True)
    stored_hash = str(user_record.get("password_hash") or "") if user_record else ""

    if user_record is None or not stored_hash or not verify_password(payload.password, stored_hash):
        raise HTTPException(
            status_code=401,
            detail="Credenciales inválidas. Verifica tu $belotag/correo y contraseña o PIN.",
        )

    user_info = UserSessionInfo.model_validate(sanitize_user(user_record))
    rules = get_user_rules(user_info.id)
    balances = get_user_balances(user_info.id)
    access_token = create_access_token(user_id=user_info.id, belotag=user_info.belotag)
    return AuthResponse(
        access_token=access_token,
        user=user_info,
        rules=rules,
        balances=balances,
    )


@app.get("/api/auth/me", response_model=SessionMeResponse)
async def fetch_current_session(
    current_user: UserSessionInfo = Depends(get_current_user),
) -> SessionMeResponse:
    """Return the authenticated user's profile, rules, and balances from the Bearer token."""
    rules = get_user_rules(current_user.id)
    balances = get_user_balances(current_user.id)
    return SessionMeResponse(user=current_user, rules=rules, balances=balances)


@app.post("/api/users/onboard", response_model=UserOnboardResponse)
async def onboard_user(payload: UserOnboardRequest) -> UserOnboardResponse:
    """Quick access by $belotag, only for accounts that have no password."""
    try:
        user = create_or_get_user(
            belotag=payload.belotag,
            full_name=payload.full_name,
            email=payload.email,
        )
        if user_has_password(str(user["id"])):
            raise HTTPException(
                status_code=401,
                detail="Esta cuenta tiene contraseña. Ingresa con tu contraseña o PIN.",
            )
        rules = get_user_rules(str(user["id"]))
        access_token = create_access_token(
            user_id=str(user["id"]), belotag=str(user["belotag"])
        )
        return UserOnboardResponse(
            access_token=access_token,
            user=user,
            rules=rules,
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Error durante onboarding de usuario")
        raise HTTPException(
            status_code=500, detail=f"No se pudo completar el onboarding: {exc}"
        ) from exc


@app.get("/api/users/{user_id}/balances", response_model=UserBalancesResponse)
async def fetch_user_balances(
    user_id: str,
    current_user: UserSessionInfo = Depends(get_current_user),
) -> UserBalancesResponse:
    """Get real-time persisted asset balances for a user (only the account owner)."""
    _require_owner(user_id, current_user)
    return get_user_balances(user_id)


@app.get("/api/users/{user_id}/rules", response_model=UserRuleConfig)
async def fetch_user_rules(
    user_id: str,
    current_user: UserSessionInfo = Depends(get_current_user),
) -> UserRuleConfig:
    """Get deterministic financial rules for a user."""
    if user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="No tienes permiso para consultar las reglas de otro usuario.",
        )
    return get_user_rules(user_id)


@app.put("/api/users/{user_id}/rules", response_model=UserRuleConfig)
async def update_user_rules(
    user_id: str,
    rules: UserRuleConfig,
    current_user: UserSessionInfo = Depends(get_current_user),
) -> UserRuleConfig:
    """Update deterministic financial rules for the signed-in user."""
    _require_owner(user_id, current_user)
    alloc = rules.income_allocation
    total_pct = alloc.liquidity_pct + alloc.savings_pct + alloc.investment_pct
    if alloc.enabled and total_pct != Decimal("100"):
        raise HTTPException(
            status_code=400,
            detail=(
                "La distribución de ingresos debe sumar exactamente 100% "
                f"(actual: {total_pct}%)."
            ),
        )
    return upsert_user_rules(user_id, rules)


@app.post("/api/events/process", response_model=ProcessEventResponse)
async def process_event(
    raw_event: RawEventInput,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> ProcessEventResponse:
    """Normalize, route, evaluate deterministically, explain, audit, and optionally auto-execute."""
    by_owner = _authorize_event(raw_event.source, raw_event.user_id, credentials)
    try:
        return await _process_event_pipeline(raw_event, by_owner)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Error procesando evento financiero")
        raise HTTPException(
            status_code=500, detail=f"Error al procesar el evento financiero: {exc}"
        ) from exc


@app.post("/api/events/simulate/{scenario_name}", response_model=ProcessEventResponse)
async def simulate_event(
    scenario_name: str,
    user_id: str = Query(..., min_length=1, description="ID del usuario obtenido en /api/users/onboard"),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> ProcessEventResponse:
    """Trigger one of the 4 pre-configured demo scenarios."""
    try:
        raw_event = build_scenario_event(scenario_name=scenario_name, user_id=user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    by_owner = _authorize_event(raw_event.source, user_id, credentials)
    return await _process_event_pipeline(raw_event, by_owner)


@app.get("/api/proposals/{proposal_id}")
async def fetch_proposal(
    proposal_id: str,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    x_approval_token: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    """Return a proposal and how the caller may decide it: session, magic link or none."""
    proposal = get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=404, detail=f"Propuesta '{proposal_id}' no encontrada."
        )

    user = _optional_user(credentials)
    access = "session" if user is not None and user.id == proposal.user_id else "none"
    link_expires_at: Optional[str] = None
    if x_approval_token:
        try:
            expiry = verify_magic_token(x_approval_token, proposal.id, proposal.user_id)
            access = "magic_link"
            link_expires_at = datetime.fromtimestamp(expiry, timezone.utc).isoformat()
        except MagicLinkError as exc:
            if access == "none":
                raise HTTPException(status_code=401, detail=str(exc)) from exc

    data = proposal.model_dump(mode="json")
    data["review_url"] = build_review_url(proposal.id)
    data["approval_access"] = access
    data["link_expires_at"] = link_expires_at
    return data


@app.post("/api/proposals/{proposal_id}/magic-link", response_model=MagicLinkResponse)
async def issue_magic_link(
    proposal_id: str,
    current_user: UserSessionInfo = Depends(get_current_user),
) -> MagicLinkResponse:
    """Give the owner a signed, expiring link to decide this proposal from another device."""
    proposal = _owned_actionable_proposal(proposal_id, current_user)
    link = magic_link_for(proposal)
    assert link is not None  # actionable proposals always have one
    return MagicLinkResponse(
        url=link.url,
        expires_at=datetime.fromtimestamp(link.expires_at, timezone.utc),
        ttl_minutes=settings.MAGIC_LINK_TTL_MINUTES,
    )


@app.post("/api/proposals/{proposal_id}/notify", response_model=AlertResponse)
async def resend_alert(
    proposal_id: str,
    current_user: UserSessionInfo = Depends(get_current_user),
) -> AlertResponse:
    """Send the alert again with a fresh link, for example after the previous one expired."""
    proposal = _owned_actionable_proposal(proposal_id, current_user)
    notification = await _send_alert(proposal, get_user_rules(proposal.user_id))
    return AlertResponse(channels=notification.get("channels", {}))


@app.get("/api/users/{user_id}/proposals", response_model=list[ProposalResponse])
async def fetch_user_proposals(
    user_id: str,
    current_user: UserSessionInfo = Depends(get_current_user),
) -> list[ProposalResponse]:
    """List all proposals for a user ordered from newest to oldest (only the account owner)."""
    _require_owner(user_id, current_user)
    return list_user_proposals(user_id)


# How the decider proved who they are; recorded in the audit trail.
AuthMethod = Literal["session", "magic_link", "telegram_button", "email_magic_link"]

# Proposals being decided right now, so two simultaneous requests cannot execute twice.
_decisions_in_progress: set[str] = set()


@app.post("/api/proposals/{proposal_id}/decide", response_model=ProposalResponse)
@app.post("/api/proposals/{proposal_id}/decision", response_model=ProposalResponse)
async def decide_proposal(
    proposal_id: str,
    decision_req: HumanDecisionRequest,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    x_approval_token: Optional[str] = Header(default=None),
) -> ProposalResponse:
    """Record a human APPROVE or REJECT decision and execute via mcp_belo if approved.

    Requires the owner's session, or the signed value of an approval link in X-Approval-Token.
    """
    proposal = get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=404, detail=f"Propuesta '{proposal_id}' no encontrada."
        )

    auth_method = _authorize_decision(
        proposal, credentials, x_approval_token, decision_req.decision
    )
    if auth_method == "magic_link" and decision_req.decided_via == "WEB_UI":
        decision_req = decision_req.model_copy(update={"decided_via": "MOBILE_LINK"})
    return await _execute_human_decision(proposal, decision_req, auth_method)


def _authorize_decision(
    proposal: ProposalResponse,
    credentials: Optional[HTTPAuthorizationCredentials],
    approval_value: Optional[str],
    decision: str,
) -> AuthMethod:
    user = _optional_user(credentials)
    is_owner = user is not None and user.id == proposal.user_id

    if approval_value:
        try:
            verify_magic_token(approval_value, proposal.id, proposal.user_id, decision)
            return "magic_link"
        except MagicLinkError as exc:
            if not is_owner:
                raise HTTPException(status_code=401, detail=str(exc)) from exc

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Para decidir inicia sesión o abre el enlace de aprobación que te enviamos.",
        )
    if not is_owner:
        raise HTTPException(
            status_code=403, detail="Tu sesión no tiene permiso sobre esta propuesta."
        )
    return "session"


async def _decide_from_telegram(proposal_id: str, decision: str) -> ProposalResponse:
    """Callback of the Telegram buttons; the bot module already checked chat and expiry."""
    proposal = get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=404, detail=f"Propuesta '{proposal_id}' no encontrada."
        )
    if proposal.status == "SUSPICIOUS_HOLD" and decision == "APPROVE":
        raise HTTPException(
            status_code=403,
            detail="Una operación retenida solo se aprueba desde la pantalla de revisión.",
        )
    return await _execute_human_decision(
        proposal,
        HumanDecisionRequest(decision=decision, decided_via="TELEGRAM"),
        "telegram_button",
    )


async def _execute_human_decision(
    proposal: ProposalResponse,
    decision_req: HumanDecisionRequest,
    auth_method: AuthMethod = "email_magic_link",
) -> ProposalResponse:
    """Shared UC3 -> UC9 human decision and execution pipeline, one decision at a time."""
    if proposal.id in _decisions_in_progress:
        raise HTTPException(
            status_code=409, detail="Ya se está procesando una decisión sobre esta propuesta."
        )
    _decisions_in_progress.add(proposal.id)
    try:
        current = get_proposal(proposal.id)
        if current is None or current.status not in ACTIONABLE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"La propuesta '{proposal.id}' no puede decidirse en estado "
                    f"'{current.status if current else 'desconocido'}'."
                ),
            )
        return await _apply_decision(current, decision_req, auth_method)
    finally:
        _decisions_in_progress.discard(proposal.id)


async def _apply_decision(
    proposal: ProposalResponse,
    decision_req: HumanDecisionRequest,
    auth_method: AuthMethod,
) -> ProposalResponse:
    proposal_id = proposal.id

    # UC11: a held operation needs a matching proof (or support) before it can be approved.
    if decision_req.decision == "APPROVE":
        blocked = approval_block_reason(proposal)
        if blocked:
            raise HTTPException(status_code=409, detail=blocked)

    if decision_req.decision == "REJECT":
        log_step(
            proposal_id=proposal.id,
            user_id=proposal.user_id,
            stage="HUMAN_DECISION",
            actor="HUMAN",
            summary=(
                f"Usuario decidió {decision_req.decision} vía {decision_req.decided_via}."
                + (f" Comentario: {decision_req.user_comment}" if decision_req.user_comment else "")
            ),
            metadata={**decision_req.model_dump(mode="json"), "auth_method": auth_method},
        )
        return update_proposal_status(
            proposal_id=proposal.id,
            status="REJECTED",
        )

    # Resolve route to execute (recommended by default, or manually overridden by human)
    recommended_route_id = proposal.selected_route.route_id if proposal.selected_route else None
    route_to_execute = proposal.selected_route or _build_direct_fallback_route(
        proposal.normalized_event
    )
    requested_route_id = (decision_req.selected_route_id or "").strip()

    if requested_route_id and requested_route_id != recommended_route_id:
        all_candidates = list(proposal.candidate_routes or []) + list(proposal.alternative_routes or [])
        chosen_route = next((r for r in all_candidates if r.route_id == requested_route_id), None)
        if chosen_route is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"La ruta '{requested_route_id}' no se encontró entre las rutas evaluadas "
                    f"de la propuesta '{proposal_id}'."
                ),
            )

        # Validate chosen route chains against user_rules.allowed_chains
        rules = get_user_rules(proposal.user_id)
        allowed_chains = {c.strip().lower() for c in rules.allowed_chains}
        if allowed_chains:
            route_chains: set[str] = set()
            for step in chosen_route.steps:
                ch = (step.chain or "").strip().lower()
                if ch and ch != "belo_custodial":
                    route_chains.add(ch)
                dest = step.details.get("destination_chain") if isinstance(step.details, dict) else None
                if isinstance(dest, str) and dest.strip() and dest.strip().lower() != "belo_custodial":
                    route_chains.add(dest.strip().lower())
            disallowed = sorted(c for c in route_chains if c not in allowed_chains)
            if disallowed:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"La ruta '{chosen_route.route_id}' utiliza redes no permitidas por tus reglas: "
                        f"{', '.join(disallowed)} (permitidas: {', '.join(sorted(allowed_chains))})."
                    ),
                )

        # Persist human-selected route before execution and log explicit override
        proposal = update_proposal_selected_route(proposal.id, chosen_route)
        route_to_execute = chosen_route
        log_step(
            proposal_id=proposal.id,
            user_id=proposal.user_id,
            stage="HUMAN_ROUTE_OVERRIDE",
            actor="HUMAN",
            summary=(
                f"Usuario eligió manualmente la ruta alternativa '{chosen_route.route_id}' "
                f"({chosen_route.network}, costo {chosen_route.total_cost_pct}%) "
                f"en lugar de la recomendada '{recommended_route_id}'."
            ),
            metadata={
                "previous_route_id": recommended_route_id,
                "selected_route_id": chosen_route.route_id,
                "selected_network": chosen_route.network,
                "selected_fee_usd": str(chosen_route.estimated_fee_usd),
                "selected_cost_pct": str(chosen_route.total_cost_pct),
                "selected_output": str(chosen_route.estimated_output),
                "decided_via": decision_req.decided_via,
            },
        )

    force_simulation = (
        decision_req.execution_mode == "simulation"
        or _is_demo_recipient(proposal.normalized_event)
    )
    effective_execution_mode = (
        "simulation"
        if force_simulation
        else (
            decision_req.execution_mode
            or ("simulation" if (settings.MOCK_MODE or settings.DRY_RUN) else "live")
        )
    )

    log_step(
        proposal_id=proposal.id,
        user_id=proposal.user_id,
        stage="HUMAN_DECISION",
        actor="HUMAN",
        summary=(
            f"Usuario decidió {decision_req.decision} vía {decision_req.decided_via} "
            f"con ruta '{route_to_execute.route_id}' (modo: {effective_execution_mode})."
            + (f" Comentario: {decision_req.user_comment}" if decision_req.user_comment else "")
        ),
        metadata={
            **decision_req.model_dump(mode="json"),
            "auth_method": auth_method,
            "executed_route_id": route_to_execute.route_id,
            "execution_mode": effective_execution_mode,
        },
    )

    # APPROVE -> sign ValidatedApproval and execute via mcp_belo ExecutorService (UC9)
    approval = create_validated_approval(
        proposal_id=proposal.id,
        approved_by="HUMAN_APPROVED",
    )

    try:
        receipt = await executor_service.execute_route(
            proposal_id=proposal.id,
            route=route_to_execute,
            amount=proposal.normalized_event.amount,
            approval=approval,
            force_simulation=force_simulation,
        )
    except UnauthorizedExecutionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Error ejecutando propuesta aprobada")
        update_proposal_status(proposal_id=proposal.id, status="FAILED")
        raise HTTPException(
            status_code=500, detail=f"Error al ejecutar la propuesta en Belo MCP: {exc}"
        ) from exc

    return _finalize_or_schedule_belo_approval(
        proposal_id=proposal.id,
        user_id=proposal.user_id,
        approval_mode="HUMAN_APPROVED",
        signature=approval.signature_hash,
        receipt=receipt,
        selected_route=route_to_execute,
        automatic=False,
        execution_mode=effective_execution_mode,
    )


def _already_decided_message(status: str) -> str:
    """Return a user-friendly Spanish idempotency message for non-pending proposals."""
    messages = {
        "EXECUTED": "Esta operación ya fue aprobada y ejecutada previamente.",
        "HUMAN_APPROVED": "Esta operación ya fue aprobada previamente.",
        "AUTO_APPROVED": "Esta operación ya fue auto-aprobada por tus reglas.",
        "REJECTED": "Esta operación ya fue rechazada previamente.",
        "BLOCKED_RULE": "Esta operación fue bloqueada por tus reglas de seguridad.",
        "FAILED": "Esta operación ya fue procesada pero falló durante su ejecución.",
    }
    return messages.get(
        status,
        f"Esta operación ya no se encuentra pendiente (estado actual: {status}).",
    )


@app.post("/api/proposals/magic-decision", response_model=MagicDecisionResponse)
async def decide_proposal_via_magic_link(
    payload: MagicDecisionRequest,
) -> MagicDecisionResponse:
    """Validate a signed email Magic Link JWT (no browser session required) and apply UC3/UC9."""
    try:
        claims = verify_magic_link_token(payload.token)
    except MagicTokenExpiredError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    except MagicTokenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    proposal_id = str(claims["proposal_id"])
    token_user_id = str(claims["user_id"])
    token_action = str(claims["action"]).lower()

    requested_action = (
        payload.decision.strip().lower() if payload.decision else token_action
    )
    if requested_action not in {"approve", "reject"}:
        raise HTTPException(
            status_code=400,
            detail="Decisión inválida. Debe ser 'approve' o 'reject'.",
        )
    if token_action in {"approve", "reject"} and requested_action != token_action:
        raise HTTPException(
            status_code=403,
            detail="El enlace mágico no corresponde a la acción solicitada.",
        )

    normalized_decision = "APPROVE" if requested_action == "approve" else "REJECT"

    proposal = get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=404,
            detail="La propuesta asociada a este enlace mágico no fue encontrada.",
        )

    if proposal.user_id != token_user_id:
        raise HTTPException(
            status_code=403,
            detail="El enlace mágico no pertenece al titular de esta propuesta.",
        )

    # Idempotency: if already decided or no longer pending, return current state cleanly
    if proposal.status != "PENDING_APPROVAL":
        return MagicDecisionResponse(
            status="ALREADY_DECIDED",
            already_decided=True,
            decision=normalized_decision,
            message=_already_decided_message(proposal.status),
            proposal=proposal,
        )

    updated = await _execute_human_decision(
        proposal=proposal,
        decision_req=HumanDecisionRequest(
            decision=normalized_decision,
            decided_via="EMAIL_MAGIC_LINK",
        ),
    )

    if normalized_decision == "APPROVE":
        return MagicDecisionResponse(
            status="EXECUTED",
            already_decided=False,
            decision="APPROVE",
            message="Operación aprobada y ejecutada exitosamente mediante Magic Link.",
            proposal=updated,
        )

    return MagicDecisionResponse(
        status="REJECTED",
        already_decided=False,
        decision="REJECT",
        message="Operación rechazada correctamente mediante Magic Link. No se movieron fondos.",
        proposal=updated,
    )


@app.get("/api/proposals/{proposal_id}/audit", response_model=list[AuditStepEntry])
async def fetch_proposal_audit(
    proposal_id: str,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    x_approval_token: Optional[str] = Header(default=None),
) -> list[AuditStepEntry]:
    """Return the complete chronological audit trail for a proposal.

    Solo para el dueño con sesión o para quien tenga un enlace de aprobación válido.
    """
    proposal = get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=404, detail=f"Propuesta '{proposal_id}' no encontrada."
        )
    user = _optional_user(credentials)
    if user is None or user.id != proposal.user_id:
        try:
            if not x_approval_token:
                raise MagicLinkError("Falta la sesión o el enlace de aprobación.")
            verify_magic_token(x_approval_token, proposal.id, proposal.user_id)
        except MagicLinkError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
    return get_proposal_audit_logs(proposal_id)


@app.post("/api/proposals/{proposal_id}/escalate", response_model=EscalationResponse)
async def escalate_proposal_to_support(
    proposal_id: str,
    payload: EscalationRequest | None = None,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    x_approval_token: Optional[str] = Header(default=None),
) -> EscalationResponse:
    """UC12: open a simulated Belo Support review ticket when the risk persists."""
    proposal = get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=404, detail=f"Propuesta '{proposal_id}' no encontrada."
        )
    _authorize_decision(proposal, credentials, x_approval_token, "APPROVE")
    if proposal.status not in ESCALATABLE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Solo se escalan operaciones con riesgo persistente "
                f"({', '.join(sorted(ESCALATABLE_STATUSES))}); "
                f"esta propuesta está en estado '{proposal.status}'."
            ),
        )

    user_comment = payload.user_comment if payload is not None else None
    ticket, already_escalated = escalate_proposal(
        proposal, user_comment=user_comment, actor="COMPLIANCE"
    )
    if already_escalated:
        return EscalationResponse(
            ticket=ticket,
            already_escalated=True,
            message=(
                f"Esta operación ya tiene el ticket {ticket.ticket_id} "
                "abierto en Soporte Belo."
            ),
        )

    logger.info(
        "UC12: proposal %s escalated to Belo Support as ticket %s",
        proposal.id,
        ticket.ticket_id,
    )
    return EscalationResponse(
        ticket=ticket,
        already_escalated=False,
        message=(
            f"Ticket {ticket.ticket_id} creado. Soporte Belo revisará el caso en "
            f"hasta {ticket.sla_hours} horas hábiles."
        ),
    )


@app.get("/api/proposals/{proposal_id}/support-ticket", response_model=Optional[SupportTicket])
async def fetch_support_ticket(
    proposal_id: str,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    x_approval_token: Optional[str] = Header(default=None),
) -> Optional[SupportTicket]:
    """UC12: return the simulated support ticket of a proposal, or null if never escalated."""
    proposal = get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=404, detail=f"Propuesta '{proposal_id}' no encontrada."
        )
    _authorize_decision(proposal, credentials, x_approval_token, "APPROVE")
    return get_support_ticket(proposal_id)


@app.get("/api/proposals/{proposal_id}/audit-pdf")
async def download_proposal_audit_pdf(
    proposal_id: str,
    current_user: UserSessionInfo = Depends(get_current_user),
) -> Response:
    """Generate and download an individual PDF audit receipt for a proposal."""
    proposal = get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=404, detail=f"Propuesta '{proposal_id}' no encontrada."
        )
    if proposal.user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="No tienes permiso para descargar el comprobante de esta propuesta.",
        )

    audit_logs = get_proposal_audit_logs(proposal_id)
    pdf_bytes = generate_proposal_audit_pdf(
        proposal=proposal,
        user=current_user,
        audit_logs=audit_logs,
    )
    filename = f"belo-auditoria-{proposal.id[:8]}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/users/{user_id}/reports/summary-pdf")
async def download_user_summary_pdf(
    user_id: str,
    current_user: UserSessionInfo = Depends(get_current_user),
) -> Response:
    """Generate and download a consolidated PDF statement of all user operations."""
    if user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="No tienes permiso para descargar el resumen de otro usuario.",
        )

    proposals = list_user_proposals(user_id)
    pdf_bytes = generate_user_summary_pdf(user=current_user, proposals=proposals)
    safe_tag = current_user.belotag.lstrip("$").replace(" ", "_") or "usuario"
    filename = f"belo-resumen-{safe_tag}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class SupportChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    history: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


class SupportChatResponse(BaseModel):
    reply: str


@app.post("/api/support/chat", response_model=SupportChatResponse)
async def support_chat(
    payload: SupportChatRequest,
    current_user: UserSessionInfo = Depends(get_current_user),
) -> SupportChatResponse:
    """Agentic Belo Support assistant backed by Groq with live user balances, rules, tickets, and FX rates."""
    import httpx

    balances = get_user_balances(current_user.id)
    rules = get_user_rules(current_user.id)
    proposals = list_user_proposals(current_user.id)

    tickets: list[SupportTicket] = []
    for prop in proposals:
        ticket = get_support_ticket(prop.id)
        if ticket is not None:
            tickets.append(ticket)

    price_client = BeloPriceClient()
    rate_lines: list[str] = []
    for pair in ("USDT/USD", "USDC/USD", "USDT/ARS", "ARGt/USDT", "USDT/COP", "COLt/USDT"):
        try:
            q = await price_client.get_price(pair)
            rate_lines.append(f"- {pair}: mid={q.mid} (bid={q.bid}, ask={q.ask}, fuente={q.source})")
        except Exception as exc:
            logger.debug("Support chat rate lookup skipped for %s: %s", pair, exc)

    assets_summary = ", ".join(
        f"{a.balance} {a.ticker} ({a.chain}, ≈ ${a.usd_value} USD)" for a in balances.assets
    ) or "sin activos"

    tickets_summary = (
        "\n".join(
            f"- {t.ticket_id} | estado={t.status} | riesgo={t.risk_level} | SLA={t.sla_hours}h | {t.case_summary}"
            for t in tickets[:10]
        )
        if tickets
        else "Sin tickets de soporte abiertos."
    )

    system_prompt = (
        "Eres el Asistente de Soporte de Belo 30x Agentic Banking. "
        "Responde de forma clara y directa en español. Usa líneas cortas con viñetas simples ('• ') "
        "cuando listes tasas o reglas, y evita bloques densos o sintaxis Markdown compleja. "
        "Usa únicamente los datos reales del usuario proporcionados abajo; nunca inventes saldos, tasas, tickets ni ejecuciones.\n"
        "IMPORTANTE: No puedes ejecutar pagos, swaps, bridges ni aprobar operaciones desde este chat. "
        "Si el usuario pide realizar una operación financiera, indícale amablemente que use el "
        "'Asistente de Operaciones' en la pantalla de Inicio / Eventos.\n\n"
        f"Usuario: {current_user.full_name} ({current_user.belotag})\n"
        f"Saldos actuales: Total ≈ ${balances.total_usd} USD (≈ {balances.total_ars} ARS, tasa ARS/USD={balances.ars_per_usd}). "
        f"Detalle: {assets_summary}.\n"
        f"Reglas activas:\n"
        f"- Tope por transacción: ${rules.max_single_tx_usd} USD\n"
        f"- Presupuesto mensual: ${rules.monthly_budget_usd} USD\n"
        f"- Reserva mínima protegida: ${rules.min_reserve_balance_usd} USD\n"
        f"- Auto-aprobar recurrentes hasta: ${rules.auto_approve_recurring_under_usd} USD\n"
        f"- Multiplicador anomalías: {rules.anomaly_threshold_multiplier}x\n"
        f"- Redes permitidas: {', '.join(rules.allowed_chains) or 'ninguna'}\n"
        f"- Comercios confiables: {', '.join(rules.allowed_merchants) or 'ninguno'}\n\n"
        f"Tickets de soporte del usuario:\n{tickets_summary}\n\n"
        f"Tasas actuales (BeloPriceClient):\n" + ("\n".join(rate_lines) if rate_lines else "- No disponibles temporalmente.") + "\n\n"
        "Cómo funciona el sistema Belo 30x:\n"
        "- Reglas determinísticas: el motor de políticas evalúa cada evento antes de ejecutar; el agente IA nunca puede saltarse tus límites.\n"
        "- Aprobación por Magic Link: para eventos autónomos pendientes o retenidos, se envía un enlace firmado temporal por EmailJS sin requerir contraseña.\n"
        "- Validación de comprobantes por OCR: en operaciones retenidas (SUSPICIOUS_HOLD), el usuario adjunta una factura/recibo (imagen o PDF); "
        "se extrae el texto (OCR.space para imágenes, pypdf para PDF) y el agente IA verifica monto (±2%) y comercio. Si coincide y el riesgo es revisable, "
        "habilita la aprobación; si hay discrepancia o riesgo alto, escala automáticamente a Soporte Belo generando un ticket BELO-SUP-XXXXXX.\n"
        "- Rutas multi-venue: el optimizador compara rutas en Curve, LayerZero, Morpho Vaults y Belo Direct mostrando tarifas, tiempo estimado y salida neta."
    )

    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in payload.history[-10:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = str(item.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:2000]})
    messages.append({"role": "user", "content": payload.message.strip()})

    api_key = (settings.GROQ_API_KEY or "").strip()
    if not api_key:
        logger.warning("GROQ_API_KEY not configured for /api/support/chat")
        return SupportChatResponse(
            reply=(
                f"Tu saldo total es de ${balances.total_usd} USD y tu tope por transacción es de "
                f"${rules.max_single_tx_usd} USD. (El modelo Groq no está configurado en este entorno)."
            )
        )

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                GROQ_CHAT_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": settings.GROQ_MODEL,
                    "temperature": 0.3,
                    "messages": messages,
                },
            )
            response.raise_for_status()
            body = response.json()
            raw_reply = body["choices"][0]["message"]["content"]
            clean_reply = strip_think_blocks(raw_reply).strip()
            return SupportChatResponse(
                reply=clean_reply or "No recibí una respuesta del asistente. Intentá nuevamente."
            )
    except Exception as exc:
        logger.warning("Groq support_chat failed for user %s: %s", current_user.id, exc)
        return SupportChatResponse(
            reply=(
                "En este momento no pude conectar con el asistente de IA. "
                f"Como referencia rápida, tu saldo total es de ${balances.total_usd} USD y tu tope "
                f"por transacción es de ${rules.max_single_tx_usd} USD."
            )
        )


# UC11: proof of support for held operations.
app.include_router(build_case_router(_authorize_decision))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
