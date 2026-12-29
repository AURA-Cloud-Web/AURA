-- What admins changed: who may do what, shared API keys, feature switches.
--
-- Rows are only ever added. Each one carries a keyed hash of itself and of the row before it
-- (see api/admin_log.py), so a row that was edited, removed or slipped in later is found even
-- if it was done here in the database, past the triggers below.
CREATE TABLE IF NOT EXISTS admin_changes (
    id         BIGINT PRIMARY KEY,          -- 1, 2, 3 with no gaps
    at         TIMESTAMPTZ NOT NULL,
    actor      TEXT NOT NULL,               -- erp_id of the admin
    action     TEXT NOT NULL,
    target     TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '',
    key_name   TEXT NOT NULL,               -- which server secret made the hash, not the secret
    hash       TEXT NOT NULL
);

CREATE OR REPLACE FUNCTION admin_changes_are_final() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'admin_changes only takes new rows';
END $$;

DROP TRIGGER IF EXISTS admin_changes_no_edit ON admin_changes;
CREATE TRIGGER admin_changes_no_edit BEFORE UPDATE OR DELETE ON admin_changes
    FOR EACH ROW EXECUTE FUNCTION admin_changes_are_final();
DROP TRIGGER IF EXISTS admin_changes_no_truncate ON admin_changes;
CREATE TRIGGER admin_changes_no_truncate BEFORE TRUNCATE ON admin_changes
    FOR EACH STATEMENT EXECUTE FUNCTION admin_changes_are_final();

GRANT SELECT, INSERT ON admin_changes TO aura_app;

ALTER TABLE admin_changes ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS aura_app_access ON admin_changes;
CREATE POLICY aura_app_access ON admin_changes TO aura_app USING (true) WITH CHECK (true);

REVOKE ALL ON admin_changes FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON admin_changes FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON admin_changes FROM authenticated;
    END IF;
END $$;
