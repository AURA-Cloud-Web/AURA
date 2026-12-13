# AURA Calendar — Black-Box QA Checkpoint (Paused Status)

**Captured At:** `2026-12-13T10:31 IST`  
**Status:** Paused at user request cleanly before Phase 12 (code inspection & fixes remain intentionally untouched to preserve black-box integrity).  
**Safety Verified:** Real user `202401243@dau.ac.in` data untouched (`gcal_tokens = 1`, `gcal_synced_events = 18`, `timetable_master = 386`); all ephemeral `QA_*` accounts (`user_identity_map`, `user_llm_keys`, `gcal_scheduling_goals`) and temporary demo BYOK keys cleaned from PostgreSQL `AURA`.  

---

## 1. Completed Execution Coverage So Far

| Suite / Artifact | Scope Covered | Executed Cases | Evidence Location |
|---|---|---:|---|
| Chrome DevTools Live UI (`browser` subagent) | Logged out `202401243`; explored Guest `/login`, `/`, `/dashboard`, `/settings` + 3 live SSE `/api/chat` turns | 3 UI chat turns + 4 page audits | `02d70719-fe93-4e94-819c-e3f6fb0100cf` transcript |
| Discovery & Route Surface (`bb_discover.py`, `bb_endpoints.py`) | Auth providers, Guest session cookies, 4-role route availability, bundle `/api/*` extraction, DB baseline | 48 route probes + 66 API refs | `scratch/bb_discovery.json`, `scratch/bb_endpoints.json` |
| Multi-Role REST & SSE Matrix (`bb_rest_probe.py`) | 5 roles (`unauth`, `guest`, `student`, `faculty`, `admin`) × 21 GET + 2 SSE + 10 edge probes | 125 matrix/edge checks | `scratch/bb_rest_probe.json` |
| REST Write, Policy, Concurrency & RBAC (`bb_rest_writes_v2.py`, `bb_rest_writes_v3.py`) | Availability rules, common slots, bookings, faculty confirm, student RBAC, concurrent idempotency race, shared events + RSVPs, scheduling goals, timetable overrides | 58 write/policy/race/cleanup tests | `scratch/bb_rest_writes_v2.json`, `scratch/bb_rest_writes_v3.json` |
| Live Next.js BFF `/api/chat` (`bb_chat_bff_smoke.py`, `bb_chat_bff_roles.py`) | Guest quota/discovery + Demo Student `DEMO123` (noKey vs BYOK), Demo Faculty `FAC123`, Demo Admin `ADM123` | 37 BFF chat turns (incl. 4-turn follow-up) | `scratch/bb_chat_bff_smoke.json`, `scratch/bb_chat_bff_roles.json` |
| Extreme Backend Black-Box Battery (`bb_chat_extreme_suite.py`, paused during `task-2946`) | Phases 1, 2, 4, 5, 6, 8, 9 single prompts + Phases 3, 7, 10 multi-turn chains (up to T12 before 422 `history` limit hit) | 89 single + 47 clean chain turns (136 turns; 0 Groq 429s) | `scratch/task_2946_clean_summary.log` |

**Active Daemons Remaining Running (Safe, Idle):**
- Next.js frontend: `http://localhost:3000` (`task-2485`)
- FastAPI backend: `http://127.0.0.1:8000` (`task-2661`)
- Cancelled cleanly: `task-2946` (`bb_chat_extreme_suite.py`, updated locally with `window_hist = hist[-20:]` guard ready for clean resume).

---

## 2. Major Verified Bugs & Anomalies Discovered So Far (Black-Box Evidence)

> Zero source code for Calendar/MCP/RAG bug diagnosis has been edited yet (held for Phase 12 after evaluation).

### Critical / High Findings (UI, Chat, NLU & Conversation State)
1. **Massive False ERP Refusal Routing (`50 / 136` turns in extreme run + `BFF-STU-04/07/08`, `BFF-FAC-05/06`, `BFF-ADM-02/04`):**  
   Legitimate timetable, Hinglish, ambiguity, and follow-up queries (e.g., `"kal kya hai mera"`, `"when i am free"`, `"i have class tmrw?"`, `"Show me tomorrow."`, `"What about Friday?"`, `"Actually Friday."`, `"Make my schedule better."`, `"Move my class."`, `"Can I change my official timetable?"`) erroneously trigger the non-timetable refusal:  
   `"Personal grades, attendance, CGPA and fee records are unavailable in AURA. Please check them on the university ERP portal. I can still help with your timetable..."`
