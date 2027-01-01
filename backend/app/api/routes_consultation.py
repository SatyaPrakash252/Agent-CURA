"""
Project Cura - Consultation REST API Routes.

Provides endpoints for starting, queuing idempotent finalization jobs,
polling consultation status/results, and querying paginated histories.
"""

import contextlib
import logging
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import DatabaseUnavailable, QuotaExceeded
from app.core.logging import bind_log_context, get_request_id
from app.core.metrics import increment_counter
from app.middleware.auth import get_current_user
from app.middleware.rate_limiter import enforce_rate_limit, get_client_ip
from app.models.database import (
    enqueue_consultation_job,
    get_consultation,
    get_dashboard_stats,
    get_recent_consultations,
    log_audit,
)
from app.models.schemas import (
    ConsultationFinalizeRequest,
    ConsultationJobAccepted,
    ConsultationStartRequest,
    PatientCreate,
)
from app.services.quota import ensure_llm_quota_available

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/consultation", tags=["Consultation"])


_client_ip = get_client_ip


@router.post("/start")
async def start_consultation(
    request: ConsultationStartRequest,
    user: dict = Depends(get_current_user),
) -> dict:
    """Initialize a new consultation session ID."""
    session_id = request.session_id if request.session_id else str(uuid4())
    bind_log_context(session_id=session_id)
    logger.info(
        "Starting consultation session %s for patient %s (user: %s)",
        session_id,
        request.patient_id,
        user.get("username", "unknown"),
    )
    return {
        "session_id": session_id,
        "patient_id": request.patient_id,
        "status": "started",
    }


@router.post("/finalize", status_code=202, response_model=ConsultationJobAccepted)
async def finalize_consultation(
    request: ConsultationFinalizeRequest,
    http_request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict = Depends(get_current_user),
) -> ConsultationJobAccepted | JSONResponse:
    """
    Queue consultation processing asynchronously and return HTTP 202 with job_id
    and status_url. Supports Idempotency-Key so retries return the existing job.
    """
    if not request.transcript or not request.transcript.strip():
        raise HTTPException(
            status_code=400,
            detail="Transcript cannot be empty.",
        )

    session_id = request.session_id if request.session_id else str(uuid4())
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    username = str(user.get("username") or "unknown")
    settings = get_settings()

    await enforce_rate_limit(
        scope="finalize",
        identity=username,
        limit=settings.RATE_LIMIT_FINALIZE_PER_HOUR,
        window_seconds=3600,
        detail="Finalize rate limit exceeded (10 per hour per user).",
    )
    await ensure_llm_quota_available(org_id=org_id)

    request_id = (
        http_request.headers.get("X-Request-ID")
        or getattr(http_request.state, "request_id", None)
        or get_request_id()
        or str(uuid4())
    )
    bind_log_context(
        request_id=request_id,
        session_id=session_id,
        org_id=org_id,
        user_id=str(user.get("username") or "unknown"),
    )

    logger.info(
        "Queuing consultation %s (transcript_chars=%d, user=%s, org=%s, request_id=%s)",
        session_id,
        len(request.transcript),
        user.get("username", "unknown"),
        org_id,
        request_id,
    )

    patient_data: PatientCreate | None = None
    if any(
        val is not None
        for val in (
            request.patient_name,
            request.patient_age,
            request.patient_gender,
            request.patient_contact,
            request.patient_notes,
        )
    ):
        patient_data = PatientCreate(
            patient_id=request.patient_id,
            name=request.patient_name or f"Patient {request.patient_id}",
            age=request.patient_age if request.patient_age is not None else 35,
            gender=request.patient_gender or "Unknown",
            contact=request.patient_contact or "N/A",
            notes=request.patient_notes or "Auto-registered/updated during finalize.",
        )

    try:
        queued = await enqueue_consultation_job(
            session_id=session_id,
            patient_id=request.patient_id,
            org_id=org_id,
            idempotency_key=idempotency_key,
            patient_data=patient_data,
            job_payload={
                "session_id": session_id,
                "patient_id": request.patient_id,
                "org_id": org_id,
                "request_id": request_id,
                "transcript": request.transcript,
                "speaker_segments": [seg.model_dump() for seg in request.speaker_segments],
                "username": user.get("username", "unknown"),
            },
        )
        increment_counter("consultation_jobs_total", status="queued")
        return ConsultationJobAccepted(
            job_id=queued["job_id"],
            session_id=queued["session_id"],
            status=queued["status"],
            status_url=f"/api/v1/consultation/{queued['session_id']}",
        )
    except QuotaExceeded:
        increment_counter(
            "consultation_jobs_total", status="enqueue_failed", reason="quota_exceeded"
        )
        logger.warning(
            "Consultation finalization rejected by daily quota [request_id=%s]", request_id
        )
        raise
    except DatabaseUnavailable as db_err:
        increment_counter("consultation_jobs_total", status="enqueue_failed", reason=db_err.code)
        logger.error("Consultation finalization DB unavailable [request_id=%s]", request_id)
        raise
    except HTTPException as http_err:
        increment_counter(
            "consultation_jobs_total",
            status="enqueue_failed",
            reason=f"http_{http_err.status_code}",
        )
        logger.warning(
            "Consultation finalization rejected (status=%d, request_id=%s)",
            http_err.status_code,
            request_id,
        )
        raise
    except Exception:
        increment_counter(
            "consultation_jobs_total", status="enqueue_failed", reason="internal_error"
        )
        logger.exception("Consultation finalization enqueue failed [request_id=%s]", request_id)
        return JSONResponse(
            status_code=500,
            content={
                "detail": "Consultation processing failed",
                "request_id": request_id,
            },
        )


