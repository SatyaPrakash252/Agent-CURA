"""Baseline Postgres schema equivalent to manual 001 + 002 + 003 + 004 SQL scripts.

Revision ID: 0001_baseline
Revises: None
Create Date: 2026-12-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create baseline tables, tenancy columns, indexes, and default-deny RLS."""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS public.users (
            id                   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            username             TEXT UNIQUE NOT NULL,
            password_hash        TEXT NOT NULL,
            full_name            TEXT DEFAULT '',
            role                 TEXT DEFAULT 'doctor',
            expertise            TEXT DEFAULT '',
            credentials          TEXT DEFAULT '',
            org_id               UUID NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            must_change_password BOOLEAN NOT NULL DEFAULT false,
            is_active            BOOLEAN DEFAULT TRUE,
            created_at           TIMESTAMPTZ DEFAULT NOW(),
            last_login           TIMESTAMPTZ
        );

        CREATE TABLE IF NOT EXISTS public.patients (
            id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            patient_id  TEXT NOT NULL,
            org_id      UUID NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            name        TEXT NOT NULL DEFAULT '',
            age         INTEGER,
            gender      TEXT DEFAULT 'Unknown',
            contact     TEXT DEFAULT '',
            notes       TEXT DEFAULT '',
            created_at  TIMESTAMPTZ DEFAULT NOW(),
            CONSTRAINT uq_patients_org_patient UNIQUE (org_id, patient_id)
        );

        CREATE TABLE IF NOT EXISTS public.consultations (
            id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            session_id          TEXT UNIQUE NOT NULL,
            patient_id          TEXT NOT NULL,
            org_id              UUID NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            subjective          TEXT DEFAULT '',
            objective           TEXT DEFAULT '',
            assessment          TEXT DEFAULT '',
            plan                TEXT DEFAULT '',
            raw_transcript      TEXT DEFAULT '',
            redacted_transcript TEXT DEFAULT '',
            confidence_score    REAL DEFAULT 0,
            fhir_payload        JSONB DEFAULT '{}'::jsonb,
            created_at          TIMESTAMPTZ DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS public.audio_recordings (
            id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            session_id       TEXT NOT NULL,
            patient_id       TEXT NOT NULL,
            org_id           UUID NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            file_url         TEXT DEFAULT '',
            duration_seconds REAL DEFAULT 0,
            created_at       TIMESTAMPTZ DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS public.audit_log (
            id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            username      TEXT DEFAULT '',
            action        TEXT DEFAULT '',
            resource_type TEXT DEFAULT '',
            resource_id   TEXT DEFAULT '',
            ip_address    TEXT DEFAULT '',
            details       JSONB DEFAULT '{}'::jsonb,
            created_at    TIMESTAMPTZ DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS public.fhir_transmissions (
            id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            session_id     TEXT NOT NULL,
            patient_id     TEXT DEFAULT '',
            org_id         UUID NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            bundle         JSONB DEFAULT '{}'::jsonb,
            status         TEXT DEFAULT 'pending',
            transmitted_at TIMESTAMPTZ,
            created_at     TIMESTAMPTZ DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS public.refresh_tokens (
            id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id     BIGINT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            token_hash  TEXT UNIQUE NOT NULL,
            expires_at  TIMESTAMPTZ NOT NULL,
            revoked_at  TIMESTAMPTZ,
            user_agent  TEXT DEFAULT '',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS idx_consultations_patient_id     ON public.consultations (patient_id);
        CREATE INDEX IF NOT EXISTS idx_consultations_created_at     ON public.consultations (created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_consultations_org_created    ON public.consultations (org_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_patients_patient_id          ON public.patients (patient_id);
        CREATE INDEX IF NOT EXISTS idx_patients_org                 ON public.patients (org_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_audio_recordings_session_id  ON public.audio_recordings (session_id);
        CREATE INDEX IF NOT EXISTS idx_fhir_transmissions_session   ON public.fhir_transmissions (session_id);
        CREATE INDEX IF NOT EXISTS idx_audit_log_username           ON public.audit_log (username);
        CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user_id       ON public.refresh_tokens (user_id);

        ALTER TABLE public.users              ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.patients           ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.consultations      ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.audio_recordings   ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.audit_log          ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.fhir_transmissions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.refresh_tokens     ENABLE ROW LEVEL SECURITY;

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                REVOKE ALL ON public.users              FROM anon;
                REVOKE ALL ON public.patients           FROM anon;
                REVOKE ALL ON public.consultations      FROM anon;
                REVOKE ALL ON public.audio_recordings   FROM anon;
                REVOKE ALL ON public.audit_log          FROM anon;
                REVOKE ALL ON public.fhir_transmissions FROM anon;
                REVOKE ALL ON public.refresh_tokens     FROM anon;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                REVOKE ALL ON public.users              FROM authenticated;
                REVOKE ALL ON public.patients           FROM authenticated;
                REVOKE ALL ON public.consultations      FROM authenticated;
                REVOKE ALL ON public.audio_recordings   FROM authenticated;
                REVOKE ALL ON public.audit_log          FROM authenticated;
                REVOKE ALL ON public.fhir_transmissions FROM authenticated;
                REVOKE ALL ON public.refresh_tokens     FROM authenticated;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """Drop all baseline tables cleanly."""
    op.execute(
        """
        DROP TABLE IF EXISTS public.refresh_tokens CASCADE;
        DROP TABLE IF EXISTS public.fhir_transmissions CASCADE;
        DROP TABLE IF EXISTS public.audit_log CASCADE;
        DROP TABLE IF EXISTS public.audio_recordings CASCADE;
        DROP TABLE IF EXISTS public.consultations CASCADE;
        DROP TABLE IF EXISTS public.patients CASCADE;
        DROP TABLE IF EXISTS public.users CASCADE;
        """
    )
