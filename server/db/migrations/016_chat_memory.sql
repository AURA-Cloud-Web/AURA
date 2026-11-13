CREATE TABLE IF NOT EXISTS chat_history (
    subject TEXT PRIMARY KEY,
    threads JSONB NOT NULL CHECK (jsonb_typeof(threads) = 'array'),
    sync_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS user_memories (
    account TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL
);

GRANT SELECT, INSERT, UPDATE, DELETE ON chat_history, user_memories TO aura_app;
REVOKE ALL ON chat_history, user_memories FROM PUBLIC;
-- Supabase may grant new tables to its API roles through default privileges.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON chat_history, user_memories FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON chat_history, user_memories FROM authenticated;
    END IF;
END
$$;
