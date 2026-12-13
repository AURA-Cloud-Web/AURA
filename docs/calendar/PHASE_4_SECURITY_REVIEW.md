# Phase 4 Security Review — University-Wide Calendar Intelligence & Multi-User Coordination

> **Audit Scope:** Features A–J of `celender_phase4.md` across `server/` and `aura/`, evaluated after the final Phase 4 verification fixes (`#98`, `#99`, `#100`, `#101`) and verified in `#103` on branch `meet/calendar-phase1`.
> **Status:** **PASS — 0 open security defects** across static AST analysis, BFF/API unit tests, PostgreSQL 18.0 concurrency tests, and frontend validation gates.

---

## 1. Security Architecture Overview

Phase 4 enforces defense-in-depth across four trust boundaries:

```mermaid
flowchart TD
    Browser["Browser Client (Next.js App)"] -->|"Session Cookie"| BFF["Next.js BFF Routes (aura/app/api/calendar/*)"]
    BFF -->|"Session Check + Role/Guest Block + Zod Schema + Signed Internal JWT"| FastAPI["FastAPI Backend (server/api/routes/calendar_routes.py)"]
    FastAPI -->|"Identity Context (never model-supplied IDs)"| Services["Domain Services (directory, availability, booking, shared_events)"]
    Agent["AuraChatGraph / TimetableAgent"] -->|"Read & Derived Tools Only"| MCP["FastMCP gcal_server (erp_id & confirm stripped from model schema)"]
    PlanGate["PlanExecutor / BookingConfirmationCard"] -->|"Confirmed revision + plan_hash + claim_task_execution"| Services
    Services --> PG["PostgreSQL 18.0 (advisory xact lock + GiST exclusion + audit log)"]
    Services -->|"authorize_booking_write_owner + SCOPE_EVENTS"| GCal["Google Calendar API v3"]
```

### Critical Security Rules (`celender_phase4.md` §8 Compliance Matrix)

| §8 Requirement | Implementation Mechanism | Verified Evidence |
|---|---|---|
| 1. Never trust user-provided identity or role fields | `proxyCalendarRequest` (`aura/lib/api/calendar-proxy.ts`) extracts `erpId`, `role`, `department`, `email`, `facultyInitials` exclusively from `getServerSession(authOptions)` and mints a short-lived `INTERNAL_JWT_SECRET` token; FastAPI resolves `Identity` via `require_identity` (`Depends`) | `aura/lib/api/calendar-proxy.ts`, `calendar_mcp_client.py` (`_STRIPPED_SCHEMA_FIELDS = {"erp_id", "confirm"}`) |
| 2. Never expose private calendar event details during availability queries | `reader.list_free_busy_normalized` returns strictly `{start, end, availability_state}` (`free` / `busy` / `tentative`) with zero `summary`, `description`, `location`, or attendee emails; `/calendar/meetings` operates strictly on `identity.erp_id` | `server/rag/pipeline/timetable/availability_service.py`, `test_calendar_phase4_api_security.py` |
| 3. Never allow an LLM to bypass server-side authorization | All booking mutations (`confirm`, `reschedule`, `cancel`, `create_group_meeting`) invoke `booking_service.*(actor_identity, ...)` regardless of caller (`HTTP` or `MCP`) | `calendar_mcp_client.py`, `booking_service.py`, `shared_events_service.py` |
| 4. Never execute a write operation without required approval | Mutating MCP/planner actions are gated behind confirmation UI (`BookingConfirmationCard` / `CalendarPlanCard`), `task_store.claim_task_execution`, and `booking_service.confirm_booking` (`require_faculty_approval`) | `task_store.py`, `plan_executor.py`, `booking_service.py` |
| 5. Never execute a stale approved plan without revalidation | `claim_task_execution` asserts `current_revision == expected_revision`, `plan_hash == expected_plan_hash`, and `expires_at > now_utc`; booking actions verify `expected_revision` + fresh availability re-check | `task_store.py`, `booking_service.py` |
| 6. Never log OAuth tokens or sensitive event details | OAuth tokens stay encrypted inside `token_vault`; availability queries strip event titles; secret scan across all Phase 4 changes shows 0 token/secret leaks | Secret scan in `#103` (`PROD_SECRET_HITS: 0`), `token_vault.py` |
| 7. Never claim booking succeeded without verification | Post-write Google verification (`_verify_google_event_match` / `writer.verify_single_event`) sets `verification_status`; failed writes surface explicit status/warnings | `booking_service.py`, `BookingConfirmationCard.tsx` |
| 8. Never allow unauthorized cancellation/modification | `booking_store.begin_booking_transition(..., require_manager=(role != "admin"))` restricts destructive transitions to organizer/host (or admin); `shared_events_service` restricts updates/cancels to organizer or admin | `booking_service.py`, `booking_store.py`, `shared_events_service.py` |
| 9. Never assume an MCP tool is secure because it is called internally | `_public_schema` strips `erp_id` and `confirm` from LLM-visible JSON schemas; `calendar_mcp_client` injects verified `identity.erp_id` at dispatch time and validates `allowed_roles` | `calendar_mcp_client.py`, `test_calendar_phase4_mcp_chat.py` |
| 10. Keep an audit trail for important booking actions | Every propose, confirm, reschedule, detail update, and cancel inserts an immutable row into `gcal_appointment_audit_log` (plus `audit_log.log_action`) exposed via `/calendar/bookings/{id}/audit` | `booking_store.py`, `calendar_routes.py` |

