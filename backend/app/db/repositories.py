"""Repository layer for users, rules, proposals, and audit logs.

Uses Supabase (PostgreSQL) when configured and reachable, with seamless
automatic fallback to an in-memory store so local demos never break.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal, Optional

from app.db.session import get_supabase_client, mark_supabase_fallback, memory_store
from app.mcp_belo.schemas.models import ExecutionReceipt, RouteOption
from app.schemas.audit import AuditStepEntry
from app.schemas.balances import AssetBalance, UserBalancesResponse
from app.schemas.proposals import ProposalCreate, ProposalResponse, ProposalStatus
from app.schemas.rules import UserRuleConfig

logger = logging.getLogger(__name__)

_RESOLVED_STATUSES: frozenset[str] = frozenset(
    {"EXECUTED", "REJECTED", "BLOCKED_RULE", "SUSPICIOUS_HOLD", "FAILED"}
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class UserAlreadyExistsError(Exception):
    """Raised when attempting to register a user whose $belotag or email is already taken."""


def _normalize_belotag(belotag: str) -> str:
    cleaned = belotag.strip()
    if not cleaned:
        raise ValueError("El $belotag no puede estar vacío.")
    return cleaned if cleaned.startswith("$") else f"${cleaned}"


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def sanitize_user(user: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a user record with password_hash stripped."""
    return {k: v for k, v in user.items() if k != "password_hash"}


def _proposal_row_to_model(row: dict[str, Any]) -> ProposalResponse:
    """Hydrate a ProposalResponse from a Supabase row or in-memory dict."""
    return ProposalResponse.model_validate(
        {
            "id": str(row["id"]),
            "user_id": str(row["user_id"]),
            "normalized_event": row["normalized_event"],
            "selected_route": row.get("selected_route"),
            "alternative_routes": row.get("alternative_routes") or [],
            "candidate_routes": row.get("candidate_routes") or [],
            "status": row["status"],
            "approval_mode": row.get("approval_mode"),
            "human_explanation": row["human_explanation"],
            "rule_evaluation_reason": row["rule_evaluation_reason"],
            "approval_signature": row.get("approval_signature"),
            "execution_receipt": row.get("execution_receipt"),
            "created_at": row["created_at"],
            "resolved_at": row.get("resolved_at"),
        }
    )


def _audit_row_to_model(row: dict[str, Any]) -> AuditStepEntry:
    """Hydrate an AuditStepEntry from a Supabase row or in-memory dict."""
    return AuditStepEntry.model_validate(
        {
            "proposal_id": str(row["proposal_id"]),
            "user_id": str(row["user_id"]),
            "step_order": int(row["step_order"]),
            "stage": row["stage"],
            "actor": row["actor"],
            "summary": row["summary"],
            "metadata": row.get("metadata") or {},
            "created_at": row["created_at"],
        }
    )


