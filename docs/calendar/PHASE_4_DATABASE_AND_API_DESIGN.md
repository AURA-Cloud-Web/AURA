# Phase 4 Database Schema, REST/SSE API & MCP Design

This document describes the persisted database schema, Pydantic validation models, FastAPI REST and Server-Sent Events (SSE) endpoints, Next.js BFF proxies, and FastMCP tool surface implemented for Phase 4 multi-user calendar coordination in AURA.

---

## 1. Database Schema (`025_calendar_phase4_coordination.sql`)

Migration [`025_calendar_phase4_coordination.sql`](file:///Users/meetvirugama/AURA/server/db/migrations/025_calendar_phase4_coordination.sql) introduces 8 PostgreSQL tables (mirrored in SQLite inside [`booking_store.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/booking_store.py#L205-L389) for isolated local tests) alongside links to [`001_auth_schema.sql`](file:///Users/meetvirugama/AURA/server/db/migrations/001_auth_schema.sql), [`023_calendar_agent_tasks.sql`](file:///Users/meetvirugama/AURA/server/db/migrations/023_calendar_agent_tasks.sql), and [`024_calendar_phase3_goals.sql`](file:///Users/meetvirugama/AURA/server/db/migrations/024_calendar_phase3_goals.sql).

### 1.1 Entity-Relationship Diagram

```mermaid
erDiagram
    user_identity_map {
        uuid id PK
        text email UK
        text erp_id UK
        text role
        text dept
        boolean is_active
        timestamptz created_at
    }

    gcal_agent_tasks {
        text task_id PK
        text erp_id
        text intent
        text status
        int current_revision
        text plan_hash
        text confirmation_status
        timestamptz expires_at
    }

    gcal_scheduling_goals {
        text goal_id PK
        text erp_id
        text title
        text status
        text active_task_id FK
        int current_revision
        timestamptz expires_at
    }

    gcal_booking_policies {
        text policy_scope PK
        text scope_type
        text scope_id
        jsonb working_days
        text work_start_hhmm
        text work_end_hhmm
        text timezone
        int min_duration_minutes
        int max_duration_minutes
        int default_duration_minutes
        int slot_step_minutes
        int min_notice_minutes
        int max_horizon_days
        int buffer_minutes
        int cancellation_cutoff_minutes
        boolean require_faculty_approval
        boolean auto_confirm_office_hours
        jsonb allowed_booking_types
        jsonb allowed_departments
        text updated_by_erp_id
        timestamptz created_at
        timestamptz updated_at
    }

    gcal_faculty_availability_rules {
        text rule_id PK
        text faculty_erp_id
        text rule_kind
        smallint day_of_week
        date specific_date
        text start_time
        text end_time
        text timezone
        text location
        text meeting_mode
        int slot_duration_minutes
        int min_notice_minutes
        int max_horizon_days
        int buffer_minutes
        boolean auto_confirm_office_hours
        date effective_from
        date effective_until
        text note
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    gcal_appointments {
        text booking_id PK
        text booking_type
        text organizer_erp_id
        text host_erp_id
        text title
        text description
        text location
        text meeting_link
        boolean create_meet_link
        timestamptz start_at
        timestamptz end_at
        text timezone
        text status
        int revision
        text idempotency_key UK
        text task_id FK
        text google_calendar_id
        text google_event_id
        text google_etag
        text calendar_write_owner_erp_id
        text verification_status
        timestamptz last_verified_at
        timestamptz expires_at
        timestamptz cancelled_at
        text cancellation_reason
        jsonb metadata
        timestamptz created_at
        timestamptz updated_at
    }

    gcal_appointment_participants {
        text booking_id PK,FK
        text participant_erp_id PK
        text participant_email
        text display_name
        text participant_role
        boolean is_required
        text rsvp_status
        timestamptz start_at
        timestamptz end_at
        text active_status
        timestamptz responded_at
        timestamptz created_at
        timestamptz updated_at
    }

    gcal_shared_events {
        text event_id PK
        text title
        text description
        text event_type
        text visibility_scope
        text department
        smallint target_year
        smallint target_sem
        text target_sec
        text organizer_erp_id
        text organizer_name
        text location
        text meeting_link
        timestamptz start_at
        timestamptz end_at
        text timezone
        int max_participants
        text status
        text google_event_id
        jsonb metadata
        timestamptz created_at
        timestamptz updated_at
    }

    gcal_shared_event_rsvps {
        text event_id PK,FK
        text erp_id PK
        text rsvp_status
        text google_event_id
        timestamptz updated_at
    }

    gcal_appointment_audit_log {
        bigint id PK
        text booking_id
        text actor_erp_id
        text action
        text from_status
        text to_status
        int revision
        text reason
        jsonb detail
        timestamptz created_at
    }

    gcal_notifications {
        text notification_id PK
        text erp_id
        text booking_id FK
        text goal_id FK
        text shared_event_id FK
        text kind
        text severity
        text title
        text body
        jsonb payload
        text idempotency_key UK
        text delivery_status
        int attempt
        timestamptz next_retry_at
        text last_error
        timestamptz read_at
        timestamptz pushed_at
        timestamptz verified_at
        timestamptz created_at
        timestamptz updated_at
    }

    gcal_agent_tasks ||--o{ gcal_appointments : "links optional task_id"
    gcal_agent_tasks ||--o{ gcal_scheduling_goals : "backs active_task_id"
    gcal_appointments ||--|{ gcal_appointment_participants : "tracks slot locks"
    gcal_appointments ||--o{ gcal_appointment_audit_log : "logs transitions"
    gcal_appointments ||--o{ gcal_notifications : "emits booking alerts"
    gcal_scheduling_goals ||--o{ gcal_notifications : "emits goal alerts"
    gcal_shared_events ||--o{ gcal_shared_event_rsvps : "collects RSVPs"
    gcal_shared_events ||--o{ gcal_notifications : "emits event alerts"
    user_identity_map ||--o{ gcal_appointments : "identifies organizer/host via erp_id"
    user_identity_map ||--o{ gcal_faculty_availability_rules : "identifies faculty_erp_id"
    user_identity_map ||--o{ gcal_shared_events : "identifies organizer_erp_id"
    user_identity_map ||--o{ gcal_notifications : "identifies recipient erp_id"
```

### 1.2 Constraints, Indexes & Privilege Model

1. **Conditional `btree_gist` Extension & Overlap Exclusion Constraint** ([`025_calendar_phase4_coordination.sql`](file:///Users/meetvirugama/AURA/server/db/migrations/025_calendar_phase4_coordination.sql#L6-L12)):
   - `CREATE EXTENSION IF NOT EXISTS btree_gist;` runs inside a `DO $$ ... EXCEPTION WHEN insufficient_privilege OR undefined_file THEN NULL; END $$;` block so non-superuser environments do not abort migrations if `btree_gist` is already pre-installed or missing privileges.
   - When `pg_extension` confirms `btree_gist` is installed, [`025_calendar_phase4_coordination.sql`](file:///Users/meetvirugama/AURA/server/db/migrations/025_calendar_phase4_coordination.sql#L158-L173) attaches:
     - `CONSTRAINT excl_gcal_appointment_participants_active_slot EXCLUDE USING gist (participant_erp_id WITH =, tstzrange(start_at, end_at, '[)') WITH &&) WHERE (active_status IN ('PENDING_CONFIRMATION', 'CONFIRMING', 'CONFIRMED', 'RESCHEDULED'))`
   - Application-level serialization in [`booking_store.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/booking_store.py#L392-L439) complements this constraint by acquiring deterministic sorted `pg_advisory_xact_lock(hashtextextended('booking_part:' || pid, 0))` per participant and mapping PostgreSQL SQLSTATE `23P01` to `BookingConflictError` (HTTP `409`).
2. **Table Constraints & Uniqueness**:
   - `gcal_booking_policies`: `scope_type` in `('university', 'department', 'faculty')`, bounded duration (`5..480`), horizon (`1..365`), buffer (`0..120`), step (`5..120`), and defaults `require_faculty_approval = TRUE`, `auto_confirm_office_hours = FALSE`.
   - `gcal_faculty_availability_rules`: `rule_kind` in `('recurring_office_hours', 'one_time_available', 'unavailable_block')`, `day_of_week BETWEEN 0 AND 6`, `meeting_mode` in `('in_person', 'online', 'either')`, `slot_duration_minutes BETWEEN 10 AND 240`, `auto_confirm_office_hours = FALSE` default.
   - `gcal_appointments`: `booking_type` in `('faculty_appointment', 'office_hours', 'group_meeting', 'advising')`, `status` in `('PROPOSED', 'PENDING_CONFIRMATION', 'CONFIRMING', 'CONFIRMED', 'RESCHEDULED', 'CANCELLED', 'COMPLETED', 'FAILED', 'EXPIRED')`, `verification_status` in `('unverified', 'verified', 'mismatch', 'failed', 'local_only')`, `UNIQUE (idempotency_key)`, `CHECK (end_at > start_at)`.
   - `gcal_appointment_participants`: composite `PRIMARY KEY (booking_id, participant_erp_id)`, `ON DELETE CASCADE`, `participant_role` in `('organizer', 'host', 'required', 'optional')`, `rsvp_status` in `('pending', 'accepted', 'declined', 'tentative', 'cancelled')`, `CHECK (end_at > start_at)`.
   - `gcal_shared_events`: `event_type` in `('seminar', 'club_meeting', 'project_meeting', 'office_hours', 'academic_event', 'student_group', 'workshop', 'committee_meeting')`, `visibility_scope` in `('university', 'department', 'cohort', 'invite_only')`, `status` in `('ACTIVE', 'UPDATED', 'CANCELLED')`, `max_participants >= 1`, `CHECK (end_at > start_at)`.
   - `gcal_shared_event_rsvps`: composite `PRIMARY KEY (event_id, erp_id)`, `rsvp_status` in `('going', 'interested', 'declined')`.
   - `gcal_notifications`: `severity` in `('info', 'warning', 'critical', 'success')`, `delivery_status` in `('PENDING', 'DELIVERED', 'RETRYING', 'FAILED', 'IN_APP_ONLY')`, `UNIQUE (idempotency_key)`, cascading delete on `booking_id`, `goal_id`, and `shared_event_id`.
3. **Indexes**:
   - `idx_gcal_booking_policies_scope (scope_type, scope_id)`
   - `idx_gcal_fac_avail_rules_erp (faculty_erp_id, is_active, rule_kind)`
   - `idx_gcal_appointments_org (organizer_erp_id, status, start_at)`, `idx_gcal_appointments_host (host_erp_id, status, start_at)`, `idx_gcal_appointments_time (start_at, end_at)`
   - `idx_gcal_appt_participants_window (participant_erp_id, start_at, end_at)`, `idx_gcal_appt_participants_active (participant_erp_id, active_status, start_at)`
   - `idx_gcal_shared_events_scope_time (status, visibility_scope, start_at)`
   - `idx_gcal_shared_event_rsvps_erp (erp_id, rsvp_status)`
   - `idx_gcal_appt_audit_booking (booking_id, created_at DESC)`
   - `idx_gcal_notifications_erp_created (erp_id, created_at DESC)` and partial index `idx_gcal_notifications_retry (delivery_status, next_retry_at) WHERE delivery_status IN ('PENDING', 'RETRYING')`
4. **Least-Privilege Role Grants** ([`025_calendar_phase4_coordination.sql`](file:///Users/meetvirugama/AURA/server/db/migrations/025_calendar_phase4_coordination.sql#L275-L298)):
   - `aura_app` receives `SELECT, INSERT, UPDATE, DELETE` on `gcal_booking_policies`, `gcal_faculty_availability_rules`, `gcal_appointments`, `gcal_appointment_participants`, `gcal_shared_events`, `gcal_shared_event_rsvps`, and `gcal_notifications`.
   - `gcal_appointment_audit_log` is strictly append-only for the application role: `GRANT SELECT, INSERT ON gcal_appointment_audit_log TO aura_app;` paired with `REVOKE UPDATE, DELETE ON gcal_appointment_audit_log FROM aura_app;` and `GRANT USAGE, SELECT ON SEQUENCE gcal_appointment_audit_log_id_seq TO aura_app;`.
   - All table and sequence privileges are revoked from `PUBLIC`, `anon`, and `authenticated`.

---

## 2. Domain & Request Schemas (`booking_schemas.py` & `server/api/schemas.py`)

### 2.1 Domain Models ([`booking_schemas.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/booking_schemas.py#L28-L518))

| Model / Enum | Purpose & Key Validators |
|---|---|
| `BookingStatus` | Enum: `PROPOSED`, `PENDING_CONFIRMATION`, `CONFIRMING`, `CONFIRMED`, `RESCHEDULED`, `CANCELLED`, `COMPLETED`, `FAILED`, `EXPIRED`. |
| `BookingType` | Enum: `faculty_appointment`, `office_hours`, `group_meeting`, `advising`. |
| `ParticipantRole` / `ParticipantRSVP` | Roles: `organizer`, `host`, `required`, `optional`. RSVP states: `pending`, `accepted`, `declined`, `tentative`, `cancelled`. |
| `FacultyAvailabilityRule` / `AvailabilityRuleUpdate` | Validates `HH:MM` (`start_time < end_time`), valid IANA timezone (`Asia/Kolkata` default), required `day_of_week` for `recurring_office_hours`, required `specific_date` for `one_time_available`, non-empty target for `unavailable_block`, and `effective_from <= effective_until`. `AvailabilityRuleUpdate` uses `extra="forbid"`. |
| `BookingPolicy` / `BookingPolicyUpdate` | Enforces `work_start_hhmm < work_end_hhmm`, `min_duration_minutes <= default_duration_minutes <= max_duration_minutes`, `buffer_minutes` (`0..120`), `min_notice_minutes` (`0..43200`), `max_horizon_days` (`1..365`), `cancellation_cutoff_minutes` (`0..43200`), and `auto_confirm_office_hours = False`. |
| `DirectoryParticipant` | Verified participant record (`erp_id`, `role` in `student|faculty|admin`, `display_name`, `email`, `department`, `faculty_initials`, `courses_taught`, `relationship_tags`, `calendar_linked`, `has_write_scope`, `has_office_hours`). |
| `AppointmentRecord` / `BookingParticipantRecord` | Tracks booking state, `revision >= 1`, `idempotency_key`, `task_id`, Google references (`google_calendar_id`, `google_event_id`, `google_etag`, `calendar_write_owner_erp_id`), `verification_status` (`unverified|verified|mismatch|failed|local_only`), `meeting_link`, and participant RSVP rows. |
| `OpaqueBusySpan` / `ParticipantAvailability` | Strictly privacy-stripped `OpaqueBusySpan` (`extra="forbid"`, fields `start_utc`, `end_utc`, `availability_state` in `busy|tentative`), `completeness` (`complete|partial|calendar_unlinked|unavailable`), and `allowed_windows`. |
| `GroupSlotCandidate` | Ranked common-slot output with `slot_index`, IST & ISO timestamps, `score`, `all_required_available`, `participant_states`, `office_hours_aligned`, `reason_codes`, and human-readable `explanation`. |
| `SharedEventRecord` / `SharedEventRSVP` | Validates `end_at > start_at`, `max_participants` (`1..5000`), `status` (`ACTIVE|UPDATED|CANCELLED`), live conflict flags (`conflict_detected`, `conflict_summary`), and aggregate `going_count` / `interested_count`. |
| `UnifiedNotificationRecord` | Delivery state tracking (`PENDING`, `DELIVERED`, `RETRYING`, `FAILED`, `IN_APP_ONLY`), `attempt`, `next_retry_at`, `pushed_at`, `verified_at`, and `read_at`. |

### 2.2 Chat Action Contract ([`server/api/schemas.py`](file:///Users/meetvirugama/AURA/server/api/schemas.py#L47-L70))

`CalendarActionInput` extends Phase 2/3 chat action confirmation for direct booking actions:
- `decision`: `"confirm" | "cancel" | "modify" | "alternatives" | "approve" | "reject" | "reschedule"`
- Task/plan binding fields: `taskId` (optional on booking reschedule), `planRevision` (optional on booking reschedule), `planHash`, `slotIndex`, `goalId`, `goalRevision`
- Phase 4 booking fields: `bookingId`, `bookingRevision`, `startAt`, `endAt`, `reason` (`max_length=500`), `note` (`max_length=2000`)
- Validator `_validate_target`: allows omitting `taskId`/`planRevision` only when `decision == "reschedule"` and `bookingId` is present; all other decisions require both `taskId` and `planRevision`.

---

## 3. REST & SSE API Catalog (`/calendar/*`, `/push/*`)

All `/calendar/*` routes are registered on FastAPI `router` / `sync_router` in [`calendar_routes.py`](file:///Users/meetvirugama/AURA/server/api/routes/calendar_routes.py#L178-L2318) and `/push/subscribe` lives in [`timetable_routes.py`](file:///Users/meetvirugama/AURA/server/api/routes/timetable_routes.py#L202-L238). Requests require a verified internal JWT via `Depends(require_identity)`. Unless noted, `_require_phase4_user` requires `identity.role in ("student", "faculty", "admin")` and a non-empty `identity.erp_id`.

### 3.1 Exception-to-HTTP Status Code Mapping

| HTTP Status | Source Condition (`_booking_exc_to_http` / Route Validation) |
|---|---|
| `400` | Invalid `YYYY-MM-DD` date syntax, invalid OAuth state JWT / `return_to`, invalid Web Push endpoint, malformed Next.js BFF JSON/Zod payload |
| `401` | Missing or invalid internal JWT (FastAPI `require_identity`) or unauthenticated/guest NextAuth session in `proxyCalendarRequest` |
| `403` | `guest` callers; students calling admin/faculty-only routes (`/policies` PUT, `/availability/rules`, `/shared-events` POST); IDOR (`_assert_actor_access`, non-organizer/host updates, uninvited `invite_only` event access); student lacking relationship/office-hours for target faculty; `BookingType` forbidden by policy |
| `404` | `BookingNotFoundError`, `ParticipantNotFoundError`, missing shared event, missing notification (`mark_read`), or non-owned rule delete |
| `409` | `BookingConflictError` (overlapping active slot, `23P01` exclusion violation, or `max_participants` capacity reached), `BookingStateError` (invalid status transition, stale revision, expired booking, concurrent `CONFIRMING`, within `cancellation_cutoff_minutes`), `AmbiguousParticipantError`, missing `calendar.events` write scope (`no_write_scope`) |
| `422` | `BookingStoreError`, Pydantic `ValidationError`, `ValueError`, missing `start_at`, invalid status filter, unsupported `PATCH /bookings/{id}` body |
| `502` | `BookingExecutionError` when upstream Google Calendar write or post-write `verify_single_event` fails or mismatches |
| `503` | `AURA_CALENDAR_SYNC_ENABLED` disabled (`sync_router` dependency) or missing Web Push VAPID public key (`GET /push/vapid-public-key`) |

### 3.2 OAuth, Status, Legacy Slots & Push Endpoints

| Method & Path | Role Rules | Request / Query Params | Key Response Fields & Notes |
|---|---|---|---|
| `GET /calendar/connect` | `student`, `faculty` (`guest` -> `403`) | `?return_to=/|/dashboard|/settings/calendar`, `?scope=events|readonly` | Returns `{"url": "https://accounts.google.com/..."}`. Defaults to `events` (`SCOPE_EVENTS`) for students and `readonly` (`SCOPE_READONLY`) for faculty; faculty can explicitly opt in with `?scope=events`. |
| `GET /calendar/callback` | Signed OAuth state JWT | `?code=...&state=...` | Validates CSRF state (`exp`, `iss`, `aud`, `typ`), exchanges code for offline tokens, persists Fernet-encrypted grant matching `claims["requested_scope"]`, redirects to `{origin}{return_to}?calendar=connected`. |
| `GET /calendar/status` | `student`, `faculty` | — | Returns `{"linked", "erp_id", "scope", "can_write_calendar"}` plus `"can_sync_timetable"` for students. When calendar sync disabled, returns `available: false`. |
| `DELETE /calendar/disconnect` | `student`, `faculty` | — | Best-effort `unsync_all` (students), `revoke_oauth_token`, `unlink_calendar`, returns `{"status": "disconnected"}`. |
| `GET /calendar/slots/{faculty_erp_id}` | `student`, `faculty`, `admin` | `?date=YYYY-MM-DD` | Enforces `verify_relationship_or_availability_access` (`403` otherwise); merges legacy `get_available_slots` with Phase 4 `availability_service.get_faculty_availability` (`slots`, `available_slots`, `completeness`, `warnings`). |
| `GET /calendar/meetings` | `student`, `faculty` | `?date=YYYY-MM-DD` | Caller's own Google Calendar events for dashboard schedule merge (`get_my_meetings`). |
| `POST /push/subscribe` | `student`, `faculty` (`403` otherwise) | JSON `PushSubscriptionIn` (`endpoint`, `keys.{p256dh,auth}`, `user_agent`) | Validates HTTPS push endpoint and upserts `push_subscriptions` (`is_active = TRUE`). |
| `DELETE /push/subscribe` | Authenticated user | `?endpoint=...` | Marks `is_active = FALSE` scoped to `endpoint` and `identity.erp_id`. |

### 3.3 Directory, Availability & Policy Endpoints

| Method & Path | Role Rules | Request / Query Params | Response Shape |
|---|---|---|---|
| `GET /calendar/directory/search` | `student`, `faculty`, `admin` | `?q=&role=faculty|student|all&limit=15` (`1..50`) | `{"results": [...], "participants": [...]}` with safe fields (`erp_id`, `full_name`, `display_name`, `email`, `role`, `department`, `faculty_initials`, `courses`, `courses_taught`, `calendar_linked`, `has_write_scope`, `has_office_hours`). |
| `GET /calendar/availability/rules` | `faculty`, `admin` (`student` -> `403`) | `?faculty_erp_id=...` (used only by `admin`) | `{"faculty_erp_id", "rules": [...]}` serialized with `rule_id`, `rule_type`, `rule_kind`, `day_of_week`, `day`, `date`, `specific_date`, `start_time`, `end_time`, `location`, `meeting_link`, `meeting_mode`, `auto_confirm_office_hours`, `label`, `note`, `is_active`. |
| `PUT /calendar/availability/rules` | `faculty`, `admin` (`student` -> `403`) | JSON rule object OR `{rules: [...]}` / array (`rules` replaces atomically; single dict upserts) | `{"faculty_erp_id", "rules": [...], ...}` (`admin` may supply `faculty_erp_id`). |
| `DELETE /calendar/availability/rules/{rule_id}` | `faculty`, `admin` (`student` -> `403`) | Path `rule_id` | Enforces rule ownership (`403` if another faculty owns it; `404` if missing). Returns `{"status": "deleted", "rule_id"}`. |
| `GET /calendar/availability/faculty/{faculty_id}` | `student`, `faculty`, `admin` (+ relationship/office-hours gate) | `?date=`, `?start_date=`, `?end_date=`, `?duration_minutes=5..240` | `{"faculty", "slots", "available_slots", "completeness", "warnings", "policy", "office_hours_configured"}`. Refuses to invent slots when both office hours and calendar connection are missing. |
| `POST /calendar/availability/common-slots` | `student`, `faculty`, `admin` | JSON `{participant_erp_ids[], optional_erp_ids[], date|start_date|end_date|start_at|end_at, duration_minutes, preferred_period, limit, include_google_calendar}` | Ensures caller is included; returns `{"candidates", "slots", "completeness", "warnings"}` ranked by deterministic score with per-participant `state` (`free|busy|tentative|unknown`) and zero private titles. A student can compare only with professors whose availability they can see and students who take a course with them (`403` otherwise), and sees `busy` instead of `tentative` for others. |
| `GET /calendar/policies` | `student`, `faculty`, `admin` | `?faculty_erp_id=...&department=...` | Effective layered `BookingPolicy` (`university -> department -> faculty`). Defaults `target_fac` to `identity.erp_id` for faculty. |
| `PUT /calendar/policies` | `faculty`, `admin` (`student` -> `403`) | JSON `BookingPolicyUpdate` fields | Faculty can edit only `faculty:{identity.erp_id}`; admin can update `university:default`, `department:{DEPT}`, or `faculty:{id}`. |

### 3.4 Bookings, Audit, Shared Events, Notifications & SSE

| Method & Path | Role Rules | Request / Query Params | Response Shape |
|---|---|---|---|
| `GET /calendar/bookings` | `student`, `faculty`, `admin` (participant-scoped) | `?status=all|...&booking_type=all|...&limit=50` | `{"bookings": [...]}` visible where caller is organizer, host, or participant. |
| `POST /calendar/bookings` (`201`) | `student`, `faculty`, `admin` | JSON `{booking_type, title, start_at, end_at?, duration_minutes?, host_erp_id|host_query?, participant_erp_ids[], optional_erp_ids[], location?, description?, create_meet_link?, idempotency_key?, proposal_only?, sync_to_google?}` | Creates `PENDING_CONFIRMATION` (or `PROPOSED` if `proposal_only`; auto-confirms only if rule/policy sets `auto_confirm_office_hours=True`). Returns `{"booking": {...}, ...fields}`. |
| `GET /calendar/bookings/{booking_id}` | Organizer, host, or participant (`403` otherwise) | Path `booking_id` | Returns `{"booking": {...}, ...fields}`. |
| `PATCH /calendar/bookings/{booking_id}` | Organizer/host (`403` otherwise) | JSON `{start_at?, end_at?, duration_minutes?, title?, description?, location?, add_participants|add_participant_erp_ids?, remove_participants|remove_participant_erp_ids?, revision|expected_revision?, status?: "confirmed"|"cancelled", create_meet_link?, reason?, notes?, sync_to_google?}` | Dispatches time reschedule, atomic detail/participant edits (`update_appointment_details` with `bool` `is_required`), confirm, or cancel cleanly. Returns `{"booking": {...}, ...}`. |
| `POST /calendar/bookings/{booking_id}/confirm` | Faculty host/admin, a professor a student invited, or the organizer for peer meetings | JSON `{revision|expected_revision?, sync_to_google?, create_meet_link?, location?, notes?}` | Executes 5-stage conflict check, short `CONFIRMING` reservation, Google event + Meet creation & `verify_single_event`, transitions to `CONFIRMED`. A professor invited by a student has to confirm too. The booking stays `PENDING_CONFIRMATION` until the last one has. |
| `POST /calendar/bookings/{booking_id}/reschedule` | Organizer or host (`403` otherwise) | JSON `{start_at|new_start_at, end_at|new_end_at?, duration_minutes?, revision|expected_revision?, location?, notes?, reason?, sync_to_google?}` | Re-validates policy & conflicts, patches Google event with `expected_etag` + verifies, transitions to `RESCHEDULED` (`FAILED` on verification mismatch; prior state restored on patch error). A student cannot move a time a professor agreed to (`403`). |
| `POST /calendar/bookings/{booking_id}/cancel` | Organizer or host (`403` otherwise) | JSON `{revision|expected_revision?, reason?, sync_to_google?}` | Enforces `cancellation_cutoff_minutes` for confirmed slots, removes Google event, marks `CANCELLED` releasing lock. |
| `POST /calendar/bookings/{booking_id}/decline` | Participant other than organizer and host | JSON `{reason?}` | Frees that person's time. A request that still waits for them is cancelled. |
| `GET /calendar/bookings/{booking_id}/audit` | Organizer, host, or participant | Path `booking_id` | `{"booking_id", "audit_log": entries, "history": entries, "entries": entries}`; each row includes `id` and string `audit_id`. |
| `GET /calendar/shared-events` | `student`, `faculty`, `admin` | `?include_cancelled=false&visibility=&category=&from_date=&to_date=&limit=100` | Visibility-filtered `{"events": [...], "can_create": bool}` annotated with `has_conflict`/`conflict_detected` and `my_rsvp`. |
| `POST /calendar/shared-events` (`201`) | `faculty`, `admin` (`student` -> `403` on HTTP route) | JSON `{title, start_at, end_at, event_type|category?, visibility_scope|visibility?, department?, target_year?, target_sem?, target_sec?, location?, meeting_link?, max_participants?, invited_erp_ids[]}` | Creates event (`ACTIVE`), notifies invited users, returns `{"event": {...}, ...}`. Note: service layer allows student peer group creation when invoked internally, whereas the HTTP POST route restricts direct campus event creation to faculty/admins. |
| `PATCH /calendar/shared-events/{event_id}` | Organizer or admin | JSON updates (`status` normalizes `scheduled->ACTIVE`, `updated->UPDATED`, `cancelled->CANCELLED`) | Updates event and returns `{"event": {...}, ...}`. |
| `DELETE /calendar/shared-events/{event_id}` | Organizer or admin | `?reason=...` | Cancels event (`CANCELLED`), removes optional organizer Google event, returns updated event. |
| `POST /calendar/shared-events/{event_id}/rsvp` | Visible event viewers | JSON `{status|rsvp_status: "going"|"interested"|"declined", sync_to_google|sync_to_calendar?: bool}` | Atomically checks capacity (`max_participants`), optionally creates personal Google event if user has `SCOPE_EVENTS`, notifies organizer. |
| `GET /calendar/notifications` | Caller-scoped | `?kind=&unread_only=false&limit=50` | `{"notifications": [...], "unread_count": int}` (`event_id` and `shared_event_id` both populated). |
| `POST /calendar/notifications/{notification_id}/read` | Caller-scoped | Path `notification_id` or `"all"` | Marks single (`404` if not owned/missing) or all notifications read. |
| `GET /calendar/events` | `student`, `faculty`, `admin` | `?once=false` | SSE (`text/event-stream`). Emits `calendar_snapshot`, then polls `_snapshot()` cleanly outside DB locks (`asyncio.sleep(2.0)`) and emits `booking_proposed`, `booking_confirmed`, `booking_rescheduled`, `booking_cancelled`, `notification_created`, plus `: keepalive` comments every ~14s idle. Exits cleanly on client disconnect. |

### 3.5 Next.js BFF Route Mapping (`aura/app/api/calendar/`)

Every Next.js route under `aura/app/api/calendar/` validates the NextAuth session (`user.role !== "guest"`), validates URL segments via `isValidIdSegment` (`^[a-zA-Z0-9_-]{1,128}$`), validates JSON bodies via Zod schemas, mints a short-lived HS256 internal JWT via `signInternalJwt`, and calls `proxyCalendarRequest` ([`calendar-proxy.ts`](file:///Users/meetvirugama/AURA/aura/lib/api/calendar-proxy.ts#L14-L88)):

| Next.js BFF Route | Supported HTTP Methods | FastAPI Upstream Path |
|---|---|---|
| `aura/app/api/calendar/connect/route.ts` | `GET` | `/calendar/connect?return_to=...&scope=...` |
| `aura/app/api/calendar/status/route.ts` | `GET` | `/calendar/status` |
| `aura/app/api/calendar/disconnect/route.ts` | `DELETE` | `/calendar/disconnect` |
| `aura/app/api/calendar/meetings/route.ts` | `GET` | `/calendar/meetings?date=...` |
| `aura/app/api/calendar/directory/search/route.ts` | `GET` | `/calendar/directory/search` |
| `aura/app/api/calendar/availability/rules/route.ts` | `GET`, `PUT` | `/calendar/availability/rules` |
| `aura/app/api/calendar/availability/rules/[ruleId]/route.ts` | `DELETE` | `/calendar/availability/rules/{ruleId}` |
| `aura/app/api/calendar/availability/faculty/[facultyId]/route.ts` | `GET` | `/calendar/availability/faculty/{facultyId}` |
| `aura/app/api/calendar/availability/common-slots/route.ts` | `POST` | `/calendar/availability/common-slots` |
| `aura/app/api/calendar/policies/route.ts` | `GET`, `PUT` | `/calendar/policies` |
| `aura/app/api/calendar/bookings/route.ts` | `GET`, `POST` | `/calendar/bookings` |
| `aura/app/api/calendar/bookings/[bookingId]/route.ts` | `GET`, `PATCH` | `/calendar/bookings/{bookingId}` (normalizes `*_erp_ids` aliases) |
| `aura/app/api/calendar/bookings/[bookingId]/action/route.ts` | `POST` | `/calendar/bookings/{bookingId}/{confirm,reschedule,cancel}` |
| `aura/app/api/calendar/bookings/[bookingId]/audit/route.ts` | `GET` | `/calendar/bookings/{bookingId}/audit` |
| `aura/app/api/calendar/shared-events/route.ts` | `GET`, `POST` | `/calendar/shared-events` |
| `aura/app/api/calendar/shared-events/[eventId]/route.ts` | `PATCH`, `DELETE` | `/calendar/shared-events/{eventId}` (normalizes uppercase statuses) |
| `aura/app/api/calendar/shared-events/[eventId]/rsvp/route.ts` | `POST` | `/calendar/shared-events/{eventId}/rsvp` |
| `aura/app/api/calendar/notifications/route.ts` | `GET` | `/calendar/notifications` |
| `aura/app/api/calendar/notifications/[notificationId]/read/route.ts` | `POST` | `/calendar/notifications/{notificationId}/read` |
| `aura/app/api/calendar/events/route.ts` | `GET` | `/calendar/events` (SSE stream pass-through with `req.signal` abort) |

---

## 4. FastMCP Server & Role-Gated Client Catalog

[`gcal_server.py`](file:///Users/meetvirugama/AURA/server/rag/mcp_servers/gcal_server.py#L46-L679) resolves authoritative user role via `directory_service.resolve_participant(erp_id)` in `_identity()` instead of hardcoding `"student"`. [`calendar_mcp_client.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/calendar_mcp_client.py#L52-L455) strips both `erp_id` and `confirm` from every LLM-visible tool schema (`_STRIPPED_SCHEMA_FIELDS`) and injects verified server identity and `confirm=True` only on confirmed execution.

### 4.1 Role Isolation Across Phases

- `calendar_mcp_tools_for_role("student")` (Phase 1 default): returns ONLY the 4 Phase 1 timetable-sync tools (`calendar_status`, `preview_timetable_sync`, `sync_timetable_to_calendar`, `unsync_timetable_from_calendar`); `calendar_mcp_tools_for_role("faculty")` returns `[]`.
- `phase2_calendar_mcp_tools_for_role(role)`: exposes the 8 Phase 1/2 tools for `student` and 2 read-only tools (`calendar_status`, `calendar_list_events`) for `faculty`.
- `phase4_calendar_mcp_tools_for_role(role)`: returns all 9 Phase 4 tools for `student`, `faculty`, and `admin` (`[]` for `guest`).

### 4.2 Phase 4 FastMCP Tools (`gcal_server.py`)

| Tool Name | Category | Role Access | Confirmation Required | Inputs (After Schema Stripping `erp_id`, `confirm`) | Return Payload Highlights |
|---|---|---|---|---|---|
| `get_faculty_availability` | Read | `student`, `faculty`, `admin` | No | `faculty_query_or_erp_id`, `start_date`, `end_date?`, `duration_minutes?`, `include_google_calendar=True` | `{"status": "ok", "slots", "available_slots", "completeness", "warnings", "office_hours_configured", ...}` |
| `find_common_meeting_slots` | Read | `student`, `faculty`, `admin` | No | `participant_queries[]`, `start_at`, `end_at`, `duration_minutes=30`, `optional_queries?`, `max_candidates=8`, `include_google_calendar=True` | `{"status": "ok", "candidates", "warnings", "total_candidates_evaluated", "policy"}` |
| `propose_appointment` | Propose (draft only) | `student`, `faculty`, `admin` | No (`proposal_only=True`, `sync_to_google_if_auto_confirmed=False`) | `title`, `start_at`, `end_at`, `host_query?`, `participants?`, `booking_type="faculty_appointment"`, `description?`, `location?`, `create_meet_link=True`, `idempotency_key?` | `{"status": "<BookingStatus>", "booking_id", "booking"}` |
| `get_booking_status` | Read | `student`, `faculty`, `admin` | No | `booking_id?`, `limit=20` | `{"status": "ok", "booking_id", "booking"}` or `{"status": "ok", "bookings": [...]}` |
| `get_shared_events` | Read | `student`, `faculty`, `admin` | No | `include_cancelled=False`, `limit=50` | `{"status": "ok", "events": [...]}` with caller conflict metadata |
| `confirm_appointment` | Write / Action | `student`, `faculty`, `admin` | Yes (`confirm=True` via `_validate_phase4_call`) | `booking_id`, `expected_revision?`, `create_meet_link?`, `location?`, `notes?`, `sync_to_google?` | `{"status": "confirmed", "booking_id", "booking"}` |
| `reschedule_appointment` | Write / Action | `student`, `faculty`, `admin` | Yes (`confirm=True`) | `booking_id`, `new_start_at`, `new_end_at`, `expected_revision?`, `location?`, `notes?`, `reason?`, `sync_to_google?` | `{"status": "rescheduled", "booking_id", "booking"}` |
| `cancel_appointment` | Write / Action | `student`, `faculty`, `admin` | Yes (`confirm=True`) | `booking_id`, `expected_revision?`, `reason?`, `sync_to_google?` | `{"status": "cancelled", "booking_id", "booking"}` |
| `create_group_meeting` | Write / Action | `student`, `faculty`, `admin` | Yes (`confirm=True`) | `title`, `start_at`, `end_at`, `participants[]`, `description?`, `location?`, `create_meet_link=True`, `idempotency_key?`, `sync_to_google?` | `{"status": "confirmed", "booking_id", "booking"}` (creates & confirms with Google Meet/invite when write owner authorized) |

Execution via [`execute_phase4_mcp_tool`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/calendar_mcp_client.py#L393-L455) blocks unconfirmed mutating calls (`status: "confirmation_required"`), blocks unauthorized roles (`status: "forbidden"`), wraps asyncio loop invocation under `AURA_MCP_TIMEOUT_SECONDS` (default `30.0s`), and maps domain exceptions cleanly via `_map_booking_error` (`booking_conflict`, `state_or_revision_conflict`, `forbidden`, `not_found`, `directory_error`).
