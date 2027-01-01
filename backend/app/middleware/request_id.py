"""Pure ASGI middleware propagating X-Request-ID and emitting structured HTTP access logs."""

from __future__ import annotations

import logging
import re
import time
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import (
    bind_log_context,
    org_id_var,
    reset_log_context,
    session_id_var,
    user_id_var,
)
from app.core.metrics import increment_counter, observe_duration_ms

logger = logging.getLogger("app.http")

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,128}$")


def _extract_or_generate_request_id(scope: Scope) -> str:
    for raw_name, raw_value in scope.get("headers", ()):
        if raw_name.lower() == b"x-request-id":
            try:
                candidate = raw_value.decode("ascii").strip()
            except UnicodeDecodeError:
                break
            if _SAFE_REQUEST_ID_RE.match(candidate):
                return candidate
            break
    return str(uuid4())


class RequestIDMiddleware:
    """Pure ASGI middleware that honours/generates X-Request-ID for HTTP and WebSockets."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope.get("type")
        if scope_type not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        request_id = _extract_or_generate_request_id(scope)
        route = str(scope.get("path") or "")
        scope.setdefault("state", {})["request_id"] = request_id
        tokens = bind_log_context(request_id=request_id, route=route)

        if scope_type == "websocket":
            try:
                await self.app(scope, receive, send)
            finally:
                reset_log_context(tokens)
            return

        start = time.monotonic()
        status_code = 500
        method = str(scope.get("method") or "GET")

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"
                ]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            status_code = 500
            raise
        finally:
            duration_ms = round((time.monotonic() - start) * 1000.0, 2)
            extra_tokens = bind_log_context(status=status_code, duration_ms=duration_ms)
            increment_counter("http_requests_total", route=route, status=str(status_code))
            observe_duration_ms("http_request_duration_ms", duration_ms)

            log_level = (
                logging.ERROR
                if status_code >= 500
                else (logging.WARNING if status_code >= 400 else logging.INFO)
            )
            logger.log(
                log_level,
                "%s %s -> %d (%.2f ms)",
                method,
                route,
                status_code,
                duration_ms,
                extra={
                    "request_id": request_id,
                    "route": route,
                    "status": status_code,
                    "duration_ms": duration_ms,
                    "user_id": user_id_var.get(),
                    "org_id": org_id_var.get(),
                    "session_id": session_id_var.get(),
                },
            )
            reset_log_context(extra_tokens)
            reset_log_context(tokens)
