"""
Project Cura - Database Explorer REST API Routes.

Provides administrative endpoints to inspect tables and evict records.
Restricted to admin users and disabled completely in production.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from app.config import get_settings
from app.middleware.auth import require_role
from app.models.database import (
    delete_table_row_by_id,
    get_db_mode,
    get_table_row_counts,
    get_table_rows,
)

logger = logging.getLogger(__name__)


def _ensure_non_production() -> None:
    """Disable developer database browser endpoints in production."""
    if get_settings().APP_ENV.strip().lower() == "production":
        raise HTTPException(status_code=404, detail="Not found")


router = APIRouter(
    prefix="/api/v1/database",
    tags=["Database Explorer"],
    dependencies=[Depends(_ensure_non_production)],
)

VALID_TABLES: tuple[str, ...] = (
    "patients",
    "consultations",
    "consultation_notes",
    "billing_codes",
    "clinical_intents",
    "safety_flags",
    "speaker_segments",
    "audio_recordings",
    "users",
    "refresh_tokens",
    "audit_log",
    "fhir_transmissions",
    "jobs",
)


@router.get("/tables")
async def list_tables(current_user: dict = Depends(require_role("admin"))) -> list[dict]:
    """List all tables with their metadata and record counts."""
    db_mode = get_db_mode()
    logger.info(
        "Database Explorer accessed by %s (Mode: %s)", current_user.get("username"), db_mode
    )
    counts = await get_table_row_counts(VALID_TABLES)
    return [
        {
            "name": tbl,
            "rows": counts.get(tbl, 0),
            "mode": db_mode,
        }
        for tbl in VALID_TABLES
    ]


@router.get("/tables/{table_name}")
async def get_table_data(
    table_name: str,
    limit: int = Query(default=100, ge=1, le=500),
    current_user: dict = Depends(require_role("admin")),
) -> list[dict]:
    """Retrieve rows (up to limit) for a validated database table."""
    if table_name not in VALID_TABLES:
        raise HTTPException(status_code=400, detail="Invalid table name")
    return await get_table_rows(table_name, limit=limit)


@router.delete("/tables/{table_name}/{row_id}")
async def delete_table_row(
    table_name: str,
    row_id: int,
    current_user: dict = Depends(require_role("admin")),
) -> dict:
    """Safely delete a single record by integer ID."""
    if table_name not in VALID_TABLES:
        raise HTTPException(status_code=400, detail="Invalid table name")

    logger.warning(
        "User %s requested deletion of row %d from table %s",
        current_user.get("username"),
        row_id,
        table_name,
    )
    deleted = await delete_table_row_by_id(table_name, row_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Row not found")
    return {"status": "deleted", "id": row_id, "table": table_name}
