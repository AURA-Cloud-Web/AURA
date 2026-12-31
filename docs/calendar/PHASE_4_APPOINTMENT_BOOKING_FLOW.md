# Phase 4 Appointment & Multi-User Booking Flow

This document details the state transitions, conversational multi-turn slot negotiation, direct UI lifecycle actions, Google Calendar synchronization, and multi-layer concurrency/conflict safety powering AURA's Phase 4 appointment and group-meeting engine.

---

## 1. Booking Lifecycle State Machine (`BookingStatus` & `ParticipantRSVP`)

Authoritative booking states are defined by `BookingStatus` (`server/rag/pipeline/timetable/booking_schemas.py`) and enforced via `_ALLOWED_BOOKING_TRANSITIONS` (`server/rag/pipeline/timetable/booking_store.py`). Transient slot locking applies across `_LOCKING_STATUSES = ("PENDING_CONFIRMATION", "CONFIRMING", "CONFIRMED", "RESCHEDULED")`.

```mermaid
stateDiagram-v2
    [*] --> PROPOSED : "propose_booking (proposal_only=True)"
    [*] --> PENDING_CONFIRMATION : "propose_booking (faculty approval required)"
    [*] --> CONFIRMING : "auto_confirm_office_hours=True & booking_type=office_hours"

    PROPOSED --> PENDING_CONFIRMATION : "submit proposal"
    PROPOSED --> CONFIRMING : "begin_booking_transition"
    PROPOSED --> CONFIRMED : "direct approval without Google write"
    PROPOSED --> CANCELLED : "cancel_booking"
    PROPOSED --> FAILED : "validation/execution error"
    PROPOSED --> EXPIRED : "expires_at elapsed"

    PENDING_CONFIRMATION --> CONFIRMING : "begin_booking_transition (confirm or reschedule)"
    PENDING_CONFIRMATION --> CONFIRMED : "confirm_local"
    PENDING_CONFIRMATION --> RESCHEDULED : "reschedule transition"
    PENDING_CONFIRMATION --> CANCELLED : "cancel_booking (host decline or organizer cancel)"
    PENDING_CONFIRMATION --> FAILED : "execution error"
    PENDING_CONFIRMATION --> EXPIRED : "expires_at elapsed"

    CONFIRMING --> CONFIRMED : "finalize_booking_state (verified / local_only)"
    CONFIRMING --> RESCHEDULED : "finalize_booking_state (rescheduled)"
    CONFIRMING --> PENDING_CONFIRMATION : "reschedule of unconfirmed proposal"
    CONFIRMING --> CANCELLED : "finalize cancel"
    CONFIRMING --> FAILED : "Google write or verification mismatch"

    CONFIRMED --> CONFIRMING : "begin_booking_transition (reschedule or cancel)"
    CONFIRMED --> RESCHEDULED : "reschedule"
    CONFIRMED --> CANCELLED : "cancel_booking (before cancellation_cutoff_minutes)"
    CONFIRMED --> COMPLETED : "end_at elapsed"
    CONFIRMED --> FAILED : "sync failure"

    RESCHEDULED --> CONFIRMING : "begin_booking_transition (reschedule or cancel)"
    RESCHEDULED --> CONFIRMED : "re-confirm"
    RESCHEDULED --> RESCHEDULED : "subsequent reschedule"
    RESCHEDULED --> CANCELLED : "cancel_booking (before cutoff)"
    RESCHEDULED --> COMPLETED : "end_at elapsed"
    RESCHEDULED --> FAILED : "sync failure"

    FAILED --> PENDING_CONFIRMATION : "re-queue for confirmation"
    FAILED --> CONFIRMING : "retry confirm"
    FAILED --> CANCELLED : "cancel_booking"

    CANCELLED --> [*]
    COMPLETED --> [*]
    EXPIRED --> [*]
```

### Requests and changes that are never finished

