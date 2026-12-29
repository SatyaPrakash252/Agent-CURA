"""
Tests ensuring all LLM model identifiers and parameters are sourced from Settings
and no deprecated or hardcoded model strings exist in application source code.
"""

from pathlib import Path

import pytest

from app.agents.auditor import AuditorAgent
from app.agents.billing import BillingAgent
from app.agents.diarizer_refiner import DiarizerRefinerAgent
from app.agents.scribe import ScribeAgent
from app.config import Settings, get_settings

APP_DIR = Path(__file__).resolve().parent.parent / "app"
CONFIG_FILE = APP_DIR / "config.py"


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    """Ensure get_settings() LRU cache is clean before and after each test."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_settings_default_llm_models():
    """Verify Settings defines free-tier Groq model defaults."""
    settings = Settings(
        GROQ_API_KEY="test-groq-key",
        SUPABASE_URL="https://test.supabase.co",
        SUPABASE_SERVICE_ROLE_KEY="test-service-role-key",
        JWT_SECRET_KEY="test-jwt-secret-that-is-32-chars-min",
        ADMIN_PASSWORD="StrongTestAdminPassword!99",
        _env_file=None,
    )
    assert settings.LLM_MODEL_SCRIBE == "openai/gpt-oss-120b"
    assert settings.LLM_MODEL_AUDITOR == "openai/gpt-oss-20b"
    assert settings.LLM_MODEL_BILLING == "openai/gpt-oss-20b"
    assert settings.LLM_MODEL_REFINER == "openai/gpt-oss-20b"
    assert settings.LLM_MAX_RETRIES == 3
    assert settings.LLM_TIMEOUT_SECONDS == 45.0


def test_agents_use_models_from_settings(monkeypatch):
    """Verify every agent reads its model ID, retries, and timeout from settings."""
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")
    monkeypatch.setenv("LLM_MODEL_SCRIBE", "custom/scribe-model")
    monkeypatch.setenv("LLM_MODEL_AUDITOR", "custom/auditor-model")
    monkeypatch.setenv("LLM_MODEL_BILLING", "custom/billing-model")
    monkeypatch.setenv("LLM_MODEL_REFINER", "custom/refiner-model")
    monkeypatch.setenv("LLM_MAX_RETRIES", "5")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "12.5")

    scribe = ScribeAgent()
    auditor = AuditorAgent()
    billing = BillingAgent()
    refiner = DiarizerRefinerAgent()

    assert scribe._llm.model_name == "custom/scribe-model"
    assert auditor._llm.model_name == "custom/auditor-model"
    assert billing._llm.model_name == "custom/billing-model"
    assert refiner._llm.model_name == "custom/refiner-model"

    for agent in (scribe, auditor, billing, refiner):
        assert agent._max_retries == 5
        assert agent._llm.request_timeout == 12.5


def test_no_hardcoded_llama_models_in_app():
    """Ensure no file under backend/app references deprecated llama- model IDs."""
    violations: list[str] = []
    for py_file in sorted(APP_DIR.rglob("*.py")):
        content = py_file.read_text(encoding="utf-8")
        if "llama-" in content.lower():
            violations.append(str(py_file.relative_to(APP_DIR)))
    assert not violations, f"Found 'llama-' references in: {violations}"


def test_no_hardcoded_provider_models_outside_config():
    """Ensure no file outside config.py hardcodes openai/ or qwen/ model strings."""
    violations: list[str] = []
    forbidden_prefixes = ('"openai/', "'openai/", '"qwen/', "'qwen/")
    for py_file in sorted(APP_DIR.rglob("*.py")):
        if py_file.resolve() == CONFIG_FILE.resolve():
            continue
        content = py_file.read_text(encoding="utf-8")
        for prefix in forbidden_prefixes:
            if prefix in content:
                violations.append(f"{py_file.relative_to(APP_DIR)} ({prefix})")
    assert not violations, f"Found hardcoded model strings outside config.py: {violations}"
