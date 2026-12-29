-- ============================================================================
-- Project Cura — Phase 2 Auth Hardening & Refresh Tokens Migration
-- ============================================================================
-- Run this migration in Supabase SQL Editor.
-- ============================================================================

-- 1. Enforce users.org_id NOT NULL and add must_change_password
UPDATE public.users
SET org_id = '00000000-0000-0000-0000-000000000000'
WHERE org_id IS NULL;

ALTER TABLE public.users
    ALTER COLUMN org_id SET DEFAULT '00000000-0000-0000-0000-000000000000',
    ALTER COLUMN org_id SET NOT NULL;

ALTER TABLE public.users
    ADD COLUMN IF NOT EXISTS must_change_password boolean NOT NULL DEFAULT false;

-- 2. Refresh tokens table (only SHA-256 token hashes stored)
CREATE TABLE IF NOT EXISTS public.refresh_tokens (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    token_hash  TEXT UNIQUE NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL,
    revoked_at  TIMESTAMPTZ,
    user_agent  TEXT DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user_id ON public.refresh_tokens (user_id);

-- 3. Deny anon/authenticated direct access to refresh_tokens (service_role only)
ALTER TABLE public.refresh_tokens ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.refresh_tokens FROM anon, authenticated;
