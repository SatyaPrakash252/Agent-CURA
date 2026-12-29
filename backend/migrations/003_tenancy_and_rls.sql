-- ============================================================================
-- Project Cura — Phase 1 Tenancy & Row Level Security Hardening
-- ============================================================================
-- Run this migration in Supabase SQL Editor.
-- Drops permissive allow-all policies and revokes anon/authenticated access so
-- all client queries through the public anon key are denied by default.
-- The backend authenticates via SUPABASE_SERVICE_ROLE_KEY, which bypasses RLS.
-- ============================================================================

-- 1. Tenancy columns
ALTER TABLE public.users              ADD COLUMN IF NOT EXISTS org_id uuid;
ALTER TABLE public.patients           ADD COLUMN IF NOT EXISTS org_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE public.consultations      ADD COLUMN IF NOT EXISTS org_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE public.audio_recordings   ADD COLUMN IF NOT EXISTS org_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE public.fhir_transmissions ADD COLUMN IF NOT EXISTS org_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';

-- 2. Drop the allow-all policies from 001 / 002
DROP POLICY IF EXISTS "Allow all for users"              ON public.users;
DROP POLICY IF EXISTS "Allow all for patients"           ON public.patients;
DROP POLICY IF EXISTS "Allow all for consultations"      ON public.consultations;
DROP POLICY IF EXISTS "Allow all for audio_recordings"   ON public.audio_recordings;
DROP POLICY IF EXISTS "Allow all for audit_log"          ON public.audit_log;
DROP POLICY IF EXISTS "Allow all for fhir_transmissions" ON public.fhir_transmissions;

-- 3. Deny by default for anon & authenticated roles:
--    Ensure RLS is enabled and revoke direct table privileges so anon queries
--    fail explicitly with permission denied (42501) rather than returning 0 rows.
ALTER TABLE public.users              ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.patients           ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.consultations      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.audio_recordings   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.audit_log          ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fhir_transmissions ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.users              FROM anon, authenticated;
REVOKE ALL ON public.patients           FROM anon, authenticated;
REVOKE ALL ON public.consultations      FROM anon, authenticated;
REVOKE ALL ON public.audio_recordings   FROM anon, authenticated;
REVOKE ALL ON public.audit_log          FROM anon, authenticated;
REVOKE ALL ON public.fhir_transmissions FROM anon, authenticated;

-- 4. Indexes that the queries actually need
CREATE INDEX IF NOT EXISTS idx_consultations_org_created ON public.consultations (org_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_patients_org              ON public.patients (org_id, created_at DESC);
