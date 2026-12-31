"""
Daily Free-Tier Quota Guard ("the money guard").

Tracks per-org daily LLM calls (`LLM_CALLS_PER_DAY`, default 90) and Deepgram
audio consumption (`AUDIO_MINUTES_PER_DAY`, default 60 -> 3600 seconds) in
Upstash Redis with an automatic midnight-UTC expiry (`EXPIREAT`), falling back
to in-memory UTC-day counters whenever Redis is unconfigured or errors.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import QuotaExceeded
from app.core.redis_client import RedisUnavailableError, UpstashRestClient, get_redis_client

logger = logging.getLogger(__name__)

BYTES_PER_AUDIO_SECOND = 16000 * 2  # 16kHz * 16-bit mono PCM = 32,000 bytes/sec

# Atomic Redis INCRBY bounded by `limit`, setting midnight-UTC EXPIREAT.
# KEYS[1] = quota:{kind}:{org_id}:{YYYY-MM-DD}
# ARGV = [limit, delta, expire_at_epoch]
_QUOTA_CONSUME_LUA = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local delta = tonumber(ARGV[2])
local expire_at = tonumber(ARGV[3])
local current = tonumber(redis.call('GET', key) or '0')
if current + delta > limit then
    return {0, current}
end
local updated = redis.call('INCRBY', key, delta)
redis.call('EXPIREAT', key, expire_at)
return {1, updated}
"""

_memory_llm_calls: dict[tuple[str, str], int] = defaultdict(int)
_memory_audio_seconds: dict[tuple[str, str], int] = defaultdict(int)
_logged_missing_redis = False
quota_org_var: ContextVar[str] = ContextVar("quota_org_id", default=DEFAULT_ORG_ID)


def get_active_quota_org_id() -> str:
    """Resolve active org_id for quota attribution from quota context or logging context."""
    val = quota_org_var.get()
    if val and val != DEFAULT_ORG_ID:
        return val
    try:
        from app.core.logging import org_id_var

        obs_org = org_id_var.get()
        if obs_org:
            return obs_org
    except ImportError:
        pass
    return val or DEFAULT_ORG_ID


def reset_quota_state() -> None:
    """Clear in-memory quota fallback state (for unit tests)."""
    global _logged_missing_redis
    _memory_llm_calls.clear()
    _memory_audio_seconds.clear()
    _logged_missing_redis = False


def _utc_day_window() -> tuple[str, int, str]:
    now = datetime.now(UTC)
    date_str = now.strftime("%Y-%m-%d")
    next_midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return date_str, int(next_midnight.timestamp()), next_midnight.isoformat()


def _quota_key(kind: str, org_id: str, date_str: str) -> str:
    safe_org = (org_id or DEFAULT_ORG_ID).strip() or DEFAULT_ORG_ID
    return f"quota:{kind}:{safe_org}:{date_str}"


async def _read_counter(
    *,
    kind: str,
    org_id: str,
    memory_store: dict[tuple[str, str], int],
    redis_client: UpstashRestClient | None = None,
) -> tuple[int, str, str]:
    date_str, _expire_at, reset_at = _utc_day_window()
    safe_org = (org_id or DEFAULT_ORG_ID).strip() or DEFAULT_ORG_ID
    key = _quota_key(kind, safe_org, date_str)
    client = redis_client or get_redis_client()

    if client.is_configured():
        try:
            raw = await client.execute(["GET", key])
            used = int(raw) if raw is not None else 0
            return used, "redis", reset_at
        except Exception as exc:
            logger.warning(
                "Upstash Redis quota read failed for key=%s (%s); falling back to memory",
                key,
                exc,
            )

    return int(memory_store.get((date_str, safe_org), 0)), "memory", reset_at


async def _consume_counter(
    *,
    kind: str,
    org_id: str,
    limit: int,
    delta: int,
    detail_label: str,
    memory_store: dict[tuple[str, str], int],
    redis_client: UpstashRestClient | None = None,
) -> int:
    global _logged_missing_redis

    date_str, expire_at, reset_at = _utc_day_window()
    safe_org = (org_id or DEFAULT_ORG_ID).strip() or DEFAULT_ORG_ID
    key = _quota_key(kind, safe_org, date_str)
    client = redis_client or get_redis_client()

    if client.is_configured():
        try:
            res = await client.execute(
                ["EVAL", _QUOTA_CONSUME_LUA, "1", key, str(limit), str(delta), str(expire_at)]
            )
            if isinstance(res, list) and len(res) >= 2:
                allowed = int(res[0]) == 1
                current = int(res[1])
                if not allowed:
                    logger.warning(
                        "Daily %s quota exhausted for org_id=%s (used=%d limit=%d reset_at=%s)",
                        kind,
                        safe_org,
                        current,
                        limit,
                        reset_at,
                    )
                    raise QuotaExceeded(
                        f"Daily {detail_label} quota exceeded ({current}/{limit}). Resets at {reset_at}.",
                        reset_at=reset_at,
                    )
                return current
            raise RedisUnavailableError(f"Unexpected quota Lua result: {res!r}")
        except QuotaExceeded:
            raise
        except Exception as exc:
            logger.warning(
                "Upstash Redis quota write failed for key=%s (%s); falling back to memory",
                key,
                exc,
            )
    elif not _logged_missing_redis:
        logger.info("Upstash Redis not configured; tracking daily quotas in process memory.")
        _logged_missing_redis = True

    current = int(memory_store.get((date_str, safe_org), 0))
    if current + delta > limit:
        logger.warning(
            "Daily %s quota exhausted for org_id=%s (used=%d limit=%d reset_at=%s)",
            kind,
            safe_org,
            current,
            limit,
            reset_at,
        )
        raise QuotaExceeded(
            f"Daily {detail_label} quota exceeded ({current}/{limit}). Resets at {reset_at}.",
            reset_at=reset_at,
        )
    updated = current + delta
    memory_store[(date_str, safe_org)] = updated
    return updated


