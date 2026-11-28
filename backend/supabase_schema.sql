-- ============================================================================
-- BELO 30x AGENTIC BANKING — ESQUEMA UNIFICADO PARA SUPABASE
-- ============================================================================

-- Extensión para generación de UUIDs
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- 1. USUARIOS (Perfil, autenticación y vinculación con Belo)
CREATE TABLE IF NOT EXISTS public.users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    belotag VARCHAR(64) UNIQUE NOT NULL,
    full_name VARCHAR(120) NOT NULL,
    email VARCHAR(160) UNIQUE NOT NULL,
    password_hash TEXT,
    preferred_chain VARCHAR(32) NOT NULL DEFAULT 'arbitrum',
    base_currency VARCHAR(16) NOT NULL DEFAULT 'USDT',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Asegurar columna password_hash si la tabla users ya existía
ALTER TABLE public.users
    ADD COLUMN IF NOT EXISTS password_hash TEXT;

-- 2. REGLAS DEL USUARIO (Configuración de políticas y límites por usuario)
CREATE TABLE IF NOT EXISTS public.user_rules (
    user_id UUID PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    max_single_tx_usd NUMERIC(14, 2) NOT NULL DEFAULT 150.00,
    monthly_budget_usd NUMERIC(14, 2) NOT NULL DEFAULT 1200.00,
    min_reserve_balance_usd NUMERIC(14, 2) NOT NULL DEFAULT 100.00,
    auto_approve_recurring_under_usd NUMERIC(14, 2) NOT NULL DEFAULT 50.00,
    require_approval_for_swaps BOOLEAN NOT NULL DEFAULT TRUE,
    require_approval_for_investments BOOLEAN NOT NULL DEFAULT TRUE,
    require_approval_for_bridges BOOLEAN NOT NULL DEFAULT TRUE,
    allowed_merchants JSONB NOT NULL DEFAULT '["AWS","Netflix","Spotify","BelotagTrusted"]'::jsonb,
    allowed_chains JSONB NOT NULL DEFAULT '["arbitrum","base","polygon"]'::jsonb,
    income_allocation JSONB NOT NULL DEFAULT '{"enabled":true,"liquidity_pct":"50","savings_pct":"30","investment_pct":"20"}'::jsonb,
    notify_on_blocked BOOLEAN NOT NULL DEFAULT TRUE,
    notify_on_pending_approval BOOLEAN NOT NULL DEFAULT TRUE,
    notification_channel TEXT NOT NULL DEFAULT 'WEB_AND_MOBILE_LINK',
    anomaly_threshold_multiplier NUMERIC(6, 2) NOT NULL DEFAULT 3.0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. PROPUESTAS / OPERACIONES (Ciclo de vida de cada evento evaluado)
CREATE TABLE IF NOT EXISTS public.proposals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    event_source VARCHAR(32),
    event_type VARCHAR(32),
    normalized_event JSONB NOT NULL,
    selected_route JSONB,
    candidate_routes JSONB DEFAULT '[]'::jsonb,
    alternative_routes JSONB DEFAULT '[]'::jsonb,
    status VARCHAR(32) NOT NULL,
    approval_mode VARCHAR(32),
    requires_human_approval BOOLEAN NOT NULL DEFAULT TRUE,
    human_explanation TEXT,
    rule_evaluation_reason TEXT,
    decision_note TEXT,
    decided_by TEXT,
    decided_via TEXT,
    decided_at TIMESTAMPTZ,
    resolved_at TIMESTAMPTZ,
    approval_signature VARCHAR(128),
    execution_tx_hash TEXT,
    execution_receipt JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. AUDITORÍA PASO A PASO (Trazabilidad inmutable de cada propuesta)
CREATE TABLE IF NOT EXISTS public.audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    proposal_id UUID NOT NULL REFERENCES public.proposals(id) ON DELETE CASCADE,
    user_id UUID REFERENCES public.users(id) ON DELETE CASCADE,
    step_index INTEGER NOT NULL DEFAULT 0,
    step_order INTEGER,
    stage VARCHAR(40),
    actor VARCHAR(32) NOT NULL,
    action TEXT NOT NULL,
    detail TEXT,
    summary TEXT,
    metadata JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 5. BALANCES DEL USUARIO (Alineado con repositories.py: ticker, chain, balance)
DROP TABLE IF EXISTS public.user_balances CASCADE;

CREATE TABLE public.user_balances (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    ticker TEXT NOT NULL,
    chain TEXT NOT NULL,
    balance NUMERIC(20, 6) NOT NULL DEFAULT 0,
    bucket TEXT NOT NULL DEFAULT 'LIQUIDITY',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, ticker, chain)
);

-- ============================================================================
-- ÍNDICES
-- ============================================================================
CREATE INDEX IF NOT EXISTS idx_users_belotag ON public.users(belotag);
CREATE INDEX IF NOT EXISTS idx_users_email ON public.users(email);
CREATE INDEX IF NOT EXISTS idx_proposals_user_status ON public.proposals(user_id, status);
CREATE INDEX IF NOT EXISTS idx_audit_proposal_index ON public.audit_logs(proposal_id, step_index);
CREATE INDEX IF NOT EXISTS idx_user_balances_user_id ON public.user_balances(user_id);

-- ============================================================================
-- PERMISOS Y SEGURIDAD (Acceso completo para desarrollo y service_role)
-- ============================================================================
GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO anon, authenticated, service_role;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO anon, authenticated, service_role;

DO $$
DECLARE r RECORD;
BEGIN
  FOR r IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
    EXECUTE format('ALTER TABLE public.%I DISABLE ROW LEVEL SECURITY;', r.tablename);
  END LOOP;
END $$;

-- Recargar caché del esquema de PostgREST / Supabase API
NOTIFY pgrst, 'reload schema';