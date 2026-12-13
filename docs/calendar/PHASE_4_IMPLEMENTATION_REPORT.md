# Phase 4 Implementation Report — University-Wide Calendar Intelligence & Multi-User Coordination

> **Branch:** `meet/calendar-phase1`
> **Scope:** Features A–J of `celender_phase4.md` spanning PostgreSQL 18.0 migrations, domain services, Google Calendar privacy/write helpers, FastMCP tools, FastAPI endpoints, Next.js BFF proxies, role-aware dashboards, settings, chat confirmation cards, SSE + Web Push notifications, and verification suites.

---

## 1. Executive Summary (Features A–J Coverage)

| Feature | Capability Implemented | Primary Modules |
|---|---|---|
| **A — User & Faculty Identity Resolution** | Trusted multi-source participant & faculty lookup (`user_identity_map`, optional ERP connector, `faculty_initials.json`, `faculty_emails.json`, `timetable_master` offline fallback) with student-faculty relationship checks | `directory_service.py`, `GET /calendar/directory/search` |
| **B — Faculty Availability & Office Hours** | Configurable recurring weekly & date-specific faculty office hours + break/blackout rules, privacy-stripped Google busy projection (`list_free_busy_normalized`), explicit completeness warnings | `availability_service.py`, `booking_store.py`, `FacultyAvailabilityPanel.tsx`, `/availability/rules`, `/availability/faculty/{id}` |
| **C — Multi-User Meeting Scheduling** | Authenticated multi-participant slot search across students/faculty with required vs optional attendance, Google busy aggregation, and participant confirmation tracking | `availability_service.py`, `GroupMeetingSchedulerModal.tsx`, `/availability/common-slots`, `/bookings` |
| **D — Deterministic Scheduling Optimizer** | Deterministic window slicing, timetable + appointment + Google busy merging, buffer & working-hours scoring, required-first ranking, and transparent `rank_reasons` | `availability_service.py`, `slot_engine.py` |
| **E — Shared University Events** | University, department, cohort, and invite-only events (seminars, workshops, club/office-hour sessions) with conflict checking, RSVP workflow (`going`/`interested`/`declined`), and Google Calendar sync | `shared_events_service.py`, `SharedEventsPanel.tsx`, `/shared-events` |
| **F — Intelligent Booking Assistant** | Conversational multi-turn booking inside `AuraChatGraph` -> `TimetableAgent` -> `planner_orchestrator` -> `BookingConfirmationCard` with slot alternatives, disambiguation, confirmation, reschedule, cancel, and status lookup | `planner_orchestrator.py`, `intent_extractor.py`, `use-aura-chat.ts`, `BookingConfirmationCard.tsx`, `CalendarPlanCard.tsx` |
| **G — Conflict Prevention & Concurrency** | Multi-layer conflict checks, optimistic revision locks (`CONFIRMING` transition state), PostgreSQL `pg_advisory_xact_lock`, `btree_gist` exclusion constraint (`excl_gcal_appointment_participants_active_slot`), and idempotency keys | `025_calendar_phase4_coordination.sql`, `booking_store.py`, `booking_service.py`, `task_store.py` |
| **H — Rescheduling, Cancellation & Detail Edits** | Lifecycle-enforced reschedule, cancel (cutoff checks), metadata updates, participant add/remove, Google Calendar patch/delete (`sendUpdates="all"`), and immutable `gcal_appointment_audit_log` | `booking_service.py`, `BookingsDashboardPanel.tsx`, `BookingCardItem.tsx`, `/bookings/{id}/{action,audit}` |
| **I — Notifications & Participant Coordination** | Unified persisted notification records (`gcal_notifications`) with unread counters, Web Push deep-linking (`/dashboard?tab=appointments`), live SSE (`/calendar/events`), and `aura:calendar-bookings-changed` UI refresh | `notification_coordinator.py`, `aura/app/sw.ts`, `use-calendar-bookings.ts`, `/notifications`, `/events` |
| **J — University Scheduling Rules** | Hierarchical `university` -> `department` -> `faculty` booking policies (`min_notice_minutes`, `max_horizon_days`, `min/max_duration_minutes`, `buffer_minutes`, `cancellation_cutoff_minutes`, `require_faculty_approval`, `allow_student_bookings`) | `booking_store.py`, `booking_schemas.py`, `FacultyAvailabilityPanel.tsx`, `/policies` |

