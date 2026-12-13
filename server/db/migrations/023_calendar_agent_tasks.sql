-- Phase 2 Calendar Agent stateful task persistence, plan-revision confirmation
-- binding, and idempotent action execution receipts.

CREATE TABLE IF NOT EXISTS gcal_agent_tasks (
    task_id              TEXT PRIMARY KEY,
    erp_id               TEXT NOT NULL,
    thread_id            TEXT,
    intent               TEXT NOT NULL,
    objective            TEXT NOT NULL,
    status               TEXT NOT NULL,
    current_revision     INTEGER NOT NULL DEFAULT 1,
    plan_hash            TEXT NOT NULL,
    current_plan         JSONB NOT NULL,
    previous_plan        JSONB,
    confirmation_status  TEXT NOT NULL DEFAULT 'NOT_REQUIRED',
    confirmed_revision   INTEGER,
    confirmed_plan_hash  TEXT,
    confirmed_at         TIMESTAMPTZ,
    context_fingerprint  TEXT,
    execution_results    JSONB NOT NULL DEFAULT '[]'::jsonb,
    event_refs           JSONB NOT NULL DEFAULT '[]'::jsonb,
    last_verified_at     TIMESTAMPTZ,
    expires_at           TIMESTAMPTZ NOT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gcal_agent_tasks_erp_thread
    ON gcal_agent_tasks (erp_id, thread_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_gcal_agent_tasks_erp_status_exp
    ON gcal_agent_tasks (erp_id, status, expires_at);

CREATE TABLE IF NOT EXISTS gcal_agent_action_receipts (
    idempotency_key      TEXT PRIMARY KEY,
    task_id              TEXT NOT NULL REFERENCES gcal_agent_tasks(task_id) ON DELETE CASCADE,
    erp_id               TEXT NOT NULL,
    action_id            TEXT NOT NULL,
    action_type          TEXT NOT NULL,
    status               TEXT NOT NULL,
    calendar_id          TEXT,
    google_event_id      TEXT,
    etag                 TEXT,
    verification_status  TEXT,
    result_payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gcal_agent_receipts_task
    ON gcal_agent_action_receipts (task_id, action_id);

CREATE INDEX IF NOT EXISTS idx_gcal_agent_receipts_erp_event
    ON gcal_agent_action_receipts (erp_id, google_event_id);

GRANT SELECT, INSERT, UPDATE, DELETE ON gcal_agent_tasks, gcal_agent_action_receipts TO aura_app;

DO $$
DECLARE grantee text;
BEGIN
    FOREACH grantee IN ARRAY ARRAY['PUBLIC', 'anon', 'authenticated'] LOOP
        IF grantee = 'PUBLIC' OR EXISTS (SELECT FROM pg_roles WHERE rolname = grantee) THEN
            EXECUTE 'REVOKE ALL ON gcal_agent_tasks, gcal_agent_action_receipts FROM ' || grantee;
        END IF;
    END LOOP;
END $$;
