"""Supabase client initialization with automatic in-memory fallback for local demos."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

try:
    from supabase import Client, create_client
except ImportError:  # pragma: no cover - defensive fallback if supabase-py is unavailable
    Client = Any  # type: ignore[misc, assignment]
    create_client = None  # type: ignore[assignment]


@dataclass
class InMemoryStore:
    """Thread-safe-enough in-memory fallback store mirroring Supabase tables."""

    users: dict[str, dict[str, Any]] = field(default_factory=dict)
    users_by_belotag: dict[str, str] = field(default_factory=dict)
    users_by_email: dict[str, str] = field(default_factory=dict)
    user_rules: dict[str, dict[str, Any]] = field(default_factory=dict)
    user_balances: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    proposals: dict[str, dict[str, Any]] = field(default_factory=dict)
    audit_logs: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def clear(self) -> None:
        self.users.clear()
        self.users_by_belotag.clear()
        self.users_by_email.clear()
        self.user_rules.clear()
        self.user_balances.clear()
        self.proposals.clear()
        self.audit_logs.clear()


memory_store = InMemoryStore()

_supabase_client: Client | None = None
_supabase_initialized: bool = False
_fallback_active: bool = False
_last_supabase_error: str | None = None


def get_supabase_client() -> Client | None:
    """Return a cached Supabase client, or None if unconfigured / unavailable."""
    global _supabase_client, _supabase_initialized, _fallback_active, _last_supabase_error

    if _supabase_initialized:
        return None if _fallback_active else _supabase_client

    _supabase_initialized = True
    url = (settings.SUPABASE_URL or "").strip()
    key = (settings.SUPABASE_SERVICE_ROLE_KEY or settings.SUPABASE_KEY or "").strip()

    if not url or not key or create_client is None:
        _last_supabase_error = "SUPABASE_URL o SUPABASE_KEY / SUPABASE_SERVICE_ROLE_KEY no configurados."
        logger.warning(
            "Supabase no configurado o paquete ausente; usando almacenamiento en memoria."
        )
        _fallback_active = True
        return None

    try:
        _supabase_client = create_client(url, key)
        _fallback_active = False
        _last_supabase_error = None
        logger.info("Cliente de Supabase inicializado correctamente.")
        return _supabase_client
    except Exception as exc:
        _last_supabase_error = str(exc)
        logger.warning(
            "No se pudo inicializar Supabase (%s); activando fallback en memoria.", exc
        )
        _supabase_client = None
        _fallback_active = True
        return None


def mark_supabase_fallback(reason: Exception | str) -> None:
    """Switch to in-memory fallback if a Supabase runtime error occurs."""
    global _fallback_active, _last_supabase_error
    _last_supabase_error = str(reason)
    if not _fallback_active:
        logger.warning(
            "Error operando con Supabase (%s); activando fallback automático en memoria.",
            reason,
        )
        _fallback_active = True


def is_memory_fallback() -> bool:
    """Return True if the persistence layer is currently using in-memory storage."""
    if not _supabase_initialized:
        get_supabase_client()
    return _fallback_active


def get_supabase_last_error() -> str | None:
    """Return the last Supabase initialization or query error, if any."""
    return _last_supabase_error
