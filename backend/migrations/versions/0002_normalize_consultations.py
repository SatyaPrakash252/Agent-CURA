"""Normalize clinical payloads out of consultations.fhir_payload into child tables.

Revision ID: 0002_normalize_consultations
Revises: 0001_baseline
Create Date: 2026-12-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_normalize_consultations"
down_revision: str | Sequence[str] | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create normalized clinical tables, backfill JSONB rows, and replace fhir_payload with fhir_bundle."""
    op.execute(
        """
        -- Ensure org-scoped uniqueness on patients when upgrading pre-Alembic Supabase DBs
        ALTER TABLE public.patients DROP CONSTRAINT IF EXISTS patients_patient_id_key;
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conrelid = 'public.patients'::regclass
                  AND contype = 'u'
                  AND conname = 'uq_patients_org_patient'
            ) THEN
                ALTER TABLE public.patients
                    ADD CONSTRAINT uq_patients_org_patient UNIQUE (org_id, patient_id);
            END IF;
        END $$;

        -- 1. Normalized clinical child tables
        CREATE TABLE public.billing_codes (
            id              BIGSERIAL PRIMARY KEY,
            consultation_id BIGINT NOT NULL REFERENCES public.consultations(id) ON DELETE CASCADE,
            code            TEXT NOT NULL,
            description     TEXT,
            code_type       TEXT,
            validated       BOOLEAN DEFAULT false,
            created_at      TIMESTAMPTZ DEFAULT NOW()
        );

        CREATE TABLE public.clinical_intents (
            id              BIGSERIAL PRIMARY KEY,
            consultation_id BIGINT NOT NULL REFERENCES public.consultations(id) ON DELETE CASCADE,
            intent_type     TEXT NOT NULL,
            item            TEXT,
            urgency         TEXT,
            created_at      TIMESTAMPTZ DEFAULT NOW()
        );

        CREATE TABLE public.safety_flags (
            id              BIGSERIAL PRIMARY KEY,
            consultation_id BIGINT NOT NULL REFERENCES public.consultations(id) ON DELETE CASCADE,
            level           TEXT NOT NULL,
            message         TEXT,
            requires_review BOOLEAN DEFAULT false,
            source          TEXT,
            created_at      TIMESTAMPTZ DEFAULT NOW()
        );

        CREATE TABLE public.speaker_segments (
            id              BIGSERIAL PRIMARY KEY,
            consultation_id BIGINT NOT NULL REFERENCES public.consultations(id) ON DELETE CASCADE,
            seq             INT NOT NULL,
            speaker         TEXT,
            start_s         REAL,
            end_s           REAL,
            text            TEXT
        );

        CREATE TABLE public.consultation_notes (
            id              BIGSERIAL PRIMARY KEY,
            consultation_id BIGINT NOT NULL REFERENCES public.consultations(id) ON DELETE CASCADE,
            version         INT NOT NULL,
            source          TEXT NOT NULL CHECK (source IN ('model', 'clinician')),
            subjective      TEXT,
            objective       TEXT,
            assessment      TEXT,
            plan            TEXT,
            edited_by       UUID,
            created_at      TIMESTAMPTZ DEFAULT NOW()
        );

        CREATE INDEX idx_billing_codes_consultation_id      ON public.billing_codes (consultation_id);
        CREATE INDEX idx_clinical_intents_consultation_id   ON public.clinical_intents (consultation_id);
        CREATE INDEX idx_safety_flags_consultation_id       ON public.safety_flags (consultation_id);
        CREATE INDEX idx_speaker_segments_consultation_id   ON public.speaker_segments (consultation_id, seq);
        CREATE INDEX idx_consultation_notes_consultation_id ON public.consultation_notes (consultation_id, version DESC);
        CREATE INDEX IF NOT EXISTS idx_consultations_org_created_id
            ON public.consultations (org_id, created_at DESC, id DESC);

        ALTER TABLE public.billing_codes      ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.clinical_intents   ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.safety_flags       ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.speaker_segments   ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.consultation_notes ENABLE ROW LEVEL SECURITY;

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                REVOKE ALL ON public.billing_codes      FROM anon;
                REVOKE ALL ON public.clinical_intents   FROM anon;
                REVOKE ALL ON public.safety_flags       FROM anon;
                REVOKE ALL ON public.speaker_segments   FROM anon;
                REVOKE ALL ON public.consultation_notes FROM anon;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                REVOKE ALL ON public.billing_codes      FROM authenticated;
                REVOKE ALL ON public.clinical_intents   FROM authenticated;
                REVOKE ALL ON public.safety_flags       FROM authenticated;
                REVOKE ALL ON public.speaker_segments   FROM authenticated;
                REVOKE ALL ON public.consultation_notes FROM authenticated;
            END IF;
        END $$;

        -- 2. Backfill existing SOAP notes & JSONB fields before dropping fhir_payload
        INSERT INTO public.consultation_notes (
            consultation_id, version, source, subjective, objective, assessment, plan, created_at
        )
        SELECT
            c.id,
            1,
            'model',
            c.subjective,
            c.objective,
            c.assessment,
            c.plan,
            COALESCE(c.created_at, NOW())
        FROM public.consultations c;

        INSERT INTO public.billing_codes (
            consultation_id, code, description, code_type, validated, created_at
        )
        SELECT
            c.id,
            COALESCE(NULLIF(elem->>'code', ''), 'UNKNOWN'),
            COALESCE(elem->>'description', ''),
            COALESCE(elem->>'code_type', 'ICD-10-CM'),
            COALESCE((elem->>'validated')::boolean, false),
            COALESCE(c.created_at, NOW())
        FROM public.consultations c
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE
                WHEN jsonb_typeof(c.fhir_payload) = 'object'
                 AND jsonb_typeof(c.fhir_payload->'billing_codes') = 'array'
                THEN c.fhir_payload->'billing_codes'
                ELSE '[]'::jsonb
            END
        ) AS elem;

        INSERT INTO public.clinical_intents (
            consultation_id, intent_type, item, urgency, created_at
        )
        SELECT
            c.id,
            COALESCE(NULLIF(elem->>'type', ''), NULLIF(elem->>'intent_type', ''), 'FOLLOWUP'),
            COALESCE(elem->>'item', ''),
            COALESCE(elem->>'urgency', 'routine'),
            COALESCE(c.created_at, NOW())
        FROM public.consultations c
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE
                WHEN jsonb_typeof(c.fhir_payload) = 'array' THEN c.fhir_payload
                WHEN jsonb_typeof(c.fhir_payload) = 'object'
                 AND jsonb_typeof(c.fhir_payload->'intents') = 'array'
                THEN c.fhir_payload->'intents'
                ELSE '[]'::jsonb
            END
        ) AS elem;

        INSERT INTO public.safety_flags (
            consultation_id, level, message, requires_review, source, created_at
        )
        SELECT
            c.id,
            COALESCE(NULLIF(elem->>'level', ''), 'INFO'),
            COALESCE(elem->>'message', ''),
            COALESCE((elem->>'requires_review')::boolean, false),
            elem->>'source',
            COALESCE(c.created_at, NOW())
        FROM public.consultations c
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE
                WHEN jsonb_typeof(c.fhir_payload) = 'object'
                 AND jsonb_typeof(c.fhir_payload->'safety_flags') = 'array'
                THEN c.fhir_payload->'safety_flags'
                ELSE '[]'::jsonb
            END
        ) AS elem;

        INSERT INTO public.speaker_segments (
            consultation_id, seq, speaker, start_s, end_s, text
        )
        SELECT
            c.id,
            (seg.ord - 1)::int,
            COALESCE(seg.elem->>'speaker', 'Doctor'),
            COALESCE((seg.elem->>'start_time')::real, (seg.elem->>'start_s')::real, 0.0),
            COALESCE((seg.elem->>'end_time')::real, (seg.elem->>'end_s')::real, 0.0),
            COALESCE(seg.elem->>'text', '')
        FROM public.consultations c
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE
                WHEN jsonb_typeof(c.fhir_payload) = 'object'
                 AND jsonb_typeof(c.fhir_payload->'speaker_segments') = 'array'
                THEN c.fhir_payload->'speaker_segments'
                ELSE '[]'::jsonb
            END
        ) WITH ORDINALITY AS seg(elem, ord);

        -- 3. Replace fhir_payload blob with dedicated fhir_bundle document column
        ALTER TABLE public.consultations ADD COLUMN fhir_bundle JSONB;

        UPDATE public.consultations
        SET fhir_bundle = CASE
            WHEN jsonb_typeof(fhir_payload) = 'object' AND fhir_payload ? 'fhir_bundle'
            THEN CASE
                WHEN fhir_payload->'fhir_bundle' = 'null'::jsonb THEN NULL
                ELSE fhir_payload->'fhir_bundle'
            END
            ELSE NULL
        END;

        ALTER TABLE public.consultations DROP COLUMN fhir_payload;
        """
    )


