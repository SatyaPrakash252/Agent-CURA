"""
Project Cura - PostgreSQL Repository Layer.

Provides synchronous SQLAlchemy Core / psycopg2 queries executed off the FastAPI
event loop via `asyncio.to_thread`. All clinical and patient records are stored in
PostgreSQL (Supabase transaction pooler in production; Postgres container locally)
and strictly scoped by `org_id`.

Follow-up: migrate from `asyncio.to_thread` + `psycopg2` to SQLAlchemy 2.0 async
(`create_async_engine`) + `asyncpg` once pooler prepared-statement settings are rolled out.
"""

import asyncio
import json
import logging
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.pool import NullPool

from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import DatabaseUnavailable
from app.models.schemas import ConsultationResult, PatientCreate

logger = logging.getLogger(__name__)

T = TypeVar("T")

_engine_cache: dict[tuple[str, int, int, int], Engine] = {}
_db_ready: bool = False


def _normalize_pg_url(raw_url: str) -> tuple[str, bool]:
    """
    Normalize a PostgreSQL URL for SQLAlchemy + psycopg2 and detect pooler mode.

    Strips unsupported pooler query hints (such as `pgbouncer=true`) so psycopg2
    does not reject the DSN, and flags Supavisor/PgBouncer transaction poolers
    (port 6543 or `pgbouncer=true`) to use NullPool.
    """
    cleaned = (raw_url or "").strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        cleaned = "postgresql+psycopg2://" + cleaned[len("postgresql://") :]

    parsed = urllib.parse.urlparse(cleaned)
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    is_pooler = parsed.port == 6543 or any(
        k.lower() == "pgbouncer" and v.lower() in {"1", "true", "yes"} for k, v in query_pairs
    )
    filtered_query = [(k, v) for k, v in query_pairs if k.lower() != "pgbouncer"]
    rebuilt = parsed._replace(query=urllib.parse.urlencode(filtered_query))
    return urllib.parse.urlunparse(rebuilt), is_pooler


def reset_engine() -> None:
    """Dispose cached SQLAlchemy engines and reset readiness state (mainly for tests)."""
    global _db_ready
    for eng in _engine_cache.values():
        eng.dispose()
    _engine_cache.clear()
    _db_ready = False


def _get_engine() -> Engine:
    """Return a cached SQLAlchemy Engine for the configured PostgreSQL database."""
    settings = get_settings()
    raw_url = (settings.DATABASE_URL or "").strip()
    if not raw_url:
        raise DatabaseUnavailable("DATABASE_URL is not configured")

    normalized_url, is_pooler = _normalize_pg_url(raw_url)
    cache_key = (
        normalized_url,
        settings.DB_POOL_SIZE,
        settings.DB_MAX_OVERFLOW,
        settings.DB_CONNECT_TIMEOUT,
    )
    engine = _engine_cache.get(cache_key)
    if engine is None:
        kwargs: dict[str, Any] = {
            "connect_args": {"connect_timeout": settings.DB_CONNECT_TIMEOUT},
            "future": True,
        }
        if is_pooler:
            # Supavisor transaction mode manages pooling externally on port 6543.
            kwargs["poolclass"] = NullPool
        else:
            kwargs["pool_size"] = settings.DB_POOL_SIZE
            kwargs["max_overflow"] = settings.DB_MAX_OVERFLOW
            kwargs["pool_pre_ping"] = True
        engine = create_engine(normalized_url, **kwargs)
        _engine_cache[cache_key] = engine
    return engine


async def _run_db(fn: Callable[[], T]) -> T:
    """Run a blocking SQLAlchemy call in a worker thread, mapping DB errors."""

    def _execute() -> T:
        try:
            return fn()
        except DatabaseUnavailable:
            raise
        except IntegrityError:
            raise
        except (OperationalError, InterfaceError, OSError, SQLAlchemyError) as exc:
            logger.error("PostgreSQL query failed: %s", exc)
            raise DatabaseUnavailable("Database is temporarily unavailable") from exc

    return await asyncio.to_thread(_execute)


def _iso(val: Any) -> str:
    """Serialize a timestamp value to an ISO 8601 UTC string."""
    if val is None:
        return ""
    if isinstance(val, datetime):
        dt = val.replace(tzinfo=UTC) if val.tzinfo is None else val.astimezone(UTC)
        return dt.isoformat()
    return str(val)


def _coerce_org_uuid(org_id: str) -> str:
    """Normalize and validate org_id as a UUID string."""
    return str(UUID(str(org_id or DEFAULT_ORG_ID)))


def _decode_json_value(val: Any, default: Any) -> Any:
    if val is None:
        return default
    if isinstance(val, str):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return default
    return val


async def check_db_connection() -> bool:
    """Verify PostgreSQL connectivity at startup and record the readiness flag."""
    global _db_ready

    def _ping() -> None:
        engine = _get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    try:
        await _run_db(_ping)
        _db_ready = True
        logger.info("PostgreSQL connectivity confirmed.")
        return True
    except Exception as exc:
        _db_ready = False
        logger.error("PostgreSQL connectivity check failed: %s", exc)
        return False


def is_db_ready() -> bool:
    """Return the last recorded PostgreSQL readiness state."""
    return _db_ready


def get_db_mode() -> str:
    """Return a concise description of the configured database mode."""
    settings = get_settings()
    if (settings.DATABASE_URL or "").strip():
        return "PostgreSQL"
    return "PostgreSQL (unconfigured)"


# ── Consultations ────────────────────────────────────────────