---

## 2. File-by-File Change Inventory (Exact Measured Line Counts)

### 2.1 Database Migrations (`server/db/migrations/`)

| File | Status | Lines | Purpose |
|---|---|---:|---|
| `server/db/migrations/025_calendar_phase4_coordination.sql` | New | 298 | Phase 4 tables (`gcal_booking_policies`, `gcal_faculty_availability_rules`, `gcal_appointments`, `gcal_appointment_participants`, `gcal_shared_events`, `gcal_shared_event_rsvps`, `gcal_appointment_audit_log`, `gcal_notifications`), `btree_gist` exclusion constraint, idempotency indexes, `aura_app` grants |

### 2.2 Backend Google Calendar Integration (`server/rag/pipeline/google_calendar/`)

| File | Status | Lines | Purpose |
|---|---|---:|---|
| `server/rag/pipeline/google_calendar/reader.py` | New | 619 | Strict read-only calendar range reader + `list_free_busy_normalized` (`/freeBusy` with `403` `events.list` privacy-stripped fallback) |
| `server/rag/pipeline/google_calendar/writer.py` | Modified | 1,392 | `authorize_booking_write_owner`, single-event create/patch/verify/delete (`If-Match` etag, `send_updates`, Meet conference data) |
| `server/rag/pipeline/google_calendar/client.py` | Modified | 159 | `query_free_busy`, OAuth scope helpers (`calendar.events` vs `calendar.readonly`), token refresh |
| `server/rag/pipeline/google_calendar/token_vault.py` | Modified | 642 | Scope persistence, PG/SQLite credential vault alignment, multi-role token checks |
| `server/rag/pipeline/google_calendar/slot_service.py` | Modified | 128 | Slot helper alignment with Phase 4 availability |
| `server/rag/pipeline/google_calendar/meetings_service.py` | Modified | 74 | Caller-scoped own meetings retrieval |
| `server/rag/pipeline/google_calendar/__init__.py` | Modified | 80 | Exports & configuration validation |

### 2.3 Backend Timetable, Scheduling & Coordination (`server/rag/pipeline/timetable/`)

