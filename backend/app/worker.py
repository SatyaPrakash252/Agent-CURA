"""
Single-instance background job worker for CURA consultation processing.

Polls the PostgreSQL `jobs` table using `SELECT ... FOR UPDATE SKIP LOCKED` with
a `locked_at` lease so crashed runs can be reclaimed cleanly. Intended for
single-instance free-tier web hosting (Render free); scaling horizontally
would require dedicated workers.
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

from app.agents.orchestrator import Orchestrator
from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import classify_llm_error
from app.models.database import claim_next_job, complete_consultation_job, requeue_or_fail_job
from app.models.schemas import SpeakerSegment

logger = logging.getLogger(__name__)


async def process_one_pending_job(
    orchestrator_factory: Callable[[], Any] | None = None,
) -> bool:
    """
    Claim and process at most one queued (or lease-expired) job from Postgres.

    Returns True if a job was claimed and processed, False if the queue was empty.
    """
    settings = get_settings()
    job = await claim_next_job(lease_seconds=settings.JOB_LEASE_SECONDS)
    if job is None:
        return False

    job_id = int(job["id"])
    kind = job.get("kind", "")
    payload = job.get("payload") or {}
    attempts = int(job.get("attempts") or 1)
    session_id = str(payload.get("session_id") or "")
    patient_id = str(payload.get("patient_id") or "")
    org_id = str(payload.get("org_id") or DEFAULT_ORG_ID)
    username = str(payload.get("username") or "system")

    if kind != "finalize_consultation":
        logger.error("Unknown job kind '%s' for job_id=%d", kind, job_id)
        await requeue_or_fail_job(
            job_id=job_id,
            session_id=session_id or None,
            org_id=org_id,
            attempts=settings.JOB_MAX_ATTEMPTS,
            max_attempts=settings.JOB_MAX_ATTEMPTS,
            error_code="unknown_job_kind",
        )
        return True

    raw_segments = payload.get("speaker_segments") or []
    segments = [
        seg if isinstance(seg, SpeakerSegment) else SpeakerSegment(**seg)
        for seg in raw_segments
        if isinstance(seg, (dict, SpeakerSegment))
    ]

    try:
        orchestrator = (orchestrator_factory or Orchestrator)()
        result = await orchestrator.process_consultation(
            transcript=str(payload.get("transcript") or ""),
            patient_id=patient_id,
            session_id=session_id,
            speaker_segments=segments,
            org_id=org_id,
            save_to_db=False,
        )
        await complete_consultation_job(
            job_id=job_id,
            session_id=session_id,
            org_id=org_id,
            result=result,
            username=username,
        )
        logger.info(
            "Worker completed job_id=%d session_id=%s status=%s",
            job_id,
            session_id,
            result.status,
        )
    except Exception as exc:
        classified = classify_llm_error(exc)
        logger.error("Worker execution failed for job_id=%d (%s): %s", job_id, classified.code, exc)
        await requeue_or_fail_job(
            job_id=job_id,
            session_id=session_id or None,
            org_id=org_id,
            attempts=attempts,
            max_attempts=settings.JOB_MAX_ATTEMPTS,
            error_code=classified.code,
            backoff_seconds=min(30, 2**attempts),
        )

    return True


async def run_worker_loop(
    stop_event: asyncio.Event,
    orchestrator_factory: Callable[[], Any] | None = None,
) -> None:
    """Poll PostgreSQL jobs until stop_event is set."""
    logger.info("Background consultation job worker started")
    while not stop_event.is_set():
        did_work = False
        try:
            did_work = await process_one_pending_job(orchestrator_factory=orchestrator_factory)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Worker poll iteration error: %s", exc)

        if did_work:
            await asyncio.sleep(0)
            continue

        poll_interval = max(0.2, get_settings().WORKER_POLL_INTERVAL_SECONDS)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
    logger.info("Background consultation job worker stopped")
