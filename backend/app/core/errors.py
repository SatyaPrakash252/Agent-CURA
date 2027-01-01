"""Typed application exceptions and provider error classification."""

import asyncio
import json

import httpx


class AppError(Exception):
    """Base application error carrying machine code, retryability, and HTTP status."""

    code: str = "internal_error"
    retryable: bool = False
    http_status: int = 500

    def __init__(
        self,
        message: str = "",
        *,
        code: str | None = None,
        retryable: bool | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message or self.code)
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable
        if http_status is not None:
            self.http_status = http_status


class LLMUnavailable(AppError):  # noqa: N818
    """Raised when the upstream LLM service is down or misconfigured."""

    code = "llm_unavailable"
    retryable = True
    http_status = 503


class LLMTimeout(AppError):  # noqa: N818
    """Raised when an LLM request exceeds the configured timeout."""

    code = "llm_timeout"
    retryable = True
    http_status = 504


class LLMRateLimited(AppError):  # noqa: N818
    """Raised when the LLM provider returns HTTP 429 rate limiting."""

    code = "llm_rate_limited"
    retryable = True
    http_status = 429


class LLMInvalidOutput(AppError):  # noqa: N818
    """Raised when the model returns malformed or unparseable output."""

    code = "llm_invalid_output"
    retryable = False
    http_status = 502


class STTUnavailable(AppError):  # noqa: N818
    """Raised when speech-to-text transcription services are unavailable."""

    code = "stt_unavailable"
    retryable = True
    http_status = 503


class DatabaseUnavailable(AppError):  # noqa: N818
    """Raised when Postgres is unconfigured or unreachable."""

    code = "database_unavailable"
    retryable = True
    http_status = 503


class QuotaExceeded(AppError):  # noqa: N818
    """Raised when a daily organization usage quota is exhausted."""

    code = "quota_exceeded"
    retryable = False
    http_status = 429

    def __init__(self, message: str = "", *, reset_at: str = "") -> None:
        super().__init__(message or self.code)
        self.reset_at = reset_at


class TranscriptionEmpty(AppError):  # noqa: N818
    """Raised when a consultation has no usable transcript."""

    code = "transcription_empty"
    retryable = False
    http_status = 400


def _extract_status_code(exc: Exception) -> int | None:
    """Extract an HTTP status code from Groq, httpx, or custom exceptions."""
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    resp = getattr(exc, "response", None)
    resp_status = getattr(resp, "status_code", None)
    if isinstance(resp_status, int):
        return resp_status

    msg = str(exc).lower()
    if "429" in msg or "rate_limit" in msg or "rate limit" in msg:
        return 429
    for code in (400, 401, 403, 404, 422):
        if f"error code: {code}" in msg or f" {code} " in msg or f"status {code}" in msg:
            return code
    if "model_not_found" in msg or "does not exist" in msg:
        return 404
    for code in (500, 502, 503, 504):
        if f"error code: {code}" in msg or f" {code} " in msg or f"status {code}" in msg:
            return code
    return None


def classify_llm_error(exc: Exception) -> AppError:
    """Classify an arbitrary exception from LangChain/Groq into a typed AppError."""
    if isinstance(exc, AppError):
        return exc

    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException)):
        return LLMTimeout("LLM request timed out", retryable=True)

    exc_type_name = type(exc).__name__.lower()
    msg_lower = str(exc).lower()

    if "timeout" in exc_type_name or "timed out" in msg_lower:
        return LLMTimeout("LLM request timed out", retryable=True)

    if (
        isinstance(exc, json.JSONDecodeError)
        or "outputparser" in exc_type_name
        or "invalid json" in msg_lower
    ):
        return LLMInvalidOutput("LLM returned invalid JSON output", retryable=False)

    status_code = _extract_status_code(exc)
    if status_code == 429:
        return LLMRateLimited("LLM rate limit exceeded", retryable=True)
    if status_code in (400, 401, 403, 404, 422):
        return LLMUnavailable(
            f"LLM request rejected (status={status_code})",
            retryable=False,
        )
    if status_code is not None and status_code >= 500:
        return LLMUnavailable(
            f"LLM upstream service error (status={status_code})",
            retryable=True,
        )

    if isinstance(exc, (ValueError, KeyError, TypeError)) and "api" not in msg_lower:
        return LLMInvalidOutput("LLM returned malformed structure", retryable=False)

    return LLMUnavailable("LLM service unavailable", retryable=True)
