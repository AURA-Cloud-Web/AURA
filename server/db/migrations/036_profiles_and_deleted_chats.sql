-- What someone changes on one device has to reach their others.
--
-- Deleted chats: another device still holds its copy and would upload it again, so the
-- account remembers which chats are gone (`deleted_ids`) and up to when every chat is
-- (`cleared_at`, epoch milliseconds like `sync_at`).
SET LOCAL lock_timeout = '10s';

ALTER TABLE chat_history ADD COLUMN IF NOT EXISTS deleted_ids JSONB NOT NULL DEFAULT '[]';
ALTER TABLE chat_history ADD COLUMN IF NOT EXISTS cleared_at DOUBLE PRECISION NOT NULL DEFAULT 0;

-- The name, program, year and interests that someone gives AURA for its answers. Never the
-- institutional record, which is user_identity_map.
CREATE TABLE IF NOT EXISTS user_profiles (
    subject    TEXT PRIMARY KEY,
    profile    JSONB NOT NULL CHECK (jsonb_typeof(profile) = 'object'),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, UPDATE, DELETE ON user_profiles TO aura_app;

ALTER TABLE user_profiles ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS aura_app_own_rows ON user_profiles;
CREATE POLICY aura_app_own_rows ON user_profiles TO aura_app
    USING (coalesce(current_setting('aura.person', true), '') IN ('', subject))
    WITH CHECK (coalesce(current_setting('aura.person', true), '') IN ('', subject));

REVOKE ALL ON user_profiles FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON user_profiles FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON user_profiles FROM authenticated;
    END IF;
END $$;
