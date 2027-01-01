"""
Project Cura - Application Configuration.

Reads configuration from the .env file in the parent directory
and provides a singleton settings instance via get_settings().
"""

import base64
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

_DEFAULT_JWT_PLACEHOLDER = "change-this-to-a-random-64-char-string"
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000000"
_ADMIN_PASSWORD_PLACEHOLDERS = {
    "",
    "admin123",
    "change-me-immediately",
    "change-this-password",
}


def _extract_jwt_role(token: str) -> str | None:
    """Decode an unverified JWT payload just enough to inspect a Supabase key role."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        role = payload.get("role")
        return str(role) if role is not None else None
    except Exception:
        return None


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env file."""

    # --- Environment & Observability ---
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.05

    # --- External Services ---
    GROQ_API_KEY: str
    SUPABASE_URL: str
    SUPABASE_SERVICE_ROLE_KEY: str
    SUPABASE_KEY: str | None = None  # Deprecated anon key; service role required
    DEEPGRAM_API_KEY: str | None = None

    # --- Postgres Database (Supabase Pooler for app, Direct for Alembic migrations) ---
    DATABASE_URL: str = ""
    DIRECT_URL: str = ""
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 5
    DB_CONNECT_TIMEOUT: int = 5

    # --- LLM Models (Groq) ---
    LLM_MODEL_SCRIBE: str = "openai/gpt-oss-120b"
    LLM_MODEL_AUDITOR: str = "openai/gpt-oss-20b"
    LLM_MODEL_BILLING: str = "openai/gpt-oss-20b"
    LLM_MODEL_REFINER: str = "openai/gpt-oss-20b"
    LLM_MAX_RETRIES: int = 3
    LLM_TIMEOUT_SECONDS: float = 45.0
    LLM_CIRCUIT_BREAKER_THRESHOLD: int = 5
    LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS: float = 60.0

    # --- Background Worker & Keepalive ---
    WORKER_ENABLED: bool = True
    WORKER_POLL_INTERVAL_SECONDS: float = 2.0
    JOB_LEASE_SECONDS: int = 120
    JOB_MAX_ATTEMPTS: int = 3
    INTERNAL_TICK_SECRET: str = ""

    # --- Whisper ---
    WHISPER_MODEL_SIZE: str = "small"
    WHISPER_DEVICE: str = "cpu"
    WHISPER_COMPUTE_TYPE: str = "int8"
    MODEL_DOWNLOAD_ROOT: str = "models"

    # --- CORS ---
    CORS_ORIGINS: Any = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> list[str]:
        """Accept a comma-separated string from env or a list."""
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    # --- JWT Authentication ---
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRY_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    SIGNUP_INVITE_CODE: str | None = None

    # --- Default Admin (created on first startup if no users exist) ---
    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: str

    # --- Rate Limiting & Upstash Redis ---
    UPSTASH_REDIS_REST_URL: str = ""
    UPSTASH_REDIS_REST_TOKEN: str = ""
    RATE_LIMIT_REQUESTS: int = 120  # legacy alias for general API IP/min limit
    RATE_LIMIT_WINDOW_SECONDS: int = 60  # window size
    RATE_LIMIT_LOGIN_USER_PER_MIN: int = 5
    RATE_LIMIT_LOGIN_IP_PER_MIN: int = 20
    RATE_LIMIT_FINALIZE_PER_HOUR: int = 10
    RATE_LIMIT_TRANSCRIBE_TOKEN_PER_HOUR: int = 10
    RATE_LIMIT_API_USER_PER_MIN: int = 60
    RATE_LIMIT_API_IP_PER_MIN: int = 120
    WS_MAX_CONCURRENT_PER_USER: int = 3

    # --- Free-Tier Daily Quotas ---
    AUDIO_MINUTES_PER_DAY: int = 60
    LLM_CALLS_PER_DAY: int = 90

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
        """Enforce required non-default secrets and strict CORS/Supabase key rules."""
        service_key = self.SUPABASE_SERVICE_ROLE_KEY.strip()
        if not service_key:
            raise ValueError("SUPABASE_SERVICE_ROLE_KEY must not be empty")
        if service_key.startswith("sb_publishable_") or _extract_jwt_role(service_key) == "anon":
            raise ValueError(
                "SUPABASE_SERVICE_ROLE_KEY must be a Supabase service_role key, not an anon/publishable key"
            )

        if any(origin.strip() == "*" for origin in self.CORS_ORIGINS):
            raise ValueError("CORS_ORIGINS cannot contain '*' when allow_credentials=True")

        if self.APP_ENV.strip().lower() == "production":
            jwt_secret = self.JWT_SECRET_KEY.strip()
            if jwt_secret == _DEFAULT_JWT_PLACEHOLDER or len(jwt_secret) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be at least 32 characters and not the default placeholder in production"
                )

            if self.ADMIN_PASSWORD.strip().lower() in _ADMIN_PASSWORD_PLACEHOLDERS:
                raise ValueError("ADMIN_PASSWORD must not be a placeholder value in production")

            normalized_origins = {
                origin.strip().rstrip("/").lower() for origin in self.CORS_ORIGINS
            }
            if "http://localhost:3000" in normalized_origins:
                raise ValueError(
                    "CORS_ORIGINS must not include http://localhost:3000 in production"
                )

        return self

    model_config = {
        "env_file": str(Path(__file__).resolve().parent.parent.parent / ".env"),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


@lru_cache
def get_settings() -> Settings:
    """Return a cached singleton Settings instance."""
    return Settings()