| File | Status | Lines | Purpose |
|---|---|---:|---|
| `server/rag/pipeline/timetable/booking_schemas.py` | New | 518 | Pydantic models (`BookingStatus`, `BookingType`, `ParticipantRSVP`, `DirectoryParticipant`, `OpaqueBusySpan`, `AppointmentRecord`, `BookingPolicy`, `SharedEventRecord`, etc.) |
| `server/rag/pipeline/timetable/booking_store.py` | New | 1,833 | Advisory/transactional PG & SQLite store for bookings, participants (`bool(req_flag)` on `is_required`), policies, rules, shared events, audit logs |
| `server/rag/pipeline/timetable/booking_service.py` | New | 1,207 | Proposal, confirmation, reschedule, cancellation, conflict checks, policy window validation, Google verification & notifications |
| `server/rag/pipeline/timetable/directory_service.py` | New | 653 | Multi-source directory search, single-match faculty resolution, and `verify_relationship_or_availability_access` |
| `server/rag/pipeline/timetable/availability_service.py` | New | 927 | Faculty availability resolution & deterministic multi-user slot optimizer (`find_common_meeting_slots`) |
| `server/rag/pipeline/timetable/shared_events_service.py` | New | 496 | Shared university event CRUD, visibility filtering, RSVP management, viewer conflict annotation |
| `server/rag/pipeline/timetable/notification_coordinator.py` | New | 517 | Persisted notifications, retryable Web Push / SSE dispatch, idempotent event emission |
| `server/rag/pipeline/timetable/planner_orchestrator.py` | New | 3,871 | Unified Phases 2–4 orchestrator supporting conversational appointment booking, disambiguation, plan revision, confirm/reschedule/cancel |
| `server/rag/pipeline/timetable/intent_extractor.py` | New | 1,322 | Structured intent & slot extraction (`_coerce_llm_intent_payload`, `approve`/`reject` follow-up actions) |
| `server/rag/pipeline/timetable/planning_schemas.py` | New | 597 | Plan/booking confirmation schemas & Phase 4 status enums |
| `server/rag/pipeline/timetable/plan_builder.py` | New | 2,049 | Deterministic plan assembly & hash generation |
| `server/rag/pipeline/timetable/plan_executor.py` | New | 1,120 | Revision/hash-bound idempotent plan execution & failure classification |
| `server/rag/pipeline/timetable/plan_verifier.py` | New | 455 | Post-execution verification against Google Calendar & booking store |
| `server/rag/pipeline/timetable/task_store.py` | New | 650 | Atomic `claim_task_execution` (`READY -> RUNNING`), revision & expiration guards |
| `server/rag/pipeline/timetable/calendar_mcp_client.py` | Modified | 455 | Role-gated discovery & `erp_id`/`confirm` schema stripping for Phases 1–4 MCP tools |
| `server/rag/pipeline/timetable/agent.py` | Modified | 934 | Conversational planner dispatch & non-RAG calendar/booking response synthesis |
| `server/rag/pipeline/timetable/tool_registry.py` | Modified | 450 | Role-scoped read/derived timetable tools |
| `server/rag/pipeline/timetable/service.py` | Modified | 1,297 | Effective timetable resolution & role field helpers |
| `server/rag/pipeline/timetable/notifier.py` | Modified | 351 | Web Push + scheduler notification hooks |

### 2.4 Backend MCP, Graph & FastAPI (`server/rag/mcp_servers/`, `server/api/`)

| File | Status | Lines | Purpose |
|---|---|---:|---|
| `server/rag/pipeline/aura_chat_graph.py` | Modified | 1,972 | Routes chat turns + `calendarAction` through `TimetableAgent` / orchestrator and streams SSE events |
| `server/rag/mcp_servers/gcal_server.py` | Modified | 686 | FastMCP server exposing Phase 4 coordination tools (`get_faculty_availability`, `find_common_meeting_slots`, `propose_appointment`, `confirm_appointment`, `get_booking_status`, `reschedule_appointment`, `cancel_appointment`, `create_group_meeting`, `get_shared_events`) |
| `server/api/routes/calendar_routes.py` | Modified | 2,318 | All Phase 4 REST endpoints + `/calendar/events` SSE stream + role/policy guards |
| `server/api/routes/chat_routes.py` | Modified | 955 | `calendarAction` handling & SSE `calendar-action` streaming |
| `server/api/routes/timetable_routes.py` | Modified | 404 | Timetable + notification compatibility |
| `server/api/schemas.py` | Modified | 89 | `CalendarActionInput` validation (`reason` max 500, optional `taskId`/`planRevision` when `bookingId` supplied) |
| `server/api/api.py`, `server/api/app.py`, `server/api/deps.py` | Modified | 269 / 134 / 131 | Router registration, lifespan services, concurrency locks |

### 2.5 Frontend BFF Routes (`aura/app/api/`)

