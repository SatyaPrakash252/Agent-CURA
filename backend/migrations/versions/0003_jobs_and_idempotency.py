"""Add consultation status/idempotency_key and jobs queue table.

Revision ID: 0003_jobs_and_idempotency
Revises: 0002_normalize_consultations
Create Date: 2026-12-31
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_jobs_and_idempotency"
down_revision: str | Sequence[str] | None = "0002_normalize_consultations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add status/failure_reason/idempotency_key on consultations and create jobs table."""
    op.execute(
        """
        ALTER TABLE public.consultations
            ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'succeeded',
            ADD COLUMN IF NOT EXISTS failure_reason TEXT,
            ADD COLUMN IF NOT EXISTS idempotency_key TEXT;

        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = 'public.consultations'::regclass
                  AND conname = 'ck_consultations_status'
            ) THEN
                ALTER TABLE public.consultations
                    ADD CONSTRAINT ck_consultations_status
                    CHECK (status IN ('queued', 'running', 'succeeded', 'failed'));
            END IF;
        END $$;

        CREATE UNIQUE INDEX IF NOT EXISTS uq_consultations_org_idempotency_key
            ON public.consultations (org_id, idempotency_key)
            WHERE idempotency_key IS NOT NULL;

        CREATE TABLE IF NOT EXISTS public.jobs (
            id         BIGSERIAL PRIMARY KEY,
            kind       TEXT NOT NULL,
            payload    JSONB NOT NULL DEFAULT '{}'::jsonb,
            status     TEXT NOT NULL DEFAULT 'queued'
                       CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
            attempts   INT NOT NULL DEFAULT 0,
            run_after  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            locked_at  TIMESTAMPTZ,
            last_error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS idx_jobs_poll
            ON public.jobs (status, run_after, id);
        CREATE INDEX IF NOT EXISTS idx_jobs_locked_at
            ON public.jobs (locked_at)
            WHERE status = 'running';

        ALTER TABLE public.jobs ENABLE ROW LEVEL SECURITY;

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                REVOKE ALL ON public.jobs FROM anon;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                REVOKE ALL ON public.jobs FROM authenticated;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """Drop jobs table and consultation status/idempotency columns."""
    op.execute(
        """
        DROP TABLE IF EXISTS public.jobs CASCADE;
        DROP INDEX IF EXISTS public.uq_consultations_org_idempotency_key;
        ALTER TABLE public.consultations
            DROP CONSTRAINT IF EXISTS ck_consultations_status,
            DROP COLUMN IF EXISTS idempotency_key,
            DROP COLUMN IF EXISTS failure_reason,
            DROP COLUMN IF EXISTS status;
        """
    )
