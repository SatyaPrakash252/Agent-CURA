"""
Project Cura - Test Configuration and Fixtures.

Provides pytest fixtures for mocking external services (Groq LLM, Supabase)
and creating test clients.
"""

import asyncio
import os
import urllib.parse
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from sqlalchemy import create_engine, text

from app.config import get_settings
from app.core.retry import llm_circuit_breaker
from app.middleware.rate_limiter import reset_rate_limiter_state
from app.services.quota import reset_quota_state


@pytest.fixture(autouse=True)
def _isolate_resilience_and_worker(monkeypatch):
    """Keep circuit breaker, rate limiter, quota state, metrics, and readiness cache isolated."""
    from app.core.metrics import reset_metrics
    from app.main import reset_readiness_cache

    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "")
    get_settings.cache_clear()
    llm_circuit_breaker.reset()
    reset_rate_limiter_state()
    reset_quota_state()
    reset_metrics()
    reset_readiness_cache()
    monkeypatch.setenv("WORKER_ENABLED", "false")
    yield
    llm_circuit_breaker.reset()
    reset_rate_limiter_state()
    reset_quota_state()
    reset_metrics()
    reset_readiness_cache()
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def event_loop():
    """Create an event loop for async tests."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
def mock_settings():
    """Mock application settings."""
    settings = MagicMock()
    settings.APP_ENV = "test"
    settings.GROQ_API_KEY = "test-groq-key"
    settings.LLM_MODEL_SCRIBE = "openai/gpt-oss-120b"
    settings.LLM_MODEL_AUDITOR = "openai/gpt-oss-20b"
    settings.LLM_MODEL_BILLING = "openai/gpt-oss-20b"
    settings.LLM_MODEL_REFINER = "openai/gpt-oss-20b"
    settings.LLM_MAX_RETRIES = 3
    settings.LLM_TIMEOUT_SECONDS = 45.0
    settings.SUPABASE_URL = "https://test.supabase.co"
    settings.SUPABASE_SERVICE_ROLE_KEY = "test-service-role-key"
    settings.WHISPER_MODEL_SIZE = "small"
    settings.WHISPER_DEVICE = "cpu"
    settings.WHISPER_COMPUTE_TYPE = "int8"
    settings.MODEL_DOWNLOAD_ROOT = "./test_models"
    settings.JWT_SECRET_KEY = "test-jwt-secret-that-is-32-chars-min"
    settings.JWT_ALGORITHM = "HS256"
    settings.JWT_EXPIRY_MINUTES = 60
    settings.ADMIN_USERNAME = "admin"
    settings.ADMIN_PASSWORD = "StrongTestAdminPassword!99"
    settings.RATE_LIMIT_REQUESTS = 100
    settings.RATE_LIMIT_WINDOW_SECONDS = 60
    settings.CORS_ORIGINS = ["http://localhost:3000"]
    return settings


@pytest.fixture
def mock_supabase():
    """Mock Supabase client."""
    client = MagicMock()

    # Mock table().select().execute() chain
    mock_response = MagicMock()
    mock_response.data = []
    mock_response.count = 0

    table = MagicMock()
    table.select.return_value = table
    table.insert.return_value = table
    table.update.return_value = table
    table.eq.return_value = table
    table.or_.return_value = table
    table.gte.return_value = table
    table.limit.return_value = table
    table.order.return_value = table
    table.execute.return_value = mock_response

    client.table.return_value = table
    return client


@pytest.fixture
def mock_llm_response():
    """Create a mock LLM chain response for SOAP note generation."""
    return {
        "detected_language": "English",
        "subjective": "Patient reports persistent headache for 3 days.",
        "objective": "BP 120/80, Temp 98.6F. No focal neurological deficits.",
        "assessment": "Tension-type headache, likely stress-related.",
        "plan": "Prescribe ibuprofen 400mg TID for 5 days. Rest advised. Follow-up in 1 week if symptoms persist.",
    }


@pytest.fixture
def sample_transcript():
    """Sample consultation transcript for testing."""
    return """
Doctor: Good morning, what brings you in today?
Patient: I've been having a headache for the last 3 days.
Doctor: Can you describe the pain? Is it on one side or both?
Patient: It's on both sides, like a pressure feeling.
Doctor: Any nausea, vomiting, or sensitivity to light?
Patient: No, just the headache.
Doctor: Let me check your vitals. Blood pressure is 120/80, temperature is normal.
Doctor: This looks like a tension headache. I'll prescribe ibuprofen 400mg three times a day for 5 days.
Doctor: Try to rest and come back if it doesn't improve in a week.
""".strip()


@pytest.fixture
def sample_soap():
    """Sample SOAP note for testing."""
    from app.models.schemas import SOAPNote

    return SOAPNote(
        subjective="Patient reports persistent headache for 3 days, bilateral, pressure-like quality. Denies nausea, vomiting, photophobia.",
        objective="BP 120/80, Temp 98.6F. No focal neurological deficits.",
        assessment="Tension-type headache, likely stress-related.",
        plan="Prescribe ibuprofen 400mg TID for 5 days. Rest advised. Follow-up in 1 week if symptoms persist.",
    )


_LOCAL_PG_DEFAULT = "postgresql://postgres:postgres@localhost:5432/cura"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db"}


def resolve_local_postgres_url() -> str:
    """Resolve a safe local/CI PostgreSQL URL for tests (never touches remote cloud DBs)."""
    explicit = (os.getenv("TEST_DATABASE_URL") or "").strip()
    if explicit:
        return explicit
    env_db = (os.getenv("DATABASE_URL") or "").strip()
    if env_db:
        parsed = urllib.parse.urlparse(env_db)
        if (parsed.hostname or "").lower() in _LOCAL_HOSTS:
            return env_db
    return _LOCAL_PG_DEFAULT


def _sqlalchemy_pg_url(raw_url: str) -> str:
    cleaned = raw_url.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        cleaned = "postgresql+psycopg2://" + cleaned[len("postgresql://") :]
    return cleaned


@pytest.fixture(scope="session")
def migrated_postgres_url() -> str:
    """Ensure local/CI PostgreSQL schema is upgraded to Alembic head once per session."""
    url = resolve_local_postgres_url()
    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    cfg = AlembicConfig(str(alembic_ini))
    with patch.dict(os.environ, {"DIRECT_URL": url, "DATABASE_URL": url}, clear=False):
        alembic_command.upgrade(cfg, "head")
    return url


@pytest.fixture
def postgres_db(monkeypatch, migrated_postgres_url):
    """Configure app Settings to use local/CI Postgres and reset all tables before each test."""
    from app.config import get_settings
    from app.models import database

    monkeypatch.setenv("DATABASE_URL", migrated_postgres_url)
    monkeypatch.setenv("DIRECT_URL", migrated_postgres_url)
    get_settings.cache_clear()
    database.reset_engine()

    engine = create_engine(_sqlalchemy_pg_url(migrated_postgres_url), future=True)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                TRUNCATE TABLE
                    public.billing_codes,
                    public.clinical_intents,
                    public.safety_flags,
                    public.speaker_segments,
                    public.consultation_notes,
                    public.refresh_tokens,
                    public.fhir_transmissions,
                    public.audio_recordings,
                    public.audit_log,
                    public.jobs,
                    public.consultations,
                    public.patients,
                    public.users
                RESTART IDENTITY CASCADE
                """
            )
        )

    yield migrated_postgres_url, engine

    database.reset_engine()
    engine.dispose()
    get_settings.cache_clear()