| File | Status | Lines | Purpose |
|---|---|---:|---|
| `aura/lib/api/calendar-proxy.ts` | New | 88 | `proxyCalendarRequest`, `readJsonBody`, `isValidIdSegment` (guest block + internal JWT) |
| `aura/lib/api/backend.ts` | Modified | 51 | `backendUrl` helper |
| `aura/app/api/calendar/status/route.ts` | Modified | 7 | Migrated to `proxyCalendarRequest` |
| `aura/app/api/calendar/disconnect/route.ts` | Modified | 7 | Migrated to `proxyCalendarRequest` |
| `aura/app/api/calendar/connect/route.ts` | Modified | 24 | `return_to` allowlist + `?scope=events\|readonly` validation |
| `aura/app/api/calendar/meetings/route.ts` | Modified | 23 | `YYYY-MM-DD` date validation via `proxyCalendarRequest` |
| `aura/app/api/calendar/directory/search/route.ts` | New | 34 | Directory search BFF proxy (`q`, `role`, `limit`) |
| `aura/app/api/calendar/availability/rules/route.ts` | New | 58 | Faculty weekly & date-override rules `GET`/`PUT` |
| `aura/app/api/calendar/availability/rules/[ruleId]/route.ts` | New | 18 | Delete faculty rule by validated ID |
| `aura/app/api/calendar/availability/faculty/[facultyId]/route.ts` | New | 51 | Faculty availability slots (`duration_minutes >= 5`) |
| `aura/app/api/calendar/availability/common-slots/route.ts` | New | 37 | Multi-user common slot finder (`POST`) |
| `aura/app/api/calendar/policies/route.ts` | New | 44 | Policy `GET`/`PUT` (`duration >= 5`) |
| `aura/app/api/calendar/bookings/route.ts` | New | 73 | Booking list & creation (`faculty_appointment`, `office_hours`, `advising`, `group_meeting`) |
| `aura/app/api/calendar/bookings/[bookingId]/route.ts` | New | 82 | Booking detail & `PATCH` (normalizes `add_participants`/`add_participant_erp_ids` and `remove_participants`/`remove_participant_erp_ids`) |
| `aura/app/api/calendar/bookings/[bookingId]/action/route.ts` | New | 52 | Booking `confirm`, `reschedule`, `cancel` actions (`reason` max 500) |
| `aura/app/api/calendar/bookings/[bookingId]/audit/route.ts` | New | 18 | Booking audit history `GET` |
| `aura/app/api/calendar/shared-events/route.ts` | New | 72 | Shared campus events list/create (`visibility`, `category`, dates) |
| `aura/app/api/calendar/shared-events/[eventId]/route.ts` | New | 72 | Event `PATCH`/`DELETE` (`scheduled`->`ACTIVE`, `updated`->`UPDATED`, `cancelled`->`CANCELLED`) |
| `aura/app/api/calendar/shared-events/[eventId]/rsvp/route.ts` | New | 38 | Shared event RSVP `POST` |
| `aura/app/api/calendar/notifications/route.ts` | New | 34 | Notifications `GET` (`unread_only`, `limit`) |
| `aura/app/api/calendar/notifications/[notificationId]/read/route.ts` | New | 18 | Mark read / `all` read `POST` |
| `aura/app/api/calendar/events/route.ts` | New | 91 | Authenticated SSE proxy (`no-cache`, `Cache-Control: no-store`) |
| `aura/app/api/chat/route.ts` | Modified | 397 | Extended `calendarActionSchema` (`bookingId`, `bookingRevision`, `planHash`, `reschedule`, `reason` max 500) |
| `aura/app/api/auth/history/route.ts` | Modified | 333 | Extended `calendar_action` persistence (`booking_confirmation`, `reason` max 500, `nullishToUndef`) |

### 2.6 Frontend UI, Hooks, Types & Service Worker (`aura/`)

