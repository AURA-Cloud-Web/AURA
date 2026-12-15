-- Multi-key storage and per-key token usage tracking for user-provided LLM API keys.
--
-- Extends the single-key-per-provider `user_llm_keys` table with `user_llm_key_entries`,
-- allowing each user to save multiple named Gemini and/or Groq keys with priority-based
-- automatic failover, pause/resume controls, optional daily token budgets, and real
-- prompt/completion/total token usage counters.

CREATE TABLE IF NOT EXISTS user_llm_key_entries (
    id                TEXT PRIMARY KEY,
    erp_id            TEXT NOT NULL,
    provider          TEXT NOT NULL CHECK (provider IN ('gemini', 'groq')),
    label             TEXT NOT NULL DEFAULT '',
    key_cipher        TEXT NOT NULL,
    key_hint          TEXT NOT NULL CHECK (char_length(key_hint) <= 8),
    is_active         BOOLEAN NOT NULL DEFAULT TRUE,
    priority          INTEGER NOT NULL DEFAULT 0,
    prompt_tokens     BIGINT NOT NULL DEFAULT 0,
    completion_tokens BIGINT NOT NULL DEFAULT 0,
    total_tokens      BIGINT NOT NULL DEFAULT 0,
    request_count     BIGINT NOT NULL DEFAULT 0,
    today_tokens      BIGINT NOT NULL DEFAULT 0,
    today_requests    INTEGER NOT NULL DEFAULT 0,
    today_date        DATE NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date,
    daily_token_limit BIGINT,
    last_used_at      TIMESTAMPTZ,
    last_error        TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_user_llm_key_entries_erp_provider
    ON user_llm_key_entries (erp_id, provider, priority ASC, created_at ASC);

-- Backfill any existing single-key rows from user_llm_keys idempotently.
INSERT INTO user_llm_key_entries (
    id, erp_id, provider, label, key_cipher, key_hint, is_active, priority, created_at, updated_at
)
SELECT
    'legacy-' || erp_id || '-' || provider,
    erp_id,
    provider,
    'Primary key',
    key_cipher,
    key_hint,
    TRUE,
    0,
    updated_at,
    updated_at
FROM user_llm_keys
ON CONFLICT (id) DO NOTHING;

GRANT SELECT, INSERT, UPDATE, DELETE ON user_llm_key_entries TO aura_app;

REVOKE ALL ON TABLE public.user_llm_key_entries FROM PUBLIC;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    EXECUTE 'REVOKE ALL ON TABLE public.user_llm_key_entries FROM anon';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    EXECUTE 'REVOKE ALL ON TABLE public.user_llm_key_entries FROM authenticated';
  END IF;
END
$$;

REVOKE ALL ON TABLE public.user_llm_key_entries FROM PUBLIC;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    EXECUTE 'REVOKE ALL ON TABLE public.user_llm_key_entries FROM anon';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    EXECUTE 'REVOKE ALL ON TABLE public.user_llm_key_entries FROM authenticated';
  END IF;
END
$$;

REVOKE ALL ON TABLE public.user_llm_key_entries FROM PUBLIC;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    EXECUTE 'REVOKE ALL ON TABLE public.user_llm_key_entries FROM anon';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    EXECUTE 'REVOKE ALL ON TABLE public.user_llm_key_entries FROM authenticated';
  END IF;
END
$$;
