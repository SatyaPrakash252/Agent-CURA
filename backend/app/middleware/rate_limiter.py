"""
Project Cura - Distributed Sliding-Window Rate Limiter.

Uses Upstash Redis REST API (`rl:{scope}:{identity}:{window}` keys with an
atomic Lua ZSET sliding-window check -> 1 Redis command per check, plus optional
1-second allow-cache to stay well inside Upstash's 500k commands/month limit).
Falls back cleanly to in-memory sliding windows if Redis is unconfigured or errors.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from uuid import uuid4

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import get_settings
from app.core.redis_client import RedisUnavailableError, UpstashRestClient, get_redis_client
from app.middleware.auth import decode_token

logger = logging.getLogger(__name__)

# Atomic Redis ZSET sliding window executed in 1 command via EVAL.
# KEYS[1] = rl:{scope}:{identity}:{window}
# ARGV = [now_ms, window_ms, limit, unique_member, ttl_seconds]
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
local ttl = tonumber(ARGV[5])
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_ms = window_ms
    if oldest and #oldest >= 2 then
        retry_ms = math.max(1000, tonumber(oldest[2]) + window_ms - now_ms)
    end
    return {0, count, retry_ms}
end
redis.call('ZADD', key, now_ms, member)
redis.call('EXPIRE', key, ttl)
return {1, count + 1, 0}
"""

_WS_SLOT_ACQUIRE_LUA = """
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
if cur >= tonumber(ARGV[1]) then
    return {0, cur}
end
local nxt = redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
return {1, nxt}
"""

_WS_SLOT_RELEASE_LUA = """
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
if cur <= 1 then
    redis.call('DEL', KEYS[1])
    return 0
end
return redis.call('DECR', KEYS[1])
"""

_in_memory_windows: dict[str, list[float]] = defaultdict(list)
_short_allow_cache: dict[str, float] = {}
_ws_active_memory: dict[str, int] = defaultdict(int)
_logged_missing_redis = False


def reset_ws_slots() -> None:
    """Clear in-memory WebSocket concurrency counters (for unit tests)."""
    _ws_active_memory.clear()


def reset_rate_limiter_state() -> None:
    """Clear local in-memory rate-limit windows and caches (for unit tests)."""
    global _logged_missing_redis
    _in_memory_windows.clear()
    _short_allow_cache.clear()
    _ws_active_memory.clear()
    _logged_missing_redis = False


def extract_client_ip_from_headers(
    headers: dict[bytes, bytes],
    client: tuple[str, int] | None,
) -> str:
    """
    Resolve client IP safely behind a single-hop reverse proxy (Render).

    Never trusts X-Forwarded-For[0] (which clients can spoof); takes the last hop
    appended by the edge proxy when present, otherwise falls back to TCP peer IP.
    """
    forwarded = headers.get(b"x-forwarded-for")
    if forwarded:
        try:
            parts = [p.strip() for p in forwarded.decode("utf-8").split(",") if p.strip()]
            if parts:
                return parts[-1]
        except Exception:
            pass
    return client[0] if client else "unknown"


def get_client_ip(request: Request) -> str:
    """Extract client IP from a FastAPI/Starlette Request using the trusted proxy rule."""
    raw_headers = {
        k.lower().encode("latin-1"): v.encode("latin-1") for k, v in request.headers.items()
    }
    client = (request.client.host, request.client.port) if request.client else None
    return extract_client_ip_from_headers(raw_headers, client)