_CONSULTATION_JOIN_SELECT = """
SELECT
    c.id,
    c.session_id,
    c.patient_id,
    c.org_id,
    COALESCE(c.status, 'succeeded')           AS status,
    c.failure_reason,
    COALESCE(cn.subjective, c.subjective, '') AS soap_subjective,
    COALESCE(cn.objective,  c.objective,  '') AS soap_objective,
    COALESCE(cn.assessment, c.assessment, '') AS soap_assessment,
    COALESCE(cn.plan,       c.plan,       '') AS soap_plan,
    COALESCE(c.raw_transcript, '')            AS raw_transcript,
    COALESCE(c.redacted_transcript, '')       AS redacted_transcript,
    COALESCE(c.confidence_score, 0.0)         AS confidence_score,
    c.fhir_bundle,
    c.created_at,
    COALESCE(bc.items, '[]'::json)            AS billing_codes,
    COALESCE(ci.items, '[]'::json)            AS intents,
    COALESCE(sf.items, '[]'::json)            AS safety_flags,
    COALESCE(ss.items, '[]'::json)            AS speaker_segments
FROM public.consultations c
LEFT JOIN LATERAL (
    SELECT subjective, objective, assessment, plan
    FROM public.consultation_notes
    WHERE consultation_id = c.id
    ORDER BY version DESC, id DESC
    LIMIT 1
) cn ON TRUE
LEFT JOIN LATERAL (
    SELECT json_agg(
        json_build_object(
            'code', code,
            'description', COALESCE(description, ''),
            'code_type', COALESCE(code_type, 'ICD-10-CM'),
            'validated', COALESCE(validated, false)
        )
        ORDER BY id
    ) AS items
    FROM public.billing_codes
    WHERE consultation_id = c.id
) bc ON TRUE
LEFT JOIN LATERAL (
    SELECT json_agg(
        json_build_object(
            'type', intent_type,
            'item', COALESCE(item, ''),
            'urgency', COALESCE(urgency, 'routine')
        )
        ORDER BY id
    ) AS items
    FROM public.clinical_intents
    WHERE consultation_id = c.id
) ci ON TRUE
LEFT JOIN LATERAL (
    SELECT json_agg(
        json_build_object(
            'level', level,
            'message', COALESCE(message, ''),
            'requires_review', COALESCE(requires_review, false),
            'source', source
        )
        ORDER BY id
    ) AS items
    FROM public.safety_flags
    WHERE consultation_id = c.id
) sf ON TRUE
LEFT JOIN LATERAL (
    SELECT json_agg(
        json_build_object(
            'speaker', COALESCE(speaker, 'Doctor'),
            'text', COALESCE(text, ''),
            'start_time', COALESCE(start_s, 0.0),
            'end_time', COALESCE(end_s, 0.0)
        )
        ORDER BY seq, id
    ) AS items
    FROM public.speaker_segments
    WHERE consultation_id = c.id
) ss ON TRUE
"""


def _row_to_consultation(row: Any) -> dict:
    """Map a joined consultation SQL row into the API response shape."""
    fhir_bundle = _decode_json_value(row["fhir_bundle"], None)
    status_val = row["status"] or "succeeded"
    subj = row["soap_subjective"] or ""
    obj = row["soap_objective"] or ""
    assess = row["soap_assessment"] or ""
    plan = row["soap_plan"] or ""
    soap_dict = (
        {
            "subjective": subj,
            "objective": obj,
            "assessment": assess,
            "plan": plan,
        }
        if status_val == "succeeded" or any((subj, obj, assess, plan))
        else None
    )
    return {
        "session_id": row["session_id"],
        "patient_id": row["patient_id"],
        "org_id": str(row["org_id"]),
        "status": status_val,
        "failure_reason": row["failure_reason"],
        "soap": soap_dict,
        "soap_subjective": subj,
        "soap_objective": obj,
        "soap_assessment": assess,
        "soap_plan": plan,
        "raw_transcript": row["raw_transcript"] or "",
        "redacted_transcript": row["redacted_transcript"] or "",
        "billing_codes": _decode_json_value(row["billing_codes"], []),
        "intents": _decode_json_value(row["intents"], []),
        "safety_flags": _decode_json_value(row["safety_flags"], []),
        "speaker_segments": _decode_json_value(row["speaker_segments"], []),
        "confidence_score": float(row["confidence_score"] or 0.0),
        "fhir_bundle": fhir_bundle,
        "created_at": _iso(row["created_at"]),
    }


def _parse_created_at(created_at: str | datetime | None) -> datetime:
    if isinstance(created_at, datetime):
        return (
            created_at.replace(tzinfo=UTC)
            if created_at.tzinfo is None
            else created_at.astimezone(UTC)
        )
    if isinstance(created_at, str) and created_at.strip():
        dt = datetime.fromisoformat(created_at.strip().replace("Z", "+00:00"))
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return datetime.now(UTC)


def _insert_normalized_consultation_children(
    conn: Any,
    cid: int,
    result: ConsultationResult,
    created_dt: datetime,
) -> None:
    """Persist normalized SOAP note, billing codes, intents, flags, and speaker segments."""
    if result.soap is not None:
        conn.execute(
            text(
                """
                INSERT INTO public.consultation_notes (
                    consultation_id, version, source, subjective, objective, assessment, plan, created_at
                ) VALUES (
                    :cid, 1, 'model', :subjective, :objective, :assessment, :plan, :created_at
                )
                """
            ),
            {
                "cid": cid,
                "subjective": result.soap.subjective,
                "objective": result.soap.objective,
                "assessment": result.soap.assessment,
                "plan": result.soap.plan,
                "created_at": created_dt,
            },
        )

    if result.billing_codes:
        conn.execute(
            text(
                """
                INSERT INTO public.billing_codes (
                    consultation_id, code, description, code_type, validated, created_at
                ) VALUES (
                    :cid, :code, :description, :code_type, :validated, :created_at
                )
                """
            ),
            [
                {
                    "cid": cid,
                    "code": bc.code,
                    "description": bc.description,
                    "code_type": bc.code_type,
                    "validated": bool(getattr(bc, "validated", False)),
                    "created_at": created_dt,
                }
                for bc in result.billing_codes
            ],
        )

    if result.intents:
        conn.execute(
            text(
                """
                INSERT INTO public.clinical_intents (
                    consultation_id, intent_type, item, urgency, created_at
                ) VALUES (
                    :cid, :intent_type, :item, :urgency, :created_at
                )
                """
            ),
            [
                {
                    "cid": cid,
                    "intent_type": intent.type,
                    "item": intent.item,
                    "urgency": intent.urgency,
                    "created_at": created_dt,
                }
                for intent in result.intents
            ],
        )

    if result.safety_flags:
        conn.execute(
            text(
                """
                INSERT INTO public.safety_flags (
                    consultation_id, level, message, requires_review, source, created_at
                ) VALUES (
                    :cid, :level, :message, :requires_review, :source, :created_at
                )
                """
            ),
            [
                {
                    "cid": cid,
                    "level": sf.level,
                    "message": sf.message,
                    "requires_review": sf.requires_review,
                    "source": getattr(sf, "source", None),
                    "created_at": created_dt,
                }
                for sf in result.safety_flags
            ],
        )

    if result.speaker_segments:
        conn.execute(
            text(
                """
                INSERT INTO public.speaker_segments (
                    consultation_id, seq, speaker, start_s, end_s, text
                ) VALUES (
                    :cid, :seq, :speaker, :start_s, :end_s, :text
                )
                """
            ),
            [
                {
                    "cid": cid,
                    "seq": idx,
                    "speaker": seg.speaker,
                    "start_s": seg.start_time,
                    "end_s": seg.end_time,
                    "text": seg.text,
                }
                for idx, seg in enumerate(result.speaker_segments)
            ],
        )


