"""
Project Cura - Patient REST API Routes.

Provides endpoints for creating, listing, and querying patients
and their consultation history, scoped to the caller's org_id.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from app.config import DEFAULT_ORG_ID
from app.middleware.auth import get_current_user
from app.models.database import (
    create_patient,
    get_patient,
    get_patient_history,
    list_patients,
)
from app.models.schemas import PatientCreate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/patients", tags=["Patients"])


@router.get("/")
async def list_all_patients(
    search: str = Query(default="", description="Search term for patient name or ID"),
    limit: int = Query(default=50, ge=1, le=200, description="Max results to return"),
    user: dict = Depends(get_current_user),
) -> list[dict]:
    """List all patients within the caller's org_id with optional search filtering."""
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    return await list_patients(search=search, limit=limit, org_id=org_id)


@router.get("/{patient_id}")
async def get_single_patient(
    patient_id: str,
    user: dict = Depends(get_current_user),
) -> dict:
    """Retrieve a single patient by patient_id within the caller's org_id."""
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    patient = await get_patient(patient_id, org_id=org_id)
    if patient is None:
        raise HTTPException(
            status_code=404,
            detail=f"Patient {patient_id} not found.",
        )
    return patient


@router.post("/", response_model=dict)
async def create_new_patient(
    patient: PatientCreate,
    user: dict = Depends(get_current_user),
) -> dict:
    """Create a new patient record within the caller's org_id."""
    if not patient.patient_id or not patient.patient_id.strip():
        raise HTTPException(
            status_code=400,
            detail="patient_id is required.",
        )

    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    logger.info(
        "Creating patient: %s (user: %s, org: %s)",
        patient.patient_id,
        user.get("username", "unknown"),
        org_id,
    )
    result = await create_patient(patient, org_id=org_id)
    if result is None:
        raise HTTPException(
            status_code=500,
            detail="Failed to create patient. The patient_id may already exist.",
        )
    return result


@router.get("/{patient_id}/history")
async def get_patient_consultation_history(
    patient_id: str,
    user: dict = Depends(get_current_user),
) -> list[dict]:
    """Retrieve all consultation records for a patient within the caller's org_id."""
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    return await get_patient_history(patient_id, org_id=org_id)
