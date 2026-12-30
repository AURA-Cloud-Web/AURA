# AURA operational review

Baseline was main at `ab83b70`. This review covers repository code and local tests. Provider settings, production traffic, billing and live backups were outside the review. Changes use existing services, queries and test jobs. There is no new subscription, scheduled job or external data transfer. Ordinary build and hosting quotas still apply.

## Security

| # | Capability | Evidence and decision |
|---|---|---|
| 1 | Passkeys | No app WebAuthn enrollment found. Keep Google sign-in and existing second-factor checks in `aura/lib/auth`. A separate credential store would need secure enrollment and recovery. |
| 2 | Secret scanning | Added a local staged check. The existing dependency audit checks package vulnerabilities. See scan procedure below. |
| 3 | Malware scanning | Partial protection. `server/api/upload_checks.py` and the speech and bug report routes check signatures and sizes. There is no antivirus verdict. Avoid external student-file scanning and budget memory before adding a local scanner. |
| 4 | Container signing | No image-signing or admission verification found. Add signing together with verification when deploying immutable registry images. |
| 5 | Encryption key rotation | Supported in `user_llm_keys.py` and `google_calendar/token_vault.py` via MultiFernet. No live keys changed. Keep old keys until stored values and backups can be decrypted after migration. |
| 6 | Least privilege | Existing RLS migrations and scoped workflow permissions. This change disables saved checkout credentials for CI, backup and dependency audits. Production grants still need independent verification. |
| 7 | Bot detection | Rate limits and admission controls exist in `pipeline/rate_limiter.py` and `api/deps.py`. No distinct bot classifier found. Track abuse before imposing challenges on campus users sharing an IP. |

## Scaling

| # | Capability | Evidence and decision |
|---|---|---|
| 8 | CQRS | No independent read store. Keep transactional reads while consistency matters for schedules and bookings. |
| 9 | Distributed locks | Existing PostgreSQL advisory locks for bookings and Redis locks for Pulse. Extended transaction locks to serialize elective replacements and resets per student. |
| 10 | Database sharding | No application sharding found. Measure contention and query plans before partitioning. |
| 11 | Job concurrency | Chat and speech semaphores in `api/deps.py` are per process. The calendar scheduler uses a database lock. No fleet-wide chat limit assumed. |
| 12 | WebSocket broadcast | Chat uses server-sent events in `chat_routes.py`. No shared socket fan-out found. There is no current requirement for a persistent broadcast service. |
| 13 | API gateway | Next.js API proxies, FastAPI middleware and an optional Nginx scale configuration exist. Keep these instead of adding a paid gateway. |

## Reliability

| # | Capability | Evidence and decision |
|---|---|---|
| 14 | SLO and error budget | Added a budget to the existing admin query statistics and UI. Definition below. |
| 15 | Chaos tests | Targeted failure injection only. The PostgreSQL test in `server/tests/test_launch_timetable_import.py` rejects an insert after deletion and verifies recovery. The UI test simulates out-of-order network responses. No production disruption. |
| 16 | API contracts | Extended `server/tests/test_query_trace_routes.py` to assert the new JSON fields. Existing role and response tests remain in place. |
| 17 | Blue-green deployment | Render readiness checks and CI-gated Vercel releases exist. No dedicated second production environment or traffic switch was added. |
| 18 | Recovery objectives | Adopt the initial targets below. Nightly encrypted restore-tested backups in `.github/workflows/backup.yml` require setup. |

## Performance and interface

| # | Capability | Evidence and decision |
|---|---|---|
| 19 | API ETags | Calendar conflict detection uses ETags. No general conditional GET layer found. Keep personal API responses out of shared caches. Evaluate validators on public, stable resources first. |
| 20 | Request cancellation | Extended cancellation to elective refreshes and admin query statistics and lists. Discard late responses even when the transport ignores cancellation. |
| 21 | Batch writes | Winter seeding already uses execute_values. Saving electives now sends one parameterized array insert after deleting the prior set, all within one transaction. |
| 22 | EXPLAIN ANALYZE | Tested a disposable database with 43,200 synthetic minute-spaced trace rows. The daily status aggregate used the created_at index. The 30-day aggregate scanned the whole table as expected. A synthetic 24-slot insert used one unnest scan. Production latency remains unmeasured. |
| 23 | Offline mode | `aura/app/sw.ts` and `app/offline` provide an offline shell. Authenticated API requests remain network-only on shared devices. |
| 24 | Unsaved changes | Added warnings for class editor dismissal and browser unload. Browser unload prompts are best-effort. Other forms and internal navigation are outside this change. |
| 25 | Disabled controls | Added a visible and accessible explanation for the fixed class start time. Other controls still need individual review. |
| 26 | Version history | Admin change log, chat history and undo exist. No universal revision store. Avoid duplicating private data without a retention policy. |
| 27 | Notifications | The goals panel shows unread notifications and supports dismissal. Calendar notifications have read endpoints. A single cross-feature inbox is deferred. |
| 28 | Dashboard arrangement | Tabs and visibility controls exist. No persistent drag-and-drop layout found. Defer until user demand is clear. |

## Measuring the answer objective

Use **Last 30 days** in admin query traces. The initial objective is at least **95% passed** among traces marked passed, failed or fallback. The budget is floor(eligible × 0.05) minus failed and fallback counts. A negative result is the number over budget for the selected sample. Zero eligible queries has no verdict. Other time ranges are diagnostic. The broader Answered card still uses all traces.

This measures recorded outcomes, not factual accuracy or uptime. Flagged and clarification statuses are excluded. A trace classified as failed still counts even if the cause was an access denial. Inspect failure stages before taking action. Never relax privacy gates to improve the score. If over budget, investigate leading stages and recent releases, reproduce with redacted examples and prioritize recovery before further rollout.

## Recovery objectives

Initial **RPO is 24 hours** of database changes and **RTO is 4 hours** from incident declaration to verified service restoration. These are planning targets. Confirm a successful backup less than 24 hours old and time a full restore drill before relying on them. A skipped backup workflow is insufficient evidence. Keep decryption keys and deployment configuration recoverable separately.

Follow [the backup runbook](backups.md). Pause writes, verify the latest usable backup, restore to an isolated database, check row counts and access controls, then verify readiness, login, a timetable read and a chat response before switching traffic. Record elapsed time and the timestamp of the restored data. Preserve the previous database for rollback. Escalate any missed target.

## Local secret check

Install the official Gitleaks CLI (tested with 8.30.1). Run `scripts/check_staged_secrets.sh` after staging and before committing. It checks staged additions locally and redacts values. It does not install hooks or automatically block remote pushes. For history, run `gitleaks git --redact --log-opts=HEAD .` from the repository root.

The baseline snapshot scan found 37 generic-key matches. The history scan reported 69 matches across 454 scanned commits. These counts overlap. All matches were in test code or one QA document. No live credential was confirmed. Scanners can miss secrets, especially in binaries or untracked files. If a real credential is found, revoke it immediately, replace dependent configuration and check access logs. Keep raw findings out of tickets and chat.