def _check_in_memory_window(key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
    now = time.monotonic()
    cutoff = now - window_seconds
    recent = [ts for ts in _in_memory_windows[key] if ts > cutoff]
    if len(recent) >= limit:
        _in_memory_windows[key] = recent
        oldest = recent[0] if recent else now
        retry_after = max(1, int(oldest + window_seconds - now))
        return False, retry_after
    recent.append(now)
    _in_memory_windows[key] = recent
    return True, 0


async def check_rate_limit(
    *,
    scope: str,
    identity: str,
    limit: int,
    window_seconds: int,
    redis_client: UpstashRestClient | None = None,
    use_short_cache: bool = False,
) -> tuple[bool, int, str]:
    """
    Evaluate a sliding-window limit on key `rl:{scope}:{identity}:{window_seconds}`.

    Returns (allowed, retry_after_seconds, backend_used['redis'|'memory']).
    Falls back to in-memory if Redis is unconfigured or errors.
    """
    global _logged_missing_redis

    safe_identity = (identity or "unknown").strip() or "unknown"
    key = f"rl:{scope}:{safe_identity}:{window_seconds}"

    if use_short_cache:
        cached_until = _short_allow_cache.get(key, 0.0)
        if time.monotonic() < cached_until:
            return True, 0, "cache"

    client = redis_client or get_redis_client()
    if client.is_configured():
        now_ms = int(time.time() * 1000)
        window_ms = int(window_seconds * 1000)
        member = f"{now_ms}:{uuid4().hex[:10]}"
        ttl = max(1, int(window_seconds) + 5)
        try:
            res = await client.execute(
                [
                    "EVAL",
                    _SLIDING_WINDOW_LUA,
                    "1",
                    key,
                    str(now_ms),
                    str(window_ms),
                    str(limit),
                    member,
                    str(ttl),
                ]
            )
            if isinstance(res, list) and len(res) >= 3:
                allowed = int(res[0]) == 1
                retry_after = max(1, int(int(res[2]) / 1000)) if not allowed else 0
                if allowed and use_short_cache:
                    _short_allow_cache[key] = time.monotonic() + 1.0
                return allowed, retry_after, "redis"
            raise RedisUnavailableError(f"Unexpected Lua result from Redis: {res!r}")
        except Exception as exc:
            logger.warning(
                "Upstash Redis rate limiter failed for key=%s (%s); falling back to in-memory limiter",
                key,
                exc,
            )
    elif not _logged_missing_redis:
        logger.info("Upstash Redis not configured; using in-memory sliding-window rate limiter.")
        _logged_missing_redis = True

    allowed, retry_after = _check_in_memory_window(key, limit, window_seconds)
    return allowed, retry_after, "memory"


async def enforce_rate_limit(
    *,
    scope: str,
    identity: str,
    limit: int,
    window_seconds: int,
    detail: str = "Rate limit exceeded. Please try again later.",
    redis_client: UpstashRestClient | None = None,
) -> None:
    """Enforce a named rate limit scope, raising HTTP 429 on excess."""
    allowed, retry_after, _backend = await check_rate_limit(
        scope=scope,
        identity=identity,
        limit=limit,
        window_seconds=window_seconds,
        redis_client=redis_client,
    )
    if not allowed:
        logger.warning(
            "Rate limit exceeded scope=%s identity=%s limit=%d window=%ds",
            scope,
            identity,
            limit,
            window_seconds,
        )
        raise HTTPException(
            status_code=429,
            detail=detail,
            headers={"Retry-After": str(retry_after)},
        )


async def acquire_ws_slot(
    *,
    identity: str,
    limit: int,
    ttl_seconds: int = 3600,
    redis_client: UpstashRestClient | None = None,
) -> tuple[bool, int, str]:
    """
    Reserve a concurrent WebSocket slot for `identity` (default limit: 3).

    Uses key `rl:ws_concurrent:{identity}:active` in Upstash Redis with automatic
    fallback to process memory if Redis is unconfigured or errors.
    """
    safe_identity = (identity or "unknown").strip() or "unknown"
    key = f"rl:ws_concurrent:{safe_identity}:active"
    client = redis_client or get_redis_client()

    if client.is_configured():
        try:
            res = await client.execute(
                ["EVAL", _WS_SLOT_ACQUIRE_LUA, "1", key, str(limit), str(ttl_seconds)]
            )
            if isinstance(res, list) and len(res) >= 2:
                return int(res[0]) == 1, int(res[1]), "redis"
            raise RedisUnavailableError(f"Unexpected WS slot Lua result: {res!r}")
        except Exception as exc:
            logger.warning(
                "Upstash Redis WS slot acquire failed for key=%s (%s); falling back to memory",
                key,
                exc,
            )

    current = int(_ws_active_memory.get(safe_identity, 0))
    if current >= limit:
        return False, current, "memory"
    updated = current + 1
    _ws_active_memory[safe_identity] = updated
    return True, updated, "memory"


async def release_ws_slot(
    *,
    identity: str,
    backend: str = "memory",
    redis_client: UpstashRestClient | None = None,
) -> None:
    """Release a previously acquired WebSocket concurrency slot."""
    safe_identity = (identity or "unknown").strip() or "unknown"
    key = f"rl:ws_concurrent:{safe_identity}:active"

    if backend == "redis":
        client = redis_client or get_redis_client()
        if client.is_configured():
            try:
                await client.execute(["EVAL", _WS_SLOT_RELEASE_LUA, "1", key])
                return
            except Exception as exc:
                logger.warning(
                    "Upstash Redis WS slot release failed for key=%s (%s)",
                    key,
                    exc,
                )

    current = int(_ws_active_memory.get(safe_identity, 0))
    if current <= 1:
        _ws_active_memory.pop(safe_identity, None)
    else:
        _ws_active_memory[safe_identity] = current - 1


class RateLimiterMiddleware:
    """
    Pure ASGI global API & auth IP/user rate-limit middleware backed by Upstash Redis
    with automatic in-memory fallback. WebSockets handle concurrency limits directly.
    """

    def __init__(self, app: ASGIApp, redis_client: UpstashRestClient | None = None) -> None:
        self.app = app
        self._redis_client = redis_client

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in {"websocket"} or scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if (
            path.startswith("/ws/")
            or path.endswith("/health")
            or path == "/api/v1/ready"
            or path == "/"
            or path.startswith("/docs")
            or path.startswith("/openapi")
        ):
            await self.app(scope, receive, send)
            return

        settings = get_settings()
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        client_ip = extract_client_ip_from_headers(headers, scope.get("client"))

        # Check specific strict login IP cap (20/min per IP)
        if path == "/api/v1/auth/login" and scope.get("method", "").upper() == "POST":
            allowed_login, retry_login, _ = await check_rate_limit(
                scope="login_ip",
                identity=client_ip,
                limit=settings.RATE_LIMIT_LOGIN_IP_PER_MIN,
                window_seconds=60,
                redis_client=self._redis_client,
            )
            if not allowed_login:
                response = JSONResponse(
                    status_code=429,
                    content={
                        "detail": "Too many login attempts from this IP. Please try again later.",
                        "retry_after": retry_login,
                    },
                    headers={"Retry-After": str(retry_login)},
                )
                await response(scope, receive, send)
                return

        # General API per-IP limit (120/min default, or legacy RATE_LIMIT_REQUESTS override)
        ip_limit = settings.RATE_LIMIT_API_IP_PER_MIN
        if settings.RATE_LIMIT_REQUESTS != 120:
            ip_limit = settings.RATE_LIMIT_REQUESTS
        ip_window = settings.RATE_LIMIT_WINDOW_SECONDS

        allowed_ip, retry_ip, _ = await check_rate_limit(
            scope="api_ip",
            identity=client_ip,
            limit=ip_limit,
            window_seconds=ip_window,
            redis_client=self._redis_client,
        )
        if not allowed_ip:
            logger.warning("General IP rate limit exceeded for %s", client_ip)
            response = JSONResponse(
                status_code=429,
                content={
                    "detail": "Rate limit exceeded. Please try again later.",
                    "retry_after": retry_ip,
                },
                headers={"Retry-After": str(retry_ip)},
            )
            await response(scope, receive, send)
            return

        # Authenticated per-user general API limit (60/min default when token is valid)
        auth_header = headers.get(b"authorization")
        if auth_header:
            try:
                scheme, _, token = auth_header.decode("latin-1").partition(" ")
                if scheme.lower() == "bearer" and token.strip():
                    payload = decode_token(token.strip())
                    username = payload.get("sub") if payload else None
                    if username:
                        user_limit = (
                            settings.RATE_LIMIT_REQUESTS
                            if settings.RATE_LIMIT_REQUESTS > settings.RATE_LIMIT_API_USER_PER_MIN
                            and settings.RATE_LIMIT_REQUESTS != 120
                            else settings.RATE_LIMIT_API_USER_PER_MIN
                        )
                        allowed_user, retry_user, _ = await check_rate_limit(
                            scope="api_user",
                            identity=str(username),
                            limit=user_limit,
                            window_seconds=ip_window,
                            redis_client=self._redis_client,
                        )
                        if not allowed_user:
                            logger.warning("General user rate limit exceeded for user=%s", username)
                            response = JSONResponse(
                                status_code=429,
                                content={
                                    "detail": "User rate limit exceeded. Please slow down.",
                                    "retry_after": retry_user,
                                },
                                headers={"Retry-After": str(retry_user)},
                            )
                            await response(scope, receive, send)
                            return
            except Exception:
                pass

        await self.app(scope, receive, send)