| File | Status | Lines | Purpose |
|---|---|---:|---|
| `aura/lib/chat-types.ts` | Modified | 656 | Phase 4 TypeScript contracts (`AppointmentRecord`, `DirectoryParticipant`, `SharedEventRecord`, `UnifiedNotificationRecord`, `CalendarActionData`, etc.) |
| `aura/lib/api/calendar-bookings-client.ts` | New | 109 | Typed BFF client helpers + normalized `fetchBookingAuditLog` (`audit_log ?? entries ?? history`, `audit_id ?? id`) |
| `aura/hooks/use-calendar-bookings.ts` | New | 252 | Bookings, notifications, `EventSource` SSE + `aura:calendar-bookings-changed` event listener |
| `aura/hooks/use-faculty-availability.ts` | New | 204 | Faculty rules & booking policy management hook |
| `aura/hooks/use-shared-events.ts` | New | 193 | Shared campus events & RSVP hook |
| `aura/hooks/use-google-calendar-sync.ts` | Modified | 377 | Added `scope`, `requireTimetableSyncScope` (false for faculty), `canWriteCalendar`, `calendarScope` |
| `aura/hooks/use-calendar-sync-status.ts` | Modified | 140 | Sync status hook alignment |
| `aura/hooks/use-aura-chat.ts` | Modified | 1,569 | Phase 4 `CALENDAR_STATUS_LABELS` & booking-change window event dispatches |
| `aura/app/sw.ts` | Modified | 118 | `sanitizeNotificationUrl` & Web Push deep links (`/dashboard?tab=appointments`) |
| `aura/app/dashboard/dashboard-shell.tsx` | Modified | 71 | Role-aware dashboard routing (`student` -> `StudentAcademicDashboard`, `faculty*`/`dean*`/`registrar` -> `FacultyCalendarDashboard`) |
| `aura/app/settings/page.tsx` | Modified | 140 | Unlocked Calendar Settings entry card for `faculty` |
| `aura/app/settings/calendar/page.tsx` | Modified | 286 | Faculty-unlocked calendar settings (hides student timetable sync, renders connect & availability panels) |
| `aura/components/features/settings/FacultyCalendarConnectCard.tsx` | New | 156 | Read-only default vs explicit `calendar.events` opt-in control |
| `aura/components/features/settings/FacultyAvailabilityPanel.tsx` | New | 286 | Weekly office hours & booking policy rule editor |
| `aura/components/features/dashboard/StudentAcademicDashboard.tsx` | Modified | 255 | Added `Appointments & Meetings` and `Campus Events` tabs |
| `aura/components/features/dashboard/FacultyCalendarDashboard.tsx` | New | 225 | Role-aware faculty dashboard (`Schedule`, `Appointments & Meetings`, `Campus Events`, `Availability & Office Hours`) |
| `aura/components/features/dashboard/BookingsDashboardPanel.tsx` | New | 186 | Unified appointments list, status filters, notifications banner, proposal/group triggers |
| `aura/components/features/dashboard/BookingCardItem.tsx` | New | 231 | Confirm/Reschedule/Cancel actions, inline reschedule form, Meet link & expandable audit trail |
| `aura/components/features/dashboard/BookingProposalForm.tsx` | New | 286 | Live faculty directory search, available slot picker (`office_hours` / `faculty_appointment`), conflict warnings |
| `aura/components/features/dashboard/GroupMeetingSchedulerModal.tsx` | New | 297 | Multi-user directory search, required/optional roles, common-slot ranking display, group meeting creation |
| `aura/components/features/dashboard/SharedEventsPanel.tsx` | New | 238 | Shared campus event discovery, category/visibility filters, RSVP controls, faculty creation form |
| `aura/components/features/chat-ui/BookingConfirmationCard.tsx` | New | 241 | Chat confirmation card (`Confirm`, inline `Reschedule` via `buildRescheduleRange`, `Cancel`, status & failure states) |
| `aura/components/features/chat-ui/CalendarPlanCard.tsx` | New | 290 | Multi-step plan card forwarding `planHash`, `availability_summary`, `Approve`/`Reject` |
| `aura/components/features/chat-ui/{ChatShell,Message,MessageList,PlanItemRow,TimetableSyncCard}.tsx` | Modified | 291 / 424 / 165 / 126 / 78 | Rendered `BookingConfirmationCard` & `CalendarPlanCard`, faculty `requireTimetableSyncScope: false`, `onBookingPrompt` wiring |

### 2.7 Test Suites (`server/` and `aura/`)