---

## 2. Role-Based Access Control (RBAC) & IDOR Protections

### 2.1 Guest & Unauthenticated Rejection

- **Frontend BFF Gate (`aura/lib/api/calendar-proxy.ts`):** `proxyCalendarRequest` rejects missing sessions, missing `erpId`, missing `role`, or `user.role === "guest"` with `401 Unauthorized` before contacting FastAPI. Dedicated routes (such as `aura/app/api/calendar/events/route.ts`) perform the exact same session and guest guard before opening SSE streams.
- **Backend Gate (`server/api/routes/calendar_routes.py`):** `_require_phase4_user(identity)` restricts all Phase 4 routes to `identity.role in ("student", "faculty", "admin")` with non-empty `identity.erp_id`, returning `403` otherwise.
- **Slots & Push Alignment:** `GET /calendar/slots/{faculty_erp_id}` (`calendar_routes.py`) enforces `_require_phase4_user` AND `verify_relationship_or_availability_access(identity, faculty_erp_id)`; Web Push subscription (`POST /push/subscribe`) allows `faculty` in addition to `student` while blocking `guest`.

### 2.2 Role & Resource Ownership Matrix

| Resource / Action | `guest` | `student` | `faculty` | `admin` | Enforcement Source |
|---|---|---|---|---|---|
| `GET /calendar/directory/search` | 401/403 | Allowed (masked student-to-student emails when unrelated) | Allowed | Allowed | `directory_service.py`, `calendar_routes.py` |
| `GET /calendar/slots/{faculty_id}` & `/availability/faculty/{faculty_id}` | 401/403 | Allowed **only** if ERP shared course / BTP / advisee / mentor / timetable instructor / published office hours (`verify_relationship_or_availability_access`) | Allowed | Allowed | `directory_service.py`, `calendar_routes.py` |
| `GET/PUT/DELETE /calendar/availability/rules` | 401/403 | 403 Forbidden | Own `erp_id` only (server ignores client `faculty_erp_id`) | Any `faculty_erp_id` | `calendar_routes.py` |
| `GET /calendar/policies` | 401/403 | Read effective policy | Read effective policy | Read effective policy | `calendar_routes.py` |
| `PUT /calendar/policies` | 401/403 | 403 Forbidden | Own `faculty` policy scope only | `university`, `department`, or `faculty` scope | `calendar_routes.py` |
| `GET /calendar/bookings` & `GET /bookings/{id}` | 401/403 | Participant or organizer only (`404`/`403` otherwise) | Participant, host, or organizer only | Allowed | `booking_store.py`, `booking_service.py` |
| `POST /calendar/bookings/{id}/confirm` | 401/403 | When `require_faculty_approval` is true, blocked (`403 BookingForbiddenError`) for student-to-faculty bookings | Allowed as `host_erp_id` / manager | Allowed | `booking_service.py` |
| `POST /calendar/bookings/{id}/reschedule` or `/cancel` | 401/403 | Organizer/host only (`require_manager=True`); cancellation cutoff enforced | Organizer/host only (`require_manager=True`) | Allowed | `booking_service.py`, `booking_store.py` |
| `GET /calendar/shared-events` | 401/403 | Filtered by `visibility_scope` (`university`, matching `department`, matching `cohort`, or explicit invite) | Allowed | Allowed | `shared_events_service.py` |
| `POST/PATCH/DELETE /calendar/shared-events` | 401/403 | 403 Forbidden on create (`_is_privileged_publisher` / role gate) | Privileged publisher create; organizer-only edit/cancel | Allowed | `calendar_routes.py`, `shared_events_service.py` |
| `POST /calendar/notifications/{id}/read` & `GET /calendar/events` | 401/403 | Scoped to caller `identity.erp_id` | Scoped to caller `identity.erp_id` | Scoped to caller `identity.erp_id` | `notification_coordinator.py`, `calendar_routes.py` |

### 2.3 Cross-User Data Isolation & Privacy-by-Design