def create_or_get_user(
    belotag: str,
    full_name: str = "",
    email: str = "",
) -> dict[str, Any]:
    """Return an existing user by $belotag or create one with default rules."""
    normalized_tag = _normalize_belotag(belotag)
    client = get_supabase_client()

    if client is not None:
        try:
            existing = (
                client.table("users")
                .select("*")
                .eq("belotag", normalized_tag)
                .limit(1)
                .execute()
            )
            if existing.data:
                user = existing.data[0]
                # Ensure default rules exist for this user
                get_user_rules(str(user["id"]))
                return sanitize_user(user)

            user_id = str(uuid.uuid4())
            now_iso = _utc_now().isoformat()
            normalized_email = _normalize_email(email)
            payload = {
                "id": user_id,
                "belotag": normalized_tag,
                "full_name": full_name.strip() or normalized_tag.lstrip("$"),
                "email": normalized_email,
                "created_at": now_iso,
            }
            inserted = client.table("users").insert(payload).execute()
            user = inserted.data[0] if inserted.data else payload
            upsert_user_rules(str(user["id"]), UserRuleConfig())
            return sanitize_user(user)
        except Exception as exc:
            mark_supabase_fallback(exc)

    # In-memory fallback
    existing_id = memory_store.users_by_belotag.get(normalized_tag.lower())
    if existing_id and existing_id in memory_store.users:
        user = memory_store.users[existing_id]
        if existing_id not in memory_store.user_rules:
            memory_store.user_rules[existing_id] = UserRuleConfig().model_dump(mode="json")
        return sanitize_user(user)

    user_id = str(uuid.uuid4())
    normalized_email = _normalize_email(email)
    user = {
        "id": user_id,
        "belotag": normalized_tag,
        "full_name": full_name.strip() or normalized_tag.lstrip("$"),
        "email": normalized_email,
        "created_at": _utc_now().isoformat(),
    }
    memory_store.users[user_id] = user
    memory_store.users_by_belotag[normalized_tag.lower()] = user_id
    if normalized_email:
        memory_store.users_by_email[normalized_email] = user_id
    memory_store.user_rules[user_id] = UserRuleConfig().model_dump(mode="json")
    return sanitize_user(user)


def get_user_by_id(user_id: str) -> Optional[dict[str, Any]]:
    """Fetch a sanitized user by UUID, or None if not found."""
    client = get_supabase_client()

    if client is not None:
        try:
            res = (
                client.table("users")
                .select("*")
                .eq("id", user_id)
                .limit(1)
                .execute()
            )
            if res.data:
                return sanitize_user(res.data[0])
            return None
        except Exception as exc:
            mark_supabase_fallback(exc)

    user = memory_store.users.get(user_id)
    return sanitize_user(user) if user is not None else None


def get_user_by_belotag_or_email(
    identifier: str,
    include_password_hash: bool = False,
) -> Optional[dict[str, Any]]:
    """Find a user by $belotag or email. Strips password_hash unless explicitly requested."""
    raw = identifier.strip()
    if not raw:
        return None

    is_email = "@" in raw
    normalized_email = _normalize_email(raw)
    normalized_tag = _normalize_belotag(raw) if not is_email else ""

    client = get_supabase_client()
    if client is not None:
        try:
            if is_email:
                res = (
                    client.table("users")
                    .select("*")
                    .eq("email", normalized_email)
                    .limit(1)
                    .execute()
                )
            else:
                res = (
                    client.table("users")
                    .select("*")
                    .eq("belotag", normalized_tag)
                    .limit(1)
                    .execute()
                )
            if res.data:
                row = res.data[0]
                return dict(row) if include_password_hash else sanitize_user(row)
            return None
        except Exception as exc:
            mark_supabase_fallback(exc)

    user_id: Optional[str] = None
    if is_email:
        user_id = memory_store.users_by_email.get(normalized_email)
    else:
        user_id = memory_store.users_by_belotag.get(normalized_tag.lower())
        if user_id is None:
            user_id = memory_store.users_by_email.get(normalized_email)

    if user_id and user_id in memory_store.users:
        row = memory_store.users[user_id]
        return dict(row) if include_password_hash else sanitize_user(row)
    return None


def user_has_password(user_id: str) -> bool:
    """Whether the account is protected by a password. Answers True if it cannot tell."""
    client = get_supabase_client()

    if client is not None:
        try:
            res = (
                client.table("users")
                .select("password_hash")
                .eq("id", user_id)
                .limit(1)
                .execute()
            )
            return bool(res.data and res.data[0].get("password_hash"))
        except Exception as exc:
            mark_supabase_fallback(exc)
            return True

    return bool(memory_store.users.get(user_id, {}).get("password_hash"))


