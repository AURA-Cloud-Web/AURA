# Phase 4 Known Limitations & Engineering Roadmap

This document records verified operational constraints, external API behaviors, environment test exclusions, and coverage hotspots observed during Phase 4 implementation and verification across commits/patches up through `meet/calendar-phase1`.

---

## 1. Google Calendar OAuth Scope & `/freeBusy` Behavior

1. **Google `/freeBusy` HTTP `403` on `calendar.events` (`SCOPE_EVENTS`) Tokens**:
   - Verified against Google Calendar API v3 during live integration runs: Google's `POST https://www.googleapis.com/calendar/v3/freeBusy` requires `calendar.readonly`, `calendar.freebusy`, or full `calendar` scope, and returns `HTTP 403 Forbidden` when presented with a student/faculty token holding only `https://www.googleapis.com/auth/calendar.events` (`SCOPE_EVENTS`).
   - **Current Mitigation**: [`query_free_busy`](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/client.py#L118-L159) documents this API constraint explicitly, and [`list_free_busy_normalized`](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/reader.py#L396-L619) automatically handles `/freeBusy` failures by falling back to `list_events_in_range()` projected through `_events_to_opaque_busy()` (filtering `cancelled`/`transparent` items and stripping all titles, descriptions, locations, and IDs before leaving `reader.py`).
   - **Trade-off**: `events.list` fallback works accurately on accessible calendars without needing broader `calendar.readonly` alongside `calendar.events`, at the cost of one extra paginated events fetch when `/freeBusy` returns `403`.
2. **Faculty Default `calendar.readonly` vs Opt-In `calendar.events` (`?scope=events`)**:
   - Faculty accounts default to `SCOPE_READONLY` on `GET /calendar/connect` ([`calendar_routes.py`](file:///Users/meetvirugama/AURA/server/api/routes/calendar_routes.py#L284-L287)) unless they opt into write permissions from Settings (`?scope=events`).
   - When both faculty host (`SCOPE_READONLY` or unlinked) and student organizer (`SCOPE_EVENTS`) participate in a booking, [`authorize_booking_write_owner`](file:///Users/meetvirugama/AURA/server/rag/pipeline/google_calendar/writer.py#L960-L1012) routes event creation onto the student organizer's calendar (`owner_role="organizer"`) with Google `attendees` and `sendUpdates="all"`.
   - If neither party holds `SCOPE_EVENTS`, confirmed Google Calendar event creation and Google Meet conference generation cannot proceed; `confirm_booking` records `FAILED` with `reason="no_write_scope"` (`HTTP 409`) unless explicitly run with `sync_to_google=False` (`verification_status="local_only"`).
3. **Google Cloud Unverified OAuth Consent App Limit**:
   - In non-production / unverified Google Cloud OAuth Consent Screen test mode, Google restricts sign-in and refresh grants to at most 100 listed test users (`Access blocked` otherwise) until Google app verification is completed.

---

## 2. Institutional Data & PostgreSQL Environment Constraints

1. **Optional `ERP_DB_HOST` Offline Fallback**:
   - Local development and CI run without live connectivity to university ERP (`ERP_DB_HOST` unset).
   - [`directory_service.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/directory_service.py#L75-L276) gracefully bridges this gap via `user_identity_map`, `server/api/faculty_emails.json`, `server/api/faculty_initials.json`, `data/faculty/faculty_name_abbreviations_raw.txt`, `timetable_master`, and `gcal_faculty_availability_rules`.
   - **Limitation**: Students or newly onboarded faculty who have never logged in (`user_identity_map`) and are absent from the static JSON/legend files cannot be discovered for peer invites or advisee verification until they sign in or `ERP_DB_HOST` is connected. Student-to-student bookings without ERP metadata also rely on `user_identity_map` directory population (`_build_student_directory`).
2. **PostgreSQL `btree_gist` Extension Privileges**:
   - [`025_calendar_phase4_coordination.sql`](file:///Users/meetvirugama/AURA/server/db/migrations/025_calendar_phase4_coordination.sql#L6-L12) wraps `CREATE EXTENSION IF NOT EXISTS btree_gist;` inside `EXCEPTION WHEN insufficient_privilege OR undefined_file THEN NULL;` and conditionally adds `excl_gcal_appointment_participants_active_slot` only when `pg_extension` shows `btree_gist` loaded ([`025_calendar_phase4_coordination.sql`](file:///Users/meetvirugama/AURA/server/db/migrations/025_calendar_phase4_coordination.sql#L158-L173)).
   - **Limitation**: On managed PostgreSQL roles lacking `CREATE EXTENSION` permission where an administrator has not pre-installed `btree_gist`, DB-level `EXCLUDE USING gist` protection is skipped; concurrency safety falls back to sorted transaction advisory locks (`pg_advisory_xact_lock`) and SQL overlap checks inside [`booking_store.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/booking_store.py#L392-L435).

---

## 3. Scaling, Delivery & Runtime Architecture Trade-Offs

1. **SSE Poll Loop vs Horizontal Multi-Worker Pub/Sub**:
   - `GET /calendar/events` ([`calendar_routes.py`](file:///Users/meetvirugama/AURA/server/api/routes/calendar_routes.py#L2237-L2315)) safely releases DB connections between 2-second polling iterations (`run_in_threadpool(_snapshot)` followed by `asyncio.sleep(2.0)`), avoiding holding PostgreSQL pool connections idle during open SSE streams.
   - **Trade-off**: Under high concurrent SSE client counts across multiple Gunicorn/Uvicorn workers, each connected browser still triggers a periodic lightweight `SELECT` snapshot every 2 seconds instead of subscribing to a shared Redis Pub/Sub broadcast channel.
2. **Best-Effort Background Push Retries & Synced Goal Polling**:
   - [`notification_coordinator.py`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/notification_coordinator.py#L449-L517) tracks Web Push delivery status (`DELIVERED`, `RETRYING`, `FAILED`, `IN_APP_ONLY`) with exponential backoff `(60, 240, 900)` seconds and `MAX_ATTEMPTS = 3`. Retries execute during [`goal_monitor.run_monitoring_tick()`](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/goal_monitor.py#L921-L925), meaning retry latency is bounded by `AURA_PHASE3_MONITOR_INTERVAL_SECONDS` (default `300s`).
3. **Legacy Timetable / Mail Dependencies**:
   - Notification delivery relies exclusively on persistent in-app `gcal_notifications`, SSE `/calendar/events`, VAPID Web Push (`push_subscriptions`), and Google Calendar attendee `sendUpdates="all"` emails; no standalone SMTP mailer exists inside AURA.

---

## 4. Test Exclusions, Headless Browser Availability & Coverage Notes

1. **Tests Ignored or Deselected in `requirements-lite.txt` Verification Runs**:
   - Verified `server/rag/pipeline/tests` pass counts (`1591 passed, 78 skipped, 3 deselected`) exclude heavy ML/chunker modules outside the lightweight runtime venv (`test_chunker_boundaries.py`, `test_dls_pipeline.py`, `test_ingestion_metadata.py`), `-m "not integration"` live API suites, and `-k "not test_transcribe_audio_synthetic_wav"`.
   - Verified `server/tests` pass counts (`334 passed, 20 skipped, 9 deselected`) exclude corpus/ML suites (`test_chunk_text_preservation.py`, `test_ingested_corpus.py`, `test_retrieval_corpus_coverage.py`) and live `@pytest.mark.integration` tests in unit-only runs (the post-`#95` live batch passed `9/9` across all 4 Google Calendar API v3 roundtrips and 5 Groq+PG18 suites; subsequent post-`#98` live Groq batch ran `4/5` under single-key HTTP `429` burst and `1/1` on isolated re-run of `test_live_groq_phase4_multiuser_booking_e2e`).
2. **Playwright E2E Specs Listed Locally Without Chromium Binary**:
   - `npx playwright test --list` verifies 13 specs across 5 files (including `aura/tests/e2e/calendar-phase4-coordination.spec.ts`), while the local Chromium browser binary was absent during headless verification (`NO_CHROMIUM_BINARY_FOUND`), so browser-rendered E2E execution was deferred until CI/Playwright browser installation runs (`npx playwright install chromium`).
3. **Sub-90% Branch Coverage on Large Legacy/Orchestrator/Router Files**:
   - While all 7 core Phase 4 domain modules exceed 90% branch coverage (`availability_service.py` 92%, `booking_schemas.py` 91%, `booking_service.py` 94%, `booking_store.py` 91%, `directory_service.py` 91%, `notification_coordinator.py` 93%, `shared_events_service.py` 96%), larger multi-phase orchestration and FastAPI transport files carry residual uncovered legacy/error branches:
     - `planner_orchestrator.py`: `86%` (`1523 stmts / 722 branches`)
     - `intent_extractor.py`: `87%` (`542 stmts / 352 branches`)
     - `gcal_server.py`: `83%` (`267 stmts / 96 branches`)
     - `aura_chat_graph.py`: `78%` (`963 stmts / 346 branches`)
     - `calendar_routes.py`: `77%` (`1124 stmts / 300 branches`)
     - `timetable_routes.py`: `34%` (`194 stmts / 56 branches`)

---

## 5. Planned Improvements Roadmap

1. **Redis Pub/Sub SSE Fan-Out**: Replace per-connection 2-second DB snapshots in `GET /calendar/events` with a Redis channel published by `notification_coordinator` and `booking_store` (retaining DB snapshot catch-up on reconnect via `Last-Event-ID`).
2. **Live Institutional ERP Connector Sync**: Periodically hydrate `user_identity_map` and student-advisor mappings when `ERP_DB_HOST` is deployed in staging/production, removing reliance on static fallback JSON catalogs for new cohorts.
3. **Production Google OAuth App Verification & Incremental Scope Upgrade UI**: Complete Google Workspace internal/verified app review to remove the 100 test-user cap and preserve smooth faculty upgrade from `calendar.readonly` to `calendar.events`.
4. **Full CI Playwright Chromium Run & Dedicated Notification Retry Worker**: Execute `calendar-phase4-coordination.spec.ts` in CI with Chromium installed and decouple Web Push retry ticks from the `goal_monitor` 300s interval onto a 30s lightweight worker loop.
