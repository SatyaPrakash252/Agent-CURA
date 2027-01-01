"""Structured JSON logging with request/tenancy context vars and PHI/secret redaction."""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any

from app.services.safety import CuraSafety

request_id_var: ContextVar[str | None] = ContextVar("cura_request_id", default=None)
route_var: ContextVar[str | None] = ContextVar("cura_route", default=None)
status_var: ContextVar[int | None] = ContextVar("cura_status", default=None)
duration_ms_var: ContextVar[float | None] = ContextVar("cura_duration_ms", default=None)
user_id_var: ContextVar[str | None] = ContextVar("cura_user_id", default=None)
org_id_var: ContextVar[str | None] = ContextVar("cura_org_id", default=None)
session_id_var: ContextVar[str | None] = ContextVar("cura_session_id", default=None)

_SERVICE_NAME = "cura-api"
_safety = CuraSafety()

SENSITIVE_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "transcript",
        "raw_transcript",
        "redacted_transcript",
        "reference_transcript_text",
        "speaker_segments",
        "soap",
        "soap_note",
        "subjective",
        "objective",
        "assessment",
        "plan",
        "note",
        "clinical_note",
        "patient",
        "patient_name",
        "patient_age",
        "patient_gender",
        "patient_contact",
        "patient_notes",
        "contact",
        "token",
        "access_token",
        "refresh_token",
        "password",
        "password_hash",
        "new_password",
        "current_password",
        "secret",
        "api_key",
        "authorization",
        "x-api-key",
        "x-internal-secret",
    }
)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Bearer / Deepgram Token headers
    (re.compile(r"(?i)\b(Bearer|Token)\s+[A-Za-z0-9._\-]{8,}"), r"\1 [REDACTED]"),
    # JWTs
    (
        re.compile(r"\beyJ[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{4,}"),
        "[JWT_REDACTED]",
    ),
    # Groq / Supabase / OpenAI-style prefixed keys
    (
        re.compile(r"\b(?:gsk_|sb_secret_|sk-|sk_live_|sk_test_)[A-Za-z0-9_\-]{8,}"),
        "[KEY_REDACTED]",
    ),
    # Postgres URLs containing password credentials
    (re.compile(r"(?i)(postgres(?:ql)?(?:\+\w+)?://[^:\s/@]+:)([^@\s]+)(@)"), r"\1[REDACTED]\3"),
)

_CLINICAL_DIALOGUE_RE = re.compile(r"(?im)\b(?:doctor|patient|clinician|speaker\s*\d+)\s*:[^\r\n]*")

_CLINICAL_KV_RE = re.compile(
    r'(?is)("?(?:transcript|raw_transcript|redacted_transcript|subjective|objective|assessment|plan|soap|patient_name|patient_contact|patient_notes|password|refresh_token|access_token|api_key|secret)"?\s*[:=]\s*)'
    r'(?:"[^"]*"|\'[^\']*\'|\{[^}]*\}|[^\s,;]+)'
)


def bind_log_context(
    *,
    request_id: str | None = None,
    route: str | None = None,
    status: int | None = None,
    duration_ms: float | None = None,
    user_id: str | None = None,
    org_id: str | None = None,
    session_id: str | None = None,
) -> dict[str, Token[Any]]:
    """Bind non-None observability fields into ContextVars and return reset tokens."""
    tokens: dict[str, Token[Any]] = {}
    mapping: tuple[tuple[str, ContextVar[Any], Any], ...] = (
        ("request_id", request_id_var, request_id),
        ("route", route_var, route),
        ("status", status_var, status),
        ("duration_ms", duration_ms_var, duration_ms),
        ("user_id", user_id_var, user_id),
        ("org_id", org_id_var, org_id),
        ("session_id", session_id_var, session_id),
    )
    for key, var, value in mapping:
        if value is not None:
            tokens[key] = var.set(value)
    return tokens


def reset_log_context(tokens: dict[str, Token[Any]]) -> None:
    """Restore ContextVars from tokens returned by `bind_log_context`."""
    vars_by_key: dict[str, ContextVar[Any]] = {
        "request_id": request_id_var,
        "route": route_var,
        "status": status_var,
        "duration_ms": duration_ms_var,
        "user_id": user_id_var,
        "org_id": org_id_var,
        "session_id": session_id_var,
    }
    for key, token in tokens.items():
        var = vars_by_key.get(key)
        if var is not None:
            var.reset(token)