def create_registered_user(
    belotag: str,
    email: str,
    password_hash: str,
    full_name: str = "",
) -> dict[str, Any]:
    """Register a new user with password_hash, raising UserAlreadyExistsError on conflict."""
    normalized_tag = _normalize_belotag(belotag)
    normalized_email = _normalize_email(email)
    if not normalized_email or "@" not in normalized_email:
        raise ValueError("Debes proporcionar un correo electrónico válido.")

    if get_user_by_belotag_or_email(normalized_tag) is not None:
        raise UserAlreadyExistsError(
            f"El usuario con $belotag '{normalized_tag}' ya está registrado."
        )
    if get_user_by_belotag_or_email(normalized_email) is not None:
        raise UserAlreadyExistsError(
            f"El correo electrónico '{normalized_email}' ya está registrado."
        )

    user_id = str(uuid.uuid4())
    now_iso = _utc_now().isoformat()
    payload: dict[str, Any] = {
        "id": user_id,
        "belotag": normalized_tag,
        "full_name": full_name.strip() or normalized_tag.lstrip("$"),
        "email": normalized_email,
        "password_hash": password_hash,
        "created_at": now_iso,
    }

    client = get_supabase_client()
    if client is not None:
        try:
            inserted = client.table("users").insert(payload).execute()
            saved = inserted.data[0] if inserted.data else payload
            # Mirror in memory_store so active sessions never break if a secondary table falls back
            memory_store.users[str(saved["id"])] = dict(saved)
            memory_store.users_by_belotag[normalized_tag.lower()] = str(saved["id"])
            memory_store.users_by_email[normalized_email] = str(saved["id"])
            upsert_user_rules(str(saved["id"]), UserRuleConfig())
            return sanitize_user(saved)
        except Exception as exc:
            mark_supabase_fallback(exc)

    memory_store.users[user_id] = payload
    memory_store.users_by_belotag[normalized_tag.lower()] = user_id
    memory_store.users_by_email[normalized_email] = user_id
    memory_store.user_rules[user_id] = UserRuleConfig().model_dump(mode="json")
    return sanitize_user(payload)


_USER_RULES_COLUMNS: tuple[str, ...] = (
    "max_single_tx_usd",
    "monthly_budget_usd",
    "min_reserve_balance_usd",
    "auto_approve_recurring_under_usd",
    "require_approval_for_swaps",
    "require_approval_for_investments",
    "require_approval_for_bridges",
    "allowed_merchants",
    "allowed_chains",
    "income_allocation",
    "notify_on_blocked",
    "notify_on_pending_approval",
    "notification_channel",
    "anomaly_threshold_multiplier",
)


def _extract_flat_user_rules(row: dict[str, Any]) -> UserRuleConfig:
    """Parse flat public.user_rules columns (ignoring legacy rules_config/config JSONB)."""
    flat_data = {
        col: row[col]
        for col in _USER_RULES_COLUMNS
        if col in row and row[col] is not None
    }
    return UserRuleConfig.model_validate(flat_data)


def get_user_rules(user_id: str) -> UserRuleConfig:
    """Fetch a user's deterministic rules, initializing defaults if missing."""
    client = get_supabase_client()

    if client is not None:
        try:
            res = (
                client.table("user_rules")
                .select("*")
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            )
            if res.data:
                parsed = _extract_flat_user_rules(res.data[0])
                memory_store.user_rules[user_id] = parsed.model_dump(mode="json")
                return parsed
            default_rules = UserRuleConfig()
            return upsert_user_rules(user_id, default_rules)
        except Exception as exc:
            logger.exception("Error leyendo user_rules desde Supabase para %s", user_id)
            mark_supabase_fallback(exc)

    stored = memory_store.user_rules.get(user_id)
    if stored is None:
        default_rules = UserRuleConfig()
        memory_store.user_rules[user_id] = default_rules.model_dump(mode="json")
        return default_rules
    return UserRuleConfig.model_validate(stored)


