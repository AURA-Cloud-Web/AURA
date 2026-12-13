# Phase 4 Multi-User Identity, Availability & Group Scheduling

This document details how Phase 4 resolves institutional identities, aggregates privacy-stripped cross-user availability, runs deterministic group common-slot optimization, and coordinates campus shared events.

---

## 1. Identity Resolution & Relationship Access Control (`directory_service.py`)

Institutional participant resolution lives in [`directory_service.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/directory_service.py#L67-L653).

### 1.1 Trusted Data Sources & Resolution Hierarchy

1. **PostgreSQL `user_identity_map`** (`_query_identity_map`): Authoritative source when `AUTH_DB_URL` is configured (`token_vault.uses_postgres()`). Supplies active `student`, `faculty`, and `admin` `erp_id`, `email`, `dept`, `full_name`, and `faculty_initials`.
2. **Institutional Static Faculty Catalog** (`_load_faculty_static_catalog`, `@lru_cache`): Combines `server/api/faculty_emails.json`, `server/api/faculty_initials.json`, and `data/faculty/faculty_name_abbreviations_raw.txt` (`Name (INITIALS)`). Faculty not yet signed into `user_identity_map` are synthesized with canonical `FAC_<PREFIX>` IDs and humanized fallback display names (`_humanize_email_prefix`) so queries work even in fresh or offline environments.
3. **Teaching Course Enrichment** (`_faculty_courses_from_timetable`): Queries `timetable_master` (filtered by `CURRENT_SEMESTER_LABEL` when set) to attach `courses_taught` per faculty initial token (splitting slash-separated co-instructors cleanly).
4. **Published Office Hours Index** (`_published_office_hours_faculty_ids`): Queries `gcal_faculty_availability_rules` (both PostgreSQL and SQLite) for `is_active` rules to set `has_office_hours`.
5. **Optional ERP Connector** (`ERPConnector`): Consulted cleanly when `ERP_DB_HOST` is configured (no crash when unset) for faculty course codes and student names (`get_faculty_courses`, `get_student_profile`).

### 1.2 Scoring & Non-Guessing Ambiguity Rules

- [`resolve_faculty`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/directory_service.py#L326-L390) rejects unauthenticated or `guest` callers (`403` `DirectoryError`), scores candidates cleanly via `_score_faculty_match`:
  - `100`: exact `erp_id` or institutional email
  - `98`: exact `faculty_initials`
  - `95`: known alias/email prefix or exact `display_name`
  - `85`: word-boundary name token match; `75`: multi-token full-name match; `70`: substring; `60`: taught course code match
- **Strict Non-Guessing Guarantee**: When `len(top_matches) > 1` (tied highest matches or multiple `>= 90` matches), `resolve_faculty` raises [`AmbiguousParticipantError`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/directory_service.py#L56-L64) (HTTP `409`) carrying structured candidates (`display_name`, `faculty_initials`, `erp_id`) rather than silently picking the first row. When `allow_ambiguous=True` yields exactly 1 top match, it returns that `DirectoryParticipant` directly; if `> 1`, it returns the candidate list for conversational disambiguation.
- [`resolve_participant`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/directory_service.py#L521-L598) supports 9-digit student roll IDs (`^\d{9}$`), `@dau.ac.in` institutional emails, faculty lookups, and active student directory name searches with the same strict ambiguity guard.

### 1.3 Student-to-Faculty Relationship & Access Gate

[`verify_relationship_or_availability_access`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/directory_service.py#L434-L504) protects faculty schedules from arbitrary cross-user probing:
- **Guests / missing identity**: always denied (`False`).
- **Faculty / admins**: allowed across faculty availability.
- **Students**: allowed ONLY when at least one verified relationship or public availability signal exists:
  1. `ERPConnector`: shared course (`get_shared_courses`), BTP guide (`get_btp_students`), faculty advisor (`is_advisee`), or exploration mentor (`get_exploration_mentees`).
  2. Explicit published availability rules in `gcal_faculty_availability_rules` (`_published_office_hours_faculty_ids()`).
  3. Local effective timetable fallback: resolves faculty initials and checks whether they appear in the student's `service.get_effective_timetable()` rows (`timetable_course_instructor`).

---

## 2. Privacy-Preserving Availability Projection (`reader.py`, `client.py`, `availability_service.py`)

### 2.1 Google Calendar Free/Busy & `calendar.events` `403` Fallback

External busy intervals are fetched through [`query_free_busy`](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/client.py#L118-L159) and [`list_free_busy_normalized`](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/reader.py#L396-L619):

```mermaid
flowchart TD
    Start["list_free_busy_normalized(erp_id, start_dt, end_dt)"] --> Linked{"is_linked(erp_id)?"}
    Linked -- No --> Unlinked["Return status: not_connected, completeness: calendar_unlinked, busy: []"]
    Linked -- Yes --> Vault["get_preferences(erp_id) & token check"]
    Vault -- "CalendarVaultError" --> VaultErr["Return status: vault_error, completeness: calendar_unlinked"]
    Vault -- "Token valid" --> FB["POST Google /calendar/v3/freeBusy"]
    FB -- "200 OK & valid calendars" --> StripFB["Map cal.busy spans -> busy_state: busy (no titles)"]
    FB -- "401 token_expired" --> Expired["Return status: token_expired, completeness: calendar_unlinked"]
    FB -- "403 / HTTP error / calendar error" --> EvFallback["list_events_in_range -> _events_to_opaque_busy"]
    EvFallback --> FilterEv["Drop cancelled & transparent; map tentative -> tentative, opaque -> busy"]
    StripFB --> Out["Return opaque spans only: start, end, availability_state"]
    FilterEv --> Out
```

- **Strict Privacy Stripping**: Both the `/freeBusy` path and the `_events_to_opaque_busy` fallback ([`reader.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/reader.py#L372-L393)) return ONLY `{start, end, availability_state}`. Private event `summary`, `description`, `location`, organizer, attendees, and event IDs are never propagated into `ParticipantAvailability` or cross-user responses.
- **Honest Completeness Tracking**: Unlinked users, expired tokens, or vault key errors NEVER return `completeness="complete"`; they return `calendar_unlinked` or `unavailable` with user-facing warnings.

### 2.2 Multi-Source Availability Assembly ([`availability_service.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/availability_service.py#L224-L348))

For every participant in a query window `[start_dt, end_dt]`, `get_participant_availability` merges four local/remote sources into opaque UTC `OpaqueBusySpan` items:
1. **Google Calendar (`list_free_busy_normalized`)**: Appends `busy` / `tentative` spans clamped to the requested range.
2. **Academic Class Timetable (`_expand_weekly_timetable_spans`)**:
   - Faculty: `service.get_faculty_rows(initials)` via `service._row_to_slot`.
   - Students: `service.get_effective_timetable(identity)`.
   - Academic holidays (`AURA_ACADEMIC_HOLIDAYS` via `context_retriever.parse_academic_holidays()`) are excluded cleanly from weekly timetable expansion. All course codes and room names are stripped.
3. **Active AURA Bookings (`booking_store.list_active_bookings_for_participants`)**: Includes `PENDING_CONFIRMATION` (mapped as `"tentative"`), `CONFIRMING`, `CONFIRMED`, and `RESCHEDULED` (`"busy"`), ignoring `exclude_booking_id` when rescheduling.
4. **Faculty Availability Rules (`_expand_faculty_rule_windows`)**: Expands active `recurring_office_hours`, `one_time_available`, and `unavailable_block` rules (respecting `effective_from`, `effective_until`, and excluding semester holidays).
   - If a faculty member has configured office hours rules (`office_hours_configured=True`), candidate slots outside their `allowed_windows` are marked `"busy"` by `_window_state_for_participant`.
   - In `get_faculty_availability`, if a faculty member has **no published office hours** AND **no connected Google Calendar**, AURA explicitly refuses to fabricate free slots (`available_slots: []` with `"no_published_office_hours"` and calendar limitation metadata).

---

## 3. Group Common-Slot Optimizer & Deterministic Scoring

Multi-participant slot discovery is handled deterministically without LLM involvement by [`find_common_meeting_slots`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/availability_service.py#L510-L723) and [`score_group_candidate`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/availability_service.py#L430-L507).

### 3.1 Multi-User Availability & Booking Negotiation Flow

```mermaid
sequenceDiagram
    participant Caller as Caller (Student or Faculty)
    participant API as FastAPI or FastMCP Tool
    participant Dir as directory_service
    participant Avail as availability_service
    participant GCal as Google Calendar (freeBusy or events.list)
    participant Store as booking_store (PostgreSQL / SQLite)

    Caller->>API: Request common slots (participants, optional, range, duration)
    API->>Dir: resolve_participants(identity, required + optional queries)
    Dir-->>API: Verified DirectoryParticipants (or 409 AmbiguousParticipantError)
    loop Per unique participant
        API->>Avail: get_participant_availability(part, start_dt, end_dt)
        Avail->>GCal: list_free_busy_normalized(part.erp_id)
        GCal-->>Avail: Opaque busy/tentative UTC spans (or calendar_unlinked warning)
        Avail->>Store: list_active_bookings_for_participants + list_faculty_rules
        Store-->>Avail: Active slot holds + office hours windows
        Avail-->>API: Privacy-stripped ParticipantAvailability
    end
    API->>Avail: find_common_meeting_slots(availabilities, policy, preferences)
    Avail->>Avail: Step cursor (slot_step_minutes), apply buffer_minutes, filter & score
    Avail-->>Caller: Top ranked GroupSlotCandidates + completeness + warnings
```

### 3.2 Candidate Evaluation & Scoring Weights

1. **Search Window & Slicing**:
   - Clips `[start_dt, end_dt]` to `[now + min_notice_minutes, now + max_horizon_days]`.
   - Iterates local calendar dates (`Asia/Kolkata` by default), skipping `AURA_ACADEMIC_HOLIDAYS` and non-working weekdays (`policy.working_days`).
   - Snaps candidate start cursor up to local `policy.slot_step_minutes` (default `15` min) inside `[work_start_hhmm, work_end_hhmm]`.
   - Expands every participant's busy spans by `+/- policy.buffer_minutes` (`_apply_buffer_to_spans`) before testing interval intersection.
2. **Hard Filtering Criteria (`required` participants)**:
   - Any `"busy"` state rejects the candidate.
   - `"tentative"` state rejects unless `allow_tentative=True`.
   - `"unknown"` state (unlinked calendar) rejects when `allow_unknown_calendar=False`.
   - All participants must satisfy working-hours boundaries; faculty with `office_hours_configured=True` must contain the full candidate `[cand_start, cand_end]` inside an active office-hours / one-time window.
3. **Deterministic Scoring Function (`score_group_candidate`)**:
   - `+50.0`: All required participants available (`free` or `unknown`).
   - `+6.0`: All required participants have verified `"free"` Google Calendars (bonus over unlinked).
   - `+0.0 .. +20.0`: Proportional score `round(20.0 * opt_avail / len(optional), 2)` for optional attendees.
   - `+12.0`: Aligned within published faculty office hours (`office_hours_aligned`).
   - `+10.0`: Within institutional working hours (`working_hours_aligned`).
   - `+0.0 .. +8.0`: Schedule breathing room (`_min_gap_minutes`, saturating at 60 minutes adjacent gap).
   - `+5.0`: Matches organizer `SchedulingPreferences.morning_evening_bias` (`morning` `08:00..11:59`, `afternoon` `12:00..16:59`, `evening` `17:00..20:59`).
   - Deterministic tie-breaking sorts by `(-score, start_iso)` and emits `compute_multi_user_context_fingerprint` (SHA-256 over normalized opaque spans, policy, duration, and holidays) for stale-plan detection.

---

## 4. Campus Shared Events & RSVPs (`shared_events_service.py`)

[`shared_events_service.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/shared_events_service.py#L100-L496) manages university, department, cohort, and peer-group events:

1. **Creation & RBAC**:
   - Privileged roles resolved via `access_control.resolve_effective_role` (when PostgreSQL is active) or verified session roles (`faculty`, `admin`, `dean_*`, `faculty_coord`, `faculty_convenor_*`, `registrar`, `admin_staff`, `superadmin`) may publish across all visibility scopes (`university`, `department`, `cohort`, `invite_only`) and all 8 `SharedEventType` values.
   - Service-level student enforcement restricts students strictly to `visibility_scope in ("invite_only", "cohort")` and `event_type in ("student_group", "project_meeting", "club_meeting")` (and HTTP `POST /calendar/shared-events` blocks student event publishing altogether with `403`).
   - Invited users (`invited_erp_ids`) receive idempotent `shared_event_invited` notifications via `notification_coordinator.notify_user`.
2. **Visibility & Viewer Conflict Annotation**:
   - `_can_view_event` filters `department` (matching department or privileged role), `cohort` (matching non-null department, `target_year`, `target_sem`, `target_sec`), and `invite_only` (organizer, explicit invitee, or existing RSVP only).
   - `_annotate_viewer_conflicts` calls `availability_service.get_participant_availability` across `[min(start_at), max(end_at)]` and annotates overlapping events with `conflict_detected = True` and `conflict_summary`.
3. **Capacity-Safe RSVPs & Personal Calendar Sync**:
   - `rsvp_shared_event` validates visibility and status (`"going" | "interested" | "declined"`), delegates atomic capacity checking (`pg_advisory_xact_lock('shared_rsvp:' || event_id)` in PostgreSQL + `going` count `< max_participants` vs `409` `BookingConflictError`) to `booking_store.upsert_shared_event_rsvp`, rejects RSVPs on `CANCELLED` events (`409` `BookingStateError`), notifies the organizer (`shared_event_rsvp`), and when `sync_to_google=True` on `"going"` with an active `SCOPE_EVENTS` grant, promotes/copies the event onto the user's personal Google Calendar idempotently using `aura_action_id="shared_rsvp_{event_id}_{uid}"` (degrading gracefully if Google write fails).