- A request nobody answers holds its time for 48 hours. It is closed when the next booking is made, and by the goal monitor's periodic pass.
- During a move, the participant rows hold the new time and the appointment row the old one, and both count as taken.
- A booking that stays in `CONFIRMING` for 10 minutes is settled by `recover_stuck_bookings`, in the periodic pass or when someone acts on it. A move is finished if Google Calendar shows the new time and undone otherwise.

### Participant RSVP States (`ParticipantRSVP`)

Alongside the appointment-level `BookingStatus`, each row in `gcal_appointment_participants` tracks:
- `participant_role`: `organizer` | `host` | `required` | `optional`
- `is_required`: boolean (`True` rows block double-booking via `excl_gcal_appointment_participants_active_slot`)
- `rsvp_status`: `pending` (initial for invitees/host) | `accepted` (initial for organizer, and set for host/actor on `confirm_booking`) | `declined` | `tentative` | `cancelled` (set when `cancel_booking` executes)
- `active_status`: mirrored from `gcal_appointments.status` inside the same database transaction so PostgreSQL's `btree_gist` exclusion constraint covers participant time ranges directly without cross-table joins.

---

## 2. End-to-End Booking Sequences

### 2.1 Conversational Multi-Turn Booking (`TimetableAgent` + `planner_orchestrator`) & Direct UI Confirmation/Reschedule/Cancel