def downgrade() -> None:
    """Restore consultations.fhir_payload from normalized tables and drop normalized tables."""
    op.execute(
        """
        ALTER TABLE public.consultations ADD COLUMN fhir_payload JSONB DEFAULT '{}'::jsonb;

        UPDATE public.consultations c
        SET
            subjective = COALESCE((
                SELECT cn.subjective FROM public.consultation_notes cn
                WHERE cn.consultation_id = c.id ORDER BY cn.version DESC LIMIT 1
            ), c.subjective),
            objective = COALESCE((
                SELECT cn.objective FROM public.consultation_notes cn
                WHERE cn.consultation_id = c.id ORDER BY cn.version DESC LIMIT 1
            ), c.objective),
            assessment = COALESCE((
                SELECT cn.assessment FROM public.consultation_notes cn
                WHERE cn.consultation_id = c.id ORDER BY cn.version DESC LIMIT 1
            ), c.assessment),
            plan = COALESCE((
                SELECT cn.plan FROM public.consultation_notes cn
                WHERE cn.consultation_id = c.id ORDER BY cn.version DESC LIMIT 1
            ), c.plan),
            fhir_payload = jsonb_build_object(
                'billing_codes', COALESCE((
                    SELECT jsonb_agg(
                        jsonb_build_object(
                            'code', bc.code,
                            'description', COALESCE(bc.description, ''),
                            'code_type', COALESCE(bc.code_type, 'ICD-10-CM'),
                            'validated', COALESCE(bc.validated, false)
                        ) ORDER BY bc.id
                    )
                    FROM public.billing_codes bc
                    WHERE bc.consultation_id = c.id
                ), '[]'::jsonb),
                'intents', COALESCE((
                    SELECT jsonb_agg(
                        jsonb_build_object(
                            'type', ci.intent_type,
                            'item', COALESCE(ci.item, ''),
                            'urgency', COALESCE(ci.urgency, 'routine')
                        ) ORDER BY ci.id
                    )
                    FROM public.clinical_intents ci
                    WHERE ci.consultation_id = c.id
                ), '[]'::jsonb),
                'safety_flags', COALESCE((
                    SELECT jsonb_agg(
                        jsonb_build_object(
                            'level', sf.level,
                            'message', COALESCE(sf.message, ''),
                            'requires_review', COALESCE(sf.requires_review, false),
                            'source', sf.source
                        ) ORDER BY sf.id
                    )
                    FROM public.safety_flags sf
                    WHERE sf.consultation_id = c.id
                ), '[]'::jsonb),
                'speaker_segments', COALESCE((
                    SELECT jsonb_agg(
                        jsonb_build_object(
                            'speaker', COALESCE(ss.speaker, 'Doctor'),
                            'text', COALESCE(ss.text, ''),
                            'start_time', COALESCE(ss.start_s, 0.0),
                            'end_time', COALESCE(ss.end_s, 0.0)
                        ) ORDER BY ss.seq, ss.id
                    )
                    FROM public.speaker_segments ss
                    WHERE ss.consultation_id = c.id
                ), '[]'::jsonb),
                'fhir_bundle', c.fhir_bundle
            );

        ALTER TABLE public.consultations DROP COLUMN fhir_bundle;
        DROP INDEX IF EXISTS public.idx_consultations_org_created_id;

        DROP TABLE IF EXISTS public.consultation_notes CASCADE;
        DROP TABLE IF EXISTS public.speaker_segments CASCADE;
        DROP TABLE IF EXISTS public.safety_flags CASCADE;
        DROP TABLE IF EXISTS public.clinical_intents CASCADE;
        DROP TABLE IF EXISTS public.billing_codes CASCADE;
        """
    )