def get_request_id() -> str | None:
    """Return the active request ID from ContextVar if present."""
    return request_id_var.get()


def scrub_sensitive_text(text: str) -> str:
    """Scrub clinical dialogue, PII, and credential secrets from free-text strings."""
    if not text:
        return text

    scrubbed = text
    for pattern, replacement in _SECRET_PATTERNS:
        scrubbed = pattern.sub(replacement, scrubbed)

    scrubbed = _CLINICAL_DIALOGUE_RE.sub("[CLINICAL_TEXT_REDACTED]", scrubbed)
    scrubbed = _CLINICAL_KV_RE.sub(r'\1"[REDACTED]"', scrubbed)
    scrubbed = _safety.redact_pii(scrubbed)
    return scrubbed


def scrub_structured_value(value: Any, *, key_hint: str | None = None) -> Any:
    """Recursively redact sensitive keys and scrub free-text values inside dicts/lists."""
    if key_hint and key_hint.strip().lower().replace("-", "_") in {
        k.replace("-", "_") for k in SENSITIVE_FIELD_NAMES
    }:
        return "[REDACTED]"

    if isinstance(value, dict):
        return {str(k): scrub_structured_value(v, key_hint=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_structured_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(scrub_structured_value(item) for item in value)
    if isinstance(value, str):
        return scrub_sensitive_text(value)
    return value


class ClinicalLogRedactionFilter(logging.Filter):
    """Logging filter that redacts clinical transcripts, notes, PII, and credentials."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "_cura_redacted", False):
            return True

        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)

        record.msg = scrub_sensitive_text(rendered)
        record.args = None

        for key in list(record.__dict__.keys()):
            if key.lower().replace("-", "_") in {
                k.replace("-", "_") for k in SENSITIVE_FIELD_NAMES
            }:
                record.__dict__[key] = "[REDACTED]"
            elif key == "data" and isinstance(record.__dict__[key], (dict, list)):
                record.__dict__[key] = scrub_structured_value(record.__dict__[key])

        record._cura_redacted = True  # type: ignore[attr-defined]
        return True


class JsonLogFormatter(logging.Formatter):
    """Format log records as single-line JSON including request and tenancy context."""

    def __init__(self, *, service_name: str = _SERVICE_NAME) -> None:
        super().__init__()
        self._service_name = service_name
        self._redactor = ClinicalLogRedactionFilter()

    def format(self, record: logging.LogRecord) -> str:
        self._redactor.filter(record)

        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": self._service_name,
            "logger": record.name,
            "message": str(record.msg),
            "request_id": getattr(record, "request_id", None) or request_id_var.get(),
            "route": getattr(record, "route", None) or route_var.get(),
            "status": getattr(record, "status", None)
            if getattr(record, "status", None) is not None
            else status_var.get(),
            "duration_ms": getattr(record, "duration_ms", None)
            if getattr(record, "duration_ms", None) is not None
            else duration_ms_var.get(),
            "user_id": getattr(record, "user_id", None) or user_id_var.get(),
            "org_id": getattr(record, "org_id", None) or org_id_var.get(),
            "session_id": getattr(record, "session_id", None) or session_id_var.get(),
        }

        if record.exc_info:
            payload["exception"] = scrub_sensitive_text(self.formatException(record.exc_info))

        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(*, level: str = "INFO", service_name: str = _SERVICE_NAME) -> None:
    """Configure root logging with JSON formatting and clinical/secret redaction."""
    global _SERVICE_NAME
    _SERVICE_NAME = service_name

    resolved_level = getattr(logging, (level or "INFO").strip().upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(resolved_level)

    # Re-enable app loggers in case external ini logging (e.g. Alembic) ran earlier
    for name, logger_obj in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(logger_obj, logging.Logger) and name.startswith(("app", "cura")):
            logger_obj.disabled = False

    redactor = ClinicalLogRedactionFilter()
    for existing in list(root.handlers):
        mod = getattr(type(existing), "__module__", "")
        if mod.startswith("_pytest"):
            if not any(isinstance(f, ClinicalLogRedactionFilter) for f in existing.filters):
                existing.addFilter(redactor)
            continue
        root.removeHandler(existing)

    handler = logging.StreamHandler()
    handler.setLevel(resolved_level)
    handler.setFormatter(JsonLogFormatter(service_name=service_name))
    handler.addFilter(redactor)
    root.addHandler(handler)
