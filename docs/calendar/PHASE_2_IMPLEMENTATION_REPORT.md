# AURA Calendar Agent & MCP — Phase 2 Implementation Report

> **Branch**: `meet/calendar-phase1` (uncommitted Phase 1 + Phase 2 changes atop `main` at `f036c90`)  
> **Specification**: [celender_phase2.md](file:///Users/meetvirugama/AURA/celender_phase2.md)  
> **Phase 1 Report**: [AURA_CALENDAR_PHASE_1_IMPLEMENTATION_REPORT.md](file:///Users/meetvirugama/AURA/AURA_CALENDAR_PHASE_1_IMPLEMENTATION_REPORT.md)  
> **Technical Documentation**: [CALENDAR_AGENT_AND_MCP_COMPLETE_TECHNICAL_DOCUMENTATION.md](file:///Users/meetvirugama/AURA/CALENDAR_AGENT_AND_MCP_COMPLETE_TECHNICAL_DOCUMENTATION.md)

---

## 1. Executive Summary

Phase 2 upgraded AURA's Calendar & Timetable assistant into a stateful, multi-step planning, deterministic conflict-checking, slot-optimizing, revision-locked execution, and authoritative verification system across PostgreSQL/SQLite, FastMCP, Google Calendar v3, LangGraph (`AuraChatGraph`), FastAPI SSE, and Next.js (`CalendarPlanCard`).

All 9 core agentic capabilities (`Feature A`–`Feature I` in [celender_phase2.md](file:///Users/meetvirugama/AURA/celender_phase2.md)), PostgreSQL migration `023`, REST task lifecycle endpoints, live Groq E2E verification, live Google Calendar API v3 single-event CRUD verification (`task-1553`), and frontend plan card + SSE wiring are implemented and verified on branch `meet/calendar-phase1` with shared UI primitives (`aura/components/ui/`) and shared build/CI configuration files left untouched.

---

## 2. Files Added

18 new files (`11,931` lines total across SQL, backend modules, frontend UI, and tests) were added for Phase 2 on top of the Phase 1 foundation:

| File | Lines | Domain | Purpose |
|---|---:|---|---|
| [023_calendar_agent_tasks.sql](file:///Users/meetvirugama/AURA/server/db/migrations/023_calendar_agent_tasks.sql) | 66 | DB / Schema | Creates `gcal_agent_tasks` and `gcal_agent_action_receipts` tables, `erp_id`/`thread_id`/`status` indexes, and `aura_app` least-privilege grants. |
| [reader.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/reader.py) | 321 | Calendar Read | Read-only multi-calendar range listing (`list_events_in_range`) with pagination, `404` degradation to `partial`, and extended-property normalization. |
| [planning_schemas.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/planning_schemas.py) | 393 | Planner Core | Pydantic v2 models (`CalendarIntentType`, `PlanStatus`, `CalendarPhaseState`, `ActionType`, `ExtractedIntent`, `ContextBundle`, `SlotSearchRequest`, `FreeSlotOption`, `PlannedAction`, `ActionPlan`, `TaskRecord`, `VerificationOutcome`, `PlanExecutionResult`, `CalendarStatusEvent`). |
| [intent_extractor.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/intent_extractor.py) | 635 | Planner Core | `InferenceRouter` JSON intent extractor (`extract_calendar_intent`) with deterministic date/duration/time resolution, guards, and deterministic offline fallback. |
| [context_retriever.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/context_retriever.py) | 342 | Planner Core | Retrieves `erp_id`-scoped effective timetable, overrides, holiday calendar, vault preferences, synced map, and `reader.list_events_in_range` events, computing `context_fingerprint` with calendar text sanitization. |
| [slot_engine.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/slot_engine.py) | 465 | Planner Core | Deterministic interval builder (`build_busy_intervals`), overlap detection (`detect_conflicts`), scored free-slot discovery (`find_free_slots`), and non-overlapping selection (`pick_non_overlapping_slots`). |
| [plan_builder.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/plan_builder.py) | 1,581 | Planner Core | Builds, dependency-sorts, hashes (`compute_plan_hash`), and validates (`validate_plan`) structured `ActionPlan` objects, including conflict-alternative clarifications and follow-up edits (`_apply_followup_to_plan`). |
| [task_store.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/task_store.py) | 573 | Planner State | PostgreSQL/SQLite persistence for `gcal_agent_tasks` and `gcal_agent_action_receipts` with `(task_id, erp_id)` scoping, revision/hash confirmation locking, and atomic idempotency claims. |
| [plan_executor.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/plan_executor.py) | 566 | Execution | Topological `execute_plan` runner enforcing expiry, revision/hash confirmation, `context_fingerprint` staleness checks, retry backoff for safe ops, receipt deduplication, and audit logging. |
| [plan_verifier.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/plan_verifier.py) | 294 | Verification | Post-execution authoritative verification (`verify_action_outcome`) comparing created/updated/deleted events against `writer.verify_single_event` and timetable/sync DB state. |
| [planner_orchestrator.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/planner_orchestrator.py) | 1,449 | Orchestration | End-to-end `run_phase2_calendar_turn`, frontend `calendar_plan` payload serializer (`serialize_calendar_plan`), lowercase SSE `calendar-status` emitter, `connect_required` gate, and HTTP task handlers. |
| [CalendarPlanCard.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/CalendarPlanCard.tsx) | 276 | Frontend UI | Interactive chat card rendering plan phases, items, conflict badges, verification summaries, warnings, clickable alternatives, Reply/Modify form, Confirm, and Cancel controls. |
| [calendar-plan-presentation.ts](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/calendar-plan-presentation.ts) | 95 | Frontend UI | Type-safe phase metadata badges, duration/calendar formatters, and conflict badge styling for `CalendarPlanCard`. |
| [test_calendar_phase2_planner.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase2_planner.py) | 2,359 | Backend Tests | 22 test functions covering intent parsing, slot engine, plan builder/validation, task store, executor retries/staleness, verifier, and error paths. |
| [test_calendar_phase2_gcal_mcp.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase2_gcal_mcp.py) | 708 | Backend Tests | 12 test functions covering `reader.py`, `writer.py` single-event CRUD/etag/verification, `gcal_server.py` write gates, and `calendar_mcp_client.py`. |
| [test_calendar_phase2_integration.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase2_integration.py) | 1,348 | Backend Tests | 11 test functions covering FastAPI `/chat` & `/chat/stream` SSE, `AuraChatGraph` dict-identity & unified planner bypass, follow-ups, role guards, `/calendar/tasks/*`, and Phase 1 non-regression. |
| [calendar-phase2-frontend.test.tsx](file:///Users/meetvirugama/AURA/aura/tests/calendar-phase2-frontend.test.tsx) | 298 | Frontend Tests | 3 Vitest suites verifying `CalendarPlanCard`, `/api/chat` forwarding, `/api/auth/history` nullish parsing, and `calendar_plan` OAuth non-auto-sync. |
| [calendar-plan-chat.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-plan-chat.spec.ts) | 162 | E2E Spec | Playwright E2E spec covering `calendar-status` thinking steps, `Modify -> Confirm -> Completed`, and `Cancel` flows (unexecuted locally without Chromium binary). |

*(Note: line counts above reflect all 18 Phase 2 newly added files; `CALENDAR_AGENT_AND_MCP_COMPLETE_TECHNICAL_DOCUMENTATION.md` and Phase 1 test/migration files already existed prior to Phase 2 additions.)*

---

## 3. Files Modified

On `meet/calendar-phase1`, `git diff --stat` spans 37 files combining Phase 1 and Phase 2 work. The files added or modified specifically for Phase 2 wiring are:

### Backend (`server/`)

- [writer.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/writer.py): Added `CalendarConflictError` and Phase 2 single-event CRUD/verification APIs (`create_single_event` with `aura_action_id` duplicate check, `patch_single_event` with `If-Match` etag enforcement, `delete_single_event`, `verify_single_event`, `_normalize_reminders`). Preserves existing `test_write_tool_removal.py` allowlist invariants (`requests.post` + `requests.delete` only).
- [gcal_server.py](file:///Users/meetvirugama/AURA/server/rag/mcp_servers/gcal_server.py): Added 4 Phase 2 FastMCP `@mcp.tool()` tools (`calendar_list_events`, `calendar_create_event`, `calendar_update_event`, `calendar_delete_event`) backed by `_validate_write_access(erp_id, confirm)` (`SCOPE_EVENTS` check + `confirm=True` required) and `_handle_write_exception`.
- [calendar_mcp_client.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/calendar_mcp_client.py): Added `include_phase2` filtering (`calendar_mcp_tools_for_role`, `phase2_calendar_mcp_tools_for_role`) keeping Phase 1 LLM tool discovery isolated from Phase 2 write tools, plus `execute_phase2_mcp_tool(name, identity, arguments, *, confirmed=False)` for `plan_executor`.
- [agent.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/agent.py): Added `_is_phase2_calendar_query`, `_has_pending_phase2_task_for_turn`, and `_should_route_to_phase2` without altering Phase 1 sync/unsync/read gates (`_required_calendar_tool`, `_is_calendar_unsync_intent`, `_is_timetable_edit_intent`); threaded `thread_id`, `calendar_action`, and `status_callback` into `TimetableAgent.run()`.
- [aura_chat_graph.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/aura_chat_graph.py) & [rag.py](file:///Users/meetvirugama/AURA/server/rag/rag.py): Fixed `AuraChatGraph.chat()` dropping cohort/lab-group/faculty fields on dict identities by passing `SimpleIdentity(identity)`; extended `AuraState`, `AURA.ask()`, `_n_plan_turn` (incl. `AURA_UNIFIED_PLANNER=true`), `_n_safety_guardrail`, `_n_wellness_check`, `_n_greeting_check`, `_n_understand`, `_timetable_read_single`, and `_personal_tools_single` for `thread_id`, `calendar_action`, `on_status`, and faculty read-only Phase 2 scheduling queries.
- [schemas.py](file:///Users/meetvirugama/AURA/server/api/schemas.py) & [chat_routes.py](file:///Users/meetvirugama/AURA/server/api/routes/chat_routes.py): Added `CalendarActionInput` on `ChatRequest`, disabled shared response cache when `calendarAction` is set, forwarded `threadId` and `calendarAction` to `get_aura().ask(...)`, and streamed live `{"type": "calendar-status", ...}` SSE frames via `on_status`.
- [calendar_routes.py](file:///Users/meetvirugama/AURA/server/api/routes/calendar_routes.py): Added `GET /calendar/tasks/{task_id}`, `POST /calendar/tasks/{task_id}/confirm` (`TaskConfirmRequest`), and `POST /calendar/tasks/{task_id}/cancel` with strict `erp_id` and role checks.
- [test_calendar_live_api.py](file:///Users/meetvirugama/AURA/server/tests/test_calendar_live_api.py): Appended `test_live_groq_phase2_planning_and_execution_e2e` and `test_live_google_calendar_phase2_single_event_crud_and_conflict` (`+379/-2` lines).

### Frontend (`aura/`)

- [chat-types.ts](file:///Users/meetvirugama/AURA/aura/lib/chat-types.ts): Added `CalendarPlanDecision`, `CalendarStatusPhase`, `CalendarPlanPhase`, `CalendarPlanItem`, `CalendarPlanAlternative`, `CalendarPlanClarification`, `CalendarPlanVerificationSummary`, and `calendar_plan` fields on `CalendarActionData`.
- [aura/app/api/chat/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/chat/route.ts) & [backend.ts](file:///Users/meetvirugama/AURA/aura/lib/api/backend.ts): Validated optional `calendarAction` via Zod (`calendarActionSchema`) and forwarded it in `BackendChatRequest`.
- [aura/app/api/auth/history/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/auth/history/route.ts): Extended `historyMessageSchema` for `calendar_plan` and wrapped nullable fields with `nullishToUndef(...)` so explicit JSON `null` values (`clarification: null`, `verification_summary: null`, nullable `plan_items[*]`) persist without HTTP `400`.
- [use-aura-chat.ts](file:///Users/meetvirugama/AURA/aura/hooks/use-aura-chat.ts): Added `calendarAction` option on `sendMessage`, consumed `calendar-status` SSE events for live thinking indicators, and attached `calendar_plan` `calendar-action` payloads to assistant messages.
- [use-google-calendar-sync.ts](file:///Users/meetvirugama/AURA/aura/hooks/use-google-calendar-sync.ts): Guarded OAuth return handling so `reason === "calendar_plan"` skips automatic full-timetable sync after Google Calendar connection.
- [Message.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/Message.tsx), [MessageList.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/MessageList.tsx), & [ChatShell.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/ChatShell.tsx): Wired `CalendarPlanCard` rendering and decision callback dispatch back into `sendMessage(text, { calendarAction: decision })`.

---

## 4. Features Implemented

| Spec Feature | Implementation Summary | Verification Evidence |
|---|---|---|
| **Feature A — Structured Intent Understanding** | `extract_calendar_intent` produces validated `ExtractedIntent` (`CalendarIntentType`, constraints, `save_to_google_calendar`, missing fields) via `InferenceRouter` with deterministic fallback and non-hallucination guards. | Unit + live Groq (`test_calendar_phase2_planner.py`, `test_live_groq_phase2_planning_and_execution_e2e`) |
| **Feature B — Structured Planning Engine** | `plan_builder.build_plan` / `validate_plan` / `topological_order` compiles DAG `ActionPlan`s with sibling-overlap checks, dependency tracking, revision numbers, and canonical `plan_hash`. | Unit + integration (`test_calendar_phase2_planner.py`) |
| **Feature C — Context Retrieval** | `context_retriever.retrieve_planning_context` loads `erp_id`-scoped timetable + overrides + `reader.list_events_in_range`, sanitizes untrusted event titles/notes, flags incomplete calendars, and computes `context_fingerprint`. | Unit + live (`test_calendar_phase2_planner.py`, `test_calendar_phase2_gcal_mcp.py`) |
| **Feature D — Deterministic Free Slot Discovery** | `slot_engine` (`build_busy_intervals`, `detect_conflicts`, `find_free_slots`, `pick_non_overlapping_slots`) handles IST timezones, all-day exclusivity, midnight boundaries, holidays, buffers, and ranked candidates. | Unit + live Google event check (`test_calendar_phase2_planner.py`, `test_live_google_calendar_phase2_single_event_crud_and_conflict`) |
| **Feature E — Multi-Step Study & Scheduling Plans** | Multi-session study plans (`CREATE_STUDY_PLAN`), single study blocks (`SCHEDULE_STUDY_SESSION`), reminders (`CREATE_REMINDER`), reschedules (`RESCHEDULE_EVENT`), cancellations (`CANCEL_EVENT`), read-only opt-out plans, and clarification prompts (`WAITING_FOR_CLARIFICATION`). | Integration + live Groq (`test_calendar_phase2_integration.py`, `test_live_groq_phase2_planning_and_execution_e2e`) |
| **Feature F — Stateful Follow-Up** | `task_store` persists `TaskRecord` in PostgreSQL/SQLite (`gcal_agent_tasks`) supporting card buttons (`confirm`/`cancel`/`modify`/`alternatives`/`slotIndex`) and NL follow-ups (`"make the first one longer"`, `"move the second session"`, `"cancel the last event"`, `"show me the updated plan"`). | Integration + live Groq + UI tests |
| **Feature G — Safe Action Execution** | `plan_executor.execute_plan` enforces expiry, `(task_id, revision, plan_hash)` confirmation lock, `context_fingerprint` staleness check, atomic `gcal_agent_action_receipts` deduplication, transient retries, and partial-failure stopping. | Planner + Postgres E2E + partial-failure tests |
| **Feature H — Human Approval & Plan Preview** | `CalendarPlanCard` + `calendar_plan` SSE + `connect_required(reason="calendar_plan")` display preview items, conflict status, warnings, alternatives, and explicit Confirm/Modify/Alternatives/Cancel controls before external writes. | Frontend Vitest + backend integration tests |
| **Feature I — Verification & Honest Reporting** | `plan_verifier.verify_action_outcome` checks Google Calendar live state (`verify_single_event`), timetable effective rows, and sync map before building `VerificationOutcome` and honest partial/verified summaries. | Unit + integration + live CRUD tests |

---

## 5. Features Partially Implemented

1. **Playwright Headless Browser Verification (`calendar-plan-chat.spec.ts`)**: Spec is implemented and passes ESLint/TypeScript checks (`0` errors), but Playwright Chromium browser binaries are not installed in this local environment so live Chromium UI clicks remain unexecuted locally.
2. **Next.js Proxy Routes for `/calendar/tasks/*`**: FastAPI exposes `GET /calendar/tasks/{task_id}`, `POST /calendar/tasks/{task_id}/confirm`, and `POST /calendar/tasks/{task_id}/cancel` (`calendar_routes.py`), while the Next.js chat UI executes card actions through `POST /api/chat` -> `/chat/stream` SSE and has no separate `/api/calendar/tasks/*` Next.js BFF proxy.
3. **Faculty Calendar Access**: Faculty read-only scheduling queries (`FIND_FREE_TIME`, `CHECK_CONFLICTS`) work against faculty timetables, while Google Calendar mutations and timetable writes remain restricted to students by design.

---

## 6. Features Not Implemented

1. **Unrestricted / Bulk External Calendar Deletion**: Intentionally rejected (`UNSUPPORTED_REQUEST` + defense-in-depth `_BULK_DELETE_RE` in `planner_orchestrator.py`) to satisfy §7 safety constraints.
2. **Google Push Webhook Listener (`gcal_webhook_channels`)**: Background two-way webhook event ingestion from Google Calendar is not implemented in Phase 2 (`reader.list_events_in_range` pulls live events per planning/staleness check).
3. **Expanded Multi-Calendar Discovery Consent (`calendarlist.readonly`)**: Student OAuth stays scoped strictly to `https://www.googleapis.com/auth/calendar.events` without broadening consent.

---

## 7. Database Migrations

- Added additive PostgreSQL migration [023_calendar_agent_tasks.sql](file:///Users/meetvirugama/AURA/server/db/migrations/023_calendar_agent_tasks.sql):
  - **`gcal_agent_tasks`**: Stores `task_id` PK, `erp_id`, `thread_id`, `intent`, `objective`, `status`, `current_revision`, `plan_hash`, `current_plan` (`JSONB`), `previous_plan` (`JSONB`), `confirmation_status`, `confirmed_revision`, `confirmed_plan_hash`, `confirmed_at`, `context_fingerprint`, `execution_results` (`JSONB`), `event_refs` (`JSONB`), `last_verified_at`, `expires_at`, `created_at`, `updated_at`; indexed on `(erp_id, thread_id, updated_at DESC)` and `(erp_id, status, expires_at)`.
  - **`gcal_agent_action_receipts`**: Stores `idempotency_key` PK (`erp_id:task_id:revision:action_id`), `task_id` FK (`ON DELETE CASCADE`), `erp_id`, `action_id`, `action_type`, `status`, `calendar_id`, `google_event_id`, `etag`, `verification_status`, `result_payload` (`JSONB`), timestamps; indexed on `(task_id, action_id)` and `(erp_id, google_event_id)`.
  - Least-privilege `GRANT SELECT, INSERT, UPDATE, DELETE` to `aura_app` and `REVOKE ALL` from `PUBLIC`, `anon`, and `authenticated`.
- `task_store._ensure_tables()` also initializes identical local SQLite tables under `GOOGLE_CALENDAR_VAULT_DB` when `AUTH_DB_URL` is unset (used by local dev/unit tests).

---

## 8. API Changes

- **FastAPI `ChatRequest` ([schemas.py](file:///Users/meetvirugama/AURA/server/api/schemas.py))**: Added `CalendarActionInput` (`taskId`, `planRevision >= 0`, `decision: "confirm" | "cancel" | "modify" | "alternatives"`, optional `note`, optional `slotIndex >= 0`) as optional `calendarAction`.
- **FastAPI `POST /chat` & `POST /chat/stream` ([chat_routes.py](file:///Users/meetvirugama/AURA/server/api/routes/chat_routes.py))**:
  - Bypasses shared guest/public response cache whenever `calendarAction` is present.
  - Forwards `thread_id` and `calendar_action` through `AURA.ask()` -> `AuraChatGraph.chat()` -> `TimetableAgent.run()`.
  - Emits real-time SSE `{"type": "calendar-status", "phase": <snake_case>, "label": <str>, "task_id": <str|null>, "plan_revision": <int|null>}` frames and final `{"type": "calendar-action", "action": <calendar_plan dict>}` alongside `personal-data-flag` and `timetable-changed`.
- **FastAPI Task Lifecycle Endpoints ([calendar_routes.py](file:///Users/meetvirugama/AURA/server/api/routes/calendar_routes.py))**:
  - `GET /calendar/tasks/{task_id}`: Returns serialized `task`, `status`, `confirmation_status`, `expires_at`, `created_at`, `updated_at` (`403` guest, `404` missing/cross-user, `410` expired).
  - `POST /calendar/tasks/{task_id}/confirm`: Accepts optional `TaskConfirmRequest` (`planRevision`/`plan_revision`, `planHash`/`plan_hash`), binds approval strictly to current revision/hash, checks write scope (`409` `connect_required` if unlinked), and executes/verifies (`403` non-student, `404` missing/cross-user, `409` revision/state conflict, `410` expired).
  - `POST /calendar/tasks/{task_id}/cancel`: Cancels an `erp_id`-scoped pending task (`403`/`404`/`409`/`410`).
- **Next.js Routes ([aura/app/api/chat/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/chat/route.ts), [aura/app/api/auth/history/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/auth/history/route.ts))**: Validated/forwarded `calendarAction` and updated chat-history Zod validation via `nullishToUndef` to accept `calendar_plan` JSON `null` fields.
- **Note on `ActionPlan.to_preview_payload()` ([planning_schemas.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/planning_schemas.py))**: Aligned `clarification` shape (`{"missing_fields": ..., "prompt": ...} | None`) with `serialize_calendar_plan()`.

---

## 9. Tests Added

| Test File | Suites / Cases | Coverage Focus |
|---|---:|---|
| [test_calendar_phase2_planner.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase2_planner.py) | 22 | `planning_schemas`, `intent_extractor`, `context_retriever`, `slot_engine`, `plan_builder`, `task_store`, `plan_executor`, `plan_verifier` (incl. staleness, partial failure, idempotency, DST/holidays, validation errors). |
| [test_calendar_phase2_gcal_mcp.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase2_gcal_mcp.py) | 12 | `reader.py` range pagination & error normalization, `writer.py` single-event CRUD/dedup/etag `412`/verify, `gcal_server.py` write gates, `calendar_mcp_client.py` Phase 2 isolation & dispatch. |
| [test_calendar_phase2_integration.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase2_integration.py) | 11 | Full `/chat` & `/chat/stream` SSE lifecycle, rate-limiter isolation, `AuraChatGraph` dict identity & unified planner bypass, follow-ups, clarification Reply & slotIndex, `connect_required(reason="calendar_plan")`, role/bulk-delete guards, `/calendar/tasks/*`, Phase 1 non-regression. |
| [test_calendar_live_api.py](file:///Users/meetvirugama/AURA/server/tests/test_calendar_live_api.py) | +2 Phase 2 cases | `test_live_groq_phase2_planning_and_execution_e2e` (live Groq + Postgres `aura_phase2_test` + mock HTTP) and `test_live_google_calendar_phase2_single_event_crud_and_conflict` (live OAuth + Google Calendar v3 CRUD/etag/verify/delete). |
| [calendar-phase2-frontend.test.tsx](file:///Users/meetvirugama/AURA/aura/tests/calendar-phase2-frontend.test.tsx) | 3 | `CalendarPlanCard` UI states/duplicate-confirm lock, `/api/chat` forwarding, `/api/auth/history` nullish validation, `reason="calendar_plan"` non-auto-sync. |
| [calendar-plan-chat.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-plan-chat.spec.ts) | 1 | Mocked Playwright SSE chat planning flow (`Modify -> Confirm -> Completed` and `Cancel`). |

---

## 10. Tests Executed & Test Pass/Fail Summary

All verification runs below were recorded **after the final code edits** (board `#26` and live Google Calendar run `task-1553`):

| Verification Suite | Scope / Command Filters | Result | Duration | Notes / Exclusions |
|---|---|---|---|---|
| **AST Write-Tool Guard** | `server/rag/pipeline/tests/test_write_tool_removal.py` | **2 passed, 0 failed** | 0.07s | Verified zero forbidden write call sites in `pipeline/google_calendar/`. |
| **Full `pipeline/tests` Suite** | `server/rag/pipeline/tests` (`-m "not integration" -k "not test_transcribe_audio_synthetic_wav"`, ignoring `test_chunker_boundaries.py`, `test_dls_pipeline.py`, `test_ingestion_metadata.py`, `test_chunk_text_preservation.py`) | **1,506 passed, 0 failed, 78 skipped, 3 deselected** | 14.53s | `test_chat_context_length_contract.py` passed with **0 HTTP 429s**; heavy ML (`transformers`/`whisper`) & corpus tests excluded (unavailable in `requirements-lite.txt` venv); `78` skipped tests require live external DB/API flags. |
| **Server Unit Runtime Suite** | `server/tests` (`-m "not integration"`, ignoring `test_chunk_text_preservation.py`, `test_ingested_corpus.py`, `test_retrieval_corpus_coverage.py`) | **334 passed, 0 failed, 20 skipped, 4 deselected, 30 subtests passed** | 17.39s | Corpus-hash & `transformers` retrieval tests excluded cleanly for `requirements-lite.txt` environment. |
| **PostgreSQL 18.0 Migrations + 6-Suite Regression** | `server/db/migrate.py` x2 + `test_calendar_phase1_reliability.py`, `test_wave4_regressions.py`, `test_wave5_calendar_regressions.py`, `tests/test_postgres_memory.py`, `tests/test_launch_timetable_import.py`, `tests/test_db_connection_pool.py` against disposable `aura_phase2_test` | **64 passed, 0 failed, 0 skipped** | 2.82s | Migrations `000`–`023` applied cleanly and verified idempotent on Run 2; `aura_phase2_test` dropped cleanly afterward. |
| **Live Groq LLM + Postgres 18.0 E2E** | `server/tests/test_calendar_live_api.py -k "groq"` (`LLM_PROVIDER_ORDER=groq`, `GROQ_API_KEY` from `server/.env`, `aura_phase2_test`) | **2 passed, 0 failed, 2 deselected** | 113.97s | Covers both `test_live_groq_agent_postgres_mcp_end_to_end` and `test_live_groq_phase2_planning_and_execution_e2e` (mocking only Google HTTP transport cleanly). |
| **Live Google Calendar API v3 Smoke (`task-1553`)** | `server/tests/test_calendar_live_api.py -k "not groq"` (live OAuth refresh token + primary test calendar) | **2 passed, 0 failed, 2 deselected** | 16.66s | Passed `test_real_google_calendar_roundtrip` and `test_live_google_calendar_phase2_single_event_crud_and_conflict` after all source edits; test events & temporary vault cleaned afterward. |
| **Frontend Lint (`aura/`)** | `npm run lint` | **0 errors, 5 warnings** | — | All 5 warnings are pre-existing (`login/page.tsx`, `offline/page.tsx`, `BugReportsDashboard.tsx`). |
| **Frontend Type-Check (`aura/`)** | `npm run type-check` | **0 errors** | — | Covers Next.js app, hooks, components, Vitest, and Playwright E2E spec. |
| **Frontend Unit & Component Tests (`aura/`)** | `npm test` (`vitest run`) | **23/23 files passed, 233/233 tests passed** | 4.75s | Includes Phase 2 frontend contract & `nullish` `/api/auth/history` regression tests. |
| **Frontend Production Build (`aura/`)** | `npm run build` (CI env vars) | **Passed (38/38 routes)** | — | `aura/next-env.d.ts` modified by `next build` was restored cleanly via `git checkout -- aura/next-env.d.ts`. |
| **Playwright Chromium Browser E2E** | [calendar-plan-chat.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-plan-chat.spec.ts) | **Not Executed Locally** | — | Type-checked clean; local Playwright Chromium headless binary not downloaded. |

---

## 11. Coverage Results

Measured via `pytest --cov-branch` across the full `pipeline/tests` run (board `#26`; temporary `.cov` artifact deleted afterwards):

| Module | Statement Coverage | Branch Coverage | Combined (`--cov-branch`) |
|---|---:|---:|---:|
| `planning_schemas.py` | **100.0%** (265/265) | **100.0%** (4/4) | **100.0%** |
| `context_retriever.py` | **96.1%** (171/178) | **97.7%** (43/44) | **96.4%** |
| `reader.py` | **92.4%** (146/158) | **95.5%** (63/66) | **93.3%** |
| `plan_builder.py` | **96.3%** (440/457) | **93.0%** (227/244) | **95.1%** |
| `plan_executor.py` | **93.0%** (253/272) | **92.2%** (107/116) | **92.8%** |
| `intent_extractor.py` | **93.8%** (226/241) | **90.8%** (129/142) | **92.7%** |
| `slot_engine.py` | **96.8%** (271/280) | **90.8%** (129/142) | **94.8%** |
| `planner_orchestrator.py` | **95.2%** (519/545) | **90.4%** (235/260) | **93.7%** |
| `plan_verifier.py` | **93.9%** (107/114) | **90.4%** (47/52) | **92.8%** |
| `task_store.py` | **97.6%** (205/210) | **90.0%** (63/70) | **95.7%** |
| `gcal_server.py` | **94.4%** (102/108) | **89.6%** (43/48) | **92.9%** |
| `calendar_mcp_client.py` | **92.7%** (152/164) | **80.4%** (37/46) | **90.0%** |
| `agent.py` | **86.6%** (278/321) | **78.6%** (110/140) | **84.2%** |
| `writer.py` | **83.4%** (448/537) | **79.5%** (159/200) | **82.4%** |
| `aura_chat_graph.py` | **80.7%** (775/960) | **68.9%** (237/344) | **77.6%** |
| `chat_routes.py` | **89.2%** (445/499) | **69.9%** (109/156) | **84.6%** |
| `calendar_routes.py` | **73.0%** (246/337) | **50.0%** (46/92) | **68.1%** |

**Uncovered branches justification**: Remaining misses in `planner_orchestrator.py` (`9.6%` branch) and `task_store.py` (`10.0%` branch) are mainly Postgres-specific `pg_advisory_xact_lock` branches (verified separately in the live Postgres 18.0 E2E run without coverage) and defensive exception handlers; `calendar_routes.py` and `aura_chat_graph.py` unmeasured branches belong mostly to unrelated Phase 1 OAuth/RAG/Pulse paths not modified in Phase 2.

---

## 12. Security Findings & Mitigations

1. **Confirmation-Hijack Guard Discovered During Live Groq Testing (Fixed)**:
   - *Finding*: During live Groq E2E verification, Groq classified an edit follow-up (`"Make the first session 30 minutes longer"`) with `followup_action="confirm"`, which could have executed mutations when routed through `modify`.
   - *Fix*: `planner_orchestrator.py` now enforces `_EXPLICIT_CONFIRM_PHRASE_RE` matching for NL confirmation (`followup == "confirm"` on non-confirm phrasing downgrades safely to `"modify"`) and strictly prohibits `decision == "modify"` from confirming or executing mutations.
2. **Strict Revision & Hash Binding**: `task_store.confirm_task_revision` and `plan_executor.execute_plan` require matching `(task_id, erp_id, current_revision, plan_hash)` plus `context_fingerprint` staleness verification before external writes; any modification resets `confirmed_revision` / `confirmed_plan_hash` / `confirmed_at`.
3. **Cross-User & Role Isolation**:
   - `task_store` scopes every SQL query by `WHERE task_id = ? AND erp_id = ?`; `/calendar/tasks/{task_id}*` returns `404` on missing/cross-user access, `403` for guests/forbidden roles, `409` on revision/state/link mismatches, and `410` on expired tasks.
   - `AuraChatGraph.chat()` preserves full `SimpleIdentity` fields (`current_year`, `current_sem`, `current_sec`, `current_lab_group`, `faculty_initials`); `calendar_mcp_client` strips `erp_id` and `confirm` from schemas and injects server-verified `erp_id`.
   - Faculty are permitted read-only Phase 2 slot/conflict queries and blocked from all external/timetable mutations; guests are blocked at both graph and HTTP route boundaries.
4. **Prompt Injection & History Persistence Hardening**:
   - `context_retriever.sanitize_untrusted_calendar_text` and `intent_extractor._sanitize_delimiters` strip/neutralize untrusted Google Calendar event text and query tags before LLM formatting.
   - `aura/app/api/auth/history/route.ts` uses `nullishToUndef` so backend `null` values on non-redacted cards do not trigger HTTP `400` validation rejections.
5. **Rate-Limiter Test Isolation**: Fixed global `pipeline.rate_limiter._store` exhaustion across test suites (`test_calendar_phase2_integration.py` -> `test_chat_context_length_contract.py` `429` pollution).

---

## 13. Deployment Requirements

- **Database**: Run `python server/db/migrate.py` against PostgreSQL before rolling out backend workers so `023_calendar_agent_tasks.sql` (`gcal_agent_tasks` and `gcal_agent_action_receipts` + `aura_app` grants) is applied.
- **Backend Runtime**: Python `3.11+` (`server/requirements-lite.txt` dependencies), Gunicorn/FastAPI serving updated `api.api:app` / `api.app:app` and `rag` pipeline modules together (`CalendarActionInput`, SSE `calendar-status`, `/calendar/tasks/*`).
- **Frontend Runtime**: Rebuild Next.js bundle (`npm run build` in `aura/`) with updated TypeScript types, `/api/chat`, `/api/auth/history`, `use-aura-chat.ts`, `use-google-calendar-sync.ts`, and `CalendarPlanCard.tsx`.

---

## 14. Environment Variables

No hardcoded secrets or new mandatory paid APIs were introduced. Required/supported environment variable names (actual secret values stored outside git only):

- `AUTH_DB_URL`: PostgreSQL DSN storing auth, timetable, encrypted OAuth vault, `gcal_agent_tasks`, and `gcal_agent_action_receipts`.
- `INTERNAL_JWT_SECRET`: Internal signing secret for Next.js -> FastAPI verified identity claims (`erpId`, cohort, `labGroup`, `facultyInitials`).
- `AURA_CALENDAR_SYNC_ENABLED`: Runtime Google Calendar feature toggle (`"true"` / `"false"`).
- `GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`, `GOOGLE_CALENDAR_VAULT_KEY`, `GOOGLE_CALENDAR_SEMESTER_END`, `GOOGLE_CALENDAR_VAULT_DB`: Google OAuth client, MultiFernet vault encryption key(s), semester bound, and SQLite fallback DB path.
- `GROQ_API_KEY`, `GEMINI_API_KEY`, `LLM_PROVIDER_ORDER`: Existing `InferenceRouter` LLM provider configuration.
- `AURA_UNIFIED_PLANNER`: When `"true"`, Phase 2 `calendarAction` and scheduling turns bypass `plan_turn` `public_rag`/`off_topic` traps cleanly.
- `AURA_ACADEMIC_HOLIDAYS`: Optional comma-separated `YYYY-MM-DD` holiday dates excluded during deterministic slot discovery in `context_retriever.py` / `slot_engine.py`.
- `AURA_TEST_POSTGRES_DSN`, `AURA_TEST_GCAL_REFRESH_TOKEN`, `AURA_TEST_GCAL_CALENDAR_ID`: Opt-in live integration test variables only.

---

## 15. Manual Setup Steps

1. Set `AUTH_DB_URL` and Google Calendar + LLM environment variables cleanly in your target deployment environment (and configure `AURA_ACADEMIC_HOLIDAYS` if excluding semester break/holiday dates from slot suggestions).
2. Run database migrations:
   ```bash
   server/.venv/bin/python server/db/migrate.py
   ```
3. Build and deploy backend and frontend (`cd aura && npm run build`).
4. *(Optional — local Playwright headless E2E)*: Run `cd aura && npx playwright install chromium` before executing [calendar-plan-chat.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-plan-chat.spec.ts).

---

## 16. Remaining Blockers

- **None blocking merge/release** of the implemented backend and frontend Phase 2 functionality: all 1,840 unit/integration server runtime tests (1,506 pipeline + 334 server), 64 PostgreSQL regression tests, 2 live Groq Postgres E2E tests, 2 live Google Calendar API v3 tests (`task-1553`), and 233 frontend Vitest tests + `next build` pass cleanly.
- **Documented Local Environment Exclusions Only**:
  1. Playwright headless Chromium UI execution (`calendar-plan-chat.spec.ts`) remains unexecuted locally until Chromium binaries are installed (`npx playwright install chromium`).
  2. Heavy ML chunker/retrieval tests (`test_chunker_boundaries.py`, `test_dls_pipeline.py`, `test_ingestion_metadata.py`, `test_chunk_text_preservation.py`, `test_ingested_corpus.py`, `test_retrieval_corpus_coverage.py`) require full ML packages (`transformers`/`whisper`) outside `server/requirements-lite.txt` and remain out of scope for the lite verification environment.
