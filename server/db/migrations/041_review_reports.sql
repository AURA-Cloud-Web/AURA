-- Students can report what others wrote in Campus Pulse, and admins decide.
--
-- Three reports hide an entry until an admin has read it. `checked_at` says that one has:
-- from then on reports alone no longer hide it.
CREATE TABLE IF NOT EXISTS campus_reports (
    kind          TEXT NOT NULL CHECK (kind IN ('review', 'issue')),
    item_id       BIGINT NOT NULL,
    reporter_hash CHAR(64) NOT NULL,
    reason        TEXT NOT NULL CHECK (reason IN ('person', 'rude', 'untrue')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, item_id, reporter_hash)
);

ALTER TABLE campus_reviews ADD COLUMN IF NOT EXISTS checked_at TIMESTAMPTZ;
ALTER TABLE campus_hostel_issues ADD COLUMN IF NOT EXISTS checked_at TIMESTAMPTZ;
ALTER TABLE campus_hostel_issues DROP CONSTRAINT IF EXISTS campus_hostel_issues_status_check;
ALTER TABLE campus_hostel_issues ADD CONSTRAINT campus_hostel_issues_status_check
    CHECK (status IN ('open', 'resolved', 'expired', 'hidden'));

GRANT SELECT, INSERT, DELETE ON campus_reports TO aura_app;

ALTER TABLE campus_reports ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS aura_app_access ON campus_reports;
CREATE POLICY aura_app_access ON campus_reports TO aura_app USING (true) WITH CHECK (true);

REVOKE ALL ON campus_reports FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON campus_reports FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON campus_reports FROM authenticated;
    END IF;
END $$;