async def ensure_llm_quota_available(
    org_id: str = DEFAULT_ORG_ID,
    *,
    redis_client: UpstashRestClient | None = None,
) -> int:
    """Verify the organization has remaining LLM calls today without incrementing."""
    settings = get_settings()
    limit = int(settings.LLM_CALLS_PER_DAY)
    used, _storage, reset_at = await _read_counter(
        kind="llm",
        org_id=org_id,
        memory_store=_memory_llm_calls,
        redis_client=redis_client,
    )
    if used >= limit:
        logger.warning(
            "Daily llm quota exhausted on pre-check org_id=%s (used=%d limit=%d reset_at=%s)",
            org_id,
            used,
            limit,
            reset_at,
        )
        raise QuotaExceeded(
            f"Daily LLM call quota exceeded ({used}/{limit}). Resets at {reset_at}.",
            reset_at=reset_at,
        )
    return used


async def consume_llm_quota(
    org_id: str = DEFAULT_ORG_ID,
    calls: int = 1,
    *,
    redis_client: UpstashRestClient | None = None,
) -> int:
    """Atomically check and increment daily LLM calls for `org_id`."""
    settings = get_settings()
    return await _consume_counter(
        kind="llm",
        org_id=org_id,
        limit=int(settings.LLM_CALLS_PER_DAY),
        delta=max(1, calls),
        detail_label="LLM call",
        memory_store=_memory_llm_calls,
        redis_client=redis_client,
    )


async def ensure_audio_quota_available(
    org_id: str = DEFAULT_ORG_ID,
    *,
    redis_client: UpstashRestClient | None = None,
) -> int:
    """Verify the organization has remaining daily Deepgram audio seconds."""
    settings = get_settings()
    limit_seconds = int(settings.AUDIO_MINUTES_PER_DAY) * 60
    used_seconds, _storage, reset_at = await _read_counter(
        kind="audio",
        org_id=org_id,
        memory_store=_memory_audio_seconds,
        redis_client=redis_client,
    )
    if used_seconds >= limit_seconds:
        logger.warning(
            "Daily audio quota exhausted on pre-check org_id=%s (used_s=%d limit_s=%d reset_at=%s)",
            org_id,
            used_seconds,
            limit_seconds,
            reset_at,
        )
        raise QuotaExceeded(
            f"Daily audio minutes quota exceeded ({settings.AUDIO_MINUTES_PER_DAY} min). Resets at {reset_at}.",
            reset_at=reset_at,
        )
    return used_seconds


async def consume_audio_seconds(
    org_id: str = DEFAULT_ORG_ID,
    seconds: int = 1,
    *,
    redis_client: UpstashRestClient | None = None,
) -> int:
    """Atomically check and increment daily Deepgram audio seconds for `org_id`."""
    settings = get_settings()
    limit_seconds = int(settings.AUDIO_MINUTES_PER_DAY) * 60
    return await _consume_counter(
        kind="audio",
        org_id=org_id,
        limit=limit_seconds,
        delta=max(1, seconds),
        detail_label="audio minutes",
        memory_store=_memory_audio_seconds,
        redis_client=redis_client,
    )


async def get_quota_usage(
    org_id: str = DEFAULT_ORG_ID,
    *,
    redis_client: UpstashRestClient | None = None,
) -> dict[str, Any]:
    """Return today's UTC usage breakdown for `org_id`."""
    settings = get_settings()
    safe_org = (org_id or DEFAULT_ORG_ID).strip() or DEFAULT_ORG_ID
    date_str, _exp, reset_at = _utc_day_window()

    llm_used, llm_storage, _ = await _read_counter(
        kind="llm",
        org_id=safe_org,
        memory_store=_memory_llm_calls,
        redis_client=redis_client,
    )
    audio_secs, audio_storage, _ = await _read_counter(
        kind="audio",
        org_id=safe_org,
        memory_store=_memory_audio_seconds,
        redis_client=redis_client,
    )
    llm_limit = int(settings.LLM_CALLS_PER_DAY)
    audio_limit_min = int(settings.AUDIO_MINUTES_PER_DAY)
    audio_used_min = round(audio_secs / 60.0, 2)

    return {
        "date_utc": date_str,
        "org_id": safe_org,
        "reset_at": reset_at,
        "storage": "redis" if "redis" in {llm_storage, audio_storage} else "memory",
        "llm_calls": {
            "used": llm_used,
            "limit": llm_limit,
            "remaining": max(0, llm_limit - llm_used),
        },
        "audio_minutes": {
            "used": audio_used_min,
            "used_seconds": audio_secs,
            "limit": audio_limit_min,
            "remaining": round(max(0.0, audio_limit_min - audio_used_min), 2),
        },
    }
