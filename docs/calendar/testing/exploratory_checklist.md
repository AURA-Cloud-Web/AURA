# Exploratory QA Checklist — AURA Calendar (Phases 1–4)

Legend: `PASS` = Verified working after fixes | `FIXED` = Failed before fixes, now verified passing | `PARTIAL` = Improved/mitigated with known constraint | `EXPECTED-SEC` = Intentional fail-closed security control | `NOT TESTED` = Requires OAuth consent / device push / future cron wait.

## 1. Frontend & Browser UI (`/`, `/login`, `/settings/calendar`)
- [x] **Unauthenticated route gating**: `/login` renders clean sign-in & guest entry; API routes return JSON 401 (`FRONTEND: 5/5 PASSED`, `step_55`–`step_57`).
- [x] **Empty-state composer layout**: Tightened padding/icon spacing in `EmptyState.tsx` and `ChatShell.tsx` so prompt pills no longer overlap the composer or install banner (`FIXED`, verified via Vitest + `type-check` + `lint`; desktop + responsive classes).
- [x] **Frontend proxy error unwrapping**: `aura/app/api/timetable/changes/route.ts` and `aura/app/api/admin/queries/route.ts` unwrap nested FastAPI JSON `{detail}` cleanly (`FIXED`, `aura/tests/qa-regressions.test.tsx`).
- [x] **Guest chat routing & quota headers**: Unauthenticated `POST /api/chat` for `"What is my timetable today?"` prompts `@dau.ac.in` Google sign-in instead of `"Academic Office"` (`FIXED`, live `200`, `SIGN_IN_REQUIRED`).
- [ ] **UI Google Calendar OAuth consent round-trip**: Live browser OAuth callback with Google consent screen not re-triggered to preserve owner (`202401243@dau.ac.in`) existing 18 synced events (`PARTIAL` — OAuth connect endpoint and CSRF/state validation verified via automated security suite + GET status).

## 2. Authentication, RBAC & Privacy (`server/api/`)
- [x] **Guest personal route denial**: 12 authenticated endpoints reject Guest & unauthenticated callers with HTTP 401 (`PASS`).
- [x] **Faculty-only route enforcement for students**: `PUT /calendar/availability/rules`, `POST /calendar/shared-events`, and booking `accept`/`approve`/`confirm` return `403` for students (`PASS`).
- [x] **Directory peer-student enumeration blocking**: `GET /calendar/directory/search?role=student` and `?q=202401243&role=all` hide peer students and strip `calendar_linked` / `has_write_scope` for students (`FIXED`, live `403` / `200`).
- [x] **Admin role bindings fail-closed behavior**: `ADM123` with empty `role_bindings` table returns `403` on `/admin/queries` (`EXPECTED-SEC`, SEC-08 RBAC).
- [x] **Non-UUID / missing override deletion**: `DELETE /timetable/me/changes/{override_id}` returns `404` on invalid UUID or non-existent row (`FIXED`, live `404`).

## 3. Timetable Agent & Read Flows (`timetable/agent.py`, `timetable/service.py`)
- [x] **Standard & Hinglish / typo timetable routing**: `"kal kya hai mera"`, `"when i am free"`, `"show my time table pls"`, `"my next lecture when"` route to `TimetableAgent` instead of ERP guardrail (`FIXED` in routing + NLU; live verified for `HINGLISH-01/02`, `HUMAN-006`; `HUMAN-002` confirmed routing into `TimetableAgent`).
- [x] **Explicit DD/MM/YYYY & DD-MM-YYYY date parsing**: `"Show my schedule on 15/12/2026."` resolves deterministically to Tuesday `2026-12-15` (`FIXED`, live `200`).
- [x] **Dirty SQL placeholder `.` filtering**: `course_code='.' AND course_name='.'` stripped in `service.py` so Friday timetable omits garbage rows (`FIXED`, live verified on `BFF-STU-02`).
- [x] **Upstream Groq 429 / `RAGPipelineError` degradation**: Upstream exhaustion returns `VLLM_TIMEOUT` ask-to-retry instead of false ERP grades/attendance refusal (`FIXED`, live observed during TPM burst).
- [x] **Capabilities discovery**: `"What can you help me with?"` returns AURA capabilities without Alumni/Placement RAG hallucination (`FIXED`, live `200` `0.81s`).

## 4. Phase 2–3 Goal Planning, Preferences & Confirmation Safety (`intent_extractor.py`, `planner_orchestrator.py`, `goal_engine.py`)
- [x] **Negative / zero / impossible duration rejection**: `-30 minutes`, `0 minutes`, `500 hours before tonight` return validation errors before DB insertion or unlinked calendar CTA (`FIXED`, live `DATE-018`, `DATE-019`, `BREAK-006`).
- [x] **Post-cancel `"Yes."` & `"Can I undo it?"` safety**: `task_store.get_latest_task_for_thread` surfaces recently cancelled task so post-cancel `"Yes."` does NOT re-execute or fall back into unrelated chat (`FIXED`, live verified `C1->C2->C3` & unit tests).
- [x] **Mid-flow goal resize**: `"Create a 2 hour study goal..."` -> `"Wait make it 1 hour instead."` revises existing plan from 2 sessions to 1 session (`FIXED`, live verified `T12->T13`).
- [x] **Standalone `"can you sync it"` clarification**: Clarifies sync intent cleanly instead of RAG failure (`FIXED`, live `HUMAN-009`).

## 5. Phase 4 Bookings, Common Slots, Shared Events & Policy Q&A
- [x] **Booking working-day & working-hour enforcement**: Sunday 11:00 (`POL-BOOK-SUN`) and Monday 21:00 (`POL-BOOK-LATE`) rejected (`422`) (`FIXED`, live verified).
- [x] **Concurrent booking idempotency race**: 3 concurrent `POST /calendar/bookings` calls with identical `idempotency_key` return a single shared `booking_id` (`FIXED`, live verified `[201, 201, 201]`).
- [x] **Common-slots date alias & completeness truthfulness**: Accepts `date_start`/`date_end`, rejects Feb 30 (`422` without Pydantic class leak), reports `completeness != "complete"` when unlinked, anonymizes peer warnings for students (`FIXED`, live verified; `COMMON-PEER-02` on linked user `202401243` stalls >60s if host lacks IPv6 route to `googleapis.com`).
- [x] **Booking & faculty workflow Q&A**: `FAC-04`, `POLICY-006`, `POLICY-007`, `POLICY-008`, `POLICY-012` return grounded policy & Availability Rules explanations (`FIXED`, live verified).

## 6. Concurrency, Rate Limits & Resilience
- [x] **Over-long history boundary**: `history` len > 20 cleanly returns `422` at FastAPI and `400` at Next.js BFF (`PASS`).
- [x] **Shared events RBAC & RSVP**: Faculty creates `201`, student blocked `403` on create/delete, student RSVP `200`, faculty delete `200` (`PASS`).
- [ ] **Real Google Calendar bidirectional sync & webhook push under dual-stack IPv6-broken network**: Documented latency/timeout finding when `requests` attempts `AF_INET6` first against `www.googleapis.com` (`PARTIAL` — IPv4 succeeds in `0.05s`, IPv6 times out in `3.01s`).
