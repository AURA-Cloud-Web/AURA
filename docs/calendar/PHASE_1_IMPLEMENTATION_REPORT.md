# AURA Calendar Agent & MCP — Phase 1 Implementation Report

> **Branch**: `meet/calendar-phase1` (branched cleanly from `main` at `f036c90`)  
> **Plan Reference**: [calendar_phase1_implementation_plan.md](file:///Users/meetvirugama/.gemini/antigravity/brain/eb22d5af-2034-492f-9392-943a39d92aa6/calendar_phase1_implementation_plan.md)  
> **Specification**: [celender_phase1.md](file:///Users/meetvirugama/AURA/celender_phase1.md)

---

## 1. Executive Summary

Phase 1 hardened the existing AURA **Calendar Agent** (`TimetableAgent`), **Google Calendar integration**, **FastMCP bridge** (`gcal_server` + `calendar_mcp_client`), **token & sync persistence**, **multi-worker schedulers**, **FastAPI lifecycle/routes**, and **Next.js sync UI** on branch `meet/calendar-phase1` without introducing Phase 2 autonomous planner/booking features or adding extra agent/queue frameworks.

- **Scope Completed**: All 6 implementation and automated testing batches (`Batch 1`–`Batch 6`), **Step 4 live Google Calendar API verification**, **PostgreSQL 18.0 disposable-DB verification**, and **Live Groq LLM + FastMCP + PostgreSQL 18.0 E2E verification** across **28 modified files** and **7 new files** (`1,600` lines total across 2 additive SQL migrations and 5 new backend/frontend test files), while keeping shared UI primitives (`aura/components/ui/`) and shared build/CI config untouched.
- **Verification Summary (Automated Mocked + SQLite + PostgreSQL 18.0 + Live Google API v3 + Live Groq LLM)**:
  - **Live Groq LLM + Calendar Agent (`TimetableAgent`) + FastMCP + PostgreSQL 18.0 E2E (`tests/test_calendar_live_api.py -k test_live_groq_agent_postgres_mcp_end_to_end`)**: **PASSED (1/1 in 96.79s, Post-Final-Edit)** on disposable PostgreSQL 18.0 (`aura_phase1_test`, dropped cleanly afterward), verifying live Groq (`openai/gpt-oss-20b` / `openai/gpt-oss-120b` via `InferenceRouter` with `LLM_PROVIDER_ORDER=groq`) real tool calling: (1) reading lab-group-scoped schedule (`G2` included, `G1` excluded); (2) two-turn `set_my_cohort` partial lab-group switch (`G2 -> G1`) with confirmation and Postgres persistence; (3) `preview_timetable_sync` through real FastMCP (`calendar_mcp_client` + `gcal_server.mcp`) -> `"yes"` deterministic sync writing `etag` rows in Postgres (mocking only Google `/batch/calendar/v3` HTTP transport cleanly when live OAuth refresh token is absent).
  - **3 Real Live-LLM Bugs Caught & Fixed During Live Groq Verification ([agent.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/agent.py))**: (1) `_TIMETABLE_EDIT_CONFIRMATION_CONTEXT_RE` failed when Groq paraphrased cohort/lab-group confirmations (e.g. `"Would you like me to save this change?"`); broadened safely to cover `cohort`/`section`/`lab group`/`elective` + `save`; (2) `_CALENDAR_CONFIRMATION_CONTEXT_RE` + `out["answer"]` safeguard preserves valid calendar confirmation context if an LLM drops `"Google Calendar ... Confirm to proceed"` during preview prose; (3) Groq raised HTTP `400 - Tool choice is none, but model called a tool` on follow-up synthesis after tool execution (`agent.run()` line `665`), now handled cleanly via plain-text synthesis retry + deterministic tool-message fallback.
  - **PostgreSQL 18.0 Migrations & `[postgres]` Regression Suite (Post-Final-Edit — Disposable DB `aura_phase1_test`, Dropped Cleanly Afterwards)**:
    - `db/migrate.py` applied `000`–`022` cleanly on an empty database and ran idempotently on repeat (`All migrations already applied — nothing to do`).
    - **64/64 passed (0 failed, 0 skipped, 2.65s)** across `test_calendar_phase1_reliability.py` (including `test_postgres_phase1_heartbeat_etag_and_scheduler_claim`), `test_wave4_regressions.py`, `test_wave5_calendar_regressions.py`, `tests/test_postgres_memory.py`, `tests/test_launch_timetable_import.py`, and `tests/test_db_connection_pool.py` with `AURA_TEST_POSTGRES_DSN` set.
    - **3 Real PostgreSQL Bugs Caught & Fixed**: (1) `022_gcal_sync_jobs_heartbeat.sql` declared `heartbeat_at TEXT` instead of `TIMESTAMPTZ`, which triggered `DatatypeMismatch` in `COALESCE(heartbeat_at, triggered_at)` inside `sync_status.py`; (2) `token_vault._pg_has_column()` omitted `table_schema = current_schema()` and cached globals across schemas; (3) `scheduler._claim_nightly_sync_run()` used `detail LIKE %s` on JSONB column `gcal_audit_log.detail` (`UndefinedFunction`), fixed to `(detail->>'run') = %s` with `%s::jsonb`.
    - `tests/test_fresh_migrations.py` applied `000`–`022` twice identically (`snapshots[0] == snapshots[1]`) and stopped at line `55` only because pre-existing local cluster role `aura_app` already had `rolcanlogin = True` (left untouched to protect local user databases).
  - **Focused Calendar/Timetable/MCP Backend + Coverage (Post-Final-Edit)**: **293 passed, 9 skipped** (`4.70s`; `9` `[postgres]` cases skipped when `AURA_TEST_POSTGRES_DSN` is omitted), including `test_write_tool_removal.py`; **61% combined branch coverage** across `3,493` statements / `1,128` branches (`--cov=pipeline.google_calendar --cov=pipeline.timetable --cov=mcp_servers.gcal_server --cov=api.routes.calendar_routes`).
  - **Full Light Pipeline + Server Runtime Suite (Post-Final-Edit)**: **1,622 passed, 97 skipped, 3 deselected** (`21.22s`; `-m "not integration"`, `-k "not test_transcribe_audio_synthetic_wav"`, ignoring heavy-ML modules `test_chunker_boundaries.py`, `test_dls_pipeline.py`, `test_ingestion_metadata.py` and omitting `tests/test_chunk_text_preservation.py` whose `transformers`/`whisper` dependencies are excluded from `server/requirements-lite.txt` and failed `4` tests before exclusion).
  - **Live Classifier Test (`test_personal_query_classifier.py`)**: With `LLM_PROVIDER_ORDER=groq`, single-call live Groq classifier test + unit suite passed (**22 passed, 1 deselected in 1.32s**); `test_classifier_accuracy_on_30_query_set` was deselected after an unpaced 30-call run hit Groq's `8,000` tokens/minute per-key limit (`429`) alongside `conftest.py`'s dummy `GEMINI_API_KEY`.
  - **Step 4 — Real Google Calendar API (`tests/test_calendar_live_api.py -k test_real_google_calendar_roundtrip -m integration`)**: **PASSED (1/1 in 10.77s)** against live Google OAuth + Calendar v3 (`https://oauth2.googleapis.com/token` & `https://www.googleapis.com/calendar/v3`), verifying token refresh, `/batch/calendar/v3` event create/patch/skip, live `412 Precondition Failed` `sync_policy="merge"` manual-title preservation, `aura_slot_key` remote duplicate recovery, stale delete + `status="cancelled"` verification, MCP `calendar_status`, live FastAPI `/calendar/connect`, `/calendar/callback`, `/calendar/calendars` (`403 insufficient_scope`), `/calendar/meetings`, and `/calendar/disconnect` OAuth revocation (`meet56963@gmail.com` test grant & `/tmp/aura_gcal_live_vault.db*` cleaned afterward). *(Executed prior to the later PostgreSQL-only and `agent.py` live-Groq fixes, and not re-run afterwards since the temporary OAuth test grant and local live vault were intentionally cleaned up.)*
  - **Real-API Bug Caught & Fixed During Step 4**: Live testing revealed Google Calendar API v3 returns HTTP `200` with `"status": "cancelled"` when `GET`ting a recently deleted event rather than immediate `404`/`410`. Updated `writer._get_calendar_event()` cleanly to treat `status == "cancelled"` identically to `404`/`410` (`return None`).
  - **Frontend Verification (`aura/`, untouched since `agent.py` / Postgres test edits)**: `npm run lint` (`0 errors`, `5` pre-existing warnings), `npm run type-check` (`0 errors`), `npm test` (**22/22 test files passed, 216/216 tests passed**), `npm run build` (`next build --webpack` compiled 38 static + dynamic routes + `/sw.js`; `aura/next-env.d.ts` unchanged/clean).
- **Remaining Unexecuted External Environments**:
  - **Playwright Live Browser Shell**: `aura/tests/e2e/calendar-settings.spec.ts` compiles cleanly in ESLint/TypeScript, while Playwright Chromium headless binaries are not downloaded locally (`Playwright 1.61.0` CLI present).

---

## 2. Confirmed Bug Analysis

Inspecting `main` at `f036c90` (post-Wave 1 `b3fb866`, Wave 4 `639b433`, Wave 5 `7e7c52f`) confirmed which issues from early audits had already landed vs. which reliability, correctness, security, and UI state gaps remained open:

| Phase 1 Issue ID | Baseline State at `f036c90` | Confirmed Root Cause & Production Risk | Phase 1 Resolution Status |
|---|---|---|---|
| **Fix 1 — Feature Flag & Readiness** | Partially Fixed in Wave 5 | `gcal_server.py` lacked `calendar_sync_enabled()` enforcement on its 4 `@mcp.tool()` functions; no startup readiness diagnostic helper existed for `GOOGLE_CALENDAR_SEMESTER_END` / Fernet key syntax. | **Fixed** (`__init__.py`, `gcal_server.py`, `api/deps.py`) |
| **Fix 2 — Vault Path & Persistence** | Partially Fixed in Wave 5 | Default SQLite path in `token_vault.py` (`/var/lib/aura/gcal_tokens.db`) conflicted with `.env.example` & compose (`/var/lib/aura/google_calendar_vault.db`) without migration; single `Fernet` key only; unhandled `InvalidToken`; no bounded SQLite lock-retry; parent dir omitted explicit `chmod 0o700`. | **Fixed** (`token_vault.py`, `021_gcal_synced_events_etag.sql`, `022_gcal_sync_jobs_heartbeat.sql`) |
| **Fix 3 — Multi-Worker Scheduler & Retry Safety** | Partially Fixed in Wave 5 | Multiple Gunicorn workers each ran `google_calendar.scheduler.start_scheduler()` and `notifier.start_scheduler()`, risking duplicate nightly syncs and notification races when Redis was down; `google_calendar.scheduler` & `retry_queue` had no `stop_scheduler()`/`stop_retry_worker()`; `sync_job._executor` never shut down; `api/app.py` skipped background services completely. | **Fixed** (`scheduler.py`, `retry_queue.py`, `notifier.py`, `sync_job.py`, `deps.py`, `api.py`, `app.py`) |
| **Fix 4 — Academic Identity & `current_lab_group`** | **Broken in Chat/MCP** | `aura/app/api/chat/route.ts` omitted cohort fields & `currentLabGroup` in internal JWT; `SimpleIdentity` and `_build_tool_identity_payload` in `aura_chat_graph.py` stripped `current_sec`, `current_lab_group`, `faculty_initials`; `service.update_student_cohort` failed on partial chat updates when `identity` lacked cohort fields; `_handle_update_my_timetable` preview showed `(None, None, None)`; `save_my_elective_selections` & `set_my_cohort` omitted `resync_if_linked`; `get_effective_timetable` silently omitted labs when `lab_group=None` without flagging missing configuration. | **Fixed** (`chat/route.ts`, `aura_chat_graph.py`, `service.py`, `tool_registry.py`) |
| **Fix 5 — Retry Operation Preservation & Idempotency** | Partially Fixed in Wave 5 | `failed_slots` dropped action/event/calendar metadata; failed stale/move `delete` ops were never retried; unmapped `create` retries risked duplicates if remote `POST` had succeeded before local commit; permanent auth errors (`401`, non-rate-limit `403`, `400` `invalid_grant`, `CalendarVaultError`) burned 4 retry attempts; retry delays lacked jitter; chunk loops did not stop on mid-sync unlink. | **Fixed** (`writer.py`, `retry_queue.py`, `sync_job.py`, `timetable_sync.py`) |
| **Fix 6 — Exam Calendar Cleanup & Stale Deletion** | Mostly Fixed in Wave 5 | Failed stale/move deletions did not flow into `retry_queue` `failed_ops`. | **Fixed** (`writer.py`, `retry_queue.py`) |
| **Fix 7 — Stale Sync Job Recovery & Heartbeat** | Partially Fixed in Wave 5 | No startup reaper; no read-time stale check on `GET /calendar/timetable/sync/status`; long active syncs had no progress heartbeat (`touch_job`), risking false expiry while crashed `RUNNING` jobs hung indefinitely without audit trail. | **Fixed** (`sync_status.py`, `sync_job.py`, `writer.py`, `deps.py`, `022_gcal_sync_jobs_heartbeat.sql`) |
| **Fix 8 — MCP Discovery Recovery** | **Unfixed** | `calendar_mcp_client._discovered` cached `[]` forever on transient first-boot error; `_run()` thread join had no timeout. | **Fixed** (`calendar_mcp_client.py`) |
| **Fix 9 — `sync_policy="merge"` Semantics** | **Unfixed** | Accepted `"merge"` in `PreferenceUpdate` & prefs DB, yet `writer.py` silently overwrote identical to `"overwrite"`. | **Fixed (Option A Approved)** (`writer.py`, `token_vault.py`, `retry_queue.py`, `021_gcal_synced_events_etag.sql`) |
| **Fix 10 — Disconnect, Error Sanitization & Frontend States** | Partially Fixed | `use-aura-chat.ts` `toCalendarSyncAction(assistantText)` could overwrite/race with backend `calendar-action` SSE; frontend collapsed `PENDING` (`queued`) vs `RUNNING` (`running`) and reset sync failure straight to `"connected"` without failure phase; raw exceptions leaked in `calendar_routes.py`, `slot_service.py`, `meetings_service.py`, `sync_job.py`, `timetable_sync.py`, and `writer.py`; `GET /calendar/calendars` returned raw `502` on `403 insufficientPermissions`. | **Fixed** (`use-aura-chat.ts`, `sync/route.ts`, `use-calendar-sync-status.ts`, `use-google-calendar-sync.ts`, `settings/calendar/page.tsx`, `TimetableSyncCard.tsx`, `calendar_routes.py`, `slot_service.py`, `meetings_service.py`, `timetable_sync.py`, `sync_job.py`, `writer.py`) |

---

## 3. File-by-File Changes

### Backend — Google Calendar, Timetable, MCP & FastAPI

| File | Summary of Changes | Key Functions / Symbols Modified |
|---|---|---|
| [token_vault.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/token_vault.py) | Unified canonical SQLite path `/var/lib/aura/google_calendar_vault.db` with non-destructive SQLite `.backup()` migration from `/var/lib/aura/gcal_tokens.db`; added `CalendarVaultError(RuntimeError)`, comma-separated `MultiFernet` rotation, `InvalidToken`/`JSONDecodeError` wrapping, `0o700`/`0o600` chmod hardening, bounded SQLite lock-retry + inode-keyed `_initialized_sqlite_files` cache, additive `etag` & `heartbeat_at` columns with schema-scoped Postgres `information_schema.columns` (`WHERE table_schema = current_schema()`) detection, and `gcal_scheduler_claims`. | `CalendarVaultError`, `DEFAULT_VAULT_DB`, `LEGACY_VAULT_DB`, `resolve_vault_db_path`, `_maybe_migrate_legacy_vault_db`, `_open_sqlite_connection`, `_fernet`, `get_tokens`, `get_synced_event_etags`, `record_synced_event`, `_supports_etag_column`, `_supports_heartbeat_column`, `_pg_has_column` |
| [__init__.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/__init__.py) | Added non-fatal startup diagnostics validating required env vars, `GOOGLE_CALENDAR_VAULT_KEY` Fernet syntax, and `GOOGLE_CALENDAR_SEMESTER_END` `YYYY-MM-DD` format while preserving conservative runtime `calendar_sync_enabled()`. | `calendar_sync_enabled`, `validate_calendar_configuration` |
| [writer.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/writer.py) | Added `etag` persistence + `If-Match` batch header generation and `412 Precondition Failed` manual-edit reconciliation (`_merge_event_body`, `_get_calendar_event` treating HTTP 200 `status="cancelled"` identically to `404`/`410`) via `_batch_upsert` (`test_write_tool_removal.py`-compliant); added `_find_managed_event_by_slot_key`; emitted structured `failed_ops` (`create`/`update`/`delete`/`move`) alongside `failed_slots`; enforced mid-sync unlink abort across batch chunks & before stale cleanup; added `on_progress` heartbeat hook and sanitized error strings. | `sync_timetable`, `_batch_upsert`, `_find_managed_event_by_slot_key`, `_get_calendar_event`, `_merge_event_body`, `_sanitize_error_reason` |
| [retry_queue.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/retry_queue.py) | Added operation-preserving enqueueing (`failed_ops` + legacy `failed_slots` compatibility); added `"delete"` and `"move"` replay branches, remote `aura_slot_key` lookup before unmapped `POST` to eliminate duplicates, `Retry-After` + bounded jitter backoff, immediate fast-DLQ routing for permanent failures (`_is_permanent_failure` reusing `retry._is_retryable` + `CalendarVaultError`), immediate SQLite lock acquisition, sanitized `last_error`, and interruptible `stop_retry_worker()`. | `enqueue_failed_slots`, `_replay_slot`, `_process_due_retries`, `_is_permanent_failure`, `_next_retry_time`, `start_retry_worker`, `stop_retry_worker` |
| [sync_status.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/sync_status.py) | Added `touch_job()`, `recover_stale_jobs()` with automatic `"stale_timeout"` `gcal_audit_log` entries, `COALESCE(heartbeat_at, triggered_at)` stale window evaluation (keeping `mark_running` compatible with existing `triggered_at`-backdated tests), and read-time stale checks inside `get_job()` and `get_latest_job()`. | `recover_stale_jobs`, `acquire_job`, `mark_running`, `touch_job`, `get_job`, `get_latest_job`, `_is_stale_job` |
| [sync_job.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/sync_job.py) | Wired `on_progress=lambda: touch_job(job_id)` into `sync_timetable`; forwarded `failed_ops` into `enqueue_failed_slots`; sanitized error messages for `CalendarNotLinked`/`CalendarVaultError`/`CalendarWriteError`/unexpected exceptions; added recreate-safe `_get_executor()` and `shutdown_executor(wait=True)`. | `_get_executor`, `shutdown_executor`, `enqueue_sync`, `_run_sync_job` |
| [scheduler.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/scheduler.py) | Added `AURA_SCHEDULER_ENABLED` gate (`scheduler_enabled()`), cross-worker daily `_claim_nightly_sync_run()` (Redis `SETNX`, SQLite `gcal_scheduler_claims` immediate insert, or Postgres `pg_advisory_xact_lock` + JSONB `gcal_audit_log` `(detail->>'run') = %s` / `%s::jsonb`), tracked `_timer`, and clean `stop_scheduler()`. | `scheduler_enabled`, `_claim_nightly_sync_run`, `start_scheduler`, `stop_scheduler`, `_schedule_next`, `_run_nightly_sync` |
| [timetable_sync.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/timetable_sync.py) | Enqueued `failed_slots`/`failed_ops` on inline sync failures; caught `CalendarVaultError`; made `unsync()` idempotent on `CalendarNotLinked`; sanitized `resync_if_linked()` failure payloads. | `apply`, `unsync`, `resync_if_linked` |
| [slot_service.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/slot_service.py) & [meetings_service.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/meetings_service.py) | Added `CalendarVaultError` handling and server-side logging while replacing `f"Could not fetch calendar: {e}"` raw exception strings with generic safe user notes. | `get_available_slots`, `get_my_meetings` |
| [gcal_server.py](file:///Users/meetvirugama/AURA/server/rag/mcp_servers/gcal_server.py) | Enforced `calendar_sync_enabled()` + non-empty `erp_id` checks inside all 4 `@mcp.tool()` functions via `_validate_tool_call()`. | `_validate_tool_call`, `calendar_status`, `preview_timetable_sync`, `sync_timetable_to_calendar`, `unsync_timetable_from_calendar` |
| [calendar_mcp_client.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/calendar_mcp_client.py) | Added `_MCP_CALL_TIMEOUT_SECONDS` thread join timeout in `_run()`; wrapped MCP handler exceptions safely; prevented failed `_build_tools()` calls from poisoning `_discovered` permanently; bounded empty-result cache with `_EMPTY_DISCOVERY_TTL_SECONDS = 60.0`; added `reset_discovery_cache()`. | `_run`, `_make_handler`, `_build_tools`, `calendar_mcp_tools`, `reset_discovery_cache` |
| [aura_chat_graph.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/aura_chat_graph.py) | Extended `SimpleIdentity` with `current_sec`, `current_lab_group`, and `faculty_initials` on dict & object paths; extracted `_build_tool_identity_payload()` shared by `_n_timetable_read` and `_n_personal_tools`. | `SimpleIdentity`, `_build_tool_identity_payload` |
| [service.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/service.py), [tool_registry.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/tool_registry.py), & [agent.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/agent.py) | Added `get_cohort_lab_groups()` + explicit `lab_group`/`lab_group_configured`/`lab_groups_available` visibility in `get_effective_timetable()`; enabled partial cohort updates via `_require_cohort` fallback; wired `_safe_resync_if_linked()` across all 4 timetable mutation tools; broadened `_TIMETABLE_EDIT_CONFIRMATION_CONTEXT_RE` and `_CALENDAR_CONFIRMATION_CONTEXT_RE` + preview safeguard for paraphrased LLM confirmation turns; added plain-text synthesis fallback for Groq `Tool choice is none, but model called a tool` errors in `TimetableAgent.run()`. | `get_cohort_lab_groups`, `get_effective_timetable`, `update_student_cohort`, `_safe_resync_if_linked`, `TimetableAgent.run`, `_TIMETABLE_EDIT_CONFIRMATION_CONTEXT_RE`, `_CALENDAR_CONFIRMATION_CONTEXT_RE` |
| [notifier.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/notifier.py) | Added `scheduler_enabled()`, Redis per-minute tick claim inside `_scheduler_loop()`, and atomic Postgres `INSERT ... ON CONFLICT DO NOTHING RETURNING 1` notification claim (`_claim_notification_slot` / `_release_notification_claim`) when Redis is unavailable. | `scheduler_enabled`, `_claim_notification_slot`, `_release_notification_claim`, `run_scheduler_tick`, `_scheduler_loop`, `start_scheduler` |
| [calendar_routes.py](file:///Users/meetvirugama/AURA/server/api/routes/calendar_routes.py) | Handled `CalendarVaultError` cleanly on unsync & preferences; structured `GET /calendar/calendars` `403 insufficient_scope` response without widening student OAuth consent; mapped `401` to `409`; sanitized `502` upstream errors without `{exc}`. | `unsync_timetable_from_calendar`, `get_calendar_preferences`, `update_calendar_preferences`, `list_google_calendars` |
| [deps.py](file:///Users/meetvirugama/AURA/server/api/deps.py), [api.py](file:///Users/meetvirugama/AURA/server/api/api.py), & [app.py](file:///Users/meetvirugama/AURA/server/api/app.py) | Consolidated background startup (`validate_calendar_configuration()`, `recover_stale_jobs()`, `notifier` + `google_calendar` schedulers) and shutdown (`stop_scheduler()`, `sync_job.shutdown_executor()`) into `deps.py` invoked identically by `api.py` and `app.py` `_lifespan`. | `start_background_services`, `stop_background_services`, `_start_timetable_scheduler`, `_stop_timetable_scheduler`, `_lifespan` |

### Frontend (`aura/`)

| File | Summary of Changes | Key Functions / Components Modified |
|---|---|---|
| [aura/app/api/chat/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/chat/route.ts) | Propagated verified session `fullName`, `currentYear`, `currentSem`, `currentSec`, `currentLabGroup`, and `facultyInitials` into `signInternalJwt(...)`. | `POST` handler |
| [aura/hooks/use-aura-chat.ts](file:///Users/meetvirugama/AURA/aura/hooks/use-aura-chat.ts) | Added `hasStructuredCalendarAction` guard so client-side `toCalendarSyncAction(assistantText)` regex fallback never overwrites or conflicts with authoritative backend `calendar-action` SSE events regardless of arrival order. | SSE stream loop in `useAuraChat` |
| [aura/app/api/calendar/timetable/sync/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/timetable/sync/route.ts) | Preserved 5-key JSON contract `{state, created, updated, removed, hasWarnings}` (zero raw `errors` leakage) while adding `phase: "queued" \| "running"` when status is `PENDING` vs `RUNNING`. | `GET`, `activeSyncPhase` |
| [aura/hooks/use-calendar-sync-status.ts](file:///Users/meetvirugama/AURA/aura/hooks/use-calendar-sync-status.ts) | Surfaced optional `phase` (`queued` / `running` / `completed` / `failed`) on polled `TimetableSyncStatus`. | `useCalendarSyncStatus` |
| [aura/hooks/use-google-calendar-sync.ts](file:///Users/meetvirugama/AURA/aura/hooks/use-google-calendar-sync.ts) | Added `syncPhase` (`idle` / `queued` / `running` / `completed` / `failed`), safe `.json().catch(...)` error parsing on HTTP/poll responses, and failure phase retention after job error while keeping button re-clickable (`status="connected"`). | `useGoogleCalendarSync`, `sync`, `disconnect` |
| [aura/app/settings/calendar/page.tsx](file:///Users/meetvirugama/AURA/aura/app/settings/calendar/page.tsx) & [TimetableSyncCard.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/TimetableSyncCard.tsx) | Rendered distinct `Queued` vs `Running` vs `Last sync failed` states cleanly. | `CalendarSettingsPage`, `TimetableSyncCard` |

---

## 4. New Files

| File | Lines | Purpose |
|---|---:|---|
| [021_gcal_synced_events_etag.sql](file:///Users/meetvirugama/AURA/server/db/migrations/021_gcal_synced_events_etag.sql) | 4 | Additive PostgreSQL migration adding `etag TEXT` column to `gcal_synced_events` for `sync_policy="merge"`. |
| [022_gcal_sync_jobs_heartbeat.sql](file:///Users/meetvirugama/AURA/server/db/migrations/022_gcal_sync_jobs_heartbeat.sql) | 4 | Additive PostgreSQL migration adding `heartbeat_at TIMESTAMPTZ` column to `gcal_sync_jobs`. |
| [test_calendar_phase1_reliability.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase1_reliability.py) | 750 | Unit, concurrency, persistence, MCP discovery recovery, sync policy, `status="cancelled"` deletion check, identity isolation, live-Groq agent confirmation/fallback regressions, and PostgreSQL 18.0 (`etag`/`heartbeat_at`/scheduler JSONB claim) tests covering Phase 1 §5 `A`–`F`. |
| [test_calendar_routes_integration.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_routes_integration.py) | 225 | FastAPI `TestClient` integration & mocked end-to-end Google Calendar HTTP lifecycle suite covering Phase 1 §5 `G`–`H`. |
| [test_calendar_live_api.py](file:///Users/meetvirugama/AURA/server/tests/test_calendar_live_api.py) | 339 | Opt-in `@pytest.mark.integration` live Google OAuth + Calendar v3 round-trip smoke suite (`Step 4`) and live Groq LLM -> `TimetableAgent` -> FastMCP -> PostgreSQL 18.0 E2E suite; self-skips cleanly without credentials. |
| [calendar-phase1-frontend.test.tsx](file:///Users/meetvirugama/AURA/aura/tests/calendar-phase1-frontend.test.tsx) | 195 | Vitest suite covering `/api/calendar/timetable/sync` phases, `useGoogleCalendarSync`, `TimetableSyncCard`, `CalendarSettingsPage`, and `useAuraChat` SSE precedence (§5 `I`). |
| [calendar-settings.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-settings.spec.ts) | 83 | Playwright mocked browser E2E test suite for `/settings/calendar` unavailable, queued->failed, and disconnect error recovery flows (§5 `J`). |

---

## 5. Architecture Changes

```mermaid
flowchart TB
    NextChat["Next.js /api/chat (JWT w/ fullName, cohort, currentLabGroup, facultyInitials)"] --> Graph["AuraChatGraph SimpleIdentity + _build_tool_identity_payload"]
    Graph --> Native["TimetableAgent Native Tools (10) -> service.py (_require_cohort + lab_group visibility + safe resync)"]
    Graph --> MCPClient["calendar_mcp_client (non-sticky error discovery, 60s empty TTL, call timeout, JWT erp_id injection)"]
    MCPClient --> MCPServer["gcal_server.mcp (calendar_sync_enabled + erp_id check)"]
    MCPServer --> Sync["timetable_sync -> writer.py (etag / If-Match merge, failed_ops, mid-sync unlink abort)"]
    Sync --> RetryQ["retry_queue (create/update/delete/move, aura_slot_key dup check, fast-DLQ, Retry-After + jitter)"]
    App["api.py & api/app.py"] --> Deps["api/deps.py start/stop_background_services (config validation, recover_stale_jobs, cross-worker locks)"]
    Deps --> Sched["scheduler + notifier (AURA_SCHEDULER_ENABLED + Redis/SQLite/PG advisory leases)"]
```

- **Unified Lifespan Ownership**: Both `server/api/api.py` (Gunicorn production) and `server/api/app.py` (Uvicorn/tests) now invoke `start_background_services()` and `stop_background_services()` from `server/api/deps.py`, ensuring identical startup diagnostics, stale-job recovery, scheduler startup, and clean shutdown across entrypoints.
- **Non-Breaking Schema Evolution**: SQLite auto-migrates idempotently in `token_vault._init_sqlite()`, while Postgres compatibility guards (`_supports_etag_column()`, `_supports_heartbeat_column()`) prevent failures even if `021` / `022` migrations are applied after deployment rollout begins.

---

## 6. Test Report

All local SQLite/mocked, PostgreSQL 18.0, and live Groq E2E commands below were executed on branch `meet/calendar-phase1` **after the final code edit** (except Step 4 Live Google API v3 and frontend checks prior to the server-only Postgres/`agent.py` edits):

| Suite | Command | Outcome | Notes / Exclusions |
|---|---|---|---|
| **Live Groq LLM + `TimetableAgent` + FastMCP + PostgreSQL 18.0 E2E** | `pytest tests/test_calendar_live_api.py -k test_live_groq_agent_postgres_mcp_end_to_end -vv` (`GROQ_API_KEY`, `LLM_PROVIDER_ORDER=groq`, `AURA_TEST_POSTGRES_DSN` on disposable `aura_phase1_test`) | **1 passed in 96.79s** | Exercised live Groq tool calling (`G2` vs `G1` schedule read, two-turn `set_my_cohort` `G2->G1` Postgres write, `preview_timetable_sync` via FastMCP -> `"yes"` deterministic sync writing Postgres `etag`); mocked only `/batch/calendar/v3` HTTP transport cleanly; dropped `aura_phase1_test` afterwards. |
| **PostgreSQL 18.0 Migrations + `[postgres]` Regression Suite** | `db/migrate.py` x2 + `pytest rag/pipeline/tests/test_calendar_phase1_reliability.py rag/pipeline/tests/test_wave4_regressions.py rag/pipeline/tests/test_wave5_calendar_regressions.py tests/test_postgres_memory.py tests/test_launch_timetable_import.py tests/test_db_connection_pool.py -q` (`AURA_TEST_POSTGRES_DSN` on disposable `aura_phase1_test`) | **64 passed, 0 failed, 0 skipped** (2.65s) | Ran on clean PostgreSQL 18.0 (`000`–`022` applied idempotently); dropped `aura_phase1_test` cleanly afterward. (`test_fresh_migrations.py` applied `000`–`022` twice identically before stopping at line `55` on local pre-existing `aura_app` `rolcanlogin=True` role.) |
| Focused Calendar/Timetable/MCP Backend + Coverage | `pytest rag/pipeline/tests/test_calendar_phase1_reliability.py ... rag/pipeline/tests/test_write_tool_removal.py --cov=pipeline.google_calendar --cov=pipeline.timetable --cov=mcp_servers.gcal_server --cov=api.routes.calendar_routes --cov-branch -q` | **293 passed, 9 skipped** (4.70s) | `9` Postgres `[postgres]` tests skipped without `AURA_TEST_POSTGRES_DSN` in this offline sweep (covered separately in the `64/64` Postgres run above). |
| Full Light Pipeline + Server Runtime Suite | `pytest rag/pipeline/tests tests/test_*.py --ignore=rag/pipeline/tests/test_chunker_boundaries.py --ignore=rag/pipeline/tests/test_dls_pipeline.py --ignore=rag/pipeline/tests/test_ingestion_metadata.py -m "not integration" -k "not test_transcribe_audio_synthetic_wav" -q` | **1,622 passed, 97 skipped, 3 deselected** (21.22s) | `test_write_tool_removal.py` included and passing; excluded tests require optional heavy ML packages (`transformers`, `whisper`, corpus files) not in `requirements-lite.txt` (an unfiltered run failed those 4 ML tests before exclusion). |
| Live Groq Personal Query Classifier (`test_personal_query_classifier.py`) | `pytest rag/pipeline/tests/test_personal_query_classifier.py -k "not test_classifier_accuracy_on_30_query_set" -vv` (`LLM_PROVIDER_ORDER=groq`) | **22 passed, 1 deselected** (1.32s) | Ran single-call live Groq test (`test_personal_query_extracts_self_target`) + 21 unit checks; 30-query batch hit Groq free-tier `8,000` TPM `429` + dummy `conftest.py` `GEMINI_API_KEY` when unpaced. |
| Step 4 — Live Google Calendar API (`tests/test_calendar_live_api.py`) | `pytest tests/test_calendar_live_api.py -k test_real_google_calendar_roundtrip -m integration -vv` | **1 passed in 10.77s** *(pre-Postgres/agent edits)* | Exercised live token refresh, `/batch/calendar/v3` create/patch/skip, `412` `sync_policy="merge"`, `aura_slot_key` dup recovery, stale delete, MCP `calendar_status`, live OAuth callback + `/calendar/calendars` `403 insufficient_scope` + `/calendar/disconnect` revocation. |
| Frontend ESLint | `cd aura && npm run lint` | **0 errors, 5 warnings** *(pre-server-final edits; `aura/` untouched)* | All 5 warnings are pre-existing (`login/page.tsx`, `offline/page.tsx`, `BugReportsDashboard.tsx`). |
| Frontend TypeScript | `cd aura && npm run type-check` | **0 errors** *(pre-server-final edits; `aura/` untouched)* | Covers app, hooks, components, Vitest, and Playwright E2E spec. |
| Frontend Unit & Component Suite | `cd aura && npm test` | **22 passed files, 216 passed tests** (4.47s) *(pre-server-final edits; `aura/` untouched)* | Includes 4 new suites in `calendar-phase1-frontend.test.tsx`. |
| Frontend Production Build | `cd aura && npm run build` | **Passed** *(pre-server-final edits; `aura/` untouched)* | Built 38 static + dynamic routes + Serwist `/sw.js`; `aura/next-env.d.ts` clean. |
| Playwright Headless Browser E2E | `aura/tests/e2e/calendar-settings.spec.ts` | **Not Run Locally** | Compiled clean in `tsc`/`eslint`; Playwright browser binaries not installed in local cache (`Playwright 1.61.0` CLI present). |

---

## 7. Coverage Report

Measured post-final-edit via `pytest --cov-branch` across the focused 23-file backend suite (`293 passed, 9 skipped`, where `[postgres]`-only paths are verified in the separate `64 passed` Postgres run):

| Module | Baseline Cover | Post-Fix Stmts | Post-Fix Miss | Post-Fix Branch | Post-Fix BrPart | Post-Fix Cover |
|---|---:|---:|---:|---:|---:|---:|
| `server/api/routes/calendar_routes.py` | 49% | 286 | 84 | 82 | 28 | **65%** |
| `server/rag/mcp_servers/gcal_server.py` | 86% | 45 | 7 | 20 | 6 | **80%** |
| `server/rag/pipeline/google_calendar/__init__.py` | 100% | 41 | 9 | 14 | 5 | **71%** |
| `server/rag/pipeline/google_calendar/audit_log.py` | 79% | 28 | 5 | 6 | 2 | **79%** |
| `server/rag/pipeline/google_calendar/change_detector.py` | 87% | 13 | 1 | 2 | 1 | **87%** |
| `server/rag/pipeline/google_calendar/client.py` | 78% | 44 | 10 | 6 | 1 | **78%** |
| `server/rag/pipeline/google_calendar/meetings_service.py` | 100% | 20 | 2 | 2 | 0 | **91%** |
| `server/rag/pipeline/google_calendar/retry.py` | 45% | 60 | 30 | 20 | 6 | **45%** |
| `server/rag/pipeline/google_calendar/retry_queue.py` | 67% | 197 | 34 | 66 | 17 | **78%** |
| `server/rag/pipeline/google_calendar/revoke.py` | 21% | 28 | 10 | 6 | 2 | **59%** |
| `server/rag/pipeline/google_calendar/scheduler.py` | 53% | 123 | 47 | 30 | 8 | **59%** |
| `server/rag/pipeline/google_calendar/slot_service.py` | 78% | 64 | 10 | 22 | 7 | **80%** |
| `server/rag/pipeline/google_calendar/sync_job.py` | 19% | 75 | 33 | 12 | 5 | **56%** |
| `server/rag/pipeline/google_calendar/sync_status.py` | 84% | 101 | 19 | 24 | 6 | **78%** |
| `server/rag/pipeline/google_calendar/timetable_sync.py` | 14% | 85 | 60 | 14 | 3 | **28%** |
| `server/rag/pipeline/google_calendar/token_vault.py` | 88% | 280 | 64 | 50 | 16 | **75%** |
| `server/rag/pipeline/google_calendar/writer.py` | 77% | 400 | 94 | 142 | 28 | **75%** |
| `server/rag/pipeline/timetable/agent.py` | 83% | 262 | 35 | 108 | 18 | **84%** |
| `server/rag/pipeline/timetable/calendar_mcp_client.py` | 77% | 115 | 14 | 24 | 8 | **83%** |
| `server/rag/pipeline/timetable/notifier.py` | 52% | 188 | 130 | 60 | 2 | **29%** |
| `server/rag/pipeline/timetable/service.py` | 66% | 538 | 142 | 238 | 53 | **69%** |
| `server/rag/pipeline/timetable/tool_registry.py` | 52% | 133 | 47 | 20 | 7 | **62%** |
| `server/rag/pipeline/timetable/xlsx_parser.py` | — | 367 | 367 | 160 | 0 | **0%** |
| **Combined Post-Fix Measured Scope** | — | **3,493** | **1,254** | **1,128** | **229** | **61%** |

---

## 8. Security and Regression Report

- **OAuth & CSRF Integrity**: Signed OAuth state JWT (`aud="aura-gcal-oauth"`, `iss="aura-api"`, `typ="gcal_oauth_state"`) and `redirect_to` allowlisting preserved untouched; `CalendarVaultError` inherits `RuntimeError` cleanly so `/calendar/callback` continues surfacing missing `GOOGLE_CALENDAR_VAULT_KEY` clearly without exposing tokens, keys, or ciphertext.
- **No Unintended Scope Expansion**: Student OAuth consent remains strictly `calendar.events` (not broadened to `calendar.readonly`/`calendarList`); `GET /calendar/calendars` returns a structured HTTP `403` (`code="insufficient_scope"`) cleanly.
- **Strict Identity & MCP Write Governance**: `calendar_mcp_client._public_schema()` strips `erp_id`, `_make_handler()` injects verified JWT `erp_id`, `gcal_server.py` enforces `calendar_sync_enabled()` + non-empty `erp_id`, and `test_write_tool_removal.py` (`2/2` passed) verifies zero undocumented HTTP write call sites in `pipeline/google_calendar/`.
- **Error Sanitization**: Removed raw exception string forwarding from `calendar_routes.py` (`502` list calendars), `slot_service.py`, `meetings_service.py`, `timetable_sync.py`, `sync_job.py`, and `writer.py`, as well as Next.js `/api/calendar/timetable/sync` responses.
- **Pre-existing Security Findings Preserved / Hardened**: Cross-student `job_id` status `403` check verified in `test_calendar_routes_integration.py`; faculty slot `403` enrollment gate verified.

---

## 9. Deployment Changes

- **Schema Migrations**: Apply additive migrations [021_gcal_synced_events_etag.sql](file:///Users/meetvirugama/AURA/server/db/migrations/021_gcal_synced_events_etag.sql) and [022_gcal_sync_jobs_heartbeat.sql](file:///Users/meetvirugama/AURA/server/db/migrations/022_gcal_sync_jobs_heartbeat.sql) cleanly via `python server/db/migrate.py` before or alongside rollout (zero destructive DDL; runtime falls back cleanly even if delayed).
- **Environment Variables Verified (Unchanged Compose / Render Files)**:
  - `AURA_CALENDAR_SYNC_ENABLED`: Runtime feature flag (`false` in `render.yaml`, `true` when configured).
  - `AURA_SCHEDULER_ENABLED`: New optional boolean (`"true"` default; set `"false"` on web-only containers if offloading background ticks to one worker).
  - `AURA_MCP_TIMEOUT_SECONDS`: Optional float (`30.0` default) bounding `calendar_mcp_client._run()` worker joins.
  - `GOOGLE_CALENDAR_VAULT_KEY`: Now supports comma-separated Fernet rotation keys (`MultiFernet`).
  - `GOOGLE_CALENDAR_VAULT_DB`: Canonical default unified to `/var/lib/aura/google_calendar_vault.db`, with automatic non-destructive `.backup()` copy-migration if legacy `/var/lib/aura/gcal_tokens.db` exists.
- **Process Lifecycle**: Both `api.api:app` (Gunicorn multi-worker) and `api.app:app` share `api/deps.py` startup recovery (`recover_stale_jobs()` + `validate_calendar_configuration()`) and graceful shutdown (`stop_scheduler()`, `stop_retry_worker()`, `shutdown_executor()`), while cross-worker claims deduplicate nightly sync, retries, and push ticks.

---

## 10. Remaining Issues

1. **PostgreSQL Nightly Claim Reuse & `aura_app` Local Cluster Role**:
   - All `[postgres]` tests (`64/64`) pass on a freshly initialized disposable PostgreSQL 18.0 database. Because `scheduler._claim_nightly_sync_run` persists one claim per UTC date in `gcal_audit_log`, re-running `test_scheduler_only_enqueues_students_and_preserves_lab_group[postgres]` repeatedly on the same UTC date requires resetting the disposable test database (just as CI creates a fresh DB per run).
   - `tests/test_fresh_migrations.py` verified idempotent double-application of `000`–`022` cleanly (`snapshots[0] == snapshots[1]`), while line `55` stopped on this machine because local cluster-global role `aura_app` already had `rolcanlogin = True` (left untouched to protect local user databases).
2. **Playwright Live Chromium Execution**:
   - [aura/tests/e2e/calendar-settings.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-settings.spec.ts) passed `eslint` and `tsc --noEmit`, while live headless browser execution awaits `npx playwright install chromium` + running Next.js dev/prod server.
3. **Notification Tick Without Redis in SQLite/Non-Postgres Test Runs**:
   - Multi-worker notification dedup relies on Redis (`redis_client.available()`) or Postgres (`AUTH_DB_URL` `notification_log` atomic insert). Dev setups running multiple workers without Redis *and* without Postgres still fall back to per-process in-memory dedup.
4. **Rotate Live Test Credentials Shared During Verification Before Production Deploy**:
   - During interactive live testing, the development Google OAuth client secret and a Groq API key were written to gitignored `server/.env` after being shared in chat; revoke or rotate both in Google Cloud Console and Groq Console before any shared deployment.

---

## 11. Phase 2 Recommendations

1. **Multi-Calendar Consent & Settings UI Surface**: When ready to expose selectable secondary / exam calendars in Next.js Settings (`/settings/calendar`), add `https://www.googleapis.com/auth/calendar.calendarlist.readonly` to student consent alongside Next.js BFF proxies for `/calendar/preferences`, `/calendar/calendars`, and `/calendar/audit`.
2. **Google Push Webhooks (`gcal_webhook_channels` Renewal Worker)**: Implement channel watch registration, verified webhook receiver endpoint (`X-Goog-Channel-Token`), and channel renewal before enabling bidirectional edit sync.
3. **Playwright & Postgres CI Matrix Execution**: Wire `test_calendar_live_api.py` as an optional `workflow_dispatch` smoke job using encrypted CI test credentials, and include Playwright browser cache + disposable Postgres service for PR gating.
4. **Faculty Meeting / Slot Booking Workflow (Phase 2 Feature)**: Build transactional slot reservation and faculty confirmation workflows on top of the hardened `slot_service.py` availability APIs.
