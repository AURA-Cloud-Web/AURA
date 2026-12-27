-- Features an admin switched on or off while AURA was running. A feature without a row is on.
-- The list of features is in code: pipeline/feature_switches.py.
CREATE TABLE IF NOT EXISTS feature_switches (
    name        TEXT PRIMARY KEY,
    is_on       BOOLEAN NOT NULL,
    changed_by  TEXT NOT NULL,
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, UPDATE, DELETE ON feature_switches TO aura_app;

ALTER TABLE feature_switches ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS aura_app_access ON feature_switches;
CREATE POLICY aura_app_access ON feature_switches TO aura_app USING (true) WITH CHECK (true);

REVOKE ALL ON feature_switches FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON feature_switches FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON feature_switches FROM authenticated;
    END IF;
END $$;
