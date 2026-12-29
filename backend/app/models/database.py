"""
Project Cura - Supabase Database Client with Local SQLite Fallback.

Every PHI query is scoped by org_id. SQLite fallback will be removed
in Phase 3 once Alembic + Postgres migrations are active.
"""

import json
import logging
import socket
import sqlite3
import time
import urllib.parse
from datetime import UTC, datetime

from supabase import Client, create_client

from app.config import DEFAULT_ORG_ID, get_settings
from app.models.schemas import ConsultationResult, PatientCreate

logger = logging.getLogger(__name__)

_supabase_client: Client | None = None
_local_db_initialized = False
_supabase_available: bool | None = None
_supabase_last_check: float = 0.0
_SUPABASE_RECHECK_INTERVAL = 120.0

DB_FILE = "cura_local.db"


def _ensure_column(c: sqlite3.Cursor, table: str, column: str, definition: str) -> None:
    """Safely add a column to an existing local SQLite table if missing."""
    cols = {row[1] for row in c.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _init_local_db():
    """Initialize local SQLite database tables matching Supabase schema."""
    global _local_db_initialized
    if _local_db_initialized:
        return
    try:
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()

        c.execute(
            f"""
        CREATE TABLE IF NOT EXISTS consultations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT UNIQUE,
            patient_id TEXT,
            org_id TEXT NOT NULL DEFAULT '{DEFAULT_ORG_ID}',
            subjective TEXT,
            objective TEXT,
            assessment TEXT,
            plan TEXT,
            raw_transcript TEXT,
            redacted_transcript TEXT,
            confidence_score REAL,
            fhir_payload TEXT,
            created_at TEXT
        )
        """
        )

        c.execute(
            f"""
        CREATE TABLE IF NOT EXISTS patients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            org_id TEXT NOT NULL DEFAULT '{DEFAULT_ORG_ID}',
            name TEXT,
            age INTEGER,
            gender TEXT,
            contact TEXT,
            notes TEXT,
            created_at TEXT,
            UNIQUE(org_id, patient_id)
        )
        """
        )

        c.execute(
            f"""
        CREATE TABLE IF NOT EXISTS audio_recordings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            patient_id TEXT,
            org_id TEXT NOT NULL DEFAULT '{DEFAULT_ORG_ID}',
            file_url TEXT,
            duration_seconds REAL,
            created_at TEXT
        )
        """
        )

        c.execute(
            f"""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            password_hash TEXT,
            full_name TEXT,
            role TEXT,
            expertise TEXT,
            credentials TEXT,
            org_id TEXT NOT NULL DEFAULT '{DEFAULT_ORG_ID}',
            must_change_password INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1,
            created_at TEXT,
            last_login TEXT
        )
        """
        )

        c.execute(
            """
        CREATE TABLE IF NOT EXISTS refresh_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            token_hash TEXT UNIQUE NOT NULL,
            expires_at TEXT NOT NULL,
            revoked_at TEXT,
            user_agent TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
        )

        c.execute(
            """
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            action TEXT,
            resource_type TEXT,
            resource_id TEXT,
            ip_address TEXT,
            details TEXT,
            created_at TEXT
        )
        """
        )

        c.execute(
            f"""
        CREATE TABLE IF NOT EXISTS fhir_transmissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            patient_id TEXT,
            org_id TEXT NOT NULL DEFAULT '{DEFAULT_ORG_ID}',
            bundle TEXT,
            status TEXT,
            transmitted_at TEXT,
            created_at TEXT
        )
        """
        )

        # Upgrade any pre-existing local SQLite file cleanly
        for tbl in ("consultations", "patients", "audio_recordings", "users", "fhir_transmissions"):
            _ensure_column(c, tbl, "org_id", f"TEXT NOT NULL DEFAULT '{DEFAULT_ORG_ID}'")
        _ensure_column(c, "users", "must_change_password", "INTEGER DEFAULT 0")

        conn.commit()
        conn.close()
        _local_db_initialized = True
        logger.info("Local SQLite database fallback initialized at '%s'", DB_FILE)
    except Exception as e:
        logger.error("Failed to initialize local SQLite database: %s", e)


def is_supabase_available() -> bool:
    """
    Dynamically check if Supabase is available. Caches the result for
    _SUPABASE_RECHECK_INTERVAL seconds to avoid hammering the network.
    """
    global _supabase_available, _supabase_last_check

    now = time.monotonic()
    if (
        _supabase_available is not None
        and (now - _supabase_last_check) < _SUPABASE_RECHECK_INTERVAL
    ):
        return _supabase_available

    settings = get_settings()
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        _supabase_available = False
        _supabase_last_check = now
        return False

    try:
        parsed_url = urllib.parse.urlparse(settings.SUPABASE_URL)
        host = parsed_url.hostname
        if not host:
            _supabase_available = False
            _supabase_last_check = now
            return False

        with socket.create_connection((host, 443), timeout=1.5):
            pass

        _supabase_available = True
        _supabase_last_check = now
        logger.info("Supabase connectivity confirmed — using cloud database.")
        return True
    except Exception as e:
        _supabase_available = False
        _supabase_last_check = now
        logger.warning("Supabase unavailable (%s) — using local SQLite fallback.", e)
        return False


def get_supabase() -> Client:
    """Return a singleton Supabase client instance authenticated with the service role key."""
    global _supabase_client
    if _supabase_client is None:
        settings = get_settings()
        if not settings.SUPABASE_SERVICE_ROLE_KEY:
            raise RuntimeError("SUPABASE_SERVICE_ROLE_KEY is required for backend database access")
        _supabase_client = create_client(
            settings.SUPABASE_URL,
            settings.SUPABASE_SERVICE_ROLE_KEY,
        )
    return _supabase_client


def init_db():
    """Pre-initialize database tables and check Supabase connectivity at startup."""
    _init_local_db()
    is_supabase_available()


def get_db_mode() -> str:
    """Return current database mode string for display purposes."""
    return "Supabase (Cloud)" if is_supabase_available() else "SQLite (Local)"


# ── Consultations ────────────────────────────────────────────


async def save_consultation(
    session_id: str,
    patient_id: str,
    result: ConsultationResult,
    org_id: str = DEFAULT_ORG_ID,
) -> dict | None:
    """
    Save a complete consultation result scoped to org_id.
    Auto-registers patient in patients table if they do not exist in the org.
    """
    try:
        p_record = await get_patient(patient_id, org_id=org_id)
        if p_record is None:
            logger.info("Patient %s not found in org %s. Auto-registering...", patient_id, org_id)
            new_p = PatientCreate(
                patient_id=patient_id,
                name=f"Patient {patient_id}",
                age=35,
                gender="Unknown",
                contact="N/A",
                notes="Auto-registered during clinical consultation.",
            )
            await create_patient(new_p, org_id=org_id)
    except Exception as pe:
        logger.error("Failed to auto-register patient %s: %s", patient_id, pe)

    extended_data = {
        "billing_codes": [bc.model_dump() for bc in result.billing_codes],
        "intents": [intent.model_dump() for intent in result.intents],
        "safety_flags": [sf.model_dump() for sf in result.safety_flags],
        "speaker_segments": [seg.model_dump() for seg in result.speaker_segments],
        "fhir_bundle": result.fhir_bundle,
    }
    now_iso = datetime.now(UTC).isoformat()

    if is_supabase_available():
        try:
            client = get_supabase()
            record = {
                "session_id": session_id,
                "patient_id": patient_id,
                "org_id": org_id,
                "subjective": result.soap.subjective,
                "objective": result.soap.objective,
                "assessment": result.soap.assessment,
                "plan": result.soap.plan,
                "raw_transcript": result.raw_transcript,
                "redacted_transcript": result.redacted_transcript,
                "confidence_score": result.confidence_score,
                "fhir_payload": extended_data,
                "created_at": now_iso,
            }
            response = client.table("consultations").insert(record).execute()
            logger.info(
                "Saved consultation %s for patient %s in Supabase (org=%s)",
                session_id,
                patient_id,
                org_id,
            )
            return response.data[0] if response.data else None
        except Exception as e:
            logger.error(
                "Supabase save failed for consultation %s: %s. Falling back to SQLite.",
                session_id,
                e,
            )

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            """
        INSERT INTO consultations (
            session_id, patient_id, org_id, subjective, objective, assessment, plan,
            raw_transcript, redacted_transcript, confidence_score, fhir_payload, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                session_id,
                patient_id,
                org_id,
                result.soap.subjective,
                result.soap.objective,
                result.soap.assessment,
                result.soap.plan,
                result.raw_transcript,
                result.redacted_transcript,
                result.confidence_score,
                json.dumps(extended_data),
                now_iso,
            ),
        )
        conn.commit()
        conn.close()
        logger.info("Saved consultation %s locally (SQLite, org=%s)", session_id, org_id)
        return {"session_id": session_id, "org_id": org_id}
    except Exception as e:
        logger.error("Failed to save consultation locally: %s", e)
        return None