def upsert_user_rules(user_id: str, rules: UserRuleConfig) -> UserRuleConfig:
    """Create or update a user's deterministic rules configuration."""
    serialized = rules.model_dump(mode="json")
    flat_fields = {
        col: serialized[col]
        for col in _USER_RULES_COLUMNS
        if col in serialized
    }
    client = get_supabase_client()

    if client is not None:
        now_iso = _utc_now().isoformat()
        try:
            payload = {
                "user_id": user_id,
                **flat_fields,
                "updated_at": now_iso,
            }
            res = (
                client.table("user_rules")
                .upsert(
                    payload,
                    on_conflict="user_id",
                    returning="representation",
                )
                .execute()
            )
            persisted = _extract_flat_user_rules(res.data[0]) if res.data else rules
            memory_store.user_rules[user_id] = persisted.model_dump(mode="json")
            return persisted
        except Exception as exc:
            logger.exception("Error guardando user_rules en Supabase para %s", user_id)
            mark_supabase_fallback(exc)

    memory_store.user_rules[user_id] = flat_fields
    return rules


def create_proposal(proposal: ProposalCreate) -> ProposalResponse:
    """Persist a new financial action proposal and return ProposalResponse."""
    proposal_id = str(uuid.uuid4())
    now = _utc_now()
    resolved_at = now if proposal.status in _RESOLVED_STATUSES else None

    serialized_create = proposal.model_dump(mode="json")
    row: dict[str, Any] = {
        "id": proposal_id,
        **serialized_create,
        "approval_signature": None,
        "execution_receipt": None,
        "created_at": now.isoformat(),
        "resolved_at": resolved_at.isoformat() if resolved_at else None,
    }

    client = get_supabase_client()
    if client is not None:
        try:
            inserted = client.table("proposals").insert(row).execute()
            saved_row = inserted.data[0] if inserted.data else row
            memory_store.proposals[proposal_id] = saved_row
            return _proposal_row_to_model(saved_row)
        except Exception as exc:
            mark_supabase_fallback(exc)

    memory_store.proposals[proposal_id] = row
    return _proposal_row_to_model(row)


def update_proposal_selected_route(
    proposal_id: str,
    selected_route: RouteOption,
) -> ProposalResponse:
    """Persist a human-selected alternative route onto an existing proposal before execution."""
    existing = get_proposal(proposal_id)
    if existing is None:
        raise KeyError(f"Propuesta '{proposal_id}' no encontrada.")

    serialized_route = selected_route.model_dump(mode="json")
    updates: dict[str, Any] = {"selected_route": serialized_route}

    client = get_supabase_client()
    if client is not None:
        try:
            updated = (
                client.table("proposals")
                .update(updates)
                .eq("id", proposal_id)
                .execute()
            )
            if updated.data:
                saved_row = updated.data[0]
                memory_store.proposals[proposal_id] = saved_row
                return _proposal_row_to_model(saved_row)
        except Exception as exc:
            mark_supabase_fallback(exc)

    row = existing.model_dump(mode="json")
    row.update(updates)
    memory_store.proposals[proposal_id] = row
    return _proposal_row_to_model(row)


def update_proposal_status(
    proposal_id: str,
    status: ProposalStatus,
    approval_mode: Optional[Literal["AUTO_RULE", "HUMAN_APPROVED"]] = None,
    signature: Optional[str] = None,
    receipt: Optional[ExecutionReceipt] = None,
    selected_route: Optional[RouteOption] = None,
) -> ProposalResponse:
    """Update status, approval signature, selected route, and execution receipt of an existing proposal."""
    existing = get_proposal(proposal_id)
    if existing is None:
        raise KeyError(f"Propuesta '{proposal_id}' no encontrada.")

    now_iso = _utc_now().isoformat()
    updates: dict[str, Any] = {"status": status}
    if approval_mode is not None:
        updates["approval_mode"] = approval_mode
    if signature is not None:
        updates["approval_signature"] = signature
    if receipt is not None:
        updates["execution_receipt"] = receipt.model_dump(mode="json")
    if selected_route is not None:
        updates["selected_route"] = selected_route.model_dump(mode="json")
    if status in _RESOLVED_STATUSES:
        updates["resolved_at"] = now_iso

    client = get_supabase_client()
    if client is not None:
        try:
            updated = (
                client.table("proposals")
                .update(updates)
                .eq("id", proposal_id)
                .execute()
            )
            if updated.data:
                saved_row = updated.data[0]
                memory_store.proposals[proposal_id] = saved_row
                return _proposal_row_to_model(saved_row)
        except Exception as exc:
            mark_supabase_fallback(exc)

    row = existing.model_dump(mode="json")
    row.update(updates)
    memory_store.proposals[proposal_id] = row
    return _proposal_row_to_model(row)


