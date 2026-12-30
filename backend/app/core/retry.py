"""Shared async retry policy and circuit breaker for external provider calls."""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.config import get_settings
from app.core.errors import (
    AppError,
    LLMUnavailable,
    QuotaExceeded,
    TranscriptionEmpty,
    classify_llm_error,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


async def with_retry(
    fn: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 16.0,
    jitter: float = 0.25,
    retry_on: tuple[type[Exception], ...] = (AppError,),
    timeout_seconds: float | None = None,
    classifier: Callable[[Exception], Exception] | None = None,
) -> T:
    """
    Execute an async operation with bounded exponential backoff, jitter, and timeout.

    Only retries exceptions matching `retry_on` whose `.retryable` attribute is not False.
    Non-retryable client errors (e.g. 400/401/404) fail on the first attempt.
    """
    total_attempts = max(1, attempts)
    for attempt in range(total_attempts):
        try:
            coro = fn()
            if timeout_seconds is not None and timeout_seconds > 0:
                return await asyncio.wait_for(coro, timeout=timeout_seconds)
            return await coro
        except Exception as raw_exc:
            exc = classifier(raw_exc) if classifier is not None else raw_exc
            is_retryable_type = isinstance(exc, retry_on)
            is_retryable_flag = getattr(exc, "retryable", True)
            should_retry = (
                is_retryable_type and bool(is_retryable_flag) and attempt < total_attempts - 1
            )

            if not should_retry:
                if exc is raw_exc:
                    raise
                raise exc from raw_exc

            delay = min(max_delay, base_delay * (2**attempt))
            if jitter > 0:
                delay += random.uniform(0.0, jitter * delay)
            logger.warning(
                "Retrying transient failure (%s) attempt %d/%d in %.2fs",
                type(exc).__name__,
                attempt + 1,
                total_attempts,
                delay,
            )
            await asyncio.sleep(delay)

    raise LLMUnavailable("Retry attempts exhausted")


class CircuitBreaker:
    """Simple consecutive-failure circuit breaker with timed recovery cooldown."""

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self._clock = clock
        self._consecutive_failures = 0
        self._open_until = 0.0
        self._state = "closed"  # closed | open | half_open

    @property
    def state(self) -> str:
        """Current circuit breaker state after evaluating cooldown expiry."""
        if self._state == "open" and self._clock() >= self._open_until:
            return "half_open"
        return self._state

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    def before_call(self) -> None:
        """Fail fast with LLMUnavailable while the circuit is open."""
        now = self._clock()
        if self._state == "open":
            if now < self._open_until:
                raise LLMUnavailable("LLM circuit breaker is open", retryable=False)
            self._state = "half_open"

    def record_success(self) -> None:
        """Reset consecutive failure count and close the circuit."""
        self._consecutive_failures = 0
        self._open_until = 0.0
        self._state = "closed"

    def record_failure(self) -> None:
        """Increment failure count and open the circuit after threshold is reached."""
        self._consecutive_failures += 1
        if self._state == "half_open" or self._consecutive_failures >= self.failure_threshold:
            self._state = "open"
            self._open_until = self._clock() + self.recovery_timeout
            logger.error(
                "LLM circuit breaker OPENED for %.0fs after %d consecutive failures",
                self.recovery_timeout,
                self._consecutive_failures,
            )

    def reset(self) -> None:
        """Reset breaker state cleanly (for tests and manual recovery)."""
        self.record_success()


llm_circuit_breaker = CircuitBreaker(failure_threshold=5, recovery_timeout=60.0)


async def call_llm_with_resilience(
    fn: Callable[[], Awaitable[T]],
    *,
    attempts: int | None = None,
    timeout_seconds: float | None = None,
    breaker: CircuitBreaker | None = None,
) -> T:
    """
    Guard an async LLM call with the circuit breaker, per-request timeout,
    and retry policy for 429/5xx/timeout errors only.
    """
    settings = get_settings()
    active_breaker = breaker or llm_circuit_breaker
    active_breaker.failure_threshold = settings.LLM_CIRCUIT_BREAKER_THRESHOLD
    active_breaker.recovery_timeout = settings.LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS
    max_attempts = attempts if attempts is not None else settings.LLM_MAX_RETRIES
    timeout = timeout_seconds if timeout_seconds is not None else settings.LLM_TIMEOUT_SECONDS

    active_breaker.before_call()
    try:
        result = await with_retry(
            fn,
            attempts=max_attempts,
            base_delay=2.0,
            max_delay=16.0,
            jitter=0.25,
            retry_on=(AppError,),
            timeout_seconds=timeout,
            classifier=classify_llm_error,
        )
    except Exception as exc:
        err = classify_llm_error(exc)
        if not isinstance(err, (QuotaExceeded, TranscriptionEmpty)):
            active_breaker.record_failure()
        if err is exc:
            raise
        raise err from exc

    active_breaker.record_success()
    return result