| File | Status | Lines | Purpose |
|---|---|---:|---|
| `server/rag/pipeline/tests/test_calendar_phase4_api_security.py` | New | 581 | API, RBAC, IDOR, SSE, policy, and participant `PATCH` security tests |
| `server/rag/pipeline/tests/test_calendar_phase4_availability_optimizer.py` | New | 1,075 | Availability normalization, privacy strip, and deterministic optimizer tests |
| `server/rag/pipeline/tests/test_calendar_phase4_bookings_concurrency.py` | New | 1,406 | Booking lifecycle, PG concurrency, revision locking, cancellation cutoff tests |
| `server/rag/pipeline/tests/test_calendar_phase4_mcp_chat.py` | New | 979 | FastMCP schema stripping, agent booking conversations, plan revision & verify tests |
| `server/tests/test_calendar_live_api.py` | New | 1,302 | Live Google Calendar v3 & Groq + PostgreSQL 18.0 E2E suites |
| `aura/tests/calendar-phase4-frontend.test.tsx` | New | 724 | §9I frontend unit & integration suite covering BFF routes, hooks, dashboards, settings, chat cards, and loading/error/empty/action states |
| `aura/tests/e2e/calendar-phase4-coordination.spec.ts` | New | 176 | Playwright E2E spec for multi-user booking coordination |

---

## 3. Frontend Architecture Highlights

1. **Uniform BFF Proxy Pattern (`proxyCalendarRequest`):** All 20 Phase 4/legacy calendar BFF routes route through `proxyCalendarRequest`, ensuring consistent unauthenticated/guest blocking (`401`), session-minted internal JWT signing, structured backend error extraction, and `cache: "no-store"`.
2. **Role-Aware Dashboards & Unlocked Faculty Settings:** `dashboard-shell.tsx` routes `student` users to `StudentAcademicDashboard` and `faculty*` / `dean*` / `registrar` users to `FacultyCalendarDashboard`. `/settings` and `/settings/calendar` now support faculty without exposing student-only timetable sync toggles (`requireTimetableSyncScope: false`), presenting `FacultyCalendarConnectCard` (read-only default vs `calendar.events` opt-in) alongside `FacultyAvailabilityPanel`.
3. **Real-Time Booking Coordination:** `use-calendar-bookings.ts` pairs REST operations with an authenticated `EventSource("/api/calendar/events")` stream and `window.addEventListener("aura:calendar-bookings-changed", ...)` so bookings confirmed via conversational chat (`BookingConfirmationCard` inside `Message.tsx`) update the dashboard without manual reloads. Service Worker push notifications route deep links safely via `sanitizeNotificationUrl` in `aura/app/sw.ts`.
4. **Component Modularity & Strict Typing:** All 16 new/refactored Phase 4 React UI components remain under 300 lines (largest: `GroupMeetingSchedulerModal.tsx` at 297 lines), contain zero `any` casts or `@ts-ignore` directives, and emit zero React `act(...)` warnings in unit tests.

---

## 4. Verification Summary (Observed Post-Final-Edit Results from `#103`)

