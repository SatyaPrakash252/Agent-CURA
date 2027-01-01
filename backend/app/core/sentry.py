"""Sentry initialization and strict PHI/clinical-text stripping before_send hook."""

from __future__ import annotations

import logging
from typing import Any

from app.config import get_settings
from app.core.logging import org_id_var, request_id_var, scrub_structured_value, session_id_var

logger = logging.getLogger(__name__)


def scrub_sentry_event(
    event: dict[str, Any], _hint: dict[str, Any] | None = None
) -> dict[str, Any]:
    """
    Strip clinical text (transcript, SOAP notes, patient fields) and secrets from
    Sentry events before transmission, while preserving request/org correlation IDs.
    """
    scrubbed = scrub_structured_value(event)
    if isinstance(scrubbed, dict):
        tags = scrubbed.setdefault("tags", {})
        if isinstance(tags, dict):
            req_id = request_id_var.get()
            org_id = org_id_var.get()
            sess_id = session_id_var.get()
            if req_id and "request_id" not in tags:
                tags["request_id"] = req_id
            if org_id and "org_id" not in tags:
                tags["org_id"] = org_id
            if sess_id and "session_id" not in tags:
                tags["session_id"] = sess_id
    return scrubbed


def init_sentry() -> bool:
    """Initialize Sentry only when SENTRY_DSN is non-empty, with strict PII disabled."""
    settings = get_settings()
    dsn = (settings.SENTRY_DSN or "").strip()
    if not dsn:
        logger.info("SENTRY_DSN not configured; Sentry error reporting disabled.")
        return False

    import sentry_sdk

    sentry_sdk.init(
        dsn=dsn,
        environment=settings.APP_ENV,
        send_default_pii=False,
        traces_sample_rate=float(settings.SENTRY_TRACES_SAMPLE_RATE),
        before_send=scrub_sentry_event,
    )
    logger.info(
        "Sentry initialized (environment=%s, traces_sample_rate=%.2f, send_default_pii=False)",
        settings.APP_ENV,
        settings.SENTRY_TRACES_SAMPLE_RATE,
    )
    return True
