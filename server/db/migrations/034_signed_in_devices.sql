-- Where each person is signed in, for Settings > Security. One row per browser sign-in.
--
-- The session itself is a signed cookie. session_id is a random name for it, not a secret:
-- knowing it lets nobody in. See api/devices.py, which also deletes rows once the cookie
-- they stand for has expired.
CREATE TABLE IF NOT EXISTS user_sessions (
    session_id    TEXT PRIMARY KEY,
    erp_id        TEXT NOT NULL,
    device        TEXT NOT NULL,                       -- such as "Chrome on Windows"; no IP address
    signed_in_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at  TIMESTAMPTZ NOT NULL DEFAULT now(),  -- to within an hour
    ended_at      TIMESTAMPTZ                          -- set when signed out; the cookie then stops working
);

CREATE INDEX IF NOT EXISTS idx_user_sessions_erp ON user_sessions (erp_id, last_seen_at DESC);

GRANT SELECT, INSERT, UPDATE, DELETE ON user_sessions TO aura_app;

ALTER TABLE user_sessions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS aura_app_access ON user_sessions;
CREATE POLICY aura_app_access ON user_sessions TO aura_app USING (true) WITH CHECK (true);

REVOKE ALL ON user_sessions FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON user_sessions FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON user_sessions FROM authenticated;
    END IF;
END $$;
