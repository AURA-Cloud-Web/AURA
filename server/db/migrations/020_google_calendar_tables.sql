-- Durable Google Calendar OAuth token vault, synced event map, sync jobs,
-- retry queue, DLQ, and audit log (replaces ephemeral SQLite on Render).

CREATE TABLE IF NOT EXISTS gcal_tokens (
    erp_id                TEXT PRIMARY KEY,
    encrypted_blob        BYTEA NOT NULL,
    scope                 TEXT NOT NULL DEFAULT 'https://www.googleapis.com/auth/calendar.readonly',
    linked_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    preferred_calendar_id TEXT NOT NULL DEFAULT 'primary',
    preferred_timezone    TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    sync_policy           TEXT NOT NULL DEFAULT 'overwrite',
    reminder_minutes      TEXT NOT NULL DEFAULT '30,10',
    exam_calendar_id      TEXT
);

CREATE TABLE IF NOT EXISTS gcal_synced_events (
    erp_id          TEXT NOT NULL,
    slot_key        TEXT NOT NULL,
    google_event_id TEXT NOT NULL,
    calendar_id     TEXT NOT NULL DEFAULT 'primary',
    slot_hash       TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (erp_id, slot_key)
);

CREATE TABLE IF NOT EXISTS gcal_sync_jobs (
    job_id       TEXT PRIMARY KEY,
    erp_id       TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'PENDING',
    scope        TEXT NOT NULL DEFAULT 'full',
    subject_code TEXT,
    triggered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at   TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created      INTEGER NOT NULL DEFAULT 0,
    updated      INTEGER NOT NULL DEFAULT 0,
    skipped      INTEGER NOT NULL DEFAULT 0,
    removed      INTEGER NOT NULL DEFAULT 0,
    errors       JSONB NOT NULL DEFAULT '[]'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_gcal_sync_jobs_erp ON gcal_sync_jobs(erp_id, triggered_at DESC);

CREATE TABLE IF NOT EXISTS gcal_retry_queue (
    id          BIGSERIAL PRIMARY KEY,
    erp_id      TEXT NOT NULL,
    slot_key    TEXT NOT NULL,
    payload     JSONB NOT NULL,
    attempt     INTEGER NOT NULL DEFAULT 0,
    next_retry  TIMESTAMPTZ NOT NULL,
    last_error  TEXT,
    UNIQUE (erp_id, slot_key)
);

CREATE TABLE IF NOT EXISTS gcal_dlq (
    id          BIGSERIAL PRIMARY KEY,
    erp_id      TEXT NOT NULL,
    slot_key    TEXT NOT NULL,
    payload     JSONB NOT NULL,
    attempts    INTEGER NOT NULL,
    last_error  TEXT,
    failed_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gcal_audit_log (
    id      BIGSERIAL PRIMARY KEY,
    erp_id  TEXT NOT NULL,
    action  TEXT NOT NULL,
    status  TEXT NOT NULL,
    detail  JSONB,
    ts      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_gcal_audit_erp ON gcal_audit_log(erp_id, ts DESC);

GRANT SELECT, INSERT, UPDATE, DELETE ON gcal_tokens, gcal_synced_events, gcal_sync_jobs, gcal_retry_queue, gcal_dlq TO aura_app;
GRANT SELECT, INSERT ON gcal_audit_log TO aura_app;
GRANT USAGE, SELECT ON SEQUENCE gcal_retry_queue_id_seq, gcal_dlq_id_seq, gcal_audit_log_id_seq TO aura_app;
DO $$
DECLARE grantee text;
BEGIN
    FOREACH grantee IN ARRAY ARRAY['PUBLIC','anon','authenticated'] LOOP
        IF grantee = 'PUBLIC' OR EXISTS (SELECT FROM pg_roles WHERE rolname = grantee) THEN
            EXECUTE 'REVOKE ALL ON gcal_tokens, gcal_synced_events, gcal_sync_jobs, gcal_retry_queue, gcal_dlq, gcal_audit_log FROM ' || grantee;
        END IF;
    END LOOP;
END $$;
