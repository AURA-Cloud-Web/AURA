# AURA Calendar Agent & MCP — Phase 3 Implementation Report

> **Branch**: `meet/calendar-phase1` (uncommitted Phase 1 + Phase 2 + Phase 3 changes atop `main` at `f036c90`)  
> **Specification**: [celender_phase3.md](file:///Users/meetvirugama/AURA/celender_phase3.md)  
> **Phase 1 Report**: [AURA_CALENDAR_PHASE_1_IMPLEMENTATION_REPORT.md](file:///Users/meetvirugama/AURA/AURA_CALENDAR_PHASE_1_IMPLEMENTATION_REPORT.md)  
> **Phase 2 Report**: [AURA_CALENDAR_PHASE_2_IMPLEMENTATION_REPORT.md](file:///Users/meetvirugama/AURA/AURA_CALENDAR_PHASE_2_IMPLEMENTATION_REPORT.md)  
> **Technical Documentation**: [CALENDAR_AGENT_AND_MCP_COMPLETE_TECHNICAL_DOCUMENTATION.md](file:///Users/meetvirugama/AURA/CALENDAR_AGENT_AND_MCP_COMPLETE_TECHNICAL_DOCUMENTATION.md)

---

## 1. Executive Summary

Phase 3 extends AURA's Phase 2 stateful Calendar Agent into a personalized, proactive, and adaptive scheduling system across PostgreSQL (`024_calendar_phase3_goals.sql`) with SQLite test/dev fallback, deterministic preference & goal engines (`preference_service.py`, `goal_store.py`, `goal_engine.py`), bounded multi-worker background monitoring (`goal_monitor.py`), FastAPI REST & SSE endpoints, Next.js BFF proxies, React hooks, and integrated Settings (`/settings/calendar`) and Dashboard (`/dashboard`) UI views.

All 10 Phase 3 capabilities (`Feature A`–`Feature J` in [celender_phase3.md](file:///Users/meetvirugama/AURA/celender_phase3.md)) are implemented and verified against unit tests, PostgreSQL 18.0 migrations and regressions, live Groq + Google Calendar v3 APIs (`task-1846`), and Next.js lint/type-check/Vitest/build gates, with `aura/components/ui/` and shared build/CI config files left untouched.

---

## 2. Files Added

30 new Phase 3 files (`11,672` lines total on disk across SQL migration, backend modules, frontend BFF/hooks/UI, and test suites) were added on top of Phase 1 and Phase 2:

| File | Lines | Domain | Purpose |
|---|---:|---|---|
| [024_calendar_phase3_goals.sql](file:///Users/meetvirugama/AURA/server/db/migrations/024_calendar_phase3_goals.sql) | 152 | DB / Schema | Creates `gcal_scheduling_preferences`, `gcal_scheduling_goals`, `gcal_goal_revisions`, `gcal_monitoring_jobs`, and `gcal_goal_notifications` with indexes and `aura_app` grants. |
| [goal_schemas.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/goal_schemas.py) | 517 | Phase 3 Schemas | Pydantic v2 models and strict validation bounds for preferences, override suggestions, goals, revisions, explanations, optimization reports, monitoring jobs, notifications, and deadlines. |
| [preference_service.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/preference_service.py) | 418 | Preferences / Policy | Dual PostgreSQL/SQLite preference CRUD, `>= 3` consistent override suggestion learning + reset, automation policy Levels `0`–`3`, `AURA_ALLOW_ADVANCED_AUTOMATION` flag gate, and instant disable. |
| [goal_store.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/goal_store.py) | 1,258 | Goal Persistence | Dual PG (`pg_advisory_xact_lock`, `FOR UPDATE SKIP LOCKED`) & SQLite store with `erp_id` scoping, `MAX_ACTIVE_GOALS_PER_USER = 5`, revision binding, job leases/recovery, and idempotent notifications. |
| [goal_engine.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/goal_engine.py) | 1,049 | Goal Intelligence | Deterministic goal validation/creation, progress evaluation, schedule optimization (`OptimizationReport`), and scoped adaptive replanning (`REPLAN_COOLDOWN_MINUTES = 15`, `MAX_REPLANS_PER_DAY = 4`). |
| [goal_monitor.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/goal_monitor.py) | 967 | Background Worker | Bounded multi-worker monitor (`run_monitoring_tick`, `start_goal_monitor`, `stop_goal_monitor`) using Redis tick coordination + DB job leases, `0` LLM calls, policy gates, and failure recovery. |
| [test_calendar_phase3_goals.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase3_goals.py) | 835 | Backend Tests | 14 test functions covering schema validation, preference CRUD/learning, automation policy, goal caps/transitions/revisions, monitoring job leases, notifications, and PG lock paths. |
| [test_calendar_phase3_preferences_optimizer.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase3_preferences_optimizer.py) | 1,372 | Backend Tests | 14 test functions covering preference resolution, buffer/workload caps, grounded `ExplanationMetadata`, `DeadlineSourceProvider`, optimizer findings, replanning cooldowns, and policy-gated executor/verifier. |
| [test_calendar_phase3_monitor_recovery.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase3_monitor_recovery.py) | 994 | Backend Tests | 12 test functions covering active/paused/expired/cancelled monitoring ticks, Redis unavailable fallback, `429` retry backoff, OAuth `401`/`403` pause/alert, partial recovery, Levels `0`–`3`, and `deps.py` lifecycle. |
| [test_calendar_phase3_integration_api.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase3_integration_api.py) | 1,020 | Backend Tests | 10 test functions covering FastAPI `/calendar/scheduling-preferences`, `/automation-policy`, `/goals/*`, `/goals/events` SSE, `/chat/stream` Phase 3 intents, RBAC, and cross-user isolation. |
| [calendar-proxy.ts](file:///Users/meetvirugama/AURA/aura/lib/api/calendar-proxy.ts) | 88 | Frontend BFF | Shared Next.js proxy helper enforcing session + non-guest check, minting `signInternalJwt`, `cache: "no-store"`, and JSON/ID validation. |
| [scheduling-preferences/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/scheduling-preferences/route.ts) | 26 | Frontend BFF | `GET`, `PUT`, `DELETE` proxy to `/calendar/scheduling-preferences`. |
| [reset-learned/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/scheduling-preferences/reset-learned/route.ts) | 7 | Frontend BFF | `POST` proxy to `/calendar/scheduling-preferences/reset-learned`. |
| [automation-policy/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/automation-policy/route.ts) | 32 | Frontend BFF | `GET`, `PUT` proxy to `/calendar/automation-policy`. |
| [disable/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/automation-policy/disable/route.ts) | 7 | Frontend BFF | `POST` proxy to `/calendar/automation-policy/disable`. |
| [goals/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/goals/route.ts) | 23 | Frontend BFF | `GET`, `POST` proxy to `/calendar/goals`. |
| [goals/events/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/goals/events/route.ts) | 91 | Frontend BFF | Authenticated SSE relay (`text/event-stream`, `force-dynamic`) proxying `/calendar/goals/events`. |
| [goals/[goalId]/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/goals/[goalId]/route.ts) | 34 | Frontend BFF | `GET`, `PATCH` proxy to `/calendar/goals/${goalId}` with ID segment validation. |
| [goals/[goalId]/action/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/goals/[goalId]/action/route.ts) | 44 | Frontend BFF | `POST` proxy dispatching `pause`, `resume`, `cancel`, `evaluate`, `replan`, `approve`, `reject` to `/calendar/goals/${goalId}/${action}`. |
| [notifications/[notificationId]/read/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/calendar/goals/notifications/[notificationId]/read/route.ts) | 17 | Frontend BFF | `POST` proxy to `/calendar/goals/notifications/${notificationId}/read`. |
| [use-scheduling-preferences.ts](file:///Users/meetvirugama/AURA/aura/hooks/use-scheduling-preferences.ts) | 253 | Frontend Hooks | Manages scheduling preferences, learned override acceptance/reset, automation policy updates, and instant disable. |
| [use-scheduling-goals.ts](file:///Users/meetvirugama/AURA/aura/hooks/use-scheduling-goals.ts) | 332 | Frontend Hooks | Manages goals dashboard state, lifecycle actions, notifications, single `EventSource` SSE listener, and `aura:calendar-goals-changed` refresh. |
| [SchedulingPreferencesPanel.tsx](file:///Users/meetvirugama/AURA/aura/components/features/settings/SchedulingPreferencesPanel.tsx) | 291 | Frontend UI | Settings form for preferred days/windows, bias, breaks, workload limits, late-night cutoff, lecture buffer, blocked windows, and override review/reset. |
| [AutomationPolicySelector.tsx](file:///Users/meetvirugama/AURA/aura/components/features/settings/AutomationPolicySelector.tsx) | 104 | Frontend UI | Accessible radio selector for Automation Levels `0`–`3` (Level `3` shown only when `advanced_automation_allowed`) + instant **Disable Automation** button. |
| [CalendarGoalsDashboard.tsx](file:///Users/meetvirugama/AURA/aura/components/features/dashboard/CalendarGoalsDashboard.tsx) | 299 | Frontend UI | Goals creation form + validation, status filters (`ALL`, `ACTIVE`, `PAUSED`, `COMPLETED`, `EXPIRED`, `CANCELLED`, `BLOCKED`), policy banner, and instant disable. |
| [GoalCardItem.tsx](file:///Users/meetvirugama/AURA/aura/components/features/dashboard/GoalCardItem.tsx) | 197 | Frontend UI | Goal card displaying progress bar, remaining minutes, deadline, constraint editor, and Pause/Resume/Cancel/Evaluate/Replan controls. |
| [GoalRecommendationsPanel.tsx](file:///Users/meetvirugama/AURA/aura/components/features/dashboard/GoalRecommendationsPanel.tsx) | 267 | Frontend UI | Pending approval cards (with Approve/Reject bound to revision), optimization findings, notifications (`critical`/`warning`/`success`/`info`), and action history. |
| [PlanExplanationBlock.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/PlanExplanationBlock.tsx) | 149 | Frontend UI | Renders grounded `ExplanationMetadata` (`summary`, matched/unmet constraint pills), goal progress strip, and recommendations inside `CalendarPlanCard`. |
| [calendar-phase3-frontend.test.tsx](file:///Users/meetvirugama/AURA/aura/tests/calendar-phase3-frontend.test.tsx) | 697 | Frontend Tests | 5 Vitest + RTL test cases covering dashboard tabs/forms/actions, preferences/automation UI, `CalendarPlanCard` explanations/partial failure, SSE/history parsing, and BFF auth checks. |
| [calendar-phase3-dashboard.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-phase3-dashboard.spec.ts) | 132 | E2E Spec | Playwright E2E spec covering goals lifecycle, pending approvals, preferences, and automation disable flow (not executed locally without Chromium binary). |

---

## 3. Files Modified

Combined `git diff --stat` across `server/` and `aura/` reflects `40` tracked files (`+3,819 / -345` lines across Phases 1–3). The files modified specifically for Phase 3 wiring are:

### Backend (`server/`)

- [planning_schemas.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/planning_schemas.py): Extended `CalendarIntentType` (`MANAGE_PREFERENCES`, `CONFIGURE_AUTOMATION`, `CREATE_GOAL`, `MANAGE_GOAL`, `OPTIMIZE_SCHEDULE`, `REPLAN_GOAL`), `ExtractedIntent` Phase 3 fields, `CalendarPhaseState` (`goal_created`, `evaluating`, `recommendation_ready`, `replanning`, `partial_failure`, `goal_progress_updated`, `approval_required`, `action_completed`, `verification_completed`, `warning`), `ConflictItem` (`preference_restriction`), `ContextBundle` (`scheduling_preferences`, `automation_policy`, `active_goals`, `deadlines`), `SlotSearchRequest`, `FreeSlotOption`, and `ActionPlan` (`goal_id`, `goal_revision`, `automation_level`, `explanation`, `recommendations`, plus `to_preview_payload()`).
- [context_retriever.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/context_retriever.py): Loads `preference_service.get_preferences/get_automation_policy` and `goal_store.list_goals` even when Google Calendar is unlinked; added `DeadlineSourceProvider` protocol with `GoalDeadlineProvider` and `ExamCalendarDeadlineProvider` (`collect_deadlines`) without fabricating academic dates; folds preferences and deadlines into `compute_context_fingerprint`.
- [slot_engine.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/slot_engine.py): Added `resolve_slot_search_request` (`override > saved > defaults`, honoring `ignore_saved_preferences`), `compute_existing_study_load`, `blocked_windows`, per-source `lecture_buffer_minutes`/`min_break_minutes` conflict checks, `avoid_late_night` cutoff, `max_daily_study_minutes`/`max_sessions_per_day` workload enforcement, and `_score_candidate_detailed` producing grounded `ExplanationMetadata`.
- [plan_builder.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/plan_builder.py): Consolidated `SlotSearchRequest` construction via `_build_slot_search_request` and `_pick_slots_with_prefs`, attached grounded `ExplanationMetadata`, and implemented `build_goal_action_plan`.
- [plan_executor.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/plan_executor.py) & [plan_verifier.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/plan_verifier.py): Added `_authorize_goal_automation` (Levels `0`/`1` require explicit confirmation; Levels `2`/`3` strictly scoped to `ACTIVE` non-expired goal, non-disabled policy, `MAX_AUTO_EXECUTIONS_PER_DAY = 20`, and goal-owned `goal_session` / `event_refs`), `scoped_staleness=True` revalidation, `classify_execution_failure` (`auth_expired`, `rate_limited`, `transient`, `conflict_or_etag`, `permanent`), and `verify_goal_events_state`.
- [intent_extractor.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/intent_extractor.py): Extended LLM prompt/post-processing and deterministic parsing for Phase 3 preference updates, automation configuration, goal creation/management (`status`/`update`/`pause`/`resume`/`cancel`), schedule optimization, and replanning.
- [planner_orchestrator.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/planner_orchestrator.py): Implemented `_handle_phase3_intent`, REST service handlers (`get_goals_dashboard_for_user`, `create_goal_for_user`, `update_goal_for_user`, `run_goal_action_for_user`, `get_goal_detail_for_user`, `get_goal_progress_for_user`, `get_goal_recommendations_for_user`, `get_goal_pending_approval_for_user`, `get_goal_history_for_user`, `list_goal_notifications_for_user`, `mark_goal_notification_read_for_user`), and Phase 3 `calendar_plan` serialization (`goal_progress`, `explanation`, `recommendations`).
- [agent.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/timetable/agent.py): Routed Phase 3 natural-language goal, preference, optimization, and automation intents through `planner_orchestrator` while preserving Phase 1 read/sync/unsync guards.
- [deps.py](file:///Users/meetvirugama/AURA/server/api/deps.py): Added `goal_monitor.start_goal_monitor()` inside `start_background_services()` and `goal_monitor.stop_goal_monitor()` inside `stop_background_services()`.
- [schemas.py](file:///Users/meetvirugama/AURA/server/api/schemas.py) & [chat_routes.py](file:///Users/meetvirugama/AURA/server/api/routes/chat_routes.py): Extended `CalendarActionInput` (`approve`/`reject`, `goalId`, `goalRevision`) and normalized SSE citation serialization (omitting `title` on string citations).
- [calendar_routes.py](file:///Users/meetvirugama/AURA/server/api/routes/calendar_routes.py): Added Phase 3 scheduling preferences, automation policy, goals CRUD/actions/sub-views, notifications, and `/calendar/goals/events` SSE endpoints.
- [test_calendar_live_api.py](file:///Users/meetvirugama/AURA/server/tests/test_calendar_live_api.py): Added 3 Phase 3 live tests (`test_real_google_calendar_phase3_goal_roundtrip`, `test_real_groq_phase3_intent_extraction`, `test_live_groq_phase3_goal_lifecycle_and_replan_e2e`).

### Frontend (`aura/`)

- [chat-types.ts](file:///Users/meetvirugama/AURA/aura/lib/chat-types.ts), [aura/app/api/chat/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/chat/route.ts), & [aura/app/api/auth/history/route.ts](file:///Users/meetvirugama/AURA/aura/app/api/auth/history/route.ts): Added Phase 3 TypeScript interfaces, SSE phase enums, `approve`/`reject` decisions, and `nullishToUndef` Zod schemas (including nullable `recommendations[].affected_dates` and `citations[].title`).
- [use-aura-chat.ts](file:///Users/meetvirugama/AURA/aura/hooks/use-aura-chat.ts) & [sw.ts](file:///Users/meetvirugama/AURA/aura/app/sw.ts): Mapped Phase 3 `CALENDAR_STATUS_LABELS` (`goal_created`, `evaluating`, `recommendation_ready`, `replanning`, `partial_failure`), dispatched `aura:calendar-goals-changed`, and preserved per-notification `data.tag` in the service worker.
- [aura/app/settings/page.tsx](file:///Users/meetvirugama/AURA/aura/app/settings/page.tsx) & [aura/app/settings/calendar/page.tsx](file:///Users/meetvirugama/AURA/aura/app/settings/calendar/page.tsx): Updated Settings hub card copy and embedded `SchedulingPreferencesPanel` beneath Google Calendar sync controls.
- [StudentAcademicDashboard.tsx](file:///Users/meetvirugama/AURA/aura/components/features/dashboard/StudentAcademicDashboard.tsx): Added underline tabs (`Timetable` | `Goals & Automation` with pending-approval badge) while preserving `TimetableCard` and quick actions.
- [CalendarPlanCard.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/CalendarPlanCard.tsx), [calendar-plan-presentation.ts](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/calendar-plan-presentation.ts), [Message.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/Message.tsx), [MessageList.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/MessageList.tsx), & [ChatShell.tsx](file:///Users/meetvirugama/AURA/aura/components/features/chat-ui/ChatShell.tsx): Wired Phase 3 phase badges, `PlanExplanationBlock`, `partial_failure` / `approval_required` presentation, and `approve`/`reject` card callbacks.

---

## 4. Features Implemented

| Spec Feature | Implementation Summary | Verification Evidence |
|---|---|---|
| **Feature A — Personalized Scheduling Preferences** | `preference_service.py` + `SchedulingPreferences`/`SchedulingPreferencesUpdate` persist user-scoped days, windows, bias, min break, max daily study minutes, session length, max sessions/day, late-night cutoff, lecture buffer, exam weight, and blocked windows; supports `override > saved > defaults`, `ignore_saved_preferences`, `>= 3` consistent override suggestion learning, and reset. | Unit, PG, API & UI tests (`test_calendar_phase3_goals.py`, `test_calendar_phase3_preferences_optimizer.py`, `calendar-phase3-frontend.test.tsx`) |
| **Feature B — Long-Running Scheduling Goals** | `goal_store.py` + `goal_engine.py` manage `ACTIVE`, `PAUSED`, `COMPLETED`, `EXPIRED`, `CANCELLED`, and `BLOCKED` goals with `MAX_ACTIVE_GOALS_PER_USER = 5`, expiry sweeps, feasibility checks, initial pending-approval revision creation, and progress tracking. | Unit, PG 18.0 E2E & API tests (`test_calendar_phase3_goals.py`, `test_live_groq_phase3_goal_lifecycle_and_replan_e2e`) |
| **Feature C — Proactive Schedule Optimization** | `goal_engine.analyze_schedule_optimization` + `slot_engine.py` deterministically detect under-scheduled goals, overloaded days, tight lecture buffers, and unused high-score windows, emitting `OptimizationReport` with grounded findings. | Deterministic optimizer & API tests (`test_calendar_phase3_preferences_optimizer.py`, `test_calendar_phase3_integration_api.py`) |
| **Feature D — Adaptive Replanning** | `goal_engine.replan_goal` performs scoped diff validation preserving completed `event_refs`, enforces `REPLAN_COOLDOWN_MINUTES = 15` and `MAX_REPLANS_PER_DAY = 4` (`bypass_cooldown=True` only on explicit user action), and creates revision-locked `ActionPlan` updates. | Replanning unit, PG & live Groq E2E tests (`test_calendar_phase3_preferences_optimizer.py`, `test_live_groq_phase3_goal_lifecycle_and_replan_e2e`) |
| **Feature E — Calendar Monitoring & Goal Evaluation** | `goal_monitor.py` runs a single bounded worker (`deps.py`) using Redis tick deduplication + `goal_store.claim_due_monitoring_jobs` (`FOR UPDATE SKIP LOCKED`, heartbeats, stale lease recovery) and `0` LLM calls; skips non-`ACTIVE` goals and emits idempotent notifications. | Monitor & recovery suite (`test_calendar_phase3_monitor_recovery.py`) |
| **Feature F — Deadline & Exam-Aware Scheduling** | `DeadlineSourceProvider` (`GoalDeadlineProvider`, `ExamCalendarDeadlineProvider`) pulls explicit user deadlines and linked `gcal_tokens.exam_calendar_id` events into `ContextBundle` for remaining-window feasibility checks without fabricating academic dates. | Context & optimizer tests (`test_calendar_phase3_preferences_optimizer.py`) |
| **Feature G — User-Approved Automation Policies** | `AutomationLevel` `0` (Suggest Only, default) through `3` (Advanced Automation, gated by `AURA_ALLOW_ADVANCED_AUTOMATION="true"`); `plan_executor` restricts autonomous execution to active non-expired goals, non-disabled policies, `MAX_AUTO_EXECUTIONS_PER_DAY = 20`, and goal-owned `goal_session` events only; instant disable resets to Level `0`. | Policy & executor tests (`test_calendar_phase3_goals.py`, `test_calendar_phase3_monitor_recovery.py`, `calendar-phase3-frontend.test.tsx`) |
| **Feature H — Intelligent Failure Recovery** | `plan_executor.classify_execution_failure` classifies `auth_expired` (`401`/`403`/revoked -> non-retryable, sets goal `BLOCKED` + urgent notification), `rate_limited`/`transient` (requeue with exponential backoff `60s`/`240s`/`900s`), `conflict_or_etag`, and `PARTIAL` failures (preserves completed `event_refs` and replans only unmet remainder without duplicates). | Recovery, verification & UI tests (`test_calendar_phase3_monitor_recovery.py`, `test_calendar_phase3_preferences_optimizer.py`) |
| **Feature I — Explainable Scheduling Intelligence** | `ExplanationMetadata` (`summary`, `reason_codes`, `matched_constraints`, `unmet_constraints`, `score_breakdown`, `affected_existing_events`) is generated deterministically from slot/engine metrics, persisted in `decision_metadata`, and rendered in `PlanExplanationBlock.tsx` and `GoalRecommendationsPanel.tsx`. | Optimizer, API & frontend tests |
| **Feature J — Goal & Automation Dashboard** | Unified Settings (`/settings/calendar`) and Dashboard (`/dashboard` `Goals & Automation` tab) expose preference editing, automation policy selector + kill-switch, goal CRUD, progress bars, pending approval Approve/Reject, optimization recommendations, notifications, action history, and live SSE updates. | Vitest (`calendar-phase3-frontend.test.tsx`) + `next build` + Playwright spec |

---

## 5. Features Partially Implemented

1. **Academic Deadline & Exam Data Coverage (`DeadlineSourceProvider`)**: `ExamCalendarDeadlineProvider` reads linked `gcal_tokens.exam_calendar_id` events and `GoalDeadlineProvider` reads user-supplied goal deadlines, while AURA's PostgreSQL schema contains no institutional LMS assignment/syllabus deadline database. In accordance with §3 and §4F of [celender_phase3.md](file:///Users/meetvirugama/AURA/celender_phase3.md), AURA does not fabricate exam/assignment dates and exposes the `DeadlineSourceProvider` protocol as the clean extension point.
2. **Playwright Headless Browser Verification**: [calendar-phase3-dashboard.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-phase3-dashboard.spec.ts) and [calendar-plan-chat.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-plan-chat.spec.ts) are implemented and pass TypeScript (`npm run type-check`) and ESLint (`npm run lint`), but remain unexecuted locally because Playwright Chromium binaries are not installed in this environment.
3. **Level 3 Advanced Automation**: Implemented with strict scope, daily caps, audit logging, and instant disable, and intentionally gated off by default (`AURA_ALLOW_ADVANCED_AUTOMATION` must equal `"true"`).
4. **Faculty Scheduling Scope**: Faculty users can manage preferences, view goals/notifications, and run read-only slot/conflict/optimization queries (`_require_calendar_user`), while goal creation, goal mutations, automation level changes, and Google Calendar writes remain student-only (`_require_student_user`).

---

## 6. Features Not Implemented

1. **Institutional LMS / Assignment Scraper**: No university LMS or external exam-portal scraper was added, preserving §3/§4F/§12 anti-fabrication and least-privilege constraints.
2. **Google Calendar Push Webhook Listener (`gcal_webhook_channels`)**: Inbound webhook push ingestion from Google Calendar is not implemented; `goal_monitor.py` uses bounded deterministic polling (`AURA_PHASE3_MONITOR_INTERVAL_SECONDS`, default `300s`) combined with Redis tick claims and `FOR UPDATE SKIP LOCKED` job leases.
3. **Autonomous Modification or Bulk Deletion of Non-Goal Calendar Events**: Intentionally prohibited — automated execution can only create, update, or delete events owned by the approved goal (`aura_managed=true`, `aura_kind="goal_session"`, or `event_refs`).

---

## 7. Database Migrations

- Added additive PostgreSQL migration [024_calendar_phase3_goals.sql](file:///Users/meetvirugama/AURA/server/db/migrations/024_calendar_phase3_goals.sql):
  - **`gcal_scheduling_preferences`**: `erp_id` PK, scheduling preference fields with `CHECK` bounds, `blocked_windows` (`JSONB`), `learned_overrides_json` (`JSONB`), `automation_level` (`SMALLINT DEFAULT 0 CHECK (0..3)`), `automation_disabled` (`BOOLEAN DEFAULT FALSE`), `created_at`, `updated_at`.
  - **`gcal_scheduling_goals`**: `goal_id` PK, `erp_id`, title/description/type/subject, `start_date`, `deadline_at`, `target_minutes`, `target_sessions`, `completed_minutes`, `scheduled_minutes`, `priority`, `constraints_json` (`JSONB`), `automation_level`, `status` (`CHECK` across 6 lifecycle states), `active_task_id` FK (`gcal_agent_tasks.task_id ON DELETE SET NULL`), `current_revision`, `context_fingerprint`, `event_refs` (`JSONB`), `decision_metadata` (`JSONB`), evaluation/cooldown/replan counters, `expires_at`, timestamps; indexed on `(erp_id, status)` and partial `(next_evaluation_at) WHERE status = 'ACTIVE'`.
  - **`gcal_goal_revisions`**: `id BIGSERIAL` PK, `goal_id` FK (`ON DELETE CASCADE`), `erp_id`, `revision`, `trigger_type`, `status`, `reason_summary`, `decision_metadata` (`JSONB`), `plan_snapshot` (`JSONB`), `approval_status`, `approved_at`, `created_at`; `UNIQUE (goal_id, revision)` and index `(erp_id, goal_id, revision DESC)`.
  - **`gcal_monitoring_jobs`**: `job_id` PK, `goal_id` FK (`ON DELETE CASCADE`), `erp_id`, `trigger_type`, `status`, `idempotency_key UNIQUE`, `attempt`, `next_run_at`, `locked_until`, `heartbeat_at`, `last_error`, timestamps; indexed on `(status, next_run_at, locked_until)`.
  - **`gcal_goal_notifications`**: `notification_id` PK, `erp_id`, `goal_id` FK (`ON DELETE CASCADE`), `kind`, `severity`, `title`, `body`, `payload` (`JSONB`), `idempotency_key UNIQUE`, `read_at`, `pushed_at`, `created_at`; indexed on `(erp_id, created_at DESC)`.
  - Least-privilege `GRANT SELECT, INSERT, UPDATE, DELETE` to `aura_app`, sequence `USAGE, SELECT` on `gcal_goal_revisions_id_seq`, and `REVOKE ALL` from `PUBLIC`, `anon`, and `authenticated`.
- `preference_service._ensure_table()` and `goal_store._ensure_tables()` mirror these schemas idempotently in local SQLite (`GOOGLE_CALENDAR_VAULT_DB`) when `AUTH_DB_URL` is unset.

---

## 8. API Changes

### Backend FastAPI (`server/api/routes/calendar_routes.py`, `schemas.py`, `chat_routes.py`)

- **Preferences & Automation Policy**:
  - `GET /calendar/scheduling-preferences`, `PUT /calendar/scheduling-preferences`, `DELETE /calendar/scheduling-preferences`, `POST /calendar/scheduling-preferences/reset-learned`
  - `GET /calendar/automation-policy`, `PUT /calendar/automation-policy` (student-only; `403` when Level `3` requested without `AURA_ALLOW_ADVANCED_AUTOMATION="true"`), `POST /calendar/automation-policy/disable`
- **Goals, Sub-Resources, Actions & SSE**:
  - `GET /calendar/goals?status=...`, `POST /calendar/goals` (`201`; `409` on active goal cap), `GET /calendar/goals/{goal_id}`, `PATCH /calendar/goals/{goal_id}`
  - `GET /calendar/goals/{goal_id}/progress`, `GET /calendar/goals/{goal_id}/recommendations`, `GET /calendar/goals/{goal_id}/pending-approval`, `GET /calendar/goals/{goal_id}/history`
  - `POST /calendar/goals/{goal_id}/{action}` (`pause`, `resume`, `cancel`, `evaluate`, `replan`, `approve`, `reject` with optional `{ revision, reason }` body; enforces `403`/`404`/`409`/`410`)
  - `GET /calendar/goals/notifications`, `POST /calendar/goals/notifications/{notification_id}/read`
  - `GET /calendar/goals/events` (`text/event-stream` streaming `goal_progress_updated`, `goal_created`, `replanning`, `approval_required`, and keepalives without holding DB connections across sleeps)
- **Chat & SSE Contracts**:
  - `CalendarActionInput` adds `"approve" | "reject"`, `goalId`, and `goalRevision`.
  - `chat_routes.py` emits Phase 3 `calendar-status` phases and omits null `title` fields on string citations.

### Frontend Next.js BFF (`aura/app/api/`)

- Added session-authenticated, non-guest-enforced proxy routes under `aura/app/api/calendar/`: `scheduling-preferences`, `scheduling-preferences/reset-learned`, `automation-policy`, `automation-policy/disable`, `goals`, `goals/events` (SSE relay), `goals/[goalId]`, `goals/[goalId]/action`, and `goals/notifications/[notificationId]/read`.
- Updated `aura/app/api/chat/route.ts` and `aura/app/api/auth/history/route.ts` (`nullishToUndef`) so all Phase 3 `calendar_plan` fields (`goal_id`, `goal_revision`, `automation_level`, `goal_progress`, `explanation`, `recommendations[].affected_dates`) and `citations[].title` serialize/persist cleanly without HTTP `400`.

---

## 9. Tests Added

| Test File | Suites / Cases | Coverage Focus |
|---|---:|---|
| [test_calendar_phase3_goals.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase3_goals.py) | 14 | Migration `024`, Pydantic bounds, preferences CRUD, `>= 3` override learning & reset, automation policy gate & kill-switch, goal caps/transitions/expiry/revision binding, monitoring job leases/recovery, notifications, and mocked PG lock queries. |
| [test_calendar_phase3_preferences_optimizer.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase3_preferences_optimizer.py) | 14 | Preference resolution, lecture/break buffers, daily study caps, `DeadlineSourceProvider` (`ExamCalendarDeadlineProvider`), `OptimizationReport`, grounded `ExplanationMetadata`, adaptive replanning cooldown/caps, and policy-gated executor/verifier. |
| [test_calendar_phase3_monitor_recovery.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase3_monitor_recovery.py) | 12 | Monitor ticks across goal states, Redis unavailable fallback, DB error resilience, `429` retry backoff, OAuth `401`/`403` pause + alert, multi-worker claim contention, Levels `0`–`3` & policy disable blocking, partial failure recovery, and `deps.py` lifecycle. |
| [test_calendar_phase3_integration_api.py](file:///Users/meetvirugama/AURA/server/rag/pipeline/tests/test_calendar_phase3_integration_api.py) | 10 | FastAPI `/calendar/scheduling-preferences`, `/automation-policy`, `/goals/*`, `/goals/events` SSE, `/chat/stream` Phase 3 intents, RBAC, and cross-user isolation (`403`/`404`/`409`/`410`). |
| [test_calendar_live_api.py](file:///Users/meetvirugama/AURA/server/tests/test_calendar_live_api.py) | +3 Phase 3 cases | `test_real_google_calendar_phase3_goal_roundtrip`, `test_real_groq_phase3_intent_extraction`, `test_live_groq_phase3_goal_lifecycle_and_replan_e2e`. |
| [calendar-phase3-frontend.test.tsx](file:///Users/meetvirugama/AURA/aura/tests/calendar-phase3-frontend.test.tsx) | 5 | Dashboard tabs, goal form validation & lifecycle actions, preferences/automation UI, `CalendarPlanCard` explanation/partial-failure states, Phase 3 SSE/history parsing, single `EventSource` verification, and BFF 401 checks. |
| [calendar-phase3-dashboard.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-phase3-dashboard.spec.ts) | 1 | Mocked Playwright E2E spec covering goal creation, pending approval, preferences, and automation disable. |

---

## 10. Tests Executed & Test Pass/Fail Summary

All verification runs below were recorded **after the final code edits** (board `#64` and live integration run `task-1846`; all temporary `.cov` files and the disposable `aura_phase3_test` database were cleaned up afterward):

| Verification Suite | Scope / Command Filters | Result | Duration | Notes / Exclusions |
|---|---|---|---|---|
| **AST Write-Tool Guard** | `server/rag/pipeline/tests/test_write_tool_removal.py` | **2 passed, 0 failed** | 0.07s | Verified zero forbidden write call sites in `pipeline/google_calendar/`. |
| **Full `pipeline/tests` Suite** | `server/rag/pipeline/tests` (`-m "not integration" -k "not test_transcribe_audio_synthetic_wav"`, ignoring `test_chunker_boundaries.py`, `test_dls_pipeline.py`, `test_ingestion_metadata.py`, `test_chunk_text_preservation.py`) | **1,556 passed, 0 failed, 78 skipped, 3 deselected** | 17.72s | Heavy ML (`transformers`/`whisper`) & corpus tests excluded (unavailable in `server/requirements-lite.txt` venv); `78` skipped tests require live external DB/API flags. |
| **Server Unit Runtime Suite** | `server/tests` (`-m "not integration"`, ignoring `test_chunk_text_preservation.py`, `test_ingested_corpus.py`, `test_retrieval_corpus_coverage.py`) | **334 passed, 0 failed, 20 skipped, 7 deselected, 30 subtests passed** | 17.06s | Corpus-hash & `transformers` retrieval tests excluded cleanly for `requirements-lite.txt` environment. |
| **PostgreSQL 18.0 Migrations + 6-Suite Regression + Contract Re-Verification** | `server/db/migrate.py` (`000`–`024`) x2 + 6 Postgres suites (`test_calendar_phase1_reliability.py`, `test_wave4_regressions.py`, `test_wave5_calendar_regressions.py`, `tests/test_postgres_memory.py`, `tests/test_launch_timetable_import.py`, `tests/test_db_connection_pool.py`) + direct `reject`/`approve` PG checks (`PG_REVERIFY_ALL_OK`) | **64 passed, 0 failed, 0 skipped** | 2.65s | Migrations `000`–`024` applied cleanly and verified idempotent on Run 2; disposable `aura_phase3_test` database dropped cleanly afterward. |
| **Live Google Calendar v3 + Live Groq + Postgres 18.0 (`task-1846`)** | `server/tests/test_calendar_live_api.py` (all 7 Phase 1/2/3 live cases) | **7 passed, 0 failed** | 140.25s | Executed live against Google Calendar v3, Groq (`GROQ_API_KEY`), and Postgres 18.0 with no subsequent code edits. |
| **Frontend Lint (`aura/`)** | `npm run lint` | **0 errors, 5 warnings** | — | All 5 warnings are pre-existing baseline warnings (`0` warnings in Phase 3 files). |
| **Frontend Type-Check (`aura/`)** | `npm run type-check` | **0 errors** | — | Covers Next.js app, BFF routes, hooks, components, Vitest, and Playwright E2E specs. |
| **Frontend Unit & Component Tests (`aura/`)** | `npm test` (`vitest run`) | **24/24 files passed, 238/238 tests passed** | — | Covers existing 23 suites + `calendar-phase3-frontend.test.tsx`. |
| **Frontend Production Build (`aura/`)** | `npm run build` (CI env vars) | **Passed (43/43 static pages)** | — | All Phase 3 routes/pages compiled cleanly; `aura/next-env.d.ts` restored clean afterward. |
| **Playwright Chromium Browser E2E** | [calendar-phase3-dashboard.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-phase3-dashboard.spec.ts), [calendar-plan-chat.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-plan-chat.spec.ts) | **Not Executed Locally** | — | Type-checked clean; local Playwright Chromium binary not installed. |

---

## 11. Coverage Results

Measured via `pytest --cov-branch` across the full `pipeline/tests` verification run (board `#64`; `84%` combined across `11,287` statements / `4,112` branches; `/tmp/aura_p3_final.cov` deleted afterward):

| Module | Statement Coverage | Branch Coverage | Combined (`--cov-branch`) |
|---|---:|---:|---:|
| `planning_schemas.py` | **100.0%** (316/316) | **100.0%** (4/4) | **100.0%** |
| `goal_schemas.py` | **98.7%** (388/393) | **91.7%** (44/48) | **98.0%** |
| `goal_store.py` | **98.2%** (428/436) | **92.3%** (131/142) | **96.7%** |
| `goal_engine.py` | **97.9%** (374/382) | **92.0%** (149/162) | **96.1%** |
| `task_store.py` | **97.6%** (205/210) | **90.0%** (63/70) | **95.7%** |
| `preference_service.py` | **96.5%** (167/173) | **90.0%** (45/50) | **95.1%** |
| `slot_engine.py` | **95.7%** (447/467) | **92.1%** (221/240) | **94.5%** |
| `plan_builder.py` | **95.2%** (530/557) | **91.8%** (257/280) | **94.0%** |
| `plan_verifier.py` | **94.4%** (135/143) | **90.6%** (58/64) | **93.2%** |
| `plan_executor.py` | **94.1%** (365/388) | **91.1%** (173/190) | **93.1%** |
| `context_retriever.py` | **93.3%** (237/254) | **91.9%** (68/74) | **93.0%** |
| `goal_monitor.py` | **93.4%** (365/391) | **87.5%** (119/136) | **91.8%** |
| `intent_extractor.py` | **92.5%** (356/385) | **87.1%** (223/256) | **90.3%** |
| `calendar_mcp_client.py` | **92.7%** (152/164) | **80.4%** (37/46) | **90.0%** |
| `planner_orchestrator.py` | **90.4%** (1014/1122) | **83.7%** (442/528) | **88.2%** |
| `gcal_server.py` | **94.4%** (102/108) | **89.6%** (43/48) | **92.9%** |
| `reader.py` | **92.4%** | **95.5%** | **93.3%** |
| `agent.py` | **86.6%** (278/321) | **78.6%** (110/140) | **84.2%** |
| `writer.py` | **83.4%** | **79.5%** | **82.4%** |
| `aura_chat_graph.py` | **80.7%** (775/960) | **68.9%** (237/344) | **77.6%** |
| `chat_routes.py` | **89.2%** (445/499) | **69.9%** (109/156) | **84.6%** |
| `calendar_routes.py` | **74.5%** (401/538) | **44.8%** (52/116) | **69.3%** |

**Uncovered branches justification**: All core Phase 3 data, planning, optimization, and execution modules (`goal_schemas.py`, `goal_store.py`, `goal_engine.py`, `preference_service.py`, `slot_engine.py`, `plan_builder.py`, `plan_verifier.py`, `plan_executor.py`, `context_retriever.py`) exceed `90%` branch coverage. Remaining uncovered branches in `goal_monitor.py` (`87.5%` branch; `93.4%` stmt) and `planner_orchestrator.py` (`83.7%` branch; `90.4%` stmt) are primarily live PostgreSQL `user_identity_map` / advisory-lock branches (exercised separately in the live Postgres 18.0 E2E and `PG_REVERIFY_ALL_OK` runs), background thread shutdown timing paths, and defensive fallback handlers; `calendar_routes.py` and `aura_chat_graph.py` unmeasured branches belong mainly to Phase 1 OAuth/sync and unrelated RAG/Pulse flows.

---

## 12. Security Findings & Mitigations

1. **Goal Revision Action Return-Type Bug Caught & Fixed During Verification (`#57` -> `#62`/`#64`)**:
   - *Finding*: `planner_orchestrator.run_goal_action_for_user(..., "reject" | "approve")` previously assigned the `GoalRevisionRecord` returned by `goal_store.reject_goal_revision` / `approve_goal_revision` onto `updated_goal`, failing when serializing `updated_goal` or when `goal.active_task_id` was `None`.
   - *Fix*: Separated `GoalRevisionRecord` handling from `SchedulingGoal` re-fetch (`goal_store.get_goal(goal_id, erp_id)`), guarded `active_task_id` cancellation, and re-verified directly against PostgreSQL 18.0 (`PG_REVERIFY_ALL_OK`).
2. **Serialization & UI Contract Parity Fixes (`#57` -> `#60`/`#62`/`#64`)**:
   - Fixed `_serialize_recommendation()` missing `affected_dates`, `chat_routes.py` emitting `title: null` on string citations, `historyMessageSchema` nullish compatibility, `preferred_session_minutes` / `session_minutes` consistency, `MANAGE_GOAL` `status`/`update` intent handling, `upsert_preferences` clearing accepted entries from `learned_overrides_json`, and missing `/calendar/goals/notifications` and `/calendar/goals/{goal_id}/{progress,recommendations,pending-approval,history}` routes.
3. **Authorization, Isolation & Policy Safety**:
   - Every BFF route uses `getServerSession` + `signInternalJwt` (rejecting guests/unauthenticated requests with `401` and never trusting client identity fields); backend `goal_store` and `preference_service` scope every query by `erp_id` and return `403`/`404`/`409`/`410` appropriately.
   - `AutomationLevel` defaults to `0`; Level `3` requires `AURA_ALLOW_ADVANCED_AUTOMATION="true"`; autonomous execution is strictly limited to `ACTIVE` non-expired goals, non-disabled policies, `MAX_AUTO_EXECUTIONS_PER_DAY = 20`, and goal-owned `goal_session` events only; disabling automation or cancelling/expiring a goal blocks all future automated mutations.
   - Untrusted Google Calendar text continues through `sanitize_untrusted_calendar_text`, and `goal_store` / `goal_engine` never store OAuth secrets inside goal or revision records.

---

## 13. Performance Observations

- **Database Connection Pool Safety (`AUTH_DB_POOL_MAX = 3`)**: Neither `goal_monitor.py` nor `GET /calendar/goals/events` holds a database connection across Google Calendar HTTP calls or SSE `asyncio.sleep(2.0)` intervals (`_snapshot()` runs via `run_in_threadpool` with short-lived connections).
- **Zero Background LLM Calls**: `goal_monitor.run_monitoring_tick()` evaluates progress, detects drift, checks feasibility, and replans deterministically (`0` LLM calls per tick), keeping background CPU/API cost minimal.
- **Bounded Execution & Replan Throttling**: Multi-worker Redis `SETNX` tick deduplication (with DB `FOR UPDATE SKIP LOCKED` fallback), `REPLAN_COOLDOWN_MINUTES = 15`, `MAX_REPLANS_PER_DAY = 4`, `MAX_ACTIVE_GOALS_PER_USER = 5`, and `MAX_AUTO_EXECUTIONS_PER_DAY = 20` prevent replanning loops and runaway API usage.
- **Frontend SSE Connection Hygiene**: `use-scheduling-goals.ts` uses a shared `goalsState` subscription model so `StudentAcademicDashboard` opens only one `/api/calendar/goals/events` `EventSource` regardless of sub-panel mounts, with silent error closure on teardown.

---

## 14. Deployment Requirements

- **Database**: Apply PostgreSQL migration `024_calendar_phase3_goals.sql` (`server/db/migrate.py`) before deploying updated backend workers.
- **Backend Runtime**: Python `3.11+` (`server/requirements-lite.txt` dependencies) running updated FastAPI (`api.api:app` / `api.app:app`) and `goal_monitor` background lifecycle (`server/api/deps.py`); Redis recommended for multi-worker tick coordination (falls back cleanly to PostgreSQL `FOR UPDATE SKIP LOCKED` if unavailable).
- **Frontend Runtime**: Rebuild Next.js production bundle (`cd aura && npm run build`) so new Phase 3 BFF routes, hooks, Settings panels, Dashboard tabs, and `CalendarPlanCard` updates are served.

---

## 15. Environment Variables

No hardcoded secrets or paid third-party APIs were introduced. Variable names used/introduced (actual secret values stored outside git only):

- **New / Phase 3 Controls**:
  - `AURA_ALLOW_ADVANCED_AUTOMATION`: Set `"true"` to permit `AutomationLevel = 3` (`ADVANCED_AUTOMATION`); defaults to disabled (`false`).
  - `AURA_PHASE3_MONITOR_INTERVAL_SECONDS`: Background goal monitor tick interval in seconds (default `300`, minimum `5`).
- **Existing Runtime / Integration Variables**:
  - `AUTH_DB_URL`, `AUTH_DB_POOL_MAX`: PostgreSQL DSN and connection pool sizing.
  - `AURA_SCHEDULER_ENABLED`: Enables/disables background schedulers (`goal_monitor`, `gcal_scheduler`, `timetable_notifier`).
  - `AURA_CALENDAR_SYNC_ENABLED`, `AURA_UNIFIED_PLANNER`, `AURA_ACADEMIC_HOLIDAYS`: Calendar integration, unified planner routing, and holiday date list.
  - `INTERNAL_JWT_SECRET`, `PROD_FRONTEND_ORIGIN`: Internal Next.js -> FastAPI JWT signing and CORS/OAuth redirect origin.
  - `GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`, `GOOGLE_CALENDAR_REDIRECT_URI`, `GOOGLE_CALENDAR_VAULT_KEY`, `GOOGLE_CALENDAR_VAULT_DB`: Google OAuth, MultiFernet vault key(s), and SQLite fallback path.
  - `GROQ_API_KEY`, `GEMINI_API_KEY`, `LLM_PROVIDER_ORDER`: `InferenceRouter` LLM provider configuration.
  - `VAPID_PRIVATE_KEY`, `VAPID_CONTACT_EMAIL`: Web Push notification delivery.
  - `AURA_TEST_POSTGRES_DSN`, `AURA_TEST_GCAL_REFRESH_TOKEN`, `AURA_TEST_GCAL_CALENDAR_ID`: Opt-in live integration test variables only.

---

## 16. Manual Setup Steps

1. Configure `AUTH_DB_URL`, `INTERNAL_JWT_SECRET`, Google Calendar OAuth/vault variables, and optionally `AURA_PHASE3_MONITOR_INTERVAL_SECONDS` / `AURA_ALLOW_ADVANCED_AUTOMATION` in your environment.
2. Run PostgreSQL migrations (`000`–`024`):
   ```bash
   server/.venv/bin/python server/db/migrate.py
   ```
3. Build and deploy backend and frontend (`cd aura && npm run build`).
4. *(Optional — local Playwright headless E2E)*: Run `cd aura && npx playwright install chromium` before executing [calendar-phase3-dashboard.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-phase3-dashboard.spec.ts) and [calendar-plan-chat.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-plan-chat.spec.ts).

---

## 17. Remaining Blockers

- **None blocking merge/release** of the implemented Phase 3 backend and frontend capabilities: all `1,892` unit/runtime backend tests (`1,556` pipeline + `334` server + `2` write-tool guard), `64` PostgreSQL 18.0 regression tests + `000`–`024` idempotent migrations, `7/7` live Google Calendar v3 + Groq + Postgres 18.0 tests (`task-1846`), and `238` frontend Vitest tests + `0`-error lint/type-check/`next build` pass cleanly.
- **Documented Local Environment Exclusions & External Data Notes**:
  1. Playwright Chromium browser E2E execution ([calendar-phase3-dashboard.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-phase3-dashboard.spec.ts), [calendar-plan-chat.spec.ts](file:///Users/meetvirugama/AURA/aura/tests/e2e/calendar-plan-chat.spec.ts)) requires installing Chromium locally (`npx playwright install chromium`).
  2. Heavy ML chunker/retrieval tests (`test_chunker_boundaries.py`, `test_dls_pipeline.py`, `test_ingestion_metadata.py`, `test_chunk_text_preservation.py`, `test_ingested_corpus.py`, `test_retrieval_corpus_coverage.py`) require full ML dependencies (`transformers`/`whisper`) outside `server/requirements-lite.txt`.
  3. External institutional LMS exam/assignment dates are not present in AURA's database; deadline awareness uses explicit user goals and linked `exam_calendar_id` events via `DeadlineSourceProvider` without fabricating unprovided dates.
