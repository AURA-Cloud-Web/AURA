# AURA deep repository and privacy review — 21 December 2026

## Snapshot and scope

- Reviewed the current branch after fast-forwarding it from `f14d454` through `21c33f7` to `e7728c8` (`origin/main`). The many pre-existing untracked local reports, scripts, and generated files were left untouched.
- This is a broad review of the web app, API/auth boundaries, backend storage and access control, calendar paths, policy corpus, CI, deployment definitions, and dependency manifests. It is not a line-by-line audit of every file or a production deployment check.
- The current catalog reports 1,640 canonical source documents and 27,809 indexed passages. There are 69 tracked Markdown files under `data/policies/`.

## How the repository fits together

| Area | Main implementation | Privacy relevance |
| --- | --- | --- |
| Web app | `aura/app`, `aura/components`, `aura/hooks` | Next.js sign-in, assistant, settings, dashboards, public policy and terms pages |
| API boundary | `aura/app/api`, `aura/lib/auth` | NextAuth sessions and signed internal requests to FastAPI |
| Backend | `server/api`, `server/db` | Identity, calendar, history, memory, key storage, and migrations |
| Answer pipeline | `server/rag/pipeline`, `server/rag/access_control.py` | Retrieval scope, provider calls, memory, and answer generation |
| Knowledge corpus | `data/`, `scripts/` | Public and restricted source documents with per-file authorization metadata |
| Verification | `.github/workflows/ci.yml`, `aura/tests`, `server/tests`, `server/rag/pipeline/tests` | Frontend checks, backend tests, and fresh-database migration jobs |

The README describes AURA's hosted system and reports a remaining release gate in `reports/ace100/ACE100_VALIDATION_REPORT.md`. Its performance figures are historical report claims, not results rerun for this change.

## Findings

1. **Settings advertised privacy controls that do not exist.** `aura/app/settings/privacy/page.tsx` showed only a “Coming soon” notice, while `aura/app/privacy/page.tsx` already contained the AURA Privacy Policy. The Settings overview also marked the privacy card as a preview. The page now displays the same policy content as the public route, and the overview links to it as available. No faculty access control was added.
2. **The public policy had two inaccurate calendar statements.** `server/api/routes/calendar_routes.py` requests `calendar.readonly` or `calendar.events`, not `calendar.freebusy`. `aura/hooks/use-google-calendar-sync.ts` automatically starts a student's first timetable sync after connection, so an unconditional confirm-before-every-write claim was inaccurate. The shared policy text now describes those behaviors.
3. **Token revocation is best effort.** The calendar disconnect route calls Google's revoke endpoint but proceeds with local token deletion if revocation fails. The prior policy promised revocation as an unconditional outcome. The text now distinguishes local deletion from the revocation attempt. See `server/api/routes/calendar_routes.py` and `server/rag/pipeline/google_calendar/revoke.py`.
4. **High: two synthetic university policies are publicly retrievable.** `data/policies/it_cybersecurity_policy.md` and `data/policies/lecture_recording_policy.md` both explicitly say their text is synthetic and unverified, yet each has `authorization: ["public"]` and nine public chunks in the retrieval bundle. The university's [published policies list](https://www.daiict.ac.in/policies) does not list either policy in the page version inspected. Remove them from the official-answer corpus or add a reliable exclusion rule before further indexing.
5. **High: student-record retention claims have the wrong source.** `data/policies/data_retention_policy.md` has seven public indexed chunks and lists exact retention periods for several student-record categories. Its front matter cites the university's [alumni data privacy page](https://www.daiict.ac.in/alumni/data-privacy-policy), which discusses alumni data and does not include that fixed period table. The periods need a matching official source or removal from the answer corpus. The Settings page uses AURA's separate application policy instead.
6. **Medium: query diagnostics and bug reports need a defined lifecycle.** `server/db/migrations/013_query_trace_logs.sql` stores query text, answer previews, user identity, sources, and timings. `server/rag/pipeline/query_logger.py` redacts text for queries classified as personal, and `server/api/routes/admin_routes.py` exposes traces to admins. Bug reports can hold user text and an uploaded screenshot (`server/api/routes/bug_report_routes.py`). No deletion or expiry path for these records was found in the reviewed backend routes and migrations. Deleting a chat does not clear them. The AURA policy now discloses these records and this separation; product owners still need an explicit retention and deletion decision.
7. **Medium: frontend dependency advisories remain.** `npm audit --omit=dev` reported four affected dependency entries: one critical (`cross-spawn`), one high (`minimatch`), and two moderate (`semver`, `@serwist/next`). These are audit severities, not proof of an exploitable production path. The `cross-spawn` advisories concern Windows command execution, while the hosted containers here are Linux. Review dependency paths and compatible patched versions. Advisory details: [cross-spawn](https://github.com/advisories/GHSA-w3gc-668g-rf8f), [minimatch](https://github.com/advisories/GHSA-3924-r96c-gp9w), [semver](https://github.com/advisories/GHSA-rfgr-cjwv-66j6).
8. **Medium: backend builds are not locked to exact dependency versions.** `server/requirements.txt` has 26 unconstrained entries out of 38; `server/requirements-lite.txt` has 20 out of 32. `server/Dockerfile.render` installs them directly. A future rebuild can resolve different dependency versions for the same repository commit. Pin a tested set or generate a lockfile for the deployment image.
9. **Retention needs continued product ownership.** Chat history is stored in `server/db/chat_history.py`; separate conversational memory has a configurable expiry, defaulting to 90 days in `server/rag/pipeline/memory/user_memory.py`. The policy now distinguishes these. There is no single repository-wide retention period for all account, booking, and diagnostic data, so the page does not claim one.

## Verification performed

| Check | Result |
| --- | --- |
| Frontend Vitest | 334 passed across 21 files |
| Frontend lint | Passed with 12 existing warnings, no errors |
| Frontend TypeScript | Passed |
| Next.js production build | Passed outside the macOS sandbox; the sandboxed attempt crashed during keychain access before compilation |
| Playwright smoke and theme tests | 10 passed, including public `/privacy`, auth redirects, protected API, and PWA routes |
| CI-style backend pytest suite | 4,657 passed, 89 skipped, 4 expected failures |
| Corpus source catalog after latest `main` refresh | 1,640 sources, 27,809 chunks, zero issues |
| Corpus metadata audit | Zero YAML/authorization issues and zero duplicate chunk IDs; 40 repeated-passage groups and 26 shared-source groups reported for review |
| Ingested-corpus test | 4 passed after latest `main` refresh |
| Planned-folder retrieval | 54/54 source and passage checks passed |
| Situation retrieval | 20/20 covered |
| `git diff --check` | Passed |

The previous `21c33f7` snapshot had 33 stale source hashes and failed the ingested-corpus test. Main's automated bundle refresh (`e7728c8`) resolved that mismatch; both checks pass on this reviewed snapshot. One extra auth test initially failed when local `.env` enabled injected memory, then passed with the CI-style isolated environment. The browser run passed but warned that `next start` is not the preferred launcher for the configured standalone output; the Docker image already launches the standalone server directly. No live OAuth round trip, hosted answer run, disposable Postgres migration run, or calendar end-to-end suite was performed here.