async def save_consultation(
    session_id: str,
    patient_id: str,
    result: ConsultationResult,
    org_id: str = DEFAULT_ORG_ID,
    idempotency_key: str | None = None,
) -> dict | None:
    """
    Persist a consultation atomically across consultations and its normalized child tables.
    Auto-registers the patient within org_id if not already present.
    """
    org_uuid = _coerce_org_uuid(org_id)
    created_dt = _parse_created_at(result.created_at)
    fhir_json = json.dumps(result.fhir_bundle) if result.fhir_bundle is not None else None
    failure_val = result.failure_reason.value if result.failure_reason is not None else None
    subj = result.soap.subjective if result.soap else ""
    obj = result.soap.objective if result.soap else ""
    assess = result.soap.assessment if result.soap else ""
    plan = result.soap.plan if result.soap else ""

    def _op() -> dict:
        engine = _get_engine()
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO public.patients (
                        patient_id, org_id, name, age, gender, contact, notes, created_at
                    ) VALUES (
                        :patient_id, CAST(:org_id AS uuid), :name, :age, :gender, :contact, :notes, :created_at
                    )
                    ON CONFLICT (org_id, patient_id) DO NOTHING
                    """
                ),
                {
                    "patient_id": patient_id,
                    "org_id": org_uuid,
                    "name": f"Patient {patient_id}",
                    "age": 35,
                    "gender": "Unknown",
                    "contact": "N/A",
                    "notes": "Auto-registered during clinical consultation.",
                    "created_at": created_dt,
                },
            )

            inserted = (
                conn.execute(
                    text(
                        """
                    INSERT INTO public.consultations (
                        session_id, patient_id, org_id, status, failure_reason, idempotency_key,
                        subjective, objective, assessment, plan,
                        raw_transcript, redacted_transcript,
                        confidence_score, fhir_bundle, created_at
                    ) VALUES (
                        :session_id, :patient_id, CAST(:org_id AS uuid), :status, :failure_reason, :idempotency_key,
                        :subjective, :objective, :assessment, :plan,
                        :raw_transcript, :redacted_transcript,
                        :confidence_score, CAST(:fhir_bundle AS jsonb), :created_at
                    )
                    RETURNING id, session_id, org_id, status, created_at
                    """
                    ),
                    {
                        "session_id": session_id,
                        "patient_id": patient_id,
                        "org_id": org_uuid,
                        "status": result.status,
                        "failure_reason": failure_val,
                        "idempotency_key": idempotency_key,
                        "subjective": subj,
                        "objective": obj,
                        "assessment": assess,
                        "plan": plan,
                        "raw_transcript": result.raw_transcript,
                        "redacted_transcript": result.redacted_transcript,
                        "confidence_score": result.confidence_score,
                        "fhir_bundle": fhir_json,
                        "created_at": created_dt,
                    },
                )
                .mappings()
                .one()
            )
            _insert_normalized_consultation_children(conn, inserted["id"], result, created_dt)

        logger.info(
            "Saved consultation %s for patient %s (org=%s, status=%s)",
            session_id,
            patient_id,
            org_uuid,
            result.status,
        )
        return {
            "id": inserted["id"],
            "session_id": inserted["session_id"],
            "org_id": str(inserted["org_id"]),
            "status": inserted["status"],
            "created_at": _iso(inserted["created_at"]),
        }

    return await _run_db(_op)


async def enqueue_consultation_job(
    session_id: str,
    patient_id: str,
    org_id: str,
    job_payload: dict,
    idempotency_key: str | None = None,
    patient_data: PatientCreate | None = None,
) -> dict:
    """
    Create a queued consultation row and job atomically, returning the existing
    record/job when `idempotency_key` matches a prior submission in `org_id`.
    """
    org_uuid = _coerce_org_uuid(org_id)
    now_dt = datetime.now(UTC)
    cleaned_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None

    def _find_existing_by_key(conn: Any) -> dict | None:
        if not cleaned_key:
            return None
        row = (
            conn.execute(
                text(
                    """
                    SELECT c.session_id, c.status, j.id AS job_id
                    FROM public.consultations c
                    LEFT JOIN public.jobs j
                        ON j.kind = 'finalize_consultation'
                       AND j.payload->>'session_id' = c.session_id
                    WHERE c.org_id = CAST(:org_id AS uuid)
                      AND c.idempotency_key = :ikey
                    ORDER BY j.id DESC NULLS LAST
                    LIMIT 1
                    """
                ),
                {"org_id": org_uuid, "ikey": cleaned_key},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        return {
            "job_id": int(row["job_id"] or 0),
            "session_id": row["session_id"],
            "status": row["status"],
            "deduplicated": True,
        }

    def _op() -> dict:
        engine = _get_engine()
        with engine.begin() as conn:
            existing = _find_existing_by_key(conn)
            if existing is not None:
                return existing

            if patient_data is not None:
                conn.execute(
                    text(
                        """
                        INSERT INTO public.patients (
                            patient_id, org_id, name, age, gender, contact, notes, created_at
                        ) VALUES (
                            :patient_id, CAST(:org_id AS uuid), :name, :age, :gender, :contact, :notes, :created_at
                        )
                        ON CONFLICT (org_id, patient_id) DO UPDATE SET
                            name = EXCLUDED.name,
                            age = COALESCE(EXCLUDED.age, public.patients.age),
                            gender = EXCLUDED.gender,
                            contact = EXCLUDED.contact,
                            notes = EXCLUDED.notes
                        """
                    ),
                    {
                        "patient_id": patient_data.patient_id,
                        "org_id": org_uuid,
                        "name": patient_data.name,
                        "age": patient_data.age,
                        "gender": patient_data.gender,
                        "contact": patient_data.contact,
                        "notes": patient_data.notes,
                        "created_at": now_dt,
                    },
                )
            else:
                conn.execute(
                    text(
                        """
                        INSERT INTO public.patients (
                            patient_id, org_id, name, age, gender, contact, notes, created_at
                        ) VALUES (
                            :patient_id, CAST(:org_id AS uuid), :name, 35, 'Unknown', 'N/A',
                            'Auto-registered during clinical consultation.', :created_at
                        )
                        ON CONFLICT (org_id, patient_id) DO NOTHING
                        """
                    ),
                    {
                        "patient_id": patient_id,
                        "org_id": org_uuid,
                        "name": f"Patient {patient_id}",
                        "created_at": now_dt,
                    },
                )

            try:
                with conn.begin_nested():
                    conn.execute(
                        text(
                            """
                            INSERT INTO public.consultations (
                                session_id, patient_id, org_id, status, idempotency_key,
                                raw_transcript, created_at
                            ) VALUES (
                                :session_id, :patient_id, CAST(:org_id AS uuid), 'queued', :ikey,
                                :raw_transcript, :created_at
                            )
                            """
                        ),
                        {
                            "session_id": session_id,
                            "patient_id": patient_id,
                            "org_id": org_uuid,
                            "ikey": cleaned_key,
                            "raw_transcript": job_payload.get("transcript", ""),
                            "created_at": now_dt,
                        },
                    )
            except IntegrityError:
                deduped = _find_existing_by_key(conn)
                if deduped is not None:
                    return deduped
                raise

            payload_json = json.dumps({**job_payload, "session_id": session_id, "org_id": org_uuid})
            job_row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO public.jobs (
                            kind, payload, status, attempts, run_after, created_at, updated_at
                        ) VALUES (
                            'finalize_consultation', CAST(:payload AS jsonb), 'queued', 0, :now_dt, :now_dt, :now_dt
                        )
                        RETURNING id, status
                        """
                    ),
                    {"payload": payload_json, "now_dt": now_dt},
                )
                .mappings()
                .one()
            )
            return {
                "job_id": int(job_row["id"]),
                "session_id": session_id,
                "status": job_row["status"],
                "deduplicated": False,
            }

    return await _run_db(_op)


