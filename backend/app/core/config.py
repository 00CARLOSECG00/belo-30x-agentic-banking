"""Application configuration loaded from environment variables and .env files."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_ENV_FILE = _BACKEND_DIR / ".env"

# Load backend/.env early so both pydantic-settings and os.getenv consumers (e.g. mcp_belo) see it.
if _ENV_FILE.exists():
    load_dotenv(_ENV_FILE, override=False)
else:
    load_dotenv(override=False)


class Settings(BaseSettings):
    """Centralized backend settings."""

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    SUPABASE_URL: str = ""
    SUPABASE_KEY: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""

    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "qwen/qwen3.8-27b"
    OCR_SPACE_API_KEY: str = "helloworld"

    APP_BASE_URL: str = "http://localhost:3000"
    FRONTEND_URL: str = "http://localhost:3000"
    FRONTEND_BASE_URL: str = "http://localhost:3000"
    APP_SECRET_KEY: str = "belo-30x-dev-secret-change-in-production"

    EMAILJS_SERVICE_ID: str = ""
    EMAILJS_TEMPLATE_ID: str = ""
    EMAILJS_PUBLIC_KEY: str = ""
    EMAILJS_PRIVATE_KEY: str = ""

    MAGIC_LINK_TTL_MINUTES: int = 30

    MOCK_MODE: bool = True
    DRY_RUN: bool = True

    # Belo MCP (Streamable HTTP). Leave the key empty to omit Authorization.
    BELO_MCP_URL: str = "https://b2b.belo.app/mcp"
    BELO_MCP_API_KEY: str = ""
    BELO_MCP_REFRESH_TOKEN: str = ""
    BELO_MCP_CLIENT_ID: str = ""

    # UC10: external alerts. Only the account named in ALERT_BELOTAG is notified.
    ALERT_BELOTAG: str = ""
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    TELEGRAM_POLLING: bool = True
    ALERT_WEBHOOK_URL: str = ""

    # UC11: where proofs are kept (default backend/var/proofs).
    PROOFS_DIR: str = ""

    def resolved_app_base_url(self) -> str:
        """Return the effective public frontend URL, prioritizing APP_BASE_URL when configured."""
        default_url = "http://localhost:3000"
        for candidate in (self.APP_BASE_URL, self.FRONTEND_BASE_URL, self.FRONTEND_URL):
            cleaned = (candidate or "").strip().rstrip("/")
            if cleaned and cleaned != default_url:
                return cleaned
        for candidate in (self.APP_BASE_URL, self.FRONTEND_BASE_URL, self.FRONTEND_URL):
            cleaned = (candidate or "").strip().rstrip("/")
            if cleaned:
                return cleaned
        return default_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings instance."""
    return Settings()


settings: Settings = get_settings()