```mermaid
sequenceDiagram
    autonumber
    actor Student as "Student (Chat UI)"
    participant ChatUI as "ChatShell & BookingConfirmationCard"
    participant BFF as "Next.js /api/chat"
    participant Graph as "AuraChatGraph & TimetableAgent"
    participant Orch as "planner_orchestrator & intent_extractor"
    participant Avail as "directory_service & availability_service"
    participant Tasks as "task_store & plan_executor"
    participant BookSvc as "booking_service & booking_store"
    participant DB as "PostgreSQL 18.0 (gcal_*)"
    participant GCal as "Google Calendar API v3"
    actor Faculty as "Faculty (Dashboard / Settings)"
    participant Notif as "notification_coordinator (SSE & Web Push)"

    Note over Student,Avail: Flow A: Conversational Multi-Turn Slot Selection & Confirmation
    Student->>ChatUI: "Arrange a meeting with Prof. Mehta next Wednesday"
    ChatUI->>BFF: POST /api/chat (thread_id)
    BFF->>Graph: Forward query + HS256 identity JWT
    Graph->>Orch: TimetableAgent.run -> handle_calendar_turn
    Orch->>Orch: extract_calendar_intent ("BOOK_APPOINTMENT", target_date)
    Orch->>Avail: resolve_faculty (allow_ambiguous=True) & get_faculty_availability
    Avail-->>Orch: Ranked open slots + rules + warnings
    Orch->>Tasks: create_task (phase=waiting_for_clarification, alternatives)
    Orch-->>ChatUI: Alternatives list ("2:00 PM", "2:30 PM", ...) + task_id

    Student->>ChatUI: "2 PM"
    ChatUI->>Orch: Follow-up turn on same thread_id
    Orch->>Tasks: Load active TaskRecord
    Orch->>Orch: Match selected slot -> plan_builder.build_booking_proposal_plan
    Orch->>Tasks: Save revision N (status=READY, plan_hash, confirmation_status=PENDING)
    Orch-->>ChatUI: CalendarPlanCard (phase=waiting_for_confirmation, plan_hash, plan_revision)

    Student->>ChatUI: Click Confirm (or reply "confirm")
    ChatUI->>BFF: POST /api/chat (calendarAction or "confirm")
    BFF->>Orch: confirm_task_for_user(task_id, expected_revision, expected_plan_hash)
    Orch->>Tasks: claim_task_execution (advisory lock + READY->RUNNING)
    Tasks->>DB: UPDATE gcal_agent_tasks WHERE status='READY' AND plan_hash=...
    Orch->>Tasks: execute_plan -> claim_action_receipt (idempotency_key)
    Tasks->>BookSvc: propose_booking (PROPOSE_APPOINTMENT)
    BookSvc->>Avail: Fresh conflict & policy window check
    BookSvc->>DB: _acquire_participant_locks + _check_participant_overlaps + INSERT gcal_appointments
    BookSvc->>Notif: notify_booking_participants ("booking_proposed")
    Notif-->>Faculty: Live SSE event + Web Push (pending_confirmation)
    Tasks->>Tasks: finalize_action_receipt + mark task COMPLETED
    Orch-->>ChatUI: BookingConfirmationCard (type="booking", booking_id, status="pending_confirmation")

    Note over Faculty,Notif: Flow B: Direct UI Confirm / Reschedule / Cancel & Google Calendar Sync
    Faculty->>BookSvc: POST /calendar/bookings/{id}/confirm (via BFF)
    BookSvc->>Avail: Fresh pre-confirm conflict check (incl. Google Calendar)
    BookSvc->>DB: begin_booking_transition (revision match, -> CONFIRMING)
    alt Host or organizer holds SCOPE_EVENTS (calendar.events)
        BookSvc->>GCal: writer.create_single_event(attendees, send_updates="all", conferenceDataVersion=1)
        GCal-->>BookSvc: google_event_id, etag, hangout_link
        BookSvc->>GCal: writer.verify_single_event(event_id)
        GCal-->>BookSvc: Authoritative event matches start/end
        BookSvc->>DB: finalize_booking_state (-> CONFIRMED, verification_status="verified")
    else Neither party holds calendar.events or sync_to_google=False
        BookSvc->>DB: finalize_booking_state (-> CONFIRMED, verification_status="local_only")
    end
    BookSvc->>Notif: notify_booking_participants ("booking_confirmed")
    Notif-->>Student: SSE update + Push ("Confirmed")

    opt Reschedule (UI BookingCardItem or Chat BookingConfirmationCard)
        Student->>Orch: calendarAction (decision="reschedule", bookingId, startAt, endAt, bookingRevision)
        Orch->>BookSvc: reschedule_booking (auto-computes endAt if omitted)
        BookSvc->>DB: begin_booking_transition (revision lock -> CONFIRMING)
        opt Synced Google Calendar event exists
            BookSvc->>GCal: writer.patch_single_event(expected_etag=google_etag, send_updates="all")
            BookSvc->>GCal: writer.verify_single_event
        end
        BookSvc->>DB: finalize_booking_state (-> RESCHEDULED or PENDING_CONFIRMATION, revision+1)
        BookSvc->>Notif: notify_booking_participants ("booking_rescheduled")
    end

    opt Cancel / Decline
        Faculty->>BookSvc: POST /calendar/bookings/{id}/cancel (or PATCH status="cancelled")
        BookSvc->>BookSvc: Check cancellation_cutoff_minutes for confirmed bookings
        BookSvc->>DB: begin_booking_transition (-> CONFIRMING)
        opt Synced Google Calendar event exists
            BookSvc->>GCal: writer.delete_single_event(send_updates="all")
        end
        BookSvc->>DB: finalize_booking_state (-> CANCELLED, participant rsvp="cancelled")
        BookSvc->>Notif: notify_booking_participants ("booking_cancelled")
    end
```

---

## 3. Multi-Layer Conflict Prevention & Concurrency Safety

AURA defends against double-bookings, race conditions, stale confirmations, and duplicate side effects using **seven defense-in-depth layers**:

