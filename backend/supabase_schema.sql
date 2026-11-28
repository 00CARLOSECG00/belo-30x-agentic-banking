-- ============================================================================
-- Belo 30x Agentic Banking - Supabase PostgreSQL Schema (Idempotent)
-- Ejecutar en: Supabase Dashboard -> SQL Editor -> New Query -> Run
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- 1. Usuarios (autenticación + perfil $belotag)
CREATE TABLE IF NOT EXISTS public.users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    belotag text UNIQUE NOT NULL,
    full_name text NOT NULL DEFAULT '',
    email text NOT NULL DEFAULT '',
    password_hash text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Asegurar columnas si la tabla users ya existía previamente
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS full_name text NOT NULL DEFAULT '';
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS email text NOT NULL DEFAULT '';
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS password_hash text NOT NULL DEFAULT '';
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS idx_users_belotag ON public.users (lower(belotag));
CREATE INDEX IF NOT EXISTS idx_users_email ON public.users (lower(email));

-- 2. Reglas determinísticas por usuario
CREATE TABLE IF NOT EXISTS public.user_rules (
    user_id uuid PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    rules_config jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.user_rules ADD COLUMN IF NOT EXISTS rules_config jsonb;
ALTER TABLE public.user_rules ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

-- 3. Balances reales por usuario y activo/red
CREATE TABLE IF NOT EXISTS public.user_balances (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    ticker text NOT NULL,
    chain text NOT NULL,
    balance numeric(20, 6) NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, ticker, chain)
);

ALTER TABLE public.user_balances ADD COLUMN IF NOT EXISTS ticker text;
ALTER TABLE public.user_balances ADD COLUMN IF NOT EXISTS chain text;
ALTER TABLE public.user_balances ADD COLUMN IF NOT EXISTS balance numeric(20, 6) NOT NULL DEFAULT 0;
ALTER TABLE public.user_balances ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS idx_user_balances_user_id ON public.user_balances (user_id);

-- 4. Propuestas financieras del motor agéntico
CREATE TABLE IF NOT EXISTS public.proposals (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    normalized_event jsonb NOT NULL,
    selected_route jsonb,
    alternative_routes jsonb NOT NULL DEFAULT '[]'::jsonb,
    candidate_routes jsonb NOT NULL DEFAULT '[]'::jsonb,
    status text NOT NULL,
    approval_mode text,
    human_explanation text NOT NULL,
    rule_evaluation_reason text NOT NULL,
    approval_signature text,
    execution_receipt jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz
);

CREATE INDEX IF NOT EXISTS idx_proposals_user_created ON public.proposals (user_id, created_at DESC);

-- 5. Bitácora inmutable de auditoría por propuesta
CREATE TABLE IF NOT EXISTS public.audit_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    proposal_id uuid NOT NULL REFERENCES public.proposals(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    step_order integer NOT NULL,
    stage text NOT NULL,
    actor text NOT NULL,
    summary text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_proposal_order ON public.audit_logs (proposal_id, step_order ASC);

-- ============================================================================
-- Permisos para el backend FastAPI (tanto con service_role como con publishable/anon)
-- ============================================================================
GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;

GRANT ALL PRIVILEGES ON TABLE
    public.users,
    public.user_rules,
    public.user_balances,
    public.proposals,
    public.audit_logs
TO anon, authenticated, service_role;

ALTER TABLE public.users DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_rules DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_balances DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.proposals DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.audit_logs DISABLE ROW LEVEL SECURITY;

-- Recargar caché de PostgREST inmediatamente
NOTIFY pgrst, 'reload schema';