async def claim_next_job(lease_seconds: int = 120) -> dict | None:
    """
    Claim the next eligible queued job (or stale lease-expired running job)
    using `SELECT ... FOR UPDATE SKIP LOCKED`.
    """

    def _op() -> dict | None:
        engine = _get_engine()
        with engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT id, kind, payload, attempts
                        FROM public.jobs
                        WHERE (status = 'queued' AND run_after <= NOW())
                           OR (status = 'running' AND locked_at < NOW() - make_interval(secs => :lease))
                        ORDER BY run_after ASC, id ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT 1
                        """
                    ),
                    {"lease": lease_seconds},
                )
                .mappings()
                .first()
            )
            if row is None:
                return None

            updated = (
                conn.execute(
                    text(
                        """
                        UPDATE public.jobs
                        SET status = 'running',
                            locked_at = NOW(),
                            attempts = attempts + 1,
                            updated_at = NOW()
                        WHERE id = :job_id
                        RETURNING id, kind, payload, status, attempts
                        """
                    ),
                    {"job_id": row["id"]},
                )
                .mappings()
                .one()
            )
            payload = _decode_json_value(updated["payload"], {})
            sid = payload.get("session_id")
            org_val = payload.get("org_id")
            if sid and org_val:
                conn.execute(
                    text(
                        """
                        UPDATE public.consultations
                        SET status = 'running'
                        WHERE session_id = :sid
                          AND org_id = CAST(:org_id AS uuid)
                          AND status = 'queued'
                        """
                    ),
                    {"sid": sid, "org_id": str(org_val)},
                )
            return {
                "id": int(updated["id"]),
                "kind": updated["kind"],
                "payload": payload,
                "status": updated["status"],
                "attempts": int(updated["attempts"]),
            }

    return await _run_db(_op)


async def complete_consultation_job(
    job_id: int,
    session_id: str,
    org_id: str,
    result: ConsultationResult,
    username: str = "system",
) -> None:
    """Persist worker pipeline outcome onto consultations, child tables, jobs, and audit_log."""
    org_uuid = _coerce_org_uuid(org_id)
    created_dt = _parse_created_at(result.created_at)
    fhir_json = json.dumps(result.fhir_bundle) if result.fhir_bundle is not None else None
    failure_val = result.failure_reason.value if result.failure_reason is not None else None
    subj = result.soap.subjective if result.soap else ""
    obj = result.soap.objective if result.soap else ""
    assess = result.soap.assessment if result.soap else ""
    plan = result.soap.plan if result.soap else ""

    def _op() -> None:
        engine = _get_engine()
        with engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                        UPDATE public.consultations
                        SET status = :status,
                            failure_reason = :failure_reason,
                            subjective = :subjective,
                            objective = :objective,
                            assessment = :assessment,
                            plan = :plan,
                            raw_transcript = :raw_transcript,
                            redacted_transcript = :redacted_transcript,
                            confidence_score = :confidence_score,
                            fhir_bundle = CAST(:fhir_bundle AS jsonb)
                        WHERE session_id = :session_id
                          AND org_id = CAST(:org_id AS uuid)
                        RETURNING id
                        """
                    ),
                    {
                        "status": result.status,
                        "failure_reason": failure_val,
                        "subjective": subj,
                        "objective": obj,
                        "assessment": assess,
                        "plan": plan,
                        "raw_transcript": result.raw_transcript,
                        "redacted_transcript": result.redacted_transcript,
                        "confidence_score": result.confidence_score,
                        "fhir_bundle": fhir_json,
                        "session_id": session_id,
                        "org_id": org_uuid,
                    },
                )
                .mappings()
                .first()
            )
            if row is not None:
                cid = int(row["id"])
                for child_tbl in (
                    "consultation_notes",
                    "billing_codes",
                    "clinical_intents",
                    "safety_flags",
                    "speaker_segments",
                ):
                    conn.execute(
                        text(f"DELETE FROM public.{child_tbl} WHERE consultation_id = :cid"),
                        {"cid": cid},
                    )
                _insert_normalized_consultation_children(conn, cid, result, created_dt)

            conn.execute(
                text(
                    """
                    UPDATE public.jobs
                    SET status = :status,
                        locked_at = NULL,
                        last_error = :last_error,
                        updated_at = NOW()
                    WHERE id = :job_id
                    """
                ),
                {
                    "status": result.status,
                    "last_error": failure_val if result.status == "failed" else None,
                    "job_id": job_id,
                },
            )

            conn.execute(
                text(
                    """
                    INSERT INTO public.audit_log (
                        username, action, resource_type, resource_id, details, created_at
                    ) VALUES (
                        :username, :action, 'consultation', :resource_id, CAST(:details AS jsonb), NOW()
                    )
                    """
                ),
                {
                    "username": username,
                    "action": (
                        "consultation_finalize"
                        if result.status == "succeeded"
                        else "consultation_finalize_failed"
                    ),
                    "resource_id": session_id,
                    "details": json.dumps(
                        {
                            "org_id": org_uuid,
                            "status": result.status,
                            "failure_reason": failure_val,
                        }
                    ),
                },
            )

    await _run_db(_op)


