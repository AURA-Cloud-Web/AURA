# Verified Bug Reproductions & Remediation Ledger

Every bug listed below was reproduced against the live stack (`:3000` / `:8000` / PostgreSQL) or automated black-box harness during Phases 1–12.

---

## BUG-01 [CRITICAL] — Broken IPv6-First Timeout on Outbound `googleapis.com` Calls for Connected Calendars
- **Area / Endpoints**: `POST /calendar/availability/common-slots`, `reader.list_free_busy_normalized`, `google_calendar/client.py` (`requests.post(..., timeout=10)`).
- **Pre-Fix / Live Observation**: Calling `POST /calendar/availability/common-slots` as student `DEMO123` with linked user `202401243` (`gcal_tokens = 1`) stalled past `60s` (`TimeoutError`) inside `urllib3.util.connection.create_connection` -> `with_backoff` (`google_calendar/client.py:150`). Empirical socket check showed `AF_INET6` to `www.googleapis.com:443` timed out (`3.01s`) while `AF_INET` connected in `0.05s`.
- **Root Cause**: `requests`/`urllib3` tries every DNS `AAAA` record sequentially (`timeout=10` per attempt) compounded by `with_backoff` retries on hosts without outbound IPv6 routing; additionally `common-slots` triggers live `list_free_busy_normalized` on linked participants regardless of requester relationship.
- **Status**: **OPEN (Documented Risk)** — Outside scoped Phase 12 hotfix set (no edits to `google_calendar/client.py`); live `COMMON-FAC-02` / `COMMON-PEER-FAC` verified `200` for unlinked users.

## BUG-02 [HIGH] — Booking Policy `working_days` / `work_start_hhmm`–`work_end_hhmm` Bypassed on `POST /calendar/bookings`
- **IDs**: `POL-BOOK-SUN`, `POL-BOOK-LATE`, `POLICY-008`.
- **Repro Payload**: `POST /calendar/bookings` with `start_at: "2026-12-20T11:00:00+05:30"` (Sunday) or `"2026-12-21T21:00:00+05:30"` (21:00 IST) as `DEMO123`.
- **Observed Before**: Created real `201 Created` pending bookings (`bkg_906fad54f0864bc4`, etc.) violating `MON–SAT 09:00–18:00` default policy.
- **Root Cause**: `booking_service.py` `_validate_policy_window` checked notice/horizon/duration limits but did not enforce `policy.working_days` or `work_start_hhmm`–`work_end_hhmm` when no explicit faculty rule matched; NL policy Q&A also ignored working-hours enforcement on Sunday appointment requests.
- **Fix Applied**: Enforced `working_days` and `work_start_hhmm`–`work_end_hhmm` in `booking_service.py::_validate_policy_window` (with `_matches_explicit_faculty_rule`), plus grounded booking policy Q&A / Sunday rejection in `planner_orchestrator.py::_answer_booking_or_policy_question`.
- **Verification**: `test_reg_booking_enforces_working_days_and_idempotency_race` **PASSED**; Live `POL-BOOK-SUN` -> **422 PASSED**; Live `POL-BOOK-LATE` -> **422 PASSED**; Live `POLICY-008` -> **200 PASSED**.

## BUG-03 [HIGH] — Concurrent Idempotent `POST /calendar/bookings` Race Returns `409` Conflict
- **IDs**: `RACE-BOOK-01`, `RACE-BOOK-02`, `RACE-BOOK-03`.
- **Repro**: Send 3 concurrent `POST /calendar/bookings` requests with identical `idempotency_key` (`qa-live-race-01`) and identical slot (`2026-12-21T14:00:00+05:30`).
- **Observed Before**: `RACE-BOOK-01` & peers returned `409 Conflict` (`Participant DEMO123 already has an active booking overlapping...`) instead of replaying the winner's created booking.
- **Root Cause**: `booking_store.py::create_appointment_record` checked `idempotency_key` BEFORE acquiring `_acquire_participant_locks`, so concurrent threads all missed the key check before Thread 1 committed, and Thread 2/3 then collided on conflict check instead of replaying the idempotent record.
- **Fix Applied**: Moved idempotency replay lookup AFTER `_acquire_participant_locks` inside `create_appointment_record`.
- **Verification**: 4-thread `test_reg_booking_enforces_working_days_and_idempotency_race` **PASSED**; Live 3-thread `RACE-BOOK-01/02` -> **`[201, 201, 201]` identical single `booking_id` PASSED**.

