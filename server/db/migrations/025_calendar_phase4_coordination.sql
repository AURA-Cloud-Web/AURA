-- Phase 4 University-Wide Calendar Intelligence & Multi-User Coordination:
-- Configurable booking policies, faculty availability rules, appointments/group
-- meetings with btree_gist double-booking exclusion, shared university events,
-- append-only booking audit log, and retryable notifications.

DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS btree_gist;
EXCEPTION
    WHEN insufficient_privilege OR undefined_file THEN
        NULL;
END $$;

CREATE TABLE IF NOT EXISTS gcal_booking_policies (
    policy_scope                 TEXT PRIMARY KEY,
    scope_type                   TEXT NOT NULL CHECK (scope_type IN ('university', 'department', 'faculty')),
    scope_id                     TEXT NOT NULL,
    working_days                 JSONB NOT NULL DEFAULT '["mon","tue","wed","thu","fri"]'::jsonb,
    work_start_hhmm              TEXT NOT NULL DEFAULT '09:00',
    work_end_hhmm                TEXT NOT NULL DEFAULT '18:00',
    timezone                     TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    min_duration_minutes         INTEGER NOT NULL DEFAULT 15 CHECK (min_duration_minutes BETWEEN 5 AND 480),
    max_duration_minutes         INTEGER NOT NULL DEFAULT 120 CHECK (max_duration_minutes BETWEEN 15 AND 480),
    default_duration_minutes     INTEGER NOT NULL DEFAULT 30 CHECK (default_duration_minutes BETWEEN 15 AND 480),
    slot_step_minutes            INTEGER NOT NULL DEFAULT 15 CHECK (slot_step_minutes BETWEEN 5 AND 120),
    min_notice_minutes           INTEGER NOT NULL DEFAULT 60 CHECK (min_notice_minutes >= 0),
    max_horizon_days             INTEGER NOT NULL DEFAULT 30 CHECK (max_horizon_days BETWEEN 1 AND 365),
    buffer_minutes               INTEGER NOT NULL DEFAULT 10 CHECK (buffer_minutes BETWEEN 0 AND 120),
    cancellation_cutoff_minutes  INTEGER NOT NULL DEFAULT 60 CHECK (cancellation_cutoff_minutes >= 0),
    require_faculty_approval     BOOLEAN NOT NULL DEFAULT TRUE,
    auto_confirm_office_hours    BOOLEAN NOT NULL DEFAULT FALSE,
    allowed_booking_types        JSONB NOT NULL DEFAULT '["faculty_appointment","office_hours","group_meeting","advising"]'::jsonb,
    allowed_departments          JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_by_erp_id            TEXT,
    created_at                   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gcal_booking_policies_scope
    ON gcal_booking_policies (scope_type, scope_id);

CREATE TABLE IF NOT EXISTS gcal_faculty_availability_rules (
    rule_id                    TEXT PRIMARY KEY,
    faculty_erp_id             TEXT NOT NULL,
    rule_kind                  TEXT NOT NULL CHECK (rule_kind IN ('recurring_office_hours', 'one_time_available', 'unavailable_block')),
    day_of_week                SMALLINT CHECK (day_of_week IS NULL OR day_of_week BETWEEN 0 AND 6),
    specific_date              DATE,
    start_time                 TEXT NOT NULL,
    end_time                   TEXT NOT NULL,
    timezone                   TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    location                   TEXT,
    meeting_mode               TEXT NOT NULL DEFAULT 'either' CHECK (meeting_mode IN ('in_person', 'online', 'either')),
    slot_duration_minutes      INTEGER NOT NULL DEFAULT 30 CHECK (slot_duration_minutes BETWEEN 10 AND 240),
    min_notice_minutes         INTEGER CHECK (min_notice_minutes IS NULL OR min_notice_minutes >= 0),
    max_horizon_days           INTEGER CHECK (max_horizon_days IS NULL OR max_horizon_days BETWEEN 1 AND 365),
    buffer_minutes             INTEGER CHECK (buffer_minutes IS NULL OR buffer_minutes BETWEEN 0 AND 120),
    auto_confirm_office_hours  BOOLEAN NOT NULL DEFAULT FALSE,
    effective_from             DATE,
    effective_until            DATE,
    note                       TEXT,
    is_active                  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                 TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gcal_fac_avail_rules_erp
    ON gcal_faculty_availability_rules (faculty_erp_id, is_active, rule_kind);

CREATE TABLE IF NOT EXISTS gcal_appointments (
    booking_id                   TEXT PRIMARY KEY,
    booking_type                 TEXT NOT NULL CHECK (booking_type IN ('faculty_appointment', 'office_hours', 'group_meeting', 'advising')),
    organizer_erp_id             TEXT NOT NULL,
    host_erp_id                  TEXT,
    title                        TEXT NOT NULL,
    description                  TEXT,
    location                     TEXT,
    meeting_link                 TEXT,
    create_meet_link             BOOLEAN NOT NULL DEFAULT FALSE,
    start_at                     TIMESTAMPTZ NOT NULL,
    end_at                       TIMESTAMPTZ NOT NULL,
    timezone                     TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    status                       TEXT NOT NULL DEFAULT 'PROPOSED'
                                     CHECK (status IN (
                                         'PROPOSED',
                                         'PENDING_CONFIRMATION',
                                         'CONFIRMING',
                                         'CONFIRMED',
                                         'RESCHEDULED',
                                         'CANCELLED',
                                         'COMPLETED',
                                         'FAILED',
                                         'EXPIRED'
                                     )),
    revision                     INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    idempotency_key              TEXT UNIQUE,
    task_id                      TEXT REFERENCES gcal_agent_tasks(task_id) ON DELETE SET NULL,
    google_calendar_id           TEXT,
    google_event_id              TEXT,
    google_etag                  TEXT,
    calendar_write_owner_erp_id  TEXT,
    verification_status          TEXT NOT NULL DEFAULT 'unverified'
                                     CHECK (verification_status IN ('unverified', 'verified', 'mismatch', 'failed', 'local_only')),
    last_verified_at             TIMESTAMPTZ,
    expires_at                   TIMESTAMPTZ,
    cancelled_at                 TIMESTAMPTZ,
    cancellation_reason          TEXT,
    metadata                     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at                   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                   TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (end_at > start_at)
);

CREATE INDEX IF NOT EXISTS idx_gcal_appointments_org
    ON gcal_appointments (organizer_erp_id, status, start_at);

CREATE INDEX IF NOT EXISTS idx_gcal_appointments_host
    ON gcal_appointments (host_erp_id, status, start_at);

CREATE INDEX IF NOT EXISTS idx_gcal_appointments_time
    ON gcal_appointments (start_at, end_at);

CREATE TABLE IF NOT EXISTS gcal_appointment_participants (
    booking_id          TEXT NOT NULL REFERENCES gcal_appointments(booking_id) ON DELETE CASCADE,
    participant_erp_id  TEXT NOT NULL,
    participant_email   TEXT,
    display_name        TEXT,
    participant_role    TEXT NOT NULL CHECK (participant_role IN ('organizer', 'host', 'required', 'optional')),
    is_required         BOOLEAN NOT NULL DEFAULT TRUE,
    rsvp_status         TEXT NOT NULL DEFAULT 'pending'
                            CHECK (rsvp_status IN ('pending', 'accepted', 'declined', 'tentative', 'cancelled')),
    start_at            TIMESTAMPTZ NOT NULL,
    end_at              TIMESTAMPTZ NOT NULL,
    active_status       TEXT NOT NULL DEFAULT 'PROPOSED'
                            CHECK (active_status IN (
                                'PROPOSED',
                                'PENDING_CONFIRMATION',
                                'CONFIRMING',
                                'CONFIRMED',
                                'RESCHEDULED',
                                'CANCELLED',
                                'COMPLETED',
                                'FAILED',
                                'EXPIRED'
                            )),
    responded_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (booking_id, participant_erp_id),
    CHECK (end_at > start_at)
);

CREATE INDEX IF NOT EXISTS idx_gcal_appt_participants_window
    ON gcal_appointment_participants (participant_erp_id, start_at, end_at);

CREATE INDEX IF NOT EXISTS idx_gcal_appt_participants_active
    ON gcal_appointment_participants (participant_erp_id, active_status, start_at);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'btree_gist')
       AND NOT EXISTS (
           SELECT 1 FROM pg_constraint
           WHERE conname = 'excl_gcal_appointment_participants_active_slot'
       ) THEN
        ALTER TABLE gcal_appointment_participants
            ADD CONSTRAINT excl_gcal_appointment_participants_active_slot
            EXCLUDE USING gist (
                participant_erp_id WITH =,
                tstzrange(start_at, end_at, '[)') WITH &&
            )
            WHERE (active_status IN ('PENDING_CONFIRMATION', 'CONFIRMING', 'CONFIRMED', 'RESCHEDULED'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS gcal_shared_events (
    event_id          TEXT PRIMARY KEY,
    title             TEXT NOT NULL,
    description       TEXT,
    event_type        TEXT NOT NULL DEFAULT 'seminar'
                          CHECK (event_type IN (
                              'seminar',
                              'club_meeting',
                              'project_meeting',
                              'office_hours',
                              'academic_event',
                              'student_group',
                              'workshop',
                              'committee_meeting'
                          )),
    visibility_scope  TEXT NOT NULL DEFAULT 'university'
                          CHECK (visibility_scope IN ('university', 'department', 'cohort', 'invite_only')),
    department        TEXT,
    target_year       SMALLINT,
    target_sem        SMALLINT,
    target_sec        TEXT,
    organizer_erp_id  TEXT NOT NULL,
    organizer_name    TEXT,
    location          TEXT,
    meeting_link      TEXT,
    start_at          TIMESTAMPTZ NOT NULL,
    end_at            TIMESTAMPTZ NOT NULL,
    timezone          TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    max_participants  INTEGER CHECK (max_participants IS NULL OR max_participants >= 1),
    status            TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'UPDATED', 'CANCELLED')),
    google_event_id   TEXT,
    metadata          JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (end_at > start_at)
);

CREATE INDEX IF NOT EXISTS idx_gcal_shared_events_scope_time
    ON gcal_shared_events (status, visibility_scope, start_at);

CREATE TABLE IF NOT EXISTS gcal_shared_event_rsvps (
    event_id         TEXT NOT NULL REFERENCES gcal_shared_events(event_id) ON DELETE CASCADE,
    erp_id           TEXT NOT NULL,
    rsvp_status      TEXT NOT NULL DEFAULT 'going' CHECK (rsvp_status IN ('going', 'interested', 'declined')),
    google_event_id  TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (event_id, erp_id)
);

CREATE INDEX IF NOT EXISTS idx_gcal_shared_event_rsvps_erp
    ON gcal_shared_event_rsvps (erp_id, rsvp_status);

CREATE TABLE IF NOT EXISTS gcal_appointment_audit_log (
    id            BIGSERIAL PRIMARY KEY,
    booking_id    TEXT NOT NULL,
    actor_erp_id  TEXT NOT NULL,
    action        TEXT NOT NULL,
    from_status   TEXT,
    to_status     TEXT,
    revision      INTEGER,
    reason        TEXT,
    detail        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gcal_appt_audit_booking
    ON gcal_appointment_audit_log (booking_id, created_at DESC);

CREATE TABLE IF NOT EXISTS gcal_notifications (
    notification_id  TEXT PRIMARY KEY,
    erp_id           TEXT NOT NULL,
    booking_id       TEXT REFERENCES gcal_appointments(booking_id) ON DELETE CASCADE,
    goal_id          TEXT REFERENCES gcal_scheduling_goals(goal_id) ON DELETE CASCADE,
    shared_event_id  TEXT REFERENCES gcal_shared_events(event_id) ON DELETE CASCADE,
    kind             TEXT NOT NULL,
    severity         TEXT NOT NULL DEFAULT 'info'
                         CHECK (severity IN ('info', 'warning', 'critical', 'success')),
    title            TEXT NOT NULL,
    body             TEXT NOT NULL,
    payload          JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key  TEXT NOT NULL UNIQUE,
    delivery_status  TEXT NOT NULL DEFAULT 'PENDING'
                         CHECK (delivery_status IN ('PENDING', 'DELIVERED', 'RETRYING', 'FAILED', 'IN_APP_ONLY')),
    attempt          INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    next_retry_at    TIMESTAMPTZ,
    last_error       TEXT,
    read_at          TIMESTAMPTZ,
    pushed_at        TIMESTAMPTZ,
    verified_at      TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gcal_notifications_erp_created
    ON gcal_notifications (erp_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_gcal_notifications_retry
    ON gcal_notifications (delivery_status, next_retry_at)
    WHERE delivery_status IN ('PENDING', 'RETRYING');

GRANT SELECT, INSERT, UPDATE, DELETE ON
    gcal_booking_policies,
    gcal_faculty_availability_rules,
    gcal_appointments,
    gcal_appointment_participants,
    gcal_shared_events,
    gcal_shared_event_rsvps,
    gcal_notifications
TO aura_app;

GRANT SELECT, INSERT ON gcal_appointment_audit_log TO aura_app;
REVOKE UPDATE, DELETE ON gcal_appointment_audit_log FROM aura_app;
GRANT USAGE, SELECT ON SEQUENCE gcal_appointment_audit_log_id_seq TO aura_app;

DO $$
DECLARE grantee text;
BEGIN
    FOREACH grantee IN ARRAY ARRAY['PUBLIC', 'anon', 'authenticated'] LOOP
        IF grantee = 'PUBLIC' OR EXISTS (SELECT FROM pg_roles WHERE rolname = grantee) THEN
            EXECUTE 'REVOKE ALL ON gcal_booking_policies, gcal_faculty_availability_rules, gcal_appointments, gcal_appointment_participants, gcal_shared_events, gcal_shared_event_rsvps, gcal_appointment_audit_log, gcal_notifications FROM ' || grantee;
            EXECUTE 'REVOKE ALL ON SEQUENCE gcal_appointment_audit_log_id_seq FROM ' || grantee;
        END IF;
    END LOOP;
END $$;
