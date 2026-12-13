# Uploaded fixes integration

The additional fixes are applied on top of `18b4596` (merged PR #1), preserving the existing LangChain, Pinecone, provider failover, user-owned API keys, LangGraph memory, LangSmith and Ragas work.

## Source reconciliation

`aura-rag-fixes (3).zip` and `(4).zip` are identical. `(5).zip` includes their source changes plus additional frontend, identity and authorization fixes. The patches were reconciled against the current code rather than copied wholesale from their older base.

Existing multi-question handling, retrieval/context improvements, chunking fixes and pool reuse were retained. The uploaded older pool implementation and obsolete authorization assumptions were not substituted for the current implementations. Document access still fails closed for absent/malformed labels, enforces academic scope for restricted student documents, requires live admin bindings and returns 403 for denied access. Inactive login still returns 403; read-only session refresh uses 404 to signal revocation.

## Behavior changes

- Refresh authenticated identity claims on session reads, cached for 60 seconds with concurrent lookup deduplication. A missing/inactive account ends the session; timeout, malformed response and backend failures preserve claims and retry shortly. Refresh updates faculty initials as well as role and cohort.
- Add backend `refresh=true` identity lookups without provisioning, scope writes, version increments or faculty-initials backfill.
- Require expiry on internal JWTs and Calendar OAuth state tokens.
- Make every same-origin API path network-only in the service worker, tighten proxy path matching, and remove model-generated images from sanitized chat markdown.
- Route personal timetable questions more reliably, inject current IST date/time, and compute single-day/free-busy answers using deterministic interval overlap for students and faculty.
- Resolve Calendar scopes in the user's configured timezone, retain each event's target calendar on recreation, and retry the exact failed slot instead of guessing from a course-code string.
- Run reminders against IST, consult the durable notification log when Redis is unavailable, retry failed connections, and invalidate connections that fail during SETNX. Purge expired in-process dedup entries.
- Serialize tracking-flag updates across threads and POSIX processes; preserve unreadable stores instead of overwriting other users' flags.
- Narrow phone-number exemptions to the individual helpline line and remove fabricated ERP programme/year/semester defaults.
- Create audit archives exclusively so repeated runs cannot overwrite previously archived history; preserve archives when database commit outcome is uncertain.

## Validation

- Pipeline regression suite: **1,023 passed, 64 skipped, 1 deselected**.
- Server tests, including actual cached tokenizer/text-preservation tests: **106 passed, 30 subtests passed**.
- Frontend: **175 passed**; TypeScript and lint passed with two existing dashboard warnings and zero errors.
- Production webpack/Serwist build passed.
- Chromium browser smoke checks: **6 passed, 1 failed**. The existing guest
  smoke case assumes `/` immediately opens anonymous chat, but the current
  proxy redirects new visitors to login and requires "Continue as Guest".
  The same root-page gate exists in base `18b4596`; this follow-up does not
  change it. Protected-page/API checks, login, manifest/icons, service-worker
  serving and the offline page passed. The stale guest smoke case remains
  unresolved; live authenticated/guest conversation flows are not verified.
- `git diff --check` passed.

The pipeline command retains the repository CI exclusions for `test_dls_pipeline.py`, `test_ingestion_metadata.py` and `test_write_tool_removal.py`, and deselects synthetic Whisper inference. Legacy retrieval tests run with multi-query, MMR and compression disabled; dedicated feature tests enable them explicitly with mocked providers. Server tests run separately to avoid the pipeline suite's tokenizer stubs. No live LLM, Pinecone, OAuth, notification delivery or production database integration was exercised.

Reproduce the main suites with an installed backend environment and frontend dependencies:

```bash
AURA_MULTI_QUERY_ENABLED=false AURA_MMR_ENABLED=false AURA_COMPRESSION_ENABLED=false \
PYTHONPATH=server:server/rag python -m pytest server/rag/pipeline/tests -q \
  --ignore=server/rag/pipeline/tests/test_dls_pipeline.py \
  --ignore=server/rag/pipeline/tests/test_ingestion_metadata.py \
  --ignore=server/rag/pipeline/tests/test_write_tool_removal.py \
  -k 'not transcribe_audio_synthetic_wav'
PYTHONPATH=server:server/rag python -m pytest server/tests -q
cd aura
npm run type-check
npm run lint
npm test
npm run build
npm run test:e2e -- tests/e2e/smoke.spec.ts --workers=2
```

## Rollout and limitations

Deploy the backend identity endpoint before enabling frontend refresh. If the frontend must be deployed first, set `IDENTITY_REFRESH_SECONDS=0` until the backend supports read-only refresh. `REDIS_RETRY_INTERVAL_S` defaults to 15 seconds; both settings are documented in the environment examples.

The database notification-log fallback prevents replay of already recorded sends but does not atomically coordinate concurrent workers when Redis is unavailable. Calendar `this_week` selects the remaining weekdays; selected events retain the existing recurring-event semantics. Phone redaction remains a heuristic, including the uploaded per-line helpline exemptions. These changes do not establish exactly-once delivery, one-off Calendar events, or exhaustive PII detection.

No schema migration or npm dependency change is required by this follow-up. Prior PR #1 rollout requirements remain in `AURA_AI_IMPLEMENTATION.md`. Frontend, backend and AI owners should review the affected domains before merge.

## Changed and new files

### Modified files

- `aura/.env.example`
- `aura/app/sw.ts`
- `aura/components/ui/markdown-content.tsx`
- `aura/lib/auth/options.ts`
- `aura/proxy.ts`
- `server/api/auth.py`
- `server/api/routes/calendar_routes.py`
- `server/api/routes/identity_routes.py`
- `server/rag/.env.example`
- `server/rag/audit_log_archiver.py`
- `server/rag/erp_context_builder.py`
- `server/rag/pipeline/google_calendar/retry_queue.py`
- `server/rag/pipeline/google_calendar/sync_job.py`
- `server/rag/pipeline/google_calendar/writer.py`
- `server/rag/pipeline/personal_data/tracking_store.py`
- `server/rag/pipeline/redis_client.py`
- `server/rag/pipeline/tests/test_auth_middleware.py`
- `server/rag/pipeline/tests/test_calendar_csrf.py`
- `server/rag/pipeline/tests/test_identity_routes.py`
- `server/rag/pipeline/tests/test_timetable_read_routing.py`
- `server/rag/pipeline/timetable/agent.py`
- `server/rag/pipeline/timetable/notifier.py`
- `server/rag/pipeline/timetable/service.py`
- `server/rag/pipeline/timetable/tool_registry.py`
- `server/rag/privacy_filter.py`
- `server/tests/test_bug_report_admin_routes.py`

### New files

- `UPLOADED_FIXES.md`
- `aura/tests/auth-identity-refresh.test.ts`
- `aura/tests/markdown-content-sanitize.test.tsx`
- `aura/tests/proxy.test.ts`
- `aura/tests/service-worker-caching.test.ts`
- `server/rag/pipeline/tests/test_audit_log_archiver.py`
- `server/rag/pipeline/tests/test_check_my_schedule.py`
- `server/rag/pipeline/tests/test_documents_authorization.py`
- `server/rag/pipeline/tests/test_erp_context_builder.py`
- `server/rag/pipeline/tests/test_gcal_writer_bugs.py`
- `server/rag/pipeline/tests/test_notifier_and_redis_audit.py`
- `server/rag/pipeline/tests/test_privacy_filter.py`
- `server/rag/pipeline/tests/test_timetable_date_context.py`