def get_proposal(proposal_id: str) -> Optional[ProposalResponse]:
    """Retrieve a single proposal by ID, or None if not found."""
    client = get_supabase_client()

    if client is not None:
        try:
            res = (
                client.table("proposals")
                .select("*")
                .eq("id", proposal_id)
                .limit(1)
                .execute()
            )
            if res.data:
                return _proposal_row_to_model(res.data[0])
            return None
        except Exception as exc:
            mark_supabase_fallback(exc)

    row = memory_store.proposals.get(proposal_id)
    return _proposal_row_to_model(row) if row is not None else None


def list_user_proposals(user_id: str) -> list[ProposalResponse]:
    """List all proposals for a user ordered from newest to oldest."""
    client = get_supabase_client()

    if client is not None:
        try:
            res = (
                client.table("proposals")
                .select("*")
                .eq("user_id", user_id)
                .order("created_at", desc=True)
                .execute()
            )
            return [_proposal_row_to_model(row) for row in (res.data or [])]
        except Exception as exc:
            mark_supabase_fallback(exc)

    rows = [
        row
        for row in memory_store.proposals.values()
        if str(row.get("user_id")) == user_id
    ]
    rows.sort(key=lambda r: str(r.get("created_at", "")), reverse=True)
    return [_proposal_row_to_model(row) for row in rows]


def append_audit_log(entry: AuditStepEntry) -> AuditStepEntry:
    """Append an immutable step entry to a proposal's audit trail."""
    serialized = entry.model_dump(mode="json")
    row = {"id": str(uuid.uuid4()), **serialized}

    client = get_supabase_client()
    if client is not None:
        try:
            client.table("audit_logs").insert(row).execute()
            memory_store.audit_logs.setdefault(entry.proposal_id, []).append(serialized)
            return entry
        except Exception as exc:
            if '"action"' in str(exc) or "23502" in str(exc):
                try:
                    client.table("audit_logs").insert({**row, "action": entry.stage}).execute()
                    memory_store.audit_logs.setdefault(entry.proposal_id, []).append(serialized)
                    return entry
                except Exception as alt_exc:
                    logger.warning("No se pudo guardar audit_log en Supabase (%s).", alt_exc)
                    memory_store.audit_logs.setdefault(entry.proposal_id, []).append(serialized)
                    return entry
            mark_supabase_fallback(exc)

    memory_store.audit_logs.setdefault(entry.proposal_id, []).append(serialized)
    return entry


def get_proposal_audit_logs(proposal_id: str) -> list[AuditStepEntry]:
    """Return ordered audit trail steps for a given proposal."""
    client = get_supabase_client()

    if client is not None:
        try:
            res = (
                client.table("audit_logs")
                .select("*")
                .eq("proposal_id", proposal_id)
                .order("step_order", desc=False)
                .execute()
            )
            return [_audit_row_to_model(row) for row in (res.data or [])]
        except Exception as exc:
            mark_supabase_fallback(exc)

    entries = list(memory_store.audit_logs.get(proposal_id, []))
    entries.sort(key=lambda item: int(item.get("step_order", 0)))
    return [_audit_row_to_model(item) for item in entries]


# ---------------------------------------------------------------------------
# User Balances (Supabase `user_balances` + in-memory fallback)
# ---------------------------------------------------------------------------

_ARS_PER_USD = Decimal("1200.00")