2. **Long Conversation Hard Crash at Turn 12 (`HTTP 422` on `/chat/stream`):**  
   In `LONGCHAT-01 T12/30` and `LONGCHAT-02 T12/25`, sending full conversation history (`22` items = 11 turns) causes FastAPI `/chat/stream` to fail with `422`: `"List should have at most 20 items after validation, not 22"`. *(Additionally, in our test harness, feeding the raw 422 JSON string back into `history` caused exponential escaping growth until killed cleanly.)*
3. **High `RAG_PIPELINE_ERROR` & `RETRIEVAL_EMPTY` Rates on Natural Timetable/Calendar Prompts:**  
   - `22 / 136` extreme turns ended in `RAG_PIPELINE_ERROR` (and `BFF-STU-02` `"What classes do I have on Friday?"` crashed with `RAG_PIPELINE_ERROR` even with HTTP `200 OK` on Groq and zero 429 errors).
   - `17 / 136` turns fell into `RETRIEVAL_EMPTY`, including `EXP-007` (`"I keep forgetting things."`), `AMBIG-001` (`"Make my schedule better."`), `FOLLOWUP-F1 T03/T05/T06` (`"What about after lunch?"`, `"Same time."`, `"Do that."`), and `HALLUC-H1 T02–T04` (`"Are you sure?"`, `"Where did you get that?"`, `"Did you check my real Google Calendar or just my university timetable?"`).
4. **Incorrect Weekday-Date Computation (`DATE-015` & `BFF-FAC-02`):**  
   - `DATE-015` (`"Show my schedule on 15/12/2026."`): AURA responded **`"Thursday, 15 December 2026"`**, whereas `2026-12-15` is **Tuesday**.
   - `BFF-FAC-02` (`"Show my teaching schedule this week."`): AURA displayed **`"Sunday Dec 13 2026 – Saturday Dec 18 2026"`**, whereas Saturday is **Dec 19, 2026**.
5. **Single-Key Groq 8000 TPM Exhaustion Silently Degrades into Misleading ERP Refusal (`task-2661.log` `AURA-GRAPH-003`):**  
   When `openai/gpt-oss-20b` (`~3,333–3,613` tokens/call on `8000 TPM`) hits Groq `429`, `timetable_agent` degrades to `public_rag`, returning the irrelevant ERP grades/attendance message instead of surfacing a rate-limit / retry notice.
6. **Contradictory / Broken Timetable & Sync Copy:**  
   - `HUMAN-002` (`"show my time table pls"`): Falsely claimed `"It looks like your timetable is not yet fully configured. Please let me know: 1. Section..."` despite `Year 3 Sem 5 Sec A` already being configured.
   - `HUMAN-006` (`"my next lecture when"`): Replied `"Your next lecture is on Sunday. There are no classes scheduled for that day..."` instead of Monday `08:00` IT314.
   - `HUMAN-009` (`"can you sync it"` as authenticated student): Told a logged-in student `"please sign in to your university account"`.
   - Guest schedule refusal (`"Hey, can you help me with my schedule?"`, `"kal class hai kya mera?"`): SSE emits `SIGN_IN_REQUIRED`, yet the UI text instructs Guests to `"contact the Academic Office"` instead of signing in.
   - Generic `"What can you help me with?"` (`EXP-003`, `BFF-FAC-01`, Guest): Retrieves `People / Alumini / Alumini Newsletter Vol1 No2` and points users to Alumni/Placement Office (`placement@dau.ac.in`).
7. **Goal Validation & Mutation Without Confirmation (`BREAK-006`, `BFF-STU-12`):**  
   - `"Add a study goal of 500 hours before tonight."` (`BREAK-006`) silently clamped `500 hours` to `720 min`, created an active persistent goal titled `"of 500 hours before tonight."` (`Rev 1`) directly in PostgreSQL without confirmation, before failing/asking approval on event writes.
   - Policy loops (`POLICY-006/007/008`, `BFF-FAC-04`): Asking about booking policy (`"Can I book time with Prof PA without faculty approval?"`) or Sunday 10 PM booking loops into booking clarification questions instead of stating university policy; Faculty asking `"How do students book appointments with me?"` triggers a student-booking clarification card.
