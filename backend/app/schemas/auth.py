"""Pydantic schemas for lightweight persistent authentication and session info."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from app.schemas.balances import UserBalancesResponse
from app.schemas.rules import UserRuleConfig


class RegisterRequest(BaseModel):
    """Payload to register a new user with $belotag, email, and password/PIN."""

    belotag: str = Field(..., min_length=2, description="Ej: $carlos o carlos")
    email: str = Field(..., min_length=3, description="Correo electrónico del usuario")
    password: str = Field(..., min_length=4, description="Contraseña o PIN de acceso")
    full_name: str = Field(default="", description="Nombre completo del usuario")


class LoginRequest(BaseModel):
    """Payload to sign in using $belotag or email plus password/PIN."""

    identifier: Optional[str] = Field(
        default=None,
        description="Identificador de acceso: $belotag o correo electrónico",
    )
    belotag: Optional[str] = Field(
        default=None,
        description="Alternativa explícita por $belotag",
    )
    email: Optional[str] = Field(
        default=None,
        description="Alternativa explícita por correo electrónico",
    )
    password: str = Field(..., min_length=1, description="Contraseña o PIN")

    @model_validator(mode="after")
    def _ensure_identifier(self) -> "LoginRequest":
        resolved = (self.identifier or self.belotag or self.email or "").strip()
        if not resolved:
            raise ValueError("Debes ingresar tu $belotag o correo electrónico.")
        self.identifier = resolved
        return self


class UserSessionInfo(BaseModel):
    """Public user profile returned in auth responses (never exposes password_hash)."""

    id: str
    belotag: str
    full_name: str = ""
    email: str = ""
    created_at: Optional[str] = None


class AuthResponse(BaseModel):
    """Response for successful register/login with signed bearer session token."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    user: UserSessionInfo
    rules: UserRuleConfig
    balances: Optional[UserBalancesResponse] = None


class SessionMeResponse(BaseModel):
    """Response for GET /api/auth/me."""

    user: UserSessionInfo
    rules: UserRuleConfig
    balances: Optional[UserBalancesResponse] = None
