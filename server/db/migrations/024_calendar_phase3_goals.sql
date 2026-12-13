-- Phase 3 Calendar Autonomous Scheduling Preferences, Goals, Revisions,
-- Background Monitoring Jobs, and Goal Notifications.

CREATE TABLE IF NOT EXISTS gcal_scheduling_preferences (
    erp_id                     TEXT PRIMARY KEY,
    preferred_days             JSONB NOT NULL DEFAULT '["mon","tue","wed","thu","fri","sat"]'::jsonb,
    preferred_windows          JSONB NOT NULL DEFAULT '[]'::jsonb,
    morning_evening_bias       TEXT NOT NULL DEFAULT 'balanced'
                                   CHECK (morning_evening_bias IN ('morning', 'afternoon', 'evening', 'balanced')),
    min_break_minutes          INTEGER NOT NULL DEFAULT 15
                                   CHECK (min_break_minutes BETWEEN 0 AND 180),
    max_daily_study_minutes    INTEGER NOT NULL DEFAULT 240
                                   CHECK (max_daily_study_minutes BETWEEN 15 AND 720),
    preferred_session_minutes  INTEGER NOT NULL DEFAULT 60
                                   CHECK (preferred_session_minutes BETWEEN 15 AND 360),
    max_sessions_per_day       INTEGER NOT NULL DEFAULT 3
                                   CHECK (max_sessions_per_day BETWEEN 1 AND 12),
    avoid_late_night           BOOLEAN NOT NULL DEFAULT TRUE,
    late_night_cutoff_hour     SMALLINT NOT NULL DEFAULT 22
                                   CHECK (late_night_cutoff_hour BETWEEN 0 AND 23),
    lecture_buffer_minutes     INTEGER NOT NULL DEFAULT 15
                                   CHECK (lecture_buffer_minutes BETWEEN 0 AND 120),
    exam_priority_weight       REAL NOT NULL DEFAULT 1.5
                                   CHECK (exam_priority_weight >= 0.5 AND exam_priority_weight <= 5.0),
    blocked_windows            JSONB NOT NULL DEFAULT '[]'::jsonb,
    learned_overrides_json     JSONB NOT NULL DEFAULT '{}'::jsonb,
    automation_level           SMALLINT NOT NULL DEFAULT 0
                                   CHECK (automation_level BETWEEN 0 AND 3),
    automation_disabled        BOOLEAN NOT NULL DEFAULT FALSE,
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                 TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gcal_scheduling_goals (
    goal_id              TEXT PRIMARY KEY,
    erp_id               TEXT NOT NULL,
    title                TEXT NOT NULL,
    description          TEXT,
    goal_type            TEXT NOT NULL DEFAULT 'study',
    subject              TEXT,
    start_date           DATE,
    deadline_at          TIMESTAMPTZ,
    target_minutes       INTEGER NOT NULL CHECK (target_minutes >= 15),
    target_sessions      INTEGER CHECK (target_sessions IS NULL OR target_sessions >= 1),
    completed_minutes    INTEGER NOT NULL DEFAULT 0 CHECK (completed_minutes >= 0),
    scheduled_minutes    INTEGER NOT NULL DEFAULT 0 CHECK (scheduled_minutes >= 0),
    priority             SMALLINT NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
    constraints_json     JSONB NOT NULL DEFAULT '{}'::jsonb,
    automation_level     SMALLINT NOT NULL DEFAULT 0 CHECK (automation_level BETWEEN 0 AND 3),
    status               TEXT NOT NULL DEFAULT 'ACTIVE'
                             CHECK (status IN ('ACTIVE', 'PAUSED', 'COMPLETED', 'EXPIRED', 'CANCELLED', 'BLOCKED')),
    active_task_id       TEXT REFERENCES gcal_agent_tasks(task_id) ON DELETE SET NULL,
    current_revision     INTEGER NOT NULL DEFAULT 1 CHECK (current_revision >= 1),
    context_fingerprint  TEXT,
    event_refs           JSONB NOT NULL DEFAULT '[]'::jsonb,
    decision_metadata    JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_evaluated_at    TIMESTAMPTZ,
    next_evaluation_at   TIMESTAMPTZ,
    last_replan_at       TIMESTAMPTZ,
    cooldown_until       TIMESTAMPTZ,
    replan_count         INTEGER NOT NULL DEFAULT 0 CHECK (replan_count >= 0),
    expires_at           TIMESTAMPTZ NOT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gcal_scheduling_goals_erp_status
    ON gcal_scheduling_goals (erp_id, status);

CREATE INDEX IF NOT EXISTS idx_gcal_scheduling_goals_next_eval
    ON gcal_scheduling_goals (next_evaluation_at)
    WHERE status = 'ACTIVE';

CREATE TABLE IF NOT EXISTS gcal_goal_revisions (
    id                 BIGSERIAL PRIMARY KEY,
    goal_id            TEXT NOT NULL REFERENCES gcal_scheduling_goals(goal_id) ON DELETE CASCADE,
    erp_id             TEXT NOT NULL,
    revision           INTEGER NOT NULL CHECK (revision >= 1),
    trigger_type       TEXT NOT NULL,
    status             TEXT NOT NULL,
    reason_summary     TEXT,
    decision_metadata  JSONB NOT NULL DEFAULT '{}'::jsonb,
    plan_snapshot      JSONB NOT NULL DEFAULT '{}'::jsonb,
    approval_status    TEXT NOT NULL DEFAULT 'NOT_REQUIRED'
                           CHECK (approval_status IN ('NOT_REQUIRED', 'PENDING', 'APPROVED', 'REJECTED', 'EXPIRED')),
    approved_at        TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (goal_id, revision)
);

CREATE INDEX IF NOT EXISTS idx_gcal_goal_revisions_erp_goal
    ON gcal_goal_revisions (erp_id, goal_id, revision DESC);

CREATE TABLE IF NOT EXISTS gcal_monitoring_jobs (
    job_id           TEXT PRIMARY KEY,
    goal_id          TEXT NOT NULL REFERENCES gcal_scheduling_goals(goal_id) ON DELETE CASCADE,
    erp_id           TEXT NOT NULL,
    trigger_type     TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'PENDING'
                         CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED')),
    idempotency_key  TEXT NOT NULL UNIQUE,
    attempt          INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    next_run_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_until     TIMESTAMPTZ,
    heartbeat_at     TIMESTAMPTZ,
    last_error       TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gcal_monitoring_jobs_due
    ON gcal_monitoring_jobs (status, next_run_at, locked_until);

CREATE TABLE IF NOT EXISTS gcal_goal_notifications (
    notification_id  TEXT PRIMARY KEY,
    erp_id           TEXT NOT NULL,
    goal_id          TEXT REFERENCES gcal_scheduling_goals(goal_id) ON DELETE CASCADE,
    kind             TEXT NOT NULL,
    severity         TEXT NOT NULL DEFAULT 'info'
                         CHECK (severity IN ('info', 'warning', 'critical', 'success')),
    title            TEXT NOT NULL,
    body             TEXT NOT NULL,
    payload          JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key  TEXT NOT NULL UNIQUE,
    read_at          TIMESTAMPTZ,
    pushed_at        TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gcal_goal_notifications_erp_created
    ON gcal_goal_notifications (erp_id, created_at DESC);

GRANT SELECT, INSERT, UPDATE, DELETE ON
    gcal_scheduling_preferences,
    gcal_scheduling_goals,
    gcal_goal_revisions,
    gcal_monitoring_jobs,
    gcal_goal_notifications
TO aura_app;

GRANT USAGE, SELECT ON SEQUENCE gcal_goal_revisions_id_seq TO aura_app;

DO $$
DECLARE grantee text;
BEGIN
    FOREACH grantee IN ARRAY ARRAY['PUBLIC', 'anon', 'authenticated'] LOOP
        IF grantee = 'PUBLIC' OR EXISTS (SELECT FROM pg_roles WHERE rolname = grantee) THEN
            EXECUTE 'REVOKE ALL ON gcal_scheduling_preferences, gcal_scheduling_goals, gcal_goal_revisions, gcal_monitoring_jobs, gcal_goal_notifications FROM ' || grantee;
            EXECUTE 'REVOKE ALL ON SEQUENCE gcal_goal_revisions_id_seq FROM ' || grantee;
        END IF;
    END LOOP;
END $$;