async def requeue_or_fail_job(
    job_id: int,
    session_id: str | None,
    org_id: str | None,
    attempts: int,
    max_attempts: int,
    error_code: str,
    backoff_seconds: int = 5,
) -> str:
    """Re-queue a job while attempts remain; otherwise mark job and consultation failed."""

    def _op() -> str:
        engine = _get_engine()
        with engine.begin() as conn:
            if attempts < max_attempts:
                conn.execute(
                    text(
                        """
                        UPDATE public.jobs
                        SET status = 'queued',
                            locked_at = NULL,
                            run_after = NOW() + make_interval(secs => :backoff),
                            last_error = :err,
                            updated_at = NOW()
                        WHERE id = :job_id
                        """
                    ),
                    {"backoff": backoff_seconds, "err": error_code, "job_id": job_id},
                )
                return "queued"

            conn.execute(
                text(
                    """
                    UPDATE public.jobs
                    SET status = 'failed',
                        locked_at = NULL,
                        last_error = :err,
                        updated_at = NOW()
                    WHERE id = :job_id
                    """
                ),
                {"err": error_code, "job_id": job_id},
            )
            if session_id and org_id:
                conn.execute(
                    text(
                        """
                        UPDATE public.consultations
                        SET status = 'failed',
                            failure_reason = COALESCE(failure_reason, 'llm_unavailable')
                        WHERE session_id = :sid
                          AND org_id = CAST(:org_id AS uuid)
                        """
                    ),
                    {"sid": session_id, "org_id": _coerce_org_uuid(org_id)},
                )
            return "failed"

    return await _run_db(_op)


async def get_consultation(session_id: str, org_id: str = DEFAULT_ORG_ID) -> dict | None:
    """Fetch a single consultation by session_id scoped to org_id via relational join."""
    org_uuid = _coerce_org_uuid(org_id)

    def _op() -> dict | None:
        engine = _get_engine()
        sql = f"""
            {_CONSULTATION_JOIN_SELECT}
            WHERE c.session_id = :session_id AND c.org_id = CAST(:org_id AS uuid)
            LIMIT 1
        """
        with engine.connect() as conn:
            row = (
                conn.execute(text(sql), {"session_id": session_id, "org_id": org_uuid})
                .mappings()
                .first()
            )
            return _row_to_consultation(row) if row else None

    return await _run_db(_op)


async def get_recent_consultations(
    limit: int = 20,
    cursor: str | None = None,
    org_id: str = DEFAULT_ORG_ID,
) -> list[dict]:
    """Fetch consultations within org_id ordered newest-first with optional created_at cursor."""
    org_uuid = _coerce_org_uuid(org_id)
    cursor_dt: datetime | None = None
    if cursor is not None and cursor.strip():
        try:
            cursor_dt = datetime.fromisoformat(cursor.strip().replace("Z", "+00:00"))
            if cursor_dt.tzinfo is None:
                cursor_dt = cursor_dt.replace(tzinfo=UTC)
        except ValueError as exc:
            raise ValueError("Invalid cursor timestamp") from exc

    def _op() -> list[dict]:
        engine = _get_engine()
        where_clause = "WHERE c.org_id = CAST(:org_id AS uuid)"
        params: dict[str, Any] = {"org_id": org_uuid, "limit": limit}
        if cursor_dt is not None:
            where_clause += " AND c.created_at < :cursor_dt"
            params["cursor_dt"] = cursor_dt

        sql = f"""
            {_CONSULTATION_JOIN_SELECT}
            {where_clause}
            ORDER BY c.created_at DESC, c.id DESC
            LIMIT :limit
        """
        with engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
            return [_row_to_consultation(r) for r in rows]

    return await _run_db(_op)


async def get_patient_history(patient_id: str, org_id: str = DEFAULT_ORG_ID) -> list[dict]:
    """Fetch all consultations for a patient within org_id, ordered newest-first."""
    org_uuid = _coerce_org_uuid(org_id)

    def _op() -> list[dict]:
        engine = _get_engine()
        sql = f"""
            {_CONSULTATION_JOIN_SELECT}
            WHERE c.patient_id = :patient_id AND c.org_id = CAST(:org_id AS uuid)
            ORDER BY c.created_at DESC, c.id DESC
        """
        with engine.connect() as conn:
            rows = (
                conn.execute(text(sql), {"patient_id": patient_id, "org_id": org_uuid})
                .mappings()
                .all()
            )
            return [_row_to_consultation(r) for r in rows]

    return await _run_db(_op)