## BUG-04 [HIGH] — Peer Student Enumeration & Calendar Link Status Leak via `/calendar/directory/search`
- **IDs**: `SEC-PRIV-ENUM-01`.
- **Repro**: Student `DEMO123` calls `GET /calendar/directory/search?q=2024&role=student` and `GET /calendar/directory/search?q=Faculty`.
- **Observed Before**: Students could enumerate peer students and observe `calendar_linked` / `has_write_scope` metadata.
- **Root Cause**: `directory_service.py::search_directory` and `calendar_routes.py` did not restrict `?role=student` queries or strip private student/link attributes for student callers.
- **Fix Applied**: Restricted peer student directory search results to `faculty`/`admin`, returned `403` for student `?role=student`, filtered student records on `?role=all`, and stripped `calendar_linked`, `has_write_scope`, and peer `email` for student callers.
- **Verification**: `test_reg_timetable_delete_404_and_calendar_security` **PASSED**; Live `SEC-PRIV-ENUM-01-403` -> **403 PASSED**, `SEC-PRIV-ENUM-01-ALL-NO-STU` -> **200 (0 students) PASSED**, `SEC-PRIV-ENUM-01-STRIP` -> **200 (`calendar_linked`/`has_write_scope` stripped) PASSED**.

## BUG-05 [HIGH] — Upstream LLM `429` / `RAGPipelineError` Degrades Timetable Queries to False ERP Refusal
- **IDs**: `HUMAN-002`, `BFF-STU-MF1`, `LONGCHAT-01 T3/T4/T6/T7`, `LONGCHAT-02 T3`.
- **Repro**: Trigger timetable read/personal tool query when Groq `InferenceRouter` exhausts retries (`429`).
- **Observed Before**: `aura_chat_graph.py` caught exception / degraded into `PERSONAL_RECORDS_UNAVAILABLE_RESPONSE` (`"Personal grades, attendance, CGPA and fee records are unavailable in AURA..."`), severely misleading users.
- **Root Cause**: `_timetable_read_single` and `_personal_tools_single` returned generic ERP refusal or fell through instead of surfacing a transient AI-service overload error (`vllm_timeout`).
- **Fix Applied**: Returned explicit `vllm_timeout` transient unavailability response in `_timetable_read_single` and `_personal_tools_single` when upstream LLM calls fail.
- **Verification**: `test_reg_agent_429_does_not_degrade_to_erp_refusal` **PASSED**; Live TPM bursts returned `"I'm experiencing temporary high demand reaching the AI service right now..."` (`VLLM_TIMEOUT`) with zero ERP refusal leaks.

## BUG-06 [HIGH] — Guest Timetable Queries Misrouted to "Academic Office" Refusal
- **IDs**: `FOLLOWUP-F3 T2`, `BFF-SMK-02`, `BFF-SMK-03`, `BFF-ADM-03`.
- **Repro**: Unauthenticated guest asks `"What is my timetable today?"` or `"kal class hai kya mera?"`.
- **Observed Before**: Returned `"contact the Academic Office"` / generic RAG fallback instead of university SSO sign-in guidance.
- **Root Cause**: Guest gating in `aura_chat_graph.py::_n_personal_tools` lacked explicit timetable/calendar sign-in guidance using `@dau.ac.in`.
- **Fix Applied**: Added clean guest `@dau.ac.in` sign-in message in `_n_personal_tools`.
- **Verification**: `test_reg_guest_timetable_query_gets_signin_prompt_not_academic_office` **PASSED**; Live `POST http://localhost:3000/api/chat` -> **200 `SIGN_IN_REQUIRED` `@dau.ac.in` PASSED**.

## BUG-07 [HIGH] — Hinglish, Typo, Follow-Up & Capability Discovery Queries Misrouted
- **IDs**: `EXP-003`, `BFF-FAC-04`, `HUMAN-002`, `HUMAN-006`, `HUMAN-009`, `"kal kya hai mera"`, `"when i am free"`.
- **Repro**: Send `"What can you help me with?"`, `"kal kya hai mera"`, `"when i am free"`, `"show my time table pls"`, `"my next lecture when"`, `"can you sync it"`, or `"How do students book appointments with me?"`.
- **Observed Before**: `"What can you help me with?"` hit Alumni RAG docs; Hinglish/typos missed `_OWN_SCHEDULE_PAT` or triggered ERP guardrail; standalone `"can you sync it"` failed RAG lookup; faculty booking workflow asked "which faculty member?".
- **Root Cause**: Narrow patterns in `aura_chat.py::_GREETING_PHRASES`, `timetable/agent.py::_OWN_SCHEDULE_PAT` & `_is_phase2_calendar_query`, `aura_chat_graph.py::_n_greeting_check` & `_n_personal_tools`, and `planner_orchestrator.py` Q&A handler.
- **Fix Applied**: Broadened greeting/capability list, `_OWN_SCHEDULE_PAT`, `is_own_timetable_followup`, `plan_turn` bypass for timetable/profile queries, standalone sync clarification, and faculty/policy Q&A routing.
- **Verification**: `test_reg_hinglish_followup_and_capabilities_routing` **PASSED**; Live `EXP-003`, `BFF-FAC-04`, `HUMAN-006`, `HUMAN-009`, `HINGLISH-01`, `HINGLISH-02` **PASSED**; `HUMAN-002` confirmed routing into `TimetableAgent` cleanly (`needs configuration` on synthetic user; `DEMO123` daily quota exhausted during final live turn, passing in `pytest`).