| Layer | Mechanism | Exact Code / DB Construct | What It Prevents |
| :--- | :--- | :--- | :--- |
| **1. Client / UI Pre-Check** | Available slot slicing & single-flight UI locks | `BookingProposalForm.tsx`, `GroupMeetingSchedulerModal.tsx`, `BookingConfirmationCard.tsx` (`actionKey` / `submittedKey`) | Users picking unavailable slots or triggering duplicate submit clicks while a decision is in flight. |
| **2. Fresh Pre-Write Conflict Check** | Domain availability + buffer + live Google Calendar read | `availability_service` + `booking_service._check_slot_conflicts` (`include_google_calendar=True`, `buffer_minutes`) | Stale client slot views conflicting with recently created bookings, timetable classes, unavailable blocks, or external Google Calendar events. |
| **3. Plan Revision & Confirmation Hash Binding** | Immutable SHA-256 `plan_hash` + `plan_revision` | `plan_builder.compute_plan_hash`, `plan_executor.execute_plan`, `task_store.claim_task_execution` (`expected_revision`, `expected_plan_hash`, `confirmation_status='CONFIRMED'`) | Executing tampered, expired (`expires_at <= now`), or outdated conversational proposals after follow-up edits. |
| **4. Atomic Task & Action Receipt Claiming** | `READY -> RUNNING` + action idempotency ledger | `task_store.claim_task_execution` (`pg_advisory_xact_lock(hashtextextended('cal_task:' \|\| task_id, 0))`) + `task_store.claim_action_receipt` (`INSERT INTO gcal_agent_action_receipts ... ON CONFLICT (idempotency_key) DO NOTHING`) | Concurrent workers, SSE reconnects, or double-clicks executing the same planned action twice. |
| **5. Deadlock-Free Participant Advisory Locks** | Sorted per-participant PostgreSQL transaction locks | `booking_store._acquire_participant_locks`: `SELECT pg_advisory_xact_lock(hashtextextended('booking_part:' \|\| pid, 0))` in sorted `participant_erp_id` order + SQLite `BEGIN IMMEDIATE` | AB/BA deadlocks when two concurrent group bookings share overlapping participants, plus TOCTOU overlap races. |
| **6. Optimistic Compare-And-Swap + Booking Idempotency** | Row revision matching + `idempotency_key` unique index | `booking_store.begin_booking_transition` (`WHERE booking_id = ? AND revision = ? AND status = ?`) + `gcal_appointments.idempotency_key` `UNIQUE` (`pgcode == 23505` replay lookup) | Conflicting concurrent confirm/reschedule/cancel mutations (`BookingStateError`) and duplicate booking creation across retries. |
| **7. PostgreSQL GiST Exclusion Constraint** | Kernel-enforced interval overlap constraint | `excl_gcal_appointment_participants_active_slot`: `EXCLUDE USING gist (participant_erp_id WITH =, tstzrange(start_at, end_at, '[)') WITH &&) WHERE (active_status IN ('PENDING_CONFIRMATION', 'CONFIRMING', 'CONFIRMED', 'RESCHEDULED'))` (`pgcode == 23P01` -> `BookingConflictError`) | Hard guarantee at the PostgreSQL storage engine level that no required or active participant can ever hold two overlapping active bookings simultaneously. |

---

## 4. Google Calendar Sync & Verification Guarantees

1. **Write-Owner Authorization (`writer.authorize_booking_write_owner`)**:
   - Checks whether the faculty host (preferred when distinct and holding `calendar.events` / `SCOPE_EVENTS`) or organizer holds write scope (`calendar.events`).
   - If neither holds write scope, `propose_booking` / `local_only` bookings remain fully functional inside AURA (`verification_status = "unverified"` or `"local_only"`) with an informative warning, whereas explicit `confirm_booking(..., sync_to_google=True)` records `BookingStatus.FAILED` (`reason="no_write_scope"`, HTTP `409`) without corrupting participant slot safety.
2. **Event Lifecycle Propagation**:
   - **Confirm**: `writer.create_single_event(..., aura_action_id=f"booking_{booking_id}_rev{revision}", send_updates="all", create_meet_link=want_meet)` writes the Google Calendar event idempotently, extracts `hangout_link` / `etag`, and verifies via `_verify_google_event_match`.
   - **Reschedule**: `writer.patch_single_event(..., expected_etag=reserved.google_etag, send_updates="all")` applies optimistic ETag (`If-Match`) concurrency against external Google Calendar edits, re-verifies, increments `revision`, and updates `gcal_appointment_participants` windows atomically.
   - **Cancel**: Enforce `cancellation_cutoff_minutes` for confirmed/rescheduled bookings (unless overridden by admin policy flag), deletes the Google event (`send_updates="all"`), and downgrades cleanly with warnings if Google deletion encounters a transient upstream error while ensuring AURA's slot is freed.