- **Student-to-Student Isolation:** `GET /calendar/meetings` reads strictly `identity.erp_id` (no target user ID parameter exists). `POST /calendar/availability/common-slots` auto-includes `identity.erp_id` and returns only per-participant availability state (`available` / `busy` / `tentative`) and candidate scores — never event summaries, course rosters, or private locations.
- **Google Calendar Free/Busy Privacy Projection:** When `POST /calendar/v3/freeBusy` returns `HTTP 403` for `calendar.events`-scoped tokens (`SCOPE_EVENTS`), `reader.list_free_busy_normalized` falls back to `list_events_in_range()` and immediately strips all event titles, descriptions, attendees, and organizers into `OpaqueBusySpan` (`start`, `end`, `availability_state`), logging zero private metadata.
- **Faculty Write Opt-In & Calendar Ownership (`authorize_booking_write_owner`):** Faculty connect with `calendar.readonly` by default (`?scope=readonly`) and must explicitly opt in to `calendar.events` (`?scope=events`) via `FacultyCalendarConnectCard` to host attendee-synced Google Calendar events (`sendUpdates="all"`). Unlinked or read-only tokens are never escalated (`CalendarWriteError` 403).

---

## 3. AI Safety, Write Isolation & Prompt/Tool Injection Defenses

### 3.1 AST Write-Tool Guard (`test_write_tool_removal.py`)

`server/rag/pipeline/tests/test_write_tool_removal.py` parses ASTs across `server/rag/pipeline/google_calendar/*.py` to verify that HTTP write-like method calls (`.post`, `.put`, `.patch`, `.delete`, `.insert`, `.update`, `.write`) appear ONLY in explicitly audited allowlisted modules:

- `client.py`: `.post` (OAuth token refresh endpoint only)
- `writer.py`: `.post`, `.delete` (tagged AURA calendar writes only)
- `revoke.py`: `.post` (OAuth token revocation during disconnect)
- `retry_queue.py`: `.post`, `.patch` (retrying previously authorized calendar events)

Read-only modules such as `reader.py` remain strictly devoid of any mutating HTTP or dict-update calls (`2 passed in 0.07s` in `#103`).

### 3.2 MCP Tool Schema Stripping & Role Gate

In `server/rag/pipeline/timetable/calendar_mcp_client.py`:
- `_STRIPPED_SCHEMA_FIELDS = frozenset({"erp_id", "confirm"})` removes both identity and confirmation parameters from every schema sent to the LLM.
- `_allowed_roles_for_tool` limits Phase 1–3 timetable sync tools to `student`, public schedule read tools appropriately, and Phase 4 coordination tools to `["student", "faculty", "admin"]`.
- `erp_id` is always injected server-side from `identity` at dispatch time; prompt text in an event description or user message cannot override target ownership or set `confirm=True`.

### 3.3 Confirmation Replay, Stale Plans & Prompt Injection

- **Revision + Plan Hash Binding:** `plan_executor.py` and `task_store.claim_task_execution` lock the task row (`pg_advisory_xact_lock` on Postgres), validate `task.status == READY`, `task.confirmation_status == "CONFIRMED"`, `task.current_revision == expected_revision`, `task.plan_hash == expected_plan_hash`, and `task.expires_at > now_utc`. Replaying a previous approval or executing after plan mutation raises `TaskRevisionMismatchError` / `TaskStateError`.
- **Booking State Machine & Advisory Locking:** `booking_store.begin_booking_transition` transitions active bookings atomically through `BookingStatus.CONFIRMING` with `expected_revision` optimistic concurrency checks, preventing double-confirm, double-reschedule, and confirm/cancel race conditions. PostgreSQL enforces `excl_gcal_appointment_participants_active_slot` (`btree_gist` exclusion constraint) as the final DB-level barrier against double-booked slots.
- **Prompt Injection Hardening:** Event descriptions, titles, and cancellation reasons undergo Zod length/format bounds on the BFF, Pydantic validation on FastAPI, parameterized SQL bindings across `booking_store.py`, and safe React text rendering (`whitespace-pre-wrap` / no `dangerouslySetInnerHTML` on booking metadata) in the UI.

---

## 4. Input Validation, SSRF/Redirect & BFF Controls