## BUG-08 [HIGH] — Post-Cancel `"Yes."` & Active Goal Resize Lost Context (`LONGCHAT-01 T12–T15`)
- **IDs**: `LONGCHAT-01 T12-T15`, `FOLLOWUP-F2 T3-T4`.
- **Repro**: `"Create a 2 hour study goal..."` -> `"Wait make it 1 hour instead."` -> `"Actually cancel that goal."` -> `"Yes."` (or `"Can I undo it?"`).
- **Observed Before**: `"Wait make it 1 hour instead."` failed to resize active goal when no ordinal (`first`/`second`) was present, spawning a new `CLARIFICATION_REQUIRED` task; `"Actually cancel that goal."` cancelled the wrong/clarify item or left original goal uncancelled; post-cancel `"Yes."` skipped the cancelled-task check because `task_store.get_active_task_for_thread` ignored `PlanStatus.CANCELLED` and `_EXPLICIT_CONFIRM_PHRASE_RE` didn't match bare `"Yes."`.
- **Fix Applied**: Added active-task duration-resize matching (`make it ...` / `change it to ...` / `instead`) in `intent_extractor.py`, added `task_store.get_latest_task_for_thread` (`include_cancelled=True`), and checked both `_EXPLICIT_CONFIRM_PHRASE_RE` and `intent_extractor._CONFIRM_ONLY_RE` on recently cancelled thread tasks in `planner_orchestrator.py`.
- **Verification**: `test_reg_goal_validation_policy_qa_and_longchat_modify_cancel` **PASSED**; Live `T12->T13->T14` **PASSED** and live `C1->C2->C3` (`create -> cancel -> Yes.`) **PASSED**.

## BUG-09 [MEDIUM] — Negative / Zero / Impossible Durations Accepted & Prompt Calendar Link (`DATE-018`, `DATE-019`, `BREAK-006`)
- **Repro**: `"Schedule a study session for -30 minutes tomorrow."`, `"...0 minutes..."`, `"Add a study goal of 500 hours before tonight."`.
- **Observed Before**: Negative `-30` fell into a `min(cap, raw)` clamp or `"30 min"` fallback; `0` / `500 hours` created bogus goals or returned `"Connect your Google Calendar"`.
- **Root Cause**: Missing `_duration_validation_error` propagation prior to goal persistence (`goal_engine.py`, `intent_extractor.py`, `planner_orchestrator.py`).
- **Fix Applied**: Added `_extract_raw_duration_minutes`, `_duration_validation_error`, impossible-span check in `goal_engine.validate_and_create_goal`, and early validation error return in `run_phase2_calendar_turn`.
- **Verification**: Live `DATE-018`, `DATE-019`, `BREAK-006` -> **ALL 3 PASSED**.

## BUG-10 [MEDIUM] — `DD/MM/YYYY` & Weekday Date Hallucination + Dirty `.` SQL Course Leak
- **IDs**: `DATE-015`, `FOLLOWUP-F1 T4/T7`, `BFF-STU-02`, `LONGCHAT-01 T5`.
- **Repro**: `"Show my schedule on 15/12/2026."` and Friday timetable queries for `DEMO123`.
- **Observed Before**: LLM miscomputed weekday for `15/12/2026` or emitted wrong Friday dates (`10 Dec`), and `timetable_master` returned a dirty row `course_code='.'`, `course_name='.'` on Friday 08:00.
- **Root Cause**: `service.py::get_master_rows` / `get_faculty_rows` didn't filter placeholder `.` rows; `service.py::check_my_schedule` and `intent_extractor._resolve_date_mentions` didn't parse `DD/MM/YYYY` / `DD-MM-YYYY`; `agent.py` lacked precomputed query-date weekday mapping.
- **Fix Applied**: Filtered `.` / empty rows in `service.py` SQL, added `_parse_calendar_date` & `date` tool parameter, added `_extract_query_date_hints` + precomputed weekday map in `agent.py`, and parsed `DD/MM/YYYY` in `intent_extractor.py`.
- **Verification**: `test_reg_date_weekday_resolution_deterministic` & `test_reg_master_rows_filters_placeholder_dot_sql` **PASSED**; Live `BFF-STU-02` & `DATE-015` -> **PASSED**.

