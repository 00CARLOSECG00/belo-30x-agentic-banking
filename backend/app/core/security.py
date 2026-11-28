"""Password/PIN PBKDF2 hashing and HMAC-SHA256 signed session tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from typing import Any, Literal

import jwt

from app.core.config import settings

_PBKDF2_ALGORITHM = "sha256"
_PBKDF2_ITERATIONS = 200_000
_SALT_BYTES = 16
_DEFAULT_TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 días


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def hash_password(password: str) -> str:
    """Hash a password or PIN using PBKDF2-HMAC-SHA256 with a random salt."""
    if not password or len(password) < 4:
        raise ValueError("La contraseña o PIN debe tener al menos 4 caracteres.")
    salt = secrets.token_bytes(_SALT_BYTES)
    dk = hashlib.pbkdf2_hmac(
        _PBKDF2_ALGORITHM,
        password.encode("utf-8"),
        salt,
        _PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(plain_password: str, stored_hash: str) -> bool:
    """Verify a plaintext password/PIN against a stored PBKDF2 hash in constant time."""
    if not plain_password or not stored_hash:
        return False
    try:
        scheme, iter_str, salt_hex, expected_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except (ValueError, TypeError):
        return False

    derived = hashlib.pbkdf2_hmac(
        _PBKDF2_ALGORITHM,
        plain_password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(derived, expected)


def create_access_token(
    user_id: str,
    belotag: str,
    expires_in_seconds: int = _DEFAULT_TOKEN_TTL_SECONDS,
    secret_key: str | None = None,
) -> str:
    """Create a URL-safe HMAC-SHA256 signed session token."""
    now = int(time.time())
    payload = {
        "sub": user_id,
        "belotag": belotag,
        "iat": now,
        "exp": now + expires_in_seconds,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)

    key = (secret_key or settings.APP_SECRET_KEY).encode("utf-8")
    signature = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = _b64url_encode(signature)
    return f"{payload_b64}.{sig_b64}"


def verify_access_token(
    token: str,
    secret_key: str | None = None,
) -> dict[str, Any]:
    """Verify signature and expiration of a session token and return its claims."""
    if not token or "." not in token:
        raise ValueError("Token de sesión inválido o malformado.")

    try:
        payload_b64, sig_b64 = token.strip().split(".", 1)
    except ValueError as exc:
        raise ValueError("Token de sesión inválido.") from exc

    key = (secret_key or settings.APP_SECRET_KEY).encode("utf-8")
    expected_sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    expected_b64 = _b64url_encode(expected_sig)

    if not hmac.compare_digest(sig_b64, expected_b64):
        raise ValueError("Firma del token de sesión inválida.")

    try:
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("No se pudo decodificar el token de sesión.") from exc

    if not isinstance(claims, dict) or not claims.get("sub"):
        raise ValueError("El token de sesión no contiene un usuario válido.")

    exp = claims.get("exp")
    if isinstance(exp, (int, float)) and int(time.time()) > int(exp):
        raise ValueError("Tu sesión ha expirado. Inicia sesión nuevamente.")

    return claims


MagicLinkAction = Literal["approve", "reject", "decide"]


class MagicTokenError(ValueError):
    """Base error for invalid Magic Link JWT tokens."""


class MagicTokenExpiredError(MagicTokenError):
    """Raised when a Magic Link JWT token has expired."""


def create_magic_link_token(
    proposal_id: str,
    user_id: str,
    action: MagicLinkAction = "decide",
    expires_in_minutes: int | None = None,
    secret_key: str | None = None,
) -> str:
    """Create a short-lived HS256 JWT for one-click email Magic Link approval/rejection."""
    ttl_minutes = (
        expires_in_minutes
        if expires_in_minutes is not None
        else settings.MAGIC_LINK_TTL_MINUTES
    )
    now = int(time.time())
    payload = {
        "type": "magic_approval",
        "proposal_id": proposal_id,
        "user_id": user_id,
        "action": action,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + max(1, ttl_minutes) * 60,
    }
    key = secret_key or settings.APP_SECRET_KEY
    token = jwt.encode(payload, key, algorithm="HS256")
    return token if isinstance(token, str) else token.decode("utf-8")


def verify_magic_link_token(
    token: str,
    secret_key: str | None = None,
) -> dict[str, Any]:
    """Decode and validate a Magic Link HS256 JWT token."""
    if not token or not token.strip():
        raise MagicTokenError("Token de Magic Link ausente o inválido.")

    key = secret_key or settings.APP_SECRET_KEY
    try:
        claims = jwt.decode(token.strip(), key, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as exc:
        raise MagicTokenExpiredError(
            "El enlace mágico ha expirado (validez de 30 minutos). "
            "Ingresá al dashboard de Belo para revisar la operación."
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise MagicTokenError(
            "El enlace mágico es inválido o fue alterado."
        ) from exc

    if (
        not isinstance(claims, dict)
        or claims.get("type") != "magic_approval"
        or not claims.get("proposal_id")
        or not claims.get("user_id")
        or claims.get("action") not in {"approve", "reject", "decide"}
    ):
        raise MagicTokenError("El token del enlace mágico no tiene permisos válidos.")

    return claims