- **URL Segment Validation:** Dynamic Next.js BFF routes (`[ruleId]`, `[bookingId]`, `[eventId]`, `[notificationId]`, `[facultyId]`) validate path parameters via `isValidIdSegment` (`/^[a-zA-Z0-9_-]{1,128}$/`) before proxying to FastAPI, blocking path traversal.
- **OAuth Redirect Allowlist (`aura/app/api/calendar/connect/route.ts` & `calendar_routes.py`):** `return_to` is checked against an explicit allowlist (`{"/", "/dashboard", "/settings/calendar"}`) and defaults to `"/dashboard"` to eliminate open-redirect (`//evil.com`, `../`) attacks; `?scope` is restricted to `{"events", "readonly"}`.
- **Service Worker Notification URL Sanitization (`aura/app/sw.ts`):** `sanitizeNotificationUrl` normalizes deep links from Web Push notifications to same-origin paths (`/` fallback if invalid or cross-origin).
- **BFF Request Body Schemas (Zod):**
  - `aura/app/api/chat/route.ts` & `aura/app/api/auth/history/route.ts`: Validate `calendarAction` / `calendar_action` fields, require `(taskId && planRevision !== undefined) || bookingId` on reschedule confirmations, and enforce `reason` max length `500`.
  - `aura/app/api/calendar/**`: Enforce strict types, bounded date strings (`YYYY-MM-DD`), minimum durations (`>= 5` minutes), bounded array sizes, and explicit enums (`BookingType`, `ParticipantRSVP`, `SharedEventCategory`).

---

## 5. Security Review History & Resolved Verification Findings

Verification waves `#87` and `#97` surfaced concrete cross-layer and security-parity findings, all of which were fixed and confirmed resolved in `#103`:

| Finding ID & Wave | Severity | Issue Found | Fix Implemented | Verification Outcome |
|---|---|---|---|---|
| **#87 / Legacy Routes** | High | Legacy Next.js calendar routes (`connect`, `disconnect`, `status`, `meetings`) lacked uniform `proxyCalendarRequest` guest/session enforcement and `?scope` / `return_to` validation | Migrated all legacy routes onto `proxyCalendarRequest` (401 on guests) and added explicit `ALLOWED_RETURN_TO` & `ALLOWED_SCOPES` checks | Verified in `#90` & `#103` (`calendar-phase4-frontend.test.tsx`) |
| **#87 / `/slots/{faculty_erp_id}`** | High | Student access check needed uniform enforcement on legacy `/slots/{faculty_erp_id}` as well as `/availability/faculty/{faculty_id}` | Enforced `_require_phase4_user` and `verify_relationship_or_availability_access` on both endpoints | Verified in `#103` (`test_calendar_phase4_api_security.py`) |
| **#87 / Booking Reschedule BFF/UI Parity** | Medium | `BookingConfirmationCard` reschedule needed valid ISO `startAt` + `endAt` bounds and `planHash` binding across `chat/route.ts` and `history/route.ts` | Updated `BookingConfirmationCard` (`buildRescheduleRange`) + BFF/history Zod `.refine` & backend duration auto-fill | Verified in `#90`, `#97`, `#103` |
| **#97 Defect #5A (PG `is_required`)** | High | `booking_store.update_appointment_details` bound integer `1/0` to PostgreSQL `BOOLEAN` column `is_required`, causing HTTP `500 DatatypeMismatch` on `PATCH /bookings/{id}` | Updated `booking_store.py:1551` to bind `bool(req_flag)` (compatible with both SQLite and PostgreSQL 18.0) | Verified on real PG 18.0 in `#100` & `#103` (`[200, 200, 200, 200]`) |
| **#97 Defect #5B (`PATCH` Participant Key Parity)** | Medium | BFF `PATCH /api/calendar/bookings/[bookingId]` only accepted `*_erp_ids` while backend expected `add_participants`/`remove_participants` | Normalized both `add_participants` / `add_participant_erp_ids` and `remove_participants` / `remove_participant_erp_ids` across BFF (`[bookingId]/route.ts`) and FastAPI (`calendar_routes.py`) | Verified in `#100`, `#101`, `#103` |
| **#97 / History `reason` Parity** | Low | `aura/app/api/auth/history/route.ts` capped `calendar_action.reason` at `128` chars vs backend/chat `500` chars | Raised `calendar_action.reason` cap in `history/route.ts` to `.max(500)` with unit test in `calendar-phase4-frontend.test.tsx` | Verified in `#101` & `#103` (`244/244` Vitest pass) |

### Residual Risk Assessment

1. **Unverified Google OAuth App Consent Cap:** While Google Cloud OAuth verification is pending, tokens are limited to configured test users; mitigated by explicit scope separation (`readonly` default, opt-in `events`).
2. **In-Process SSE Fan-Out:** Real-time SSE events on `/calendar/events` use an in-process bus backed by persisted `gcal_notifications` rows in PostgreSQL; multi-worker deployments degrade gracefully to DB polling without authorization bypass because every poll/stream re-checks `identity.erp_id`.
3. **E2E Headless Browser Binary:** Playwright tests (`13 tests` across 5 files) are syntax/listing-verified (`npx playwright test --list`), though Chromium execution awaits CI/container browser provisioning.