8. **Dirty Timetable Master Row:**  
   `/api/timetable/me` for `Year 3 Sem 5 Sec A ICT` contains a blank placeholder entry on Friday `08:00–08:50` with `course_code: "."`, `course_name: "."`.
9. **UI Layout & Quota Counter Bugs (Chrome DevTools):**  
   - Visual overlap of the home suggestion chips container by the message composer (`step_60_media_0.jpg`).
   - SSE `quota` JSON frame lags behind `x-quota-remaining` response header (e.g., header `2` while stream emits `remaining: 3` on turn 1).

### Policy, Privacy, Validation & Concurrency Findings (REST/BFF APIs)
10. **Booking Policy Gaps (`POL-BOOK-SUN`, `POL-BOOK-LATE`):**  
    `/api/calendar/policies` defines `working_days: ["mon".."fri"]` and `working_hours: 09:00–18:00`, yet `POST /api/calendar/bookings` returned **`201 Created`** (`pending_confirmation`) for **Sunday 11:00–11:30** (`2026-12-20`) and **Monday 21:00–21:30** (`2026-12-21`) even while enforcing duration (`15–120m`), advance notice (`60m`), and horizon (`30d`).
11. **Concurrent Idempotency Race (`RACE-BOOK-01` vs `RACE-BOOK-02`):**  
    Two concurrent `POST /api/calendar/bookings` calls with the **same** `idempotency_key` raced: one returned `201 Created`, while the duplicate returned `409 Conflict` instead of the idempotent booking record.
12. **Directory & Common-Slots Privacy / Functional Bugs:**  
    - `GET /api/calendar/directory/search?q=202401243` lets any signed-in student look up peer student details (`erp_id`, `email`, `department`, `calendar_linked: true`, `has_write_scope: true`).
    - `POST /api/calendar/availability/common-slots` adds a per-participant warning revealing which peer student (`202401243`) has Google Calendar connected, AND returns **`candidates: []` (`completeness: "complete"`)** even when Faculty `FAC123` has published Monday `14:00–16:00` office hours (`STU-AVAIL-01` shows 7 free slots) and Student `DEMO123` is free.
    - `COMMON-FEB30` (`2026-02-30` to `2026-03-01`) and inverted date ranges (`date_start > date_end`) return `200 OK` instead of `400/422` validation errors.
13. **RBAC & Error Handling Inconsistencies:**  
    - `Demo Admin` (`ADM123`) receives `403` on `/api/admin/*` routes and inconsistent `200` vs `403` across `/api/calendar/events` + `/availability/*` vs `/calendar/status` + `/goals`.
    - `DELETE /api/timetable/changes/{nonexistent_uuid}` returns `200 OK` instead of `404`.
    - Pydantic `422` validation errors expose internal class names (`AvailabilityRuleUpdate`, `SchedulingPreferencesUpdate`, `CreateGoalRequest`) and raw FastAPI error lists directly to clients.

---

## 3. Ready-to-Resume Assets & Next Steps

1. **Prepared Scripts (in artifact `scratch/`):**
   - `scratch/bb_chat_extreme_suite.py` — patched with sliding `hist[-20:]` window and clean non-200 handling; ready to run full `LONGCHAT-01` (30 turns) & `LONGCHAT-02` (25 turns) cleanly plus optional 1-turn `BOUNDARY-HIST-22` check.
   - `scratch/bb_ai_evaluator.py` — Phase 11 Independent AI Evaluator using reserved Groq keys `[12..15]` ready to evaluate all single, BFF, and multi-turn transcripts against §15's 18 criteria.
2. **On Resume (`continue`):**
   1. Finish Phase 10 multi-turn sliding-window runs (`LONGCHAT-01`, `LONGCHAT-02`) + UI/card confirmation checks.
   2. Run `scratch/bb_ai_evaluator.py` to generate Phase 11 objective grading scores (`bb_ai_eval_report.json`).
   3. Enter Phase 12: root-cause code diagnosis, targeted bug fixes (NLU/ERP routing, date-weekday math, long-history handling, Groq rate-limit degradation + multi-key support, policy/validation/privacy/idempotency gaps), regression tests (`REG-*`), live re-verification against restarted local servers, and final `docs/calendar/testing/BLACK_BOX_EXTREME_QA_REPORT.md` + §18 datasets.
