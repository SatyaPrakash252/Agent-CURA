"""
Project Cura - Consultation REST API Routes.

Provides endpoints for starting, finalizing, and querying consultations,
all scoped to the caller's org_id and audit logged.
"""

import contextlib
import logging
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.agents.orchestrator import Orchestrator
from app.config import DEFAULT_ORG_ID
from app.core.errors import DatabaseUnavailable
from app.middleware.auth import get_current_user
from app.models.database import (
    create_patient,
    get_consultation,
    get_dashboard_stats,
    get_patient,
    get_recent_consultations,
    log_audit,
)
from app.models.schemas import (
    ConsultationFinalizeRequest,
    ConsultationResult,
    ConsultationStartRequest,
    PatientCreate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/consultation", tags=["Consultation"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return request.client.host if request.client else "unknown"


@router.post("/start")
async def start_consultation(
    request: ConsultationStartRequest,
    user: dict = Depends(get_current_user),
) -> dict:
    """
    Initialize a new consultation session.

    If session_id is not provided, one will be auto-generated.
    """
    session_id = request.session_id if request.session_id else str(uuid4())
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


@router.post("/finalize", response_model=ConsultationResult)
async def finalize_consultation(
    request: ConsultationFinalizeRequest,
    http_request: Request,
    user: dict = Depends(get_current_user),
) -> ConsultationResult:
    """
    Finalize a consultation by processing the transcript through the AI pipeline.

    Runs the full Scribe -> Auditor -> Billing pipeline and returns
    the complete ConsultationResult scoped to the caller's org_id.
    """
    if not request.transcript or not request.transcript.strip():
        raise HTTPException(
            status_code=400,
            detail="Transcript cannot be empty.",
        )

    session_id = request.session_id if request.session_id else str(uuid4())
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    logger.info(
        "Finalizing consultation %s for patient %s (transcript length: %d, user: %s, org: %s)",
        session_id,
        request.patient_id,
        len(request.transcript),
        user.get("username", "unknown"),
        org_id,
    )

    try:
        p_record = await get_patient(request.patient_id, org_id=org_id)
        if p_record is None or request.patient_name:
            patient_data = PatientCreate(
                patient_id=request.patient_id,
                name=request.patient_name
                or (p_record.get("name") if p_record else f"Patient {request.patient_id}"),
                age=request.patient_age
                if request.patient_age is not None
                else (p_record.get("age") if p_record else 35),
                gender=request.patient_gender
                or (p_record.get("gender") if p_record else "Unknown"),
                contact=request.patient_contact or (p_record.get("contact") if p_record else "N/A"),
                notes=request.patient_notes
                or (
                    p_record.get("notes")
                    if p_record
                    else "Auto-registered/updated during finalize."
                ),
            )
            await create_patient(patient_data, org_id=org_id)
            logger.info(
                "Auto-created/updated patient record for %s inside finalize", request.patient_id
            )

        orchestrator = Orchestrator()
        result = await orchestrator.process_consultation(
            transcript=request.transcript,
            patient_id=request.patient_id,
            session_id=session_id,
            speaker_segments=request.speaker_segments,
            org_id=org_id,
        )
        with contextlib.suppress(Exception):
            await log_audit(
                username=user.get("username", "unknown"),
                action="consultation_finalize",
                resource_type="consultation",
                resource_id=session_id,
                ip_address=_client_ip(http_request),
                details={
                    "patient_id": request.patient_id,
                    "org_id": org_id,
                    "user_agent": http_request.headers.get("user-agent", "")[:512],
                },
            )
        return result
    except (HTTPException, DatabaseUnavailable):
        raise
    except Exception as e:
        logger.error("Consultation finalization failed: %s", e)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to process consultation: {str(e)}",
        ) from e


@router.get("/{session_id}")
async def get_consultation_result(
    session_id: str,
    http_request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    """Retrieve a consultation result by session_id within the caller's org_id."""
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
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