# ── Patients ─────────────────────────────────────────────────


def _row_to_patient(row: Any) -> dict:
    return {
        "id": row["id"],
        "patient_id": row["patient_id"],
        "org_id": str(row["org_id"]),
        "name": row["name"] or "",
        "age": row["age"],
        "gender": row["gender"] or "Unknown",
        "contact": row["contact"] or "",
        "notes": row["notes"] or "",
        "created_at": _iso(row["created_at"]),
    }


async def create_patient(patient: PatientCreate, org_id: str = DEFAULT_ORG_ID) -> dict | None:
    """Create or update a patient record scoped to org_id."""
    org_uuid = _coerce_org_uuid(org_id)
    now_dt = datetime.now(UTC)

    def _op() -> dict | None:
        engine = _get_engine()
        with engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    INSERT INTO public.patients (
                        patient_id, org_id, name, age, gender, contact, notes, created_at
                    ) VALUES (
                        :patient_id, CAST(:org_id AS uuid), :name, :age, :gender, :contact, :notes, :created_at
                    )
                    ON CONFLICT (org_id, patient_id) DO UPDATE SET
                        name = EXCLUDED.name,
                        age = EXCLUDED.age,
                        gender = EXCLUDED.gender,
                        contact = EXCLUDED.contact,
                        notes = EXCLUDED.notes
                    RETURNING *
                    """
                    ),
                    {
                        "patient_id": patient.patient_id,
                        "org_id": org_uuid,
                        "name": patient.name,
                        "age": patient.age,
                        "gender": patient.gender,
                        "contact": patient.contact,
                        "notes": patient.notes,
                        "created_at": now_dt,
                    },
                )
                .mappings()
                .first()
            )
            return _row_to_patient(row) if row else None

    return await _run_db(_op)


async def get_patient(patient_id: str, org_id: str = DEFAULT_ORG_ID) -> dict | None:
    """Fetch a single patient by patient_id scoped to org_id."""
    org_uuid = _coerce_org_uuid(org_id)

    def _op() -> dict | None:
        engine = _get_engine()
        with engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    SELECT * FROM public.patients
                    WHERE patient_id = :patient_id AND org_id = CAST(:org_id AS uuid)
                    LIMIT 1
                    """
                    ),
                    {"patient_id": patient_id, "org_id": org_uuid},
                )
                .mappings()
                .first()
            )
            return _row_to_patient(row) if row else None

    return await _run_db(_op)


async def list_patients(
    search: str = "",
    limit: int = 50,
    org_id: str = DEFAULT_ORG_ID,
) -> list[dict]:
    """List patients within org_id with optional case-insensitive search filtering."""
    org_uuid = _coerce_org_uuid(org_id)

    def _op() -> list[dict]:
        engine = _get_engine()
        params: dict[str, Any] = {"org_id": org_uuid, "limit": limit}
        if search:
            params["pattern"] = f"%{search}%"
            sql = """
                SELECT * FROM public.patients
                WHERE org_id = CAST(:org_id AS uuid)
                  AND (name ILIKE :pattern OR patient_id ILIKE :pattern)
                ORDER BY created_at DESC, id DESC
                LIMIT :limit
            """
        else:
            sql = """
                SELECT * FROM public.patients
                WHERE org_id = CAST(:org_id AS uuid)
                ORDER BY created_at DESC, id DESC
                LIMIT :limit
            """
        with engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
            return [_row_to_patient(r) for r in rows]

    return await _run_db(_op)


async def get_patient_count(org_id: str = DEFAULT_ORG_ID) -> int:
    """Get total number of unique patients in org_id."""
    org_uuid = _coerce_org_uuid(org_id)

    def _op() -> int:
        engine = _get_engine()
        with engine.connect() as conn:
            cnt = conn.execute(
                text("SELECT COUNT(*) FROM public.patients WHERE org_id = CAST(:org_id AS uuid)"),
                {"org_id": org_uuid},
            ).scalar()
            return int(cnt or 0)

    return await _run_db(_op)


# ── Audio Recordings ─────────────────────────────────────────


async def save_audio_metadata(
    session_id: str,
    patient_id: str,
    file_url: str,
    duration_seconds: float,
    org_id: str = DEFAULT_ORG_ID,
) -> dict | None:
    """Save audio recording metadata scoped to org_id."""
    org_uuid = _coerce_org_uuid(org_id)
    now_dt = datetime.now(UTC)

    def _op() -> dict | None:
        engine = _get_engine()
        with engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    INSERT INTO public.audio_recordings (
                        session_id, patient_id, org_id, file_url, duration_seconds, created_at
                    ) VALUES (
                        :session_id, :patient_id, CAST(:org_id AS uuid), :file_url, :duration_seconds, :created_at
                    )
                    RETURNING *
                    """
                    ),
                    {
                        "session_id": session_id,
                        "patient_id": patient_id,
                        "org_id": org_uuid,
                        "file_url": file_url,
                        "duration_seconds": duration_seconds,
                        "created_at": now_dt,
                    },
                )
                .mappings()
                .first()
            )
            if not row:
                return None
            return {
                **dict(row),
                "org_id": str(row["org_id"]),
                "created_at": _iso(row["created_at"]),
            }

    return await _run_db(_op)


# ── Audit Log ────────────────────────────────────────────────


async def log_audit(
    username: str,
    action: str,
    resource_type: str = "",
    resource_id: str = "",
    ip_address: str = "",
    details: dict | None = None,
) -> None:
    """Record an audit log entry for security and clinical access tracking."""
    now_dt = datetime.now(UTC)
    details_json = json.dumps(details or {})

    def _op() -> None:
        engine = _get_engine()
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO public.audit_log (
                        username, action, resource_type, resource_id, ip_address, details, created_at
                    ) VALUES (
                        :username, :action, :resource_type, :resource_id, :ip_address, CAST(:details AS jsonb), :created_at
                    )
                    """
                ),
                {
                    "username": username,
                    "action": action,
                    "resource_type": resource_type,
                    "resource_id": resource_id,
                    "ip_address": ip_address,
                    "details": details_json,
                    "created_at": now_dt,
                },
            )

    await _run_db(_op)


