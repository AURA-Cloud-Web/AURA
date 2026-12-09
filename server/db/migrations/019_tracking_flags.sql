CREATE TABLE IF NOT EXISTS user_tracking_flags (
    erp_id TEXT PRIMARY KEY REFERENCES user_identity_map(erp_id) ON DELETE CASCADE,
    flags JSONB NOT NULL CHECK (jsonb_typeof(flags) = 'object')
);

GRANT SELECT, INSERT, UPDATE, DELETE ON user_tracking_flags TO aura_app;
REVOKE ALL ON user_tracking_flags FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON user_tracking_flags FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON user_tracking_flags FROM authenticated;
    END IF;
END
$$;