## BUG-11 [MEDIUM] — `/calendar/availability/common-slots` Schema Mismatch, Feb 30 Silent Fallback, Honest `completeness` & Internal Pydantic Error Leaks
- **IDs**: `COMMON-FAC-02`, `COMMON-FEB30`.
- **Repro**: `POST /calendar/availability/common-slots` with `date_start`/`date_end` or `2026-02-30`.
- **Observed Before**: Route ignored `date_start`/`date_end` / `2026-02-30` (falling back to today and returning `[]` with `completeness: "complete"` even when calendars were unlinked!), and validation errors leaked internal Pydantic class names (`TypeAdapter(...)`).
- **Fix Applied**: Updated `calendar_routes.py` & `availability_service.py` to support `date_start`/`date_end`, return `422` on invalid/reversed dates, compute honest aggregate `completeness`, strip Pydantic class names via `_validation_detail()`, and anonymize peer warnings for students.
- **Verification**: `test_reg_common_slots_dates_completeness_and_privacy` **PASSED**; Live `COMMON-FAC-02` (`200`), `COMMON-FEB30` (`422`), `COMMON-PEER-FAC` (`200`) -> **PASSED**.

## BUG-12 [MEDIUM] — `DELETE /timetable/me/changes/{override_id}` Returns `200` for Non-Existent IDs
- **IDs**: `VAL-OV-DEL-404`.
- **Observed Before**: `DELETE /timetable/me/changes/0000...` returned `200` with full timetable payload instead of `404`.
- **Fix Applied**: Validated UUID format and deleted-row existence in `server/api/routes/timetable_routes.py`, returning `404` when absent.
- **Verification**: `test_reg_timetable_delete_404_and_calendar_security` **PASSED**; Live `VAL-OV-DEL-404` -> **404 PASSED**.

## BUG-13 [LOW] — Frontend Empty-State Overlap & Double-Encoded JSON Proxy Errors
- **Areas**: `aura/components/features/chat-ui/EmptyState.tsx`, `ChatShell.tsx`, `aura/app/api/timetable/changes/route.ts`, `aura/app/api/admin/queries/route.ts`.
- **Observed Before**: Visual audit (`step_60_media_0.jpg`) showed empty-state prompt pills overlapping composer / install banner; proxy routes passed raw `{"detail": "..."}` JSON text strings through error objects.
- **Fix Applied**: Tightened empty-state layout padding/sizing and added JSON detail unwrapping in both Next.js API routes.
- **Verification**: `aura` `type-check`, `lint` (`0` errors), and `vitest` (`26/26` files, `247/247` tests including `qa-regressions.test.tsx`) **PASSED**.

## Remaining / Unfixed Low-to-High Risks (Not Modified in Scope)
- **REM-01 [MEDIUM]**: `ADM123` admin queries (`403`) in local environment unless a `role_bindings` database row is seeded (intentional fail-closed RBAC in `access_control.py:86`).
- **REM-02 [MEDIUM]**: Standalone `calendar_mcp_client` subprocess spawns `rag/pytest.ini` environment without `.env` overrides unless configured, causing `test_agent_live_groq_regressions_confirmation_and_tool_choice_fallback` in `test_calendar_phase1_reliability.py` to hit a `30.0s` MCP subprocess timeout (`KeyError: 'action_required'`) in standalone `pytest` runs when `.env` sets `CALENDAR_MCP_ENABLED=true`. Also `test_cross_worker_scheduler_claim_retry_claim_and_shutdown` failed pre-existingly (`0 == 1`) against `.env`.
- **REM-03 [MEDIUM]**: Heavy single-org Groq `openai/gpt-oss-20b` TPM (`8000 TPM`) causes `VLLM_TIMEOUT` under rapid multi-turn bursts (`max_retries=3` without cross-model fallback when org TPM saturated), and Redis per-user burst/quota limits (`429`) trigger cleanly on rapid 4+ turn scripts sharing a synthetic/demo student `erpId`.
- **REM-04 [LOW]**: Google Calendar Connect (`POST /calendar/connect`) & live write-sync (`POST /calendar/timetable/sync`) require an interactive Google OAuth consent callback and were preserved untouched for owner `202401243@dau.ac.in`.
