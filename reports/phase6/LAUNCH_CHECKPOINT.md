# AURA launch checkpoint · 18 November 2026

## Phase 5 verification

The Phase 5 implementation and its focused hosted retest are in main at `bafabfd` through PR #9. The attached plan asks for full repeat and correctness measurements at P5-9. The later schedule in the repository moves the 180-turn evaluation to P7-8, on the frozen release candidate. The single-question hosted retest passed after the answer stopped describing fetch years as publication years. It used two Groq calls and one Pinecone request each for embedding, retrieval and reranking. [Hosted retest](https://github.com/ParthAgrawal-07/AURA/actions/runs/43620403896) · [Saved evidence](../phase5/live-validation/RESULTS.md)

| Plan items | Verified status |
| --- | --- |
| P5-1 and P5-2 | Both retrieval paths have hosted reranking, conversion, cooldown and an unscored relevance floor behind the quality flag. The saved offline audit covers five abstention questions. Hosted reranking succeeded in the focused retest. |
| P5-3 and P5-4 | Eligible public first turns have a scope-aware cache. Bundle identity invalidates prior entries. Resolved follow-ups bypass the shared cache. |
| P5-5 through P5-8 | The merged code records provider and fallback diagnostics, uses IST in answer and recency context, reads citation lines from chunk metadata, and cautions about unsupported figures and dates. The saved Gemini fixed-excerpt run used explicit sampling. |
| P5-9 | Focused checks pass. Full release correctness and the 90% answer-repeat target remain unmeasured. Quality guards and the unified planner are still opt-in. |

At review time PRs #10 and #11 were open. The private-trace and cached key-warning fix in #10 matters before a student pilot. The bounded history snapshot in #11 matters when testing long-thread sync. Their changes are separate from this branch. [PR #10](https://github.com/ParthAgrawal-07/AURA/pull/10) · [PR #11](https://github.com/ParthAgrawal-07/AURA/pull/11)

## Phase 6 local implementation

| Plan items | Behavior and verification |
| --- | --- |
| P6-1 and P6-2 | Student IDs resolve against the current academic year in IST and the programme duration. The tests cover both regular semesters and the graduation boundary for all 12 recognized codes. New accounts recompute inferred year and semester at login. Stored cohort overrides retain precedence. A student without a section sees only common classes. Both Google login and backend resolution require `@dau.ac.in`. An unknown student programme gets an explanation and a guest option. |
| P6-3 and P6-5 | Both production ASGI entry points disable OpenAPI, Swagger and ReDoc. The Render entry point omits public metrics and starts the same background initializer used by chat. Tests check the four public 404s, health and warm-up registration. Hosted cold-start timing is still open. |
| P6-4 and P6-6 | Disconnects signal the shared request budget. Graph stages and provider attempts check it. The streaming test disconnects during a silent planner stage, verifies the quota refund and sees zero subsequent answer calls. An upstream request already sent can finish. SSE error events contain a public code, and the chat shows the retry control for retryable codes. |
| P6-7 | The single-worker backend defaults to 240 requests per minute per ASGI peer in production. Two peer addresses have independent buckets. A burst returns 429 with a retry time, and health remains available. The frontend treats this as a transient limit. Users sharing a proxy IP can share its bucket. |
| P6-8 | Launch reports are text-only. The frontend hides the screenshot input and the backend rejects attachments before writing a report image. Deployments using persistent screenshot storage can opt in on both sides. |
| P6-9 and P6-10 | The Render blueprint disables Google Calendar sync. Chat offers a timetable alternative, Settings reports unavailability, and the calendar tools and sync worker stay disabled. When ERP is unavailable, personal and mixed questions explain where to check grades and attendance. |
| Guest launch smoke | A fresh browser can choose Continue as Guest, see the three-message starting allowance, then return to university sign-in. The login page no longer promises unlimited access. |

**Academic-calendar assumption.** July and January are the configurable defaults for autumn and winter. The B.Tech policy supports those months. Other policies allow a December winter start. Confirm the launch calendar and a representative student-ID format before enabling automatic cohort inference for real accounts. The six-year doctoral inference uses the full-time maximum. An administrator can record an extended cohort when appropriate. [B.Tech policy](../../data/academics/academic_requirements/academic_requirements_for_btech_ict_program_2021_22.md) · [Doctoral policy](../../data/academics/academic_requirements/academic_requirements_for_phd_hss_and_design_2024_25.md)

## Phase 7 deployment preparation

The CSV importer now stamps the active semester, validates a whole file before replacing a cohort, and commits the import atomically. Re-importing identical rows in merge mode preserves their identifiers. Replacement is limited to the chosen semester. A disposable PostgreSQL 16 test read the imported class through the student's timetable, rejected an invalid replacement, and preserved the other semester. The existing admin seed ran twice and produced two active seeded bindings. The legacy cluster CD workflow already requires manual dispatch, satisfying P7-6.

For the deployment, supply the official CSV and its matching `CURRENT_SEMESTER_LABEL`, confirm the admin list and configure the Render and Vercel services and origin. Verify the health ping, Google sign-in, own-key journey, proxy rate limits, first-chat latency and the live smoke checklist on those services. P7-8 requires the frozen candidate, its flag settings and a new provider-quota decision. Campus launch also requires project approval.

## Verification

| Check | Result |
| --- | --- |
| Pipeline regression suite | 1,240 passed. 64 opt-in or environment-dependent checks skipped. One synthetic audio test was deselected, and the three model-dependent or retired modules excluded by the launch plan were omitted. |
| Server and PostgreSQL | 359 passed, plus the fresh-database migration test, which ran migrations twice with both Data API roles. |
| Frontend | 196 Vitest checks and all 7 Chromium smoke checks passed. Production build and TypeScript passed. ESLint reported the two existing dashboard warnings. |

All new execution evidence here came from the local checkout and disposable services. The hosted Phase 5 evidence above predates this checkpoint. The live deployment smoke, release benchmark and student rollout remain open.
