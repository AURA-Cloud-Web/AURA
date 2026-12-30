# AURA security and reliability review

Reviewed against `0a27ced`. This is a code and test review. Hosting configuration, real-user performance and production backups require separate evidence. No new hosted service, polling interval, database or scheduled workflow was introduced. Static analysis and small, one-day artifacts consume existing GitHub Actions minutes and storage. Check the project's included quotas before enabling overage billing.

## Release notes

* Set `PROD_FRONTEND_ORIGIN` to the canonical HTTPS site, for example `https://aura-dau-web.vercel.app`. Keep it singular because Google Calendar redirects use this value. Existing valid settings work unchanged. Use `AURA_EXTRA_CORS_ORIGINS` only for additional trusted, exact HTTPS origins separated by commas. Paths, credentials, wildcards, localhost and HTTP origins are rejected in production. Check both settings before deploying. CORS governs browser access. Authentication and authorization still govern each request.
* The admin latency view reports the worker that answered the request. The oldest wait is a snapshot. The 95th percentile covers up to 200 waits ending within an hour, including cancelled and timed-out waits. Immediate refusals before admission are excluded. A restart clears the sample. If wait times rise, check downstream provider latency and load shedding before increasing concurrency.
* The existing dependency audit produces CycloneDX JSON files under GitHub Actions → Dependency audit → Artifacts. Download `web-sbom` and `backend-sbom` within one day. The web inventory covers production dependencies from the npm lockfile. Vercel uses the separately audited pnpm lockfile. The backend inventory reflects the Python packages resolved for requirements-lite during the audit. Neither inventory certifies the exact deployed image or OS packages.
* The static check covers application Python under server/api, server/db and server/rag/pipeline. From server/rag, with Bandit 1.9.4 installed, run `python -m bandit -q -r ../api ../db pipeline -x /tests/ -lll -ii`. Findings must be high severity and at least medium confidence to block. The legacy anonymous memory ID stays byte-compatible. Its digest is for deduplication only.

## Assessment of all 28 items

| # | Security | Finding and decision |
|---|---|---|
| 1 | Static analysis | Added Bandit to existing backend CI. Frontend lint remains separate. |
| 2 | Staging DAST | No active staging scan was run. Production-mode test clients exercise both ASGI entry points locally. Existing deployment smoke checks have a narrower scope than DAST. |
| 3 | CORS | Both entry points now share the explicit allowlist in `api/middleware/public_api.py`. Previously the local development sites were always allowed. |
| 4 | Webhook replay | No inbound provider event webhook was identified. OAuth redirects are a separate protocol. Require signed timestamps and durable unique event IDs when adding a receiver. |
| 5 | Log privacy | Added masking to the backend JSON formatter and error tracker, including nested credential fields, bearer values, cookies, message arguments and exceptions. Avoid logging raw bodies. Arbitrary unlabeled text, external logs, historical entries and plain console output are outside this protection. |
| 6 | SBOM and audits | Added inventories to existing package audits. Existing orjson exceptions in the workflow remain and should be revisited when fixes are available. |

| # | Scaling | Finding and decision |
|---|---|---|
| 7 | Transactional outbox | Calendar sync has persistent jobs and retries. No general outbox found. Revisit if a database commit and event publication must succeed together. |
| 8 | Sagas | Booking rescheduling already has compensating rollback in `timetable/booking_service.py`. A new orchestration service is unnecessary. |
| 9 | API versioning | No broad versioned namespace. Keep changes additive for the coordinated web client. Introduce a new contract version before incompatible changes or independent mobile releases. |
| 10 | Merge identical requests | `caching/engine.py` uses bounded single-flight coordination for eligible requests. Preserve authorization boundaries and keep side effects separate. |
| 11 | Change data capture | No database CDC pipeline identified. Avoid an extra replication consumer without a downstream need. |
| 12 | Backend for frontend | Next.js routes in `aura/app/api` already translate web sessions into backend requests for the web app and PWA. No independent native client identified. |

| # | Reliability | Finding and decision |
|---|---|---|
| 13 | Graceful degradation | Provider fallback, cache safeguards and bounded chat admission already exist. Retained these paths. |
| 14 | Expand-contract migrations | Existing additive migrations include calendar job heartbeats. Use the rollout checklist below for future changes. This release needs no schema change. |
| 15 | Synthetic checks | `scripts/deploy_site.sh` checks staged and promoted sites. Render probes readiness. Continuous end-to-end chat probes would spend provider quota. |
| 16 | Recovery drills | `.github/workflows/backup.yml` includes a drill and restore verification. Confirm a recent real backup separately using the backup runbook. |
| 17 | Queue age and lag | Added chat wait depth, oldest age and recent p95 to the authenticated latency endpoint and dashboard. No extra API requests. These numbers do not measure other job queues. |
| 18 | Nightly reconciliation | `google_calendar/scheduler.py` already claims nightly full sync work for eligible users. No additional general data rewrite is scheduled. |

| # | Performance | Finding and decision |
|---|---|---|
| 19 | Core Web Vitals | Adopt the field targets below. No new tracking script or third-party telemetry was installed. |
| 20 | Main image priority | No common photo hero identified in the main chat workflow. Reserve high priority for a measured LCP image. |
| 21 | Unused assets | Existing production builds and lint checks remain. Avoid removing conditional assets from admin, offline or lazy routes without coverage or bundle evidence. |
| 22 | HTTP/3 | Edge negotiation is controlled by the host. Live protocol support remains unverified. |

| # | User experience | Finding and decision |
|---|---|---|
| 23 | Breadcrumbs | Settings subpages now include a desktop breadcrumb. The existing compact back link remains on phones. |
| 24 | Focus restoration | Shared native dialogs already close during layout cleanup to restore the opener in supported browsers. |
| 25 | Saved views | One query-trace preset per browser tab stores only status, stage and time range. Restore clears free-text search. No query text, student ID, results or credentials are saved in the preset. |
| 26 | Languages | No complete translated interface identified. Choose locales and reviewers before translating academic and consent wording. |
| 27 | Notification preferences | Existing class reminder toggle and calendar controls cover specific notifications. No universal preferences center was added. |
| 28 | Live editor presence | No collaborative document editor identified. Avoid exposing activity or adding persistent connections without a shared editing workflow. |

## Operational checks

**Database compatibility.** Add optional columns or tables first. Deploy readers that handle both versions, then update writers. Backfill in bounded, restartable batches. Verify row counts, access rules and rollback with the previous application. Stop using the old fields only after old workers are gone. Drop them in a separate reviewed migration after the rollback window and a successful restore drill.

**Core Web Vitals.** Use the 75th percentile over 28 days, separately for mobile and desktop, for chat, dashboard and settings. Target LCP at or below 2.5 seconds, INP at or below 200 milliseconds and CLS at or below 0.1. Treat missing data as unknown. Use available field data and local browser traces with test accounts to investigate regressions. Do not send private page content or URLs to external testing services.
