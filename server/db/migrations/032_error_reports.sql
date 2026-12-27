-- Errors AURA noticed by itself: one row per kind of error, however often it happens.
-- Holds where the code failed, never what a person typed. See api/error_tracking.py, which
-- also keeps this to the 500 newest rows of the last 30 days.
CREATE TABLE IF NOT EXISTS error_reports (
    fingerprint      TEXT PRIMARY KEY,
    source           TEXT NOT NULL CHECK (source IN ('server', 'site', 'browser')),
    kind             TEXT NOT NULL,
    message          TEXT NOT NULL,
    location         TEXT NOT NULL,
    stack            TEXT NOT NULL,
    occurrences      BIGINT NOT NULL DEFAULT 1,
    first_seen       TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen        TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_request_id  TEXT,
    resolved_at      TIMESTAMPTZ,       -- cleared when it happens again
    resolved_by      TEXT
);

CREATE INDEX IF NOT EXISTS idx_error_reports_last_seen ON error_reports (last_seen DESC);

GRANT SELECT, INSERT, UPDATE, DELETE ON error_reports TO aura_app;

ALTER TABLE error_reports ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS aura_app_access ON error_reports;
CREATE POLICY aura_app_access ON error_reports TO aura_app USING (true) WITH CHECK (true);

REVOKE ALL ON error_reports FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON error_reports FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON error_reports FROM authenticated;
    END IF;
END $$;