_ASSET_META: dict[str, tuple[str, Decimal]] = {
    "USDT": ("Tether", Decimal("1.00")),
    "USDC": ("USD Coin", Decimal("1.00")),
    "ARGT": ("Token argentino", (Decimal("1") / _ARS_PER_USD).quantize(Decimal("0.000001"))),
    "ARS": ("Peso argentino", (Decimal("1") / _ARS_PER_USD).quantize(Decimal("0.000001"))),
    "MEXT": ("Token mexicano", Decimal("0.055000")),
    "COLT": ("Token colombiano", Decimal("0.000240")),
}

_DEFAULT_INITIAL_BALANCES: list[dict[str, Any]] = [
    {"ticker": "USDT", "chain": "arbitrum", "balance": "1000.00"},
    {"ticker": "USDC", "chain": "base", "balance": "500.00"},
    {"ticker": "ARGt", "chain": "polygon", "balance": "250000.00"},
]


def _normalize_ticker(ticker: str) -> str:
    upper = ticker.strip().upper()
    if upper == "ARGT":
        return "ARGt"
    if upper == "MEXT":
        return "MEXt"
    if upper == "COLT":
        return "COLt"
    return upper or "USDT"


def _rows_to_balances_response(user_id: str, rows: list[dict[str, Any]]) -> UserBalancesResponse:
    assets: list[AssetBalance] = []
    total_usd = Decimal("0.00")
    latest_dt = _utc_now()

    for row in rows:
        ticker = _normalize_ticker(str(row.get("ticker", "USDT")))
        chain = str(row.get("chain", "arbitrum")).strip().lower() or "arbitrum"
        bal = Decimal(str(row.get("balance", "0"))).quantize(Decimal("0.01"))
        name, usd_rate = _ASSET_META.get(ticker.upper(), (ticker, Decimal("1.00")))
        usd_value = (bal * usd_rate).quantize(Decimal("0.01"))
        total_usd += usd_value
        assets.append(
            AssetBalance(
                ticker=ticker,
                name=name,
                chain=chain,
                balance=bal,
                usd_rate=usd_rate,
                usd_value=usd_value,
            )
        )

    total_ars = (total_usd * _ARS_PER_USD).quantize(Decimal("0.01"))
    return UserBalancesResponse(
        user_id=user_id,
        total_usd=total_usd.quantize(Decimal("0.01")),
        total_ars=total_ars,
        ars_per_usd=_ARS_PER_USD,
        assets=assets,
        updated_at=latest_dt,
    )


def _persist_balance_row(user_id: str, ticker: str, chain: str, balance: Decimal) -> None:
    norm_ticker = _normalize_ticker(ticker)
    norm_chain = chain.strip().lower() or "arbitrum"
    safe_balance = max(Decimal("0.00"), balance).quantize(Decimal("0.01"))
    now_iso = _utc_now().isoformat()

    client = get_supabase_client()
    if client is not None:
        try:
            payload = {
                "user_id": user_id,
                "ticker": norm_ticker,
                "chain": norm_chain,
                "balance": str(safe_balance),
                "updated_at": now_iso,
            }
            client.table("user_balances").upsert(
                payload, on_conflict="user_id,ticker,chain"
            ).execute()
        except Exception as exc:
            err_str = str(exc)
            if "PGRST204" in err_str or "column" in err_str.lower():
                logger.warning(
                    "Tabla user_balances en Supabase tiene un esquema distinto (%s); "
                    "manteniendo balances en memoria sin desactivar Supabase.",
                    exc,
                )
            else:
                mark_supabase_fallback(exc)

    rows = memory_store.user_balances.setdefault(user_id, [])
    for row in rows:
        if (
            _normalize_ticker(str(row["ticker"])) == norm_ticker
            and str(row["chain"]).lower() == norm_chain
        ):
            row["balance"] = str(safe_balance)
            row["updated_at"] = now_iso
            return
    rows.append(
        {
            "user_id": user_id,
            "ticker": norm_ticker,
            "chain": norm_chain,
            "balance": str(safe_balance),
            "updated_at": now_iso,
        }
    )