@router.get("/{session_id}")
async def get_consultation_result(
    session_id: str,
    http_request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    """Retrieve a consultation status/result by session_id within the caller's org_id."""
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    bind_log_context(session_id=session_id)
    result = await get_consultation(session_id, org_id=org_id)
    if result is None:
        raise HTTPException(
            status_code=404,
            detail=f"Consultation {session_id} not found.",
        )

    with contextlib.suppress(Exception):
        await log_audit(
            username=user.get("username", "unknown"),
            action="consultation_read",
            resource_type="consultation",
            resource_id=session_id,
            ip_address=_client_ip(http_request),
            details={
                "org_id": org_id,
                "user_agent": http_request.headers.get("user-agent", "")[:512],
            },
        )
    return result


@router.get("/{session_id}/fhir")
async def get_consultation_fhir(
    session_id: str,
    http_request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    """Retrieve the FHIR bundle for a consultation within the caller's org_id."""
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    bind_log_context(session_id=session_id)
    result = await get_consultation(session_id, org_id=org_id)
    if result is None:
        raise HTTPException(
            status_code=404,
            detail=f"Consultation {session_id} not found.",
        )

    fhir_bundle = result.get("fhir_bundle")
    if fhir_bundle is None:
        raise HTTPException(
            status_code=404,
            detail=f"No FHIR bundle available for consultation {session_id}.",
        )

    with contextlib.suppress(Exception):
        await log_audit(
            username=user.get("username", "unknown"),
            action="consultation_fhir_read",
            resource_type="consultation",
            resource_id=session_id,
            ip_address=_client_ip(http_request),
            details={
                "org_id": org_id,
                "user_agent": http_request.headers.get("user-agent", "")[:512],
            },
        )
    return fhir_bundle


@router.get("/")
async def list_recent_consultations(
    response: Response,
    limit: int = Query(default=20, ge=1, le=100, description="Max results per page"),
    cursor: str | None = Query(
        default=None, description="ISO timestamp cursor from previous item's created_at"
    ),
    user: dict = Depends(get_current_user),
) -> list[dict]:
    """Fetch recent consultations within the caller's org_id using cursor pagination."""
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    try:
        rows = await get_recent_consultations(limit=limit + 1, cursor=cursor, org_id=org_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if len(rows) > limit:
        page = rows[:limit]
        next_cursor = page[-1].get("created_at")
        if next_cursor:
            response.headers["X-Next-Cursor"] = next_cursor
        return page
    return rows


@router.get("/stats/dashboard")
async def dashboard_stats(
    user: dict = Depends(get_current_user),
) -> dict:
    """Aggregate dashboard statistics scoped to the caller's org_id."""
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    return await get_dashboard_stats(org_id=org_id)