# ── Users & Refresh Tokens ───────────────────────────────────


def _normalize_user(row: Any) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "password_hash": row["password_hash"],
        "full_name": row["full_name"] or "",
        "role": row["role"] or "doctor",
        "expertise": row["expertise"] or "",
        "credentials": row["credentials"] or "",
        "org_id": str(row["org_id"] or DEFAULT_ORG_ID),
        "must_change_password": bool(row["must_change_password"]),
        "is_active": bool(row["is_active"]),
        "created_at": _iso(row["created_at"]),
        "last_login": _iso(row["last_login"]),
    }


async def get_user_by_username(username: str) -> dict | None:
    """Fetch an active user by username."""

    def _op() -> dict | None:
        engine = _get_engine()
        with engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    SELECT * FROM public.users
                    WHERE username = :username AND is_active = TRUE
                    LIMIT 1
                    """
                    ),
                    {"username": username},
                )
                .mappings()
                .first()
            )
            return _normalize_user(row) if row else None

    return await _run_db(_op)


async def get_user_by_id(user_id: int | str) -> dict | None:
    """Fetch an active user by numeric primary key id."""

    def _op() -> dict | None:
        engine = _get_engine()
        with engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    SELECT * FROM public.users
                    WHERE id = :user_id AND is_active = TRUE
                    LIMIT 1
                    """
                    ),
                    {"user_id": int(user_id)},
                )
                .mappings()
                .first()
            )
            return _normalize_user(row) if row else None

    return await _run_db(_op)


async def create_user(
    username: str,
    password_hash: str,
    full_name: str = "",
    role: str = "doctor",
    expertise: str = "",
    credentials: str = "",
    org_id: str = DEFAULT_ORG_ID,
    must_change_password: bool = False,
) -> dict | None:
    """Create a new user record; returns None if username already exists."""
    org_uuid = _coerce_org_uuid(org_id)
    now_dt = datetime.now(UTC)

    def _op() -> dict | None:
        engine = _get_engine()
        try:
            with engine.begin() as conn:
                row = (
                    conn.execute(
                        text(
                            """
                        INSERT INTO public.users (
                            username, password_hash, full_name, role, expertise, credentials,
                            org_id, must_change_password, is_active, created_at
                        ) VALUES (
                            :username, :password_hash, :full_name, :role, :expertise, :credentials,
                            CAST(:org_id AS uuid), :must_change_password, TRUE, :created_at
                        )
                        RETURNING *
                        """
                        ),
                        {
                            "username": username,
                            "password_hash": password_hash,
                            "full_name": full_name,
                            "role": role,
                            "expertise": expertise,
                            "credentials": credentials,
                            "org_id": org_uuid,
                            "must_change_password": must_change_password,
                            "created_at": now_dt,
                        },
                    )
                    .mappings()
                    .first()
                )
                return _normalize_user(row) if row else None
        except IntegrityError:
            return None

    return await _run_db(_op)


async def update_user_last_login(username: str) -> None:
    """Update the last_login timestamp for a user."""
    now_dt = datetime.now(UTC)

    def _op() -> None:
        engine = _get_engine()
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE public.users SET last_login = :now_dt WHERE username = :username"),
                {"now_dt": now_dt, "username": username},
            )

    await _run_db(_op)


async def update_user_password(
    username: str,
    password_hash: str,
    must_change_password: bool = False,
) -> bool:
    """Update a user's password hash and must_change_password flag."""

    def _op() -> bool:
        engine = _get_engine()
        with engine.begin() as conn:
            res = conn.execute(
                text(
                    """
                    UPDATE public.users
                    SET password_hash = :password_hash,
                        must_change_password = :must_change_password
                    WHERE username = :username
                    """
                ),
                {
                    "password_hash": password_hash,
                    "must_change_password": must_change_password,
                    "username": username,
                },
            )
            return res.rowcount > 0

    return await _run_db(_op)


async def create_refresh_token(
    user_id: int | str,
    token_hash: str,
    expires_at: str,
    user_agent: str = "",
) -> dict | None:
    """Persist a hashed refresh token for rotation and revocation."""
    now_dt = datetime.now(UTC)
    expires_dt = _parse_created_at(expires_at)

    def _op() -> dict | None:
        engine = _get_engine()
        try:
            with engine.begin() as conn:
                row = (
                    conn.execute(
                        text(
                            """
                        INSERT INTO public.refresh_tokens (
                            user_id, token_hash, expires_at, user_agent, created_at
                        ) VALUES (
                            :user_id, :token_hash, :expires_dt, :user_agent, :created_at
                        )
                        RETURNING *
                        """
                        ),
                        {
                            "user_id": int(user_id),
                            "token_hash": token_hash,
                            "expires_dt": expires_dt,
                            "user_agent": user_agent[:512],
                            "created_at": now_dt,
                        },
                    )
                    .mappings()
                    .first()
                )
                if not row:
                    return None
                return {
                    "id": row["id"],
                    "user_id": row["user_id"],
                    "token_hash": row["token_hash"],
                    "expires_at": _iso(row["expires_at"]),
                    "revoked_at": _iso(row["revoked_at"]) if row["revoked_at"] else None,
                    "user_agent": row["user_agent"] or "",
                    "created_at": _iso(row["created_at"]),
                }
        except IntegrityError:
            return None

    return await _run_db(_op)


async def get_refresh_token(token_hash: str) -> dict | None:
    """Look up a refresh token record by its SHA-256 hash."""

    def _op() -> dict | None:
        engine = _get_engine()
        with engine.connect() as conn:
            row = (
                conn.execute(
                    text("SELECT * FROM public.refresh_tokens WHERE token_hash = :th LIMIT 1"),
                    {"th": token_hash},
                )
                .mappings()
                .first()
            )
            if not row:
                return None
            return {
                "id": row["id"],
                "user_id": row["user_id"],
                "token_hash": row["token_hash"],
                "expires_at": _iso(row["expires_at"]),
                "revoked_at": _iso(row["revoked_at"]) if row["revoked_at"] else None,
                "user_agent": row["user_agent"] or "",
                "created_at": _iso(row["created_at"]),
            }

    return await _run_db(_op)


