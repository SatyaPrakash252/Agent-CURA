"""Minimal async Upstash Redis REST client over httpx (zero extra dependencies)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)


class RedisUnavailableError(RuntimeError):
    """Raised when Upstash Redis REST cannot be reached or returns an error."""


class UpstashRestClient:
    """Thin async Upstash Redis REST wrapper supporting single-command evaluation."""

    def __init__(self, *, timeout_seconds: float = 2.0) -> None:
        self._timeout = timeout_seconds

    @staticmethod
    def _credentials() -> tuple[str, str]:
        settings = get_settings()
        return (
            (settings.UPSTASH_REDIS_REST_URL or "").strip().rstrip("/"),
            (settings.UPSTASH_REDIS_REST_TOKEN or "").strip(),
        )

    @classmethod
    def is_configured(cls) -> bool:
        """Return True when both Upstash REST URL and bearer token are set."""
        url, token = cls._credentials()
        return bool(url and token)

    async def execute(self, command: list[Any]) -> Any:
        """
        Execute a single Redis command via Upstash REST API (`POST {url}`).

        Raises RedisUnavailableError if unconfigured, timed out, or errored.
        """
        url, token = self._credentials()
        if not url or not token:
            raise RedisUnavailableError("Upstash Redis REST credentials not configured")

        try:
            async with httpx.AsyncClient() as client:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                    json=command,
                    timeout=self._timeout,
                )
        except Exception as exc:
            raise RedisUnavailableError(f"Upstash HTTP request failed: {exc}") from exc

        if resp.status_code != 200:
            raise RedisUnavailableError(
                f"Upstash returned HTTP {resp.status_code}: {resp.text[:200]}"
            )

        try:
            payload = resp.json()
        except Exception as exc:
            raise RedisUnavailableError("Upstash returned non-JSON response") from exc

        if isinstance(payload, dict) and payload.get("error"):
            raise RedisUnavailableError(f"Upstash Redis error: {payload['error']}")

        if isinstance(payload, dict) and "result" in payload:
            return payload["result"]
        return payload


_default_client = UpstashRestClient()


def get_redis_client() -> UpstashRestClient:
    """Return the shared Upstash REST client instance."""
    return _default_client