def initialize_user_balances(user_id: str) -> UserBalancesResponse:
    """Seed default initial balances for a newly created user if none exist."""
    for item in _DEFAULT_INITIAL_BALANCES:
        _persist_balance_row(
            user_id=user_id,
            ticker=item["ticker"],
            chain=item["chain"],
            balance=Decimal(item["balance"]),
        )
    return get_user_balances(user_id)


def get_user_balances(user_id: str) -> UserBalancesResponse:
    """Return a user's persisted asset balances, seeding defaults if empty."""
    client = get_supabase_client()
    if client is not None:
        try:
            res = (
                client.table("user_balances")
                .select("*")
                .eq("user_id", user_id)
                .execute()
            )
            if res.data:
                memory_store.user_balances[user_id] = list(res.data)
                return _rows_to_balances_response(user_id, list(res.data))
            if user_id in memory_store.user_balances and memory_store.user_balances[user_id]:
                return _rows_to_balances_response(user_id, memory_store.user_balances[user_id])
            return initialize_user_balances(user_id)
        except Exception as exc:
            mark_supabase_fallback(exc)

    rows = memory_store.user_balances.get(user_id)
    if not rows:
        return initialize_user_balances(user_id)
    return _rows_to_balances_response(user_id, rows)


def _find_balance(
    balances: UserBalancesResponse, ticker: str, chain: str
) -> tuple[Decimal, str]:
    norm_ticker = _normalize_ticker(ticker)
    norm_chain = chain.strip().lower() or "arbitrum"
    for asset in balances.assets:
        if asset.ticker.upper() == norm_ticker.upper() and asset.chain.lower() == norm_chain:
            return asset.balance, asset.chain
    for asset in balances.assets:
        if asset.ticker.upper() == norm_ticker.upper():
            return asset.balance, asset.chain
    return Decimal("0.00"), norm_chain


def apply_proposal_to_balances(user_id: str, proposal: ProposalResponse) -> UserBalancesResponse:
    """Apply an EXECUTED proposal's financial delta to the user's persisted balances."""
    balances = get_user_balances(user_id)
    ev = proposal.normalized_event
    amount = Decimal(str(ev.amount))
    from_ticker = _normalize_ticker(ev.from_currency)
    to_ticker = _normalize_ticker(ev.to_currency)
    from_chain = ev.from_chain.strip().lower() or "arbitrum"
    to_chain = ev.to_chain.strip().lower() or "arbitrum"

    if ev.event_type == "INCOME_RECEIVED":
        current, resolved_chain = _find_balance(balances, from_ticker, from_chain)
        _persist_balance_row(user_id, from_ticker, resolved_chain, current + amount)
    elif ev.event_type == "PAYMENT":
        current, resolved_chain = _find_balance(balances, from_ticker, from_chain)
        _persist_balance_row(user_id, from_ticker, resolved_chain, max(Decimal("0.00"), current - amount))
    elif ev.event_type in {"SWAP", "BRIDGE", "INVESTMENT", "SAVING"}:
        src_bal, src_chain = _find_balance(balances, from_ticker, from_chain)
        _persist_balance_row(user_id, from_ticker, src_chain, max(Decimal("0.00"), src_bal - amount))

        output_amount = (
            Decimal(str(proposal.selected_route.estimated_output))
            if proposal.selected_route is not None
            else amount
        )
        dst_bal, dst_chain = _find_balance(balances, to_ticker, to_chain)
        if from_ticker.upper() == to_ticker.upper() and src_chain == dst_chain:
            _persist_balance_row(user_id, to_ticker, to_chain, max(Decimal("0.00"), src_bal - amount) + output_amount)
        else:
            _persist_balance_row(user_id, to_ticker, dst_chain, dst_bal + output_amount)

    return get_user_balances(user_id)