async def revoke_refresh_token(token_hash: str) -> bool:
    """Mark an unrevoked refresh token as revoked."""
    now_dt = datetime.now(UTC)

    def _op() -> bool:
        engine = _get_engine()
        with engine.begin() as conn:
            res = conn.execute(
                text(
                    """
                    UPDATE public.refresh_tokens
                    SET revoked_at = :now_dt
                    WHERE token_hash = :th AND revoked_at IS NULL
                    """
                ),
                {"now_dt": now_dt, "th": token_hash},
            )
            return res.rowcount > 0

    return await _run_db(_op)


async def revoke_all_user_refresh_tokens(user_id: int | str) -> None:
    """Revoke all active refresh tokens belonging to a user."""
    now_dt = datetime.now(UTC)

    def _op() -> None:
        engine = _get_engine()
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE public.refresh_tokens
                    SET revoked_at = :now_dt
                    WHERE user_id = :uid AND revoked_at IS NULL
                    """
                ),
                {"now_dt": now_dt, "uid": int(user_id)},
            )

    await _run_db(_op)


# ── FHIR Transmissions ──────────────────────────────────────


async def save_fhir_transmission(
    session_id: str,
    patient_id: str,
    bundle: dict,
    org_id: str = DEFAULT_ORG_ID,
) -> dict | None:
    """Save a FHIR transmission record scoped to org_id."""
    org_uuid = _coerce_org_uuid(org_id)
    now_dt = datetime.now(UTC)
    bundle_json = json.dumps(bundle)

    def _op() -> dict | None:
        engine = _get_engine()
        with engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    INSERT INTO public.fhir_transmissions (
                        session_id, patient_id, org_id, bundle, status, transmitted_at, created_at
                    ) VALUES (
                        :session_id, :patient_id, CAST(:org_id AS uuid), CAST(:bundle AS jsonb),
                        'transmitted', :transmitted_at, :created_at
                    )
                    RETURNING *
                    """
                    ),
                    {
                        "session_id": session_id,
                        "patient_id": patient_id,
                        "org_id": org_uuid,
                        "bundle": bundle_json,
                        "transmitted_at": now_dt,
                        "created_at": now_dt,
                    },
                )
                .mappings()
                .first()
            )
            if not row:
                return None
            return {
                **dict(row),
                "org_id": str(row["org_id"]),
                "transmitted_at": _iso(row["transmitted_at"]),
                "created_at": _iso(row["created_at"]),
            }

    return await _run_db(_op)


# ── Dashboard Stats ──────────────────────────────────────────


async def get_dashboard_stats(org_id: str = DEFAULT_ORG_ID) -> dict:
    """Aggregate statistics for the dashboard scoped to org_id."""
    org_uuid = _coerce_org_uuid(org_id)
    today_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    def _op() -> dict:
        engine = _get_engine()
        with engine.connect() as conn:
            patient_count = int(
                conn.execute(
                    text(
                        "SELECT COUNT(*) FROM public.patients WHERE org_id = CAST(:org_id AS uuid)"
                    ),
                    {"org_id": org_uuid},
                ).scalar()
                or 0
            )
            today_sessions = int(
                conn.execute(
                    text(
                        """
                        SELECT COUNT(*) FROM public.consultations
                        WHERE org_id = CAST(:org_id AS uuid) AND created_at >= :today_start
                        """
                    ),
                    {"org_id": org_uuid, "today_start": today_start},
                ).scalar()
                or 0
            )
            scores = (
                conn.execute(
                    text(
                        """
                        SELECT confidence_score FROM public.consultations
                        WHERE org_id = CAST(:org_id AS uuid)
                        ORDER BY created_at DESC, id DESC
                        LIMIT 50
                        """
                    ),
                    {"org_id": org_uuid},
                )
                .scalars()
                .all()
            )
            valid_scores = [float(s) for s in scores if s]
            avg_confidence = (
                round(sum(valid_scores) / len(valid_scores), 1) if valid_scores else 0.0
            )
            return {
                "patient_count": patient_count,
                "today_sessions": today_sessions,
                "avg_confidence": avg_confidence,
            }

    return await _run_db(_op)


# ── Admin Table Explorer Helpers (Non-Production Only) ──────


async def get_table_row_counts(tables: tuple[str, ...]) -> dict[str, int]:
    """Return row counts for whitelisted tables in PostgreSQL."""

    def _op() -> dict[str, int]:
        engine = _get_engine()
        counts: dict[str, int] = {}
        with engine.connect() as conn:
            for tbl in tables:
                val = conn.execute(text(f"SELECT COUNT(*) FROM public.{tbl}")).scalar()
                counts[tbl] = int(val or 0)
        return counts

    return await _run_db(_op)


async def get_table_rows(table_name: str, limit: int = 100) -> list[dict]:
    """Return up to `limit` newest rows for a validated table name."""

    def _op() -> list[dict]:
        engine = _get_engine()
        with engine.connect() as conn:
            rows = (
                conn.execute(
                    text(f"SELECT * FROM public.{table_name} ORDER BY id DESC LIMIT :limit"),
                    {"limit": limit},
                )
                .mappings()
                .all()
            )
            out: list[dict] = []
            for row in rows:
                cleaned = {}
                for k, v in dict(row).items():
                    if isinstance(v, datetime):
                        cleaned[k] = _iso(v)
                    elif isinstance(v, UUID):
                        cleaned[k] = str(v)
                    else:
                        cleaned[k] = v
                out.append(cleaned)
            return out

    return await _run_db(_op)


async def delete_table_row_by_id(table_name: str, row_id: int) -> bool:
    """Delete a row by integer ID in a validated table."""

    def _op() -> bool:
        engine = _get_engine()
        with engine.begin() as conn:
            res = conn.execute(
                text(f"DELETE FROM public.{table_name} WHERE id = :row_id"),
                {"row_id": row_id},
            )
            return res.rowcount > 0

    return await _run_db(_op)