async def get_consultation(session_id: str, org_id: str = DEFAULT_ORG_ID) -> dict | None:
    """Fetch a single consultation by session_id scoped to org_id."""
    if is_supabase_available():
        try:
            client = get_supabase()
            response = (
                client.table("consultations")
                .select("*")
                .eq("session_id", session_id)
                .eq("org_id", org_id)
                .limit(1)
                .execute()
            )
            if response.data:
                return _normalize_row(response.data[0])
            return None
        except Exception as e:
            logger.error(
                "Supabase fetch failed for consultation %s: %s. Trying SQLite.", session_id, e
            )

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute(
            "SELECT * FROM consultations WHERE session_id = ? AND org_id = ?",
            (session_id, org_id),
        )
        row = c.fetchone()
        conn.close()
        if row:
            row_dict = dict(row)
            try:
                row_dict["fhir_payload"] = json.loads(row_dict["fhir_payload"])
            except Exception:
                row_dict["fhir_payload"] = {}
            return _normalize_row(row_dict)
        return None
    except Exception as e:
        logger.error("Failed to fetch consultation locally: %s", e)
        return None


async def get_recent_consultations(limit: int = 10, org_id: str = DEFAULT_ORG_ID) -> list[dict]:
    """Fetch the most recent consultations scoped to org_id."""
    if is_supabase_available():
        try:
            client = get_supabase()
            response = (
                client.table("consultations")
                .select("*")
                .eq("org_id", org_id)
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            if response.data:
                return [_normalize_row(row) for row in response.data]
            return []
        except Exception as e:
            logger.error("Supabase recent consultations failed: %s. Trying SQLite.", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute(
            "SELECT * FROM consultations WHERE org_id = ? ORDER BY created_at DESC LIMIT ?",
            (org_id, limit),
        )
        rows = c.fetchall()
        conn.close()
        results = []
        for r in rows:
            rd = dict(r)
            try:
                rd["fhir_payload"] = json.loads(rd["fhir_payload"])
            except Exception:
                rd["fhir_payload"] = {}
            results.append(_normalize_row(rd))
        return results
    except Exception as e:
        logger.error("Failed to fetch recent consultations locally: %s", e)
        return []


def _normalize_row(row: dict) -> dict:
    """Normalize a raw database row to the format the frontend expects."""
    payload = row.get("fhir_payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}

    if isinstance(payload, list):
        payload = {
            "intents": payload,
            "billing_codes": [],
            "safety_flags": [],
            "fhir_bundle": None,
        }
    elif not isinstance(payload, dict):
        payload = {}

    return {
        "session_id": row.get("session_id") or payload.get("session_id") or str(row.get("id", "")),
        "patient_id": row.get("patient_id", ""),
        "org_id": row.get("org_id", DEFAULT_ORG_ID),
        "soap_subjective": row.get("subjective", ""),
        "soap_objective": row.get("objective", ""),
        "soap_assessment": row.get("assessment", ""),
        "soap_plan": row.get("plan", ""),
        "raw_transcript": row.get("raw_transcript", ""),
        "redacted_transcript": row.get("redacted_transcript", ""),
        "billing_codes": payload.get("billing_codes") or [],
        "intents": payload.get("intents") or [],
        "safety_flags": payload.get("safety_flags") or [],
        "confidence_score": row.get("confidence_score") or payload.get("confidence_score") or 0,
        "fhir_bundle": payload.get("fhir_bundle"),
        "created_at": row.get("created_at", ""),
    }


async def get_patient_history(patient_id: str, org_id: str = DEFAULT_ORG_ID) -> list[dict]:
    """Fetch all consultations for a patient within org_id, ordered by created_at descending."""
    if is_supabase_available():
        try:
            client = get_supabase()
            response = (
                client.table("consultations")
                .select("*")
                .eq("patient_id", patient_id)
                .eq("org_id", org_id)
                .order("created_at", desc=True)
                .execute()
            )
            if response.data:
                return [_normalize_row(row) for row in response.data]
            return []
        except Exception as e:
            logger.error("Supabase history failed for %s: %s. Trying SQLite.", patient_id, e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute(
            "SELECT * FROM consultations WHERE patient_id = ? AND org_id = ? ORDER BY created_at DESC",
            (patient_id, org_id),
        )
        rows = c.fetchall()
        conn.close()
        results = []
        for r in rows:
            rd = dict(r)
            try:
                rd["fhir_payload"] = json.loads(rd["fhir_payload"])
            except Exception:
                rd["fhir_payload"] = {}
            results.append(_normalize_row(rd))
        return results
    except Exception as e:
        logger.error("Failed to fetch history locally: %s", e)
        return []


# ── Patients ─────────────────────────────────────────────────


async def create_patient(patient: PatientCreate, org_id: str = DEFAULT_ORG_ID) -> dict | None:
    """Create or update a patient record scoped to org_id."""
    now_iso = datetime.now(UTC).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            record = {
                "patient_id": patient.patient_id,
                "org_id": org_id,
                "name": patient.name,
                "age": patient.age,
                "gender": patient.gender,
                "contact": patient.contact,
                "notes": patient.notes,
                "created_at": now_iso,
            }
            response = client.table("patients").insert(record).execute()
            logger.info("Created patient %s in Supabase (org=%s)", patient.patient_id, org_id)
            return response.data[0] if response.data else None
        except Exception as e:
            logger.error(
                "Supabase patient create failed for %s: %s. Falling back to SQLite.",
                patient.patient_id,
                e,
            )

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            """
        INSERT INTO patients (patient_id, org_id, name, age, gender, contact, notes, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(org_id, patient_id) DO UPDATE SET
            name = excluded.name,
            age = excluded.age,
            gender = excluded.gender,
            contact = excluded.contact,
            notes = excluded.notes
        """,
            (
                patient.patient_id,
                org_id,
                patient.name,
                patient.age,
                patient.gender,
                patient.contact,
                patient.notes,
                now_iso,
            ),
        )
        conn.commit()
        conn.close()
        logger.info(
            "Created/Updated patient %s locally (SQLite, org=%s)", patient.patient_id, org_id
        )
        return {"patient_id": patient.patient_id, "name": patient.name, "org_id": org_id}
    except Exception as e:
        logger.error("Failed to save patient locally: %s", e)
        return None


async def get_patient(patient_id: str, org_id: str = DEFAULT_ORG_ID) -> dict | None:
    """Fetch a single patient by patient_id scoped to org_id."""
    if is_supabase_available():
        try:
            client = get_supabase()
            response = (
                client.table("patients")
                .select("*")
                .eq("patient_id", patient_id)
                .eq("org_id", org_id)
                .limit(1)
                .execute()
            )
            if response.data:
                return response.data[0]
            return None
        except Exception as e:
            logger.error("Supabase patient fetch failed for %s: %s. Trying SQLite.", patient_id, e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute(
            "SELECT * FROM patients WHERE patient_id = ? AND org_id = ?",
            (patient_id, org_id),
        )
        row = c.fetchone()
        conn.close()
        return dict(row) if row else None
    except Exception as e:
        logger.error("Failed to fetch patient locally: %s", e)
        return None


async def list_patients(
    search: str = "", limit: int = 50, org_id: str = DEFAULT_ORG_ID
) -> list[dict]:
    """List patients within org_id with optional search filtering."""
    if is_supabase_available():
        try:
            client = get_supabase()
            query = client.table("patients").select("*").eq("org_id", org_id)
            if search:
                query = query.or_(f"name.ilike.%{search}%,patient_id.ilike.%{search}%")
            response = query.limit(limit).order("created_at", desc=True).execute()
            if response.data is not None:
                return response.data
            return []
        except Exception as e:
            logger.error("Supabase list patients failed: %s. Trying SQLite.", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        if search:
            c.execute(
                """
            SELECT * FROM patients
            WHERE org_id = ? AND (name LIKE ? OR patient_id LIKE ?)
            ORDER BY created_at DESC LIMIT ?
            """,
                (org_id, f"%{search}%", f"%{search}%", limit),
            )
        else:
            c.execute(
                "SELECT * FROM patients WHERE org_id = ? ORDER BY created_at DESC LIMIT ?",
                (org_id, limit),
            )
        rows = c.fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        logger.error("Failed to list patients locally: %s", e)
        return []


async def get_patient_count(org_id: str = DEFAULT_ORG_ID) -> int:
    """Get total number of unique patients in org_id."""
    if is_supabase_available():
        try:
            client = get_supabase()
            response = (
                client.table("patients").select("id", count="exact").eq("org_id", org_id).execute()
            )
            return response.count or 0
        except Exception:
            pass

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM patients WHERE org_id = ?", (org_id,))
        cnt = c.fetchone()[0]
        conn.close()
        return cnt
    except Exception:
        return 0


# ── Audio Recordings ─────────────────────────────────────────


async def save_audio_metadata(
    session_id: str,
    patient_id: str,
    file_url: str,
    duration_seconds: float,
    org_id: str = DEFAULT_ORG_ID,
) -> dict | None:
    """Save audio recording metadata scoped to org_id."""
    now_iso = datetime.now(UTC).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            record = {
                "session_id": session_id,
                "patient_id": patient_id,
                "org_id": org_id,
                "file_url": file_url,
                "duration_seconds": duration_seconds,
                "created_at": now_iso,
            }
            response = client.table("audio_recordings").insert(record).execute()
            return response.data[0] if response.data else None
        except Exception as e:
            logger.error("Supabase audio metadata save failed: %s. Falling back to SQLite.", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            """
        INSERT INTO audio_recordings (session_id, patient_id, org_id, file_url, duration_seconds, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
            (session_id, patient_id, org_id, file_url, duration_seconds, now_iso),
        )
        conn.commit()
        conn.close()
        logger.info("Saved audio recording locally (SQLite)")
        return {"session_id": session_id, "org_id": org_id}
    except Exception as e:
        logger.error("Failed to save audio recording metadata locally: %s", e)
        return None


# ── Audit Log ────────────────────────────────────────────────


async def log_audit(
    username: str,
    action: str,
    resource_type: str = "",
    resource_id: str = "",
    ip_address: str = "",
    details: dict | None = None,
) -> None:
    """Record an audit log entry for compliance tracking."""
    now_iso = datetime.now(UTC).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            record = {
                "username": username,
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "ip_address": ip_address,
                "details": details or {},
                "created_at": now_iso,
            }
            client.table("audit_log").insert(record).execute()
            return
        except Exception as e:
            logger.error("Supabase audit log failed: %s. Falling back to SQLite.", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            """
        INSERT INTO audit_log (username, action, resource_type, resource_id, ip_address, details, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (
                username,
                action,
                resource_type,
                resource_id,
                ip_address,
                json.dumps(details or {}),
                now_iso,
            ),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error("Failed to save local audit log: %s", e)


# ── Users & Refresh Tokens ───────────────────────────────────


def _normalize_user(row: dict) -> dict:
    return {
        **row,
        "org_id": str(row.get("org_id") or DEFAULT_ORG_ID),
        "must_change_password": bool(row.get("must_change_password", False)),
        "is_active": bool(row.get("is_active", True)),
    }


async def get_user_by_username(username: str) -> dict | None:
    """Fetch an active user by username."""
    if is_supabase_available():
        try:
            client = get_supabase()
            response = (
                client.table("users")
                .select("*")
                .eq("username", username)
                .eq("is_active", True)
                .limit(1)
                .execute()
            )
            if response.data:
                return _normalize_user(response.data[0])
            return None
        except Exception as e:
            logger.error("Supabase user fetch failed for %s: %s. Trying SQLite.", username, e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE username = ? AND is_active = 1", (username,))
        row = c.fetchone()
        conn.close()
        if row:
            return _normalize_user(dict(row))
    except Exception as e:
        logger.error("Failed to get local user: %s", e)

    return None


async def get_user_by_id(user_id: int | str) -> dict | None:
    """Fetch an active user by numeric primary key id."""
    if is_supabase_available():
        try:
            client = get_supabase()
            response = (
                client.table("users")
                .select("*")
                .eq("id", user_id)
                .eq("is_active", True)
                .limit(1)
                .execute()
            )
            if response.data:
                return _normalize_user(response.data[0])
            return None
        except Exception as e:
            logger.error("Supabase user fetch failed for id=%s: %s. Trying SQLite.", user_id, e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE id = ? AND is_active = 1", (user_id,))
        row = c.fetchone()
        conn.close()
        if row:
            return _normalize_user(dict(row))
    except Exception as e:
        logger.error("Failed to get local user by id: %s", e)

    return None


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
    """Create a new user record."""
    now_iso = datetime.now(UTC).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            record = {
                "username": username,
                "password_hash": password_hash,
                "full_name": full_name,
                "role": role,
                "expertise": expertise,
                "credentials": credentials,
                "org_id": org_id,
                "must_change_password": must_change_password,
                "is_active": True,
                "created_at": now_iso,
            }
            response = client.table("users").insert(record).execute()
            return _normalize_user(response.data[0]) if response.data else None
        except Exception as e:
            logger.error(
                "Supabase user create failed for %s: %s. Falling back to SQLite.", username, e
            )

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            """
        INSERT INTO users (
            username, password_hash, full_name, role, expertise, credentials,
            org_id, must_change_password, is_active, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
        """,
            (
                username,
                password_hash,
                full_name,
                role,
                expertise,
                credentials,
                org_id,
                1 if must_change_password else 0,
                now_iso,
            ),
        )
        user_id = c.lastrowid
        conn.commit()
        conn.close()
        logger.info("Created local user %s (SQLite)", username)
        return {
            "id": user_id,
            "username": username,
            "full_name": full_name,
            "role": role,
            "expertise": expertise,
            "credentials": credentials,
            "org_id": org_id,
            "must_change_password": must_change_password,
            "is_active": True,
        }
    except Exception as e:
        logger.error("Failed to create local user: %s", e)
        return None


async def update_user_last_login(username: str) -> None:
    """Update the last_login timestamp for a user."""
    now_iso = datetime.now(UTC).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            client.table("users").update({"last_login": now_iso}).eq("username", username).execute()
            return
        except Exception as e:
            logger.error("Supabase last_login update failed: %s", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("UPDATE users SET last_login = ? WHERE username = ?", (now_iso, username))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error("Failed to update last login locally: %s", e)


async def update_user_password(
    username: str,
    password_hash: str,
    must_change_password: bool = False,
) -> bool:
    """Update a user's password hash and must_change_password flag."""
    if is_supabase_available():
        try:
            client = get_supabase()
            resp = (
                client.table("users")
                .update(
                    {
                        "password_hash": password_hash,
                        "must_change_password": must_change_password,
                    }
                )
                .eq("username", username)
                .execute()
            )
            return bool(resp.data)
        except Exception as e:
            logger.error("Supabase password update failed for %s: %s", username, e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            "UPDATE users SET password_hash = ?, must_change_password = ? WHERE username = ?",
            (password_hash, 1 if must_change_password else 0, username),
        )
        updated = c.rowcount
        conn.commit()
        conn.close()
        return updated > 0
    except Exception as e:
        logger.error("Failed to update local user password: %s", e)
        return False


async def create_refresh_token(
    user_id: int | str,
    token_hash: str,
    expires_at: str,
    user_agent: str = "",
) -> dict | None:
    """Persist a hashed refresh token for rotation and revocation."""
    now_iso = datetime.now(UTC).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            record = {
                "user_id": user_id,
                "token_hash": token_hash,
                "expires_at": expires_at,
                "user_agent": user_agent[:512],
                "created_at": now_iso,
            }
            resp = client.table("refresh_tokens").insert(record).execute()
            return resp.data[0] if resp.data else None
        except Exception as e:
            logger.error("Supabase refresh token insert failed: %s. Falling back to SQLite.", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            """
        INSERT INTO refresh_tokens (user_id, token_hash, expires_at, user_agent, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
            (user_id, token_hash, expires_at, user_agent[:512], now_iso),
        )
        tok_id = c.lastrowid
        conn.commit()
        conn.close()
        return {"id": tok_id, "user_id": user_id, "token_hash": token_hash}
    except Exception as e:
        logger.error("Failed to persist refresh token locally: %s", e)
        return None


async def get_refresh_token(token_hash: str) -> dict | None:
    """Look up a refresh token record by its SHA-256 hash."""
    if is_supabase_available():
        try:
            client = get_supabase()
            resp = (
                client.table("refresh_tokens")
                .select("*")
                .eq("token_hash", token_hash)
                .limit(1)
                .execute()
            )
            return resp.data[0] if resp.data else None
        except Exception as e:
            logger.error("Supabase refresh token lookup failed: %s. Trying SQLite.", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("SELECT * FROM refresh_tokens WHERE token_hash = ?", (token_hash,))
        row = c.fetchone()
        conn.close()
        return dict(row) if row else None
    except Exception as e:
        logger.error("Failed to look up local refresh token: %s", e)
        return None


async def revoke_refresh_token(token_hash: str) -> bool:
    """Mark a refresh token as revoked."""
    now_iso = datetime.now(UTC).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            resp = (
                client.table("refresh_tokens")
                .update({"revoked_at": now_iso})
                .eq("token_hash", token_hash)
                .is_("revoked_at", "null")
                .execute()
            )
            return bool(resp.data)
        except Exception as e:
            logger.error("Supabase refresh token revoke failed: %s", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            "UPDATE refresh_tokens SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (now_iso, token_hash),
        )
        updated = c.rowcount
        conn.commit()
        conn.close()
        return updated > 0
    except Exception as e:
        logger.error("Failed to revoke local refresh token: %s", e)
        return False


async def revoke_all_user_refresh_tokens(user_id: int | str) -> None:
    """Revoke all active refresh tokens belonging to a user."""
    now_iso = datetime.now(UTC).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            client.table("refresh_tokens").update({"revoked_at": now_iso}).eq(
                "user_id", user_id
            ).is_("revoked_at", "null").execute()
            return
        except Exception as e:
            logger.error("Supabase revoke all refresh tokens failed: %s", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            "UPDATE refresh_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            (now_iso, user_id),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error("Failed to revoke local user refresh tokens: %s", e)


# ── FHIR Transmissions ──────────────────────────────────────


async def save_fhir_transmission(
    session_id: str,
    patient_id: str,
    bundle: dict,
    org_id: str = DEFAULT_ORG_ID,
) -> dict | None:
    """Save a FHIR transmission record scoped to org_id."""
    now_iso = datetime.now(UTC).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            record = {
                "session_id": session_id,
                "patient_id": patient_id,
                "org_id": org_id,
                "bundle": bundle,
                "status": "transmitted",
                "transmitted_at": now_iso,
                "created_at": now_iso,
            }
            response = client.table("fhir_transmissions").insert(record).execute()
            return response.data[0] if response.data else None
        except Exception as e:
            logger.error(
                "Supabase FHIR save failed for %s: %s. Falling back to SQLite.",
                session_id,
                e,
            )

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            """
        INSERT INTO fhir_transmissions (session_id, patient_id, org_id, bundle, status, transmitted_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (session_id, patient_id, org_id, json.dumps(bundle), "transmitted", now_iso, now_iso),
        )
        conn.commit()
        conn.close()
        return {"session_id": session_id, "org_id": org_id}
    except Exception as e:
        logger.error("Failed to save local FHIR transmission: %s", e)
        return None


# ── Dashboard Stats ──────────────────────────────────────────


async def get_dashboard_stats(org_id: str = DEFAULT_ORG_ID) -> dict:
    """Aggregate statistics for the dashboard scoped to org_id."""
    today_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    if is_supabase_available():
        try:
            client = get_supabase()
            p_resp = (
                client.table("patients").select("id", count="exact").eq("org_id", org_id).execute()
            )
            patient_count = p_resp.count or 0

            c_resp = (
                client.table("consultations")
                .select("id", count="exact")
                .eq("org_id", org_id)
                .gte("created_at", today_start)
                .execute()
            )
            today_sessions = c_resp.count or 0

            conf_resp = (
                client.table("consultations")
                .select("confidence_score")
                .eq("org_id", org_id)
                .order("created_at", desc=True)
                .limit(50)
                .execute()
            )
            scores = [
                r.get("confidence_score", 0)
                for r in (conf_resp.data or [])
                if r.get("confidence_score")
            ]
            avg_confidence = round(sum(scores) / len(scores), 1) if scores else 0

            return {
                "patient_count": patient_count,
                "today_sessions": today_sessions,
                "avg_confidence": avg_confidence,
            }
        except Exception as e:
            logger.error("Supabase dashboard stats failed: %s. Trying SQLite.", e)

    try:
        _init_local_db()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()

        c.execute("SELECT COUNT(*) FROM patients WHERE org_id = ?", (org_id,))
        p_cnt = c.fetchone()[0]

        c.execute(
            "SELECT COUNT(*) FROM consultations WHERE org_id = ? AND created_at >= ?",
            (org_id, today_start),
        )
        c_cnt = c.fetchone()[0]

        c.execute(
            "SELECT confidence_score FROM consultations WHERE org_id = ? ORDER BY created_at DESC LIMIT 50",
            (org_id,),
        )
        rows = c.fetchall()
        conn.close()

        scores = [r[0] for r in rows if r[0]]
        avg_conf = round(sum(scores) / len(scores), 1) if scores else 0.0

        return {
            "patient_count": p_cnt,
            "today_sessions": c_cnt,
            "avg_confidence": avg_conf,
        }
    except Exception as e:
        logger.error("Failed to fetch dashboard stats locally: %s", e)
        return {
            "patient_count": 0,
            "today_sessions": 0,
            "avg_confidence": 0,
        }


async def sync_sqlite_to_supabase() -> None:
    """
    Scan local SQLite database and synchronize any records missing in Supabase.
    Removed in Phase 3 along with SQLite fallback.
    """
    if not is_supabase_available():
        logger.info("Supabase is offline — skipping local sync.")
        return

    logger.info("Initializing local SQLite to Supabase database sync...")
    try:
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()

        client = get_supabase()

        c.execute("SELECT * FROM users")
        for u in [dict(r) for r in c.fetchall()]:
            try:
                resp = client.table("users").select("id").eq("username", u["username"]).execute()
                if not resp.data:
                    client.table("users").insert(
                        {
                            "username": u["username"],
                            "password_hash": u["password_hash"],
                            "full_name": u["full_name"],
                            "role": u["role"],
                            "expertise": u["expertise"],
                            "credentials": u["credentials"],
                            "org_id": u.get("org_id") or DEFAULT_ORG_ID,
                            "must_change_password": bool(u.get("must_change_password", 0)),
                            "is_active": bool(u["is_active"]),
                            "created_at": u["created_at"],
                            "last_login": u["last_login"],
                        }
                    ).execute()
            except Exception as ex:
                logger.error("Failed to sync user %s: %s", u["username"], ex)

        c.execute("SELECT * FROM patients")
        for p in [dict(r) for r in c.fetchall()]:
            try:
                resp = (
                    client.table("patients")
                    .select("id")
                    .eq("patient_id", p["patient_id"])
                    .execute()
                )
                if not resp.data:
                    client.table("patients").insert(
                        {
                            "patient_id": p["patient_id"],
                            "org_id": p.get("org_id") or DEFAULT_ORG_ID,
                            "name": p["name"],
                            "age": p["age"],
                            "gender": p["gender"],
                            "contact": p["contact"],
                            "notes": p["notes"],
                            "created_at": p["created_at"],
                        }
                    ).execute()
            except Exception as ex:
                logger.error("Failed to sync patient %s: %s", p["patient_id"], ex)

        c.execute("SELECT * FROM consultations")
        for con in [dict(r) for r in c.fetchall()]:
            try:
                resp = (
                    client.table("consultations")
                    .select("id")
                    .eq("session_id", con["session_id"])
                    .execute()
                )
                if not resp.data:
                    client.table("consultations").insert(
                        {
                            "session_id": con["session_id"],
                            "patient_id": con["patient_id"],
                            "org_id": con.get("org_id") or DEFAULT_ORG_ID,
                            "subjective": con["subjective"],
                            "objective": con["objective"],
                            "assessment": con["assessment"],
                            "plan": con["plan"],
                            "raw_transcript": con["raw_transcript"],
                            "redacted_transcript": con["redacted_transcript"],
                            "confidence_score": con["confidence_score"],
                            "fhir_payload": json.loads(con["fhir_payload"])
                            if con["fhir_payload"]
                            else {},
                            "created_at": con["created_at"],
                        }
                    ).execute()
            except Exception as ex:
                logger.error("Failed to sync consultation %s: %s", con["session_id"], ex)

        conn.close()
        logger.info("Local SQLite to Supabase database sync complete.")
    except Exception as e:
        logger.error("Failed to execute database sync: %s", e)