- **Backend Unit & Pipeline Suite:** `1,591 passed, 78 skipped, 3 deselected` (`84%` overall branch/statement coverage across `16,022` statements; Phase 4 core scheduling/booking/availability/directory/shared-events modules at **91%–99%** coverage).
- **Backend Core Server Tests:** `334 passed, 20 skipped, 9 deselected` (`30 subtests passed`).
- **AST Security Guard (`test_write_tool_removal.py`):** `2 passed in 0.07s`.
- **PostgreSQL 18.0 Migration & Concurrency Suite:** Migrations `000`–`025` idempotent (`2x` verified), `btree_gist` `1.8` & `excl_gcal_appointment_participants_active_slot` active, `149 passed in 8.53s` across 14 PG/Phase 1/3/4 test files, plus real PG 18.0 `PATCH /bookings/{id}` verification (`[200, 200, 200, 200]`).
- **Frontend (`aura/`):** `npm run lint` -> `0 errors` (5 pre-existing warnings); `npm run type-check` -> `0 errors`; `npm test` -> `25/25 files, 244/244 tests passed` (0 `act(...)` warnings); `npm run build` -> exited 0 (`50 pages` + `/sw.js`).
- **Playwright Listing:** `npx playwright test --list` -> `13 tests in 5 files` (Chromium binary not installed locally).
- **Live External API Suites (`server/tests/test_calendar_live_api.py`):** Post-`#98` live Groq + PG 18.0 (`aura_phase4_test`, dropped cleanly): batch `-k "groq"` ran `4 passed, 1 failed` (`test_live_groq_phase4_multiuser_booking_e2e` hit single-key Groq HTTP `429` burst saturation) and passed `1/1 in 3.45s` on immediate isolated re-run. Post-`#95` live batch (prior to `#98`/`#99` `booking_store`/`calendar_routes`/`aura/` edits; `client.py`/`reader.py`/`writer.py`/`token_vault.py` unchanged afterward) passed **9/9 in 141.55s** across all 4 live Google Calendar API v3 roundtrips (`POST /freeBusy` `403` -> `events.list` fallback + attendees/Meet) and all 5 Groq + PG 18.0 tests. See [PHASE_4_TESTING_REPORT.md](file:///Users/meetvirugama/AURA/docs/calendar/PHASE_4_TESTING_REPORT.md) for full breakdowns.

---

## 5. Deployment & Runtime Configuration Guide

### 5.1 Environment Variable Reference (Names Only)

#### Backend (`server/.env`)
- **Database & Auth:** `AUTH_DB_URL` / `TEST_DATABASE_URL` (PostgreSQL 18.0 connection URI with `btree_gist`), `INTERNAL_JWT_SECRET`, `INTERNAL_RESOLVE_SECRET`
- **Google Calendar OAuth & Vault:** `GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`, `GOOGLE_CALENDAR_REDIRECT_URI`, `GOOGLE_CALENDAR_VAULT_KEY`, `GOOGLE_CALENDAR_VAULT_DB`, `GOOGLE_CALENDAR_SEMESTER_END`
- **Workers & AI:** `AURA_CALENDAR_SYNC_ENABLED`, `AURA_WARMUP`, `AURA_SCHEDULER_ENABLED`, `GROQ_API_KEY` (and optional `LLM_PROVIDER_ORDER`, `AURA_MCP_TIMEOUT_SECONDS`, `CHAT_CONCURRENCY`, `CHAT_QUEUE_WAIT_TIMEOUT`)
- **Web Push (when enabled):** VAPID key environment variables used by `aura` / `notifier.py`

#### Frontend (`aura/.env.local` / `.env`)
- **Upstream & Auth:** `BACKEND_URL`, `NEXTAUTH_SECRET`, `NEXTAUTH_URL`, `INTERNAL_JWT_SECRET`, `INTERNAL_RESOLVE_SECRET`
- **Google OAuth:** `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`
- **Demo Accounts (Dev Only):** `ENABLE_DEMO_ACCOUNTS`, `DEMO_STUDENT_PASSWORD`, `DEMO_FACULTY_PASSWORD`, `DEMO_ADMIN_PASSWORD`

### 5.2 Database & Service Startup Commands

```bash
# 1. Apply PostgreSQL 18.0 migrations (000 through 025, requires btree_gist)
server/.venv/bin/python server/db/migrate.py

# 2. Start FastAPI backend
cd server && .venv/bin/uvicorn api.app:app --host 0.0.0.0 --port 8000

# 3. Start Next.js frontend
cd aura && npm ci && npm run build && npm run start
```

### 5.3 Manual Google OAuth & Production Checklist

1. Configure Google Cloud Console OAuth Consent Screen and register the production redirect URI matching `GOOGLE_CALENDAR_REDIRECT_URI`.
2. Add both `calendar.readonly` and opt-in `calendar.events` scopes in Google Cloud Console; keep app test users updated until Google OAuth app verification is completed.
3. Verify `btree_gist` extension privileges on production PostgreSQL 18.0 (`CREATE EXTENSION IF NOT EXISTS btree_gist;`) and confirm `aura_app` role grants from `025_calendar_phase4_coordination.sql`.
4. Provision Playwright Chromium in CI containers if running `aura/tests/e2e/*.spec.ts` headlessly.
