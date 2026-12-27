-- Two-factor login. One row per person who set it up; people without a row sign in as before.
--
-- vault_cipher holds the authenticator secret and the unused recovery codes, encrypted with
-- LLM_KEY_VAULT_KEY (see api/two_factor.py), so a copy of this table lets nobody in.
CREATE TABLE IF NOT EXISTS user_two_factor (
    erp_id        TEXT PRIMARY KEY,
    vault_cipher  TEXT NOT NULL,
    enabled_at    TIMESTAMPTZ,                  -- NULL until the first code proves the app works
    last_step     BIGINT NOT NULL DEFAULT 0,    -- the newest code used; none works twice
    failures      SMALLINT NOT NULL DEFAULT 0,
    locked_until  TIMESTAMPTZ,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, UPDATE, DELETE ON user_two_factor TO aura_app;

ALTER TABLE user_two_factor ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS aura_app_access ON user_two_factor;
CREATE POLICY aura_app_access ON user_two_factor TO aura_app USING (true) WITH CHECK (true);

REVOKE ALL ON user_two_factor FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON user_two_factor FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON user_two_factor FROM authenticated;
    END IF;
END $$;
