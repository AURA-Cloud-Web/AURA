# Semantic Query Normalization for AURA Calendar & Timetable — Implementation & Evaluation Report

> **Branch:** `meet/calendar-phase1`  
> **Reference Spec:** [`docs/calendar/Query Normalization.md`](file:///Users/meetvirugama/AURA/docs/calendar/Query%20Normalization.md) (Sections 1–14)  
> **Scope:** Non-breaking hybrid deterministic-first + LLM semantic query normalization layer (`calendar_query_normalizer.py`) integrated across `AuraChatGraph`, `TimetableAgent`, `planner_orchestrator`, and `intent_extractor`, reusing existing Groq/Gemini `InferenceRouter` infrastructure, preserving all auth/RBAC/confirmation/date-time invariants, and verified via Section 11 unit/integration suites and Section 12 offline & bounded live evaluations.

---

## 1. Current Intent Extractor Architecture Analysis (Pre-Normalization Baseline)

Prior to this enhancement, Calendar and Timetable query understanding in AURA was split across three sequential regex- and LLM-gated layers:

1. **HTTP / Context Entry (`server/api/routes/chat_routes.py`)**: `POST /chat` and `POST /chat/stream` load user BYOK keys (`user_llm_keys.load_keys`), bind them via `llm_context.bind_user_keys`, initialize `QueryDiagnostics` + `model_call_budget`, and invoke `AuraChatGraph.chat(...)`.
2. **LangGraph Routing & Deterministic Regex Gates (`server/rag/pipeline/aura_chat_graph.py` & `server/rag/pipeline/timetable/agent.py`)**:
   - In default mode (`AURA_UNIFIED_PLANNER=false`), `AuraChatGraph._build_graph` runs:
     `greeting_check` → `safety_guardrail` → `wellness_check` → `understand` → `profile_fast_path` → `timetable_read` → `personal_tools` → `classify` → `guest_gate` → `strict_guardrail` → `personal_data` → `public_rag` → `generate` → `END`.
   - In unified mode (`AURA_UNIFIED_PLANNER=true`), `greeting_check` routes into `plan_turn`, which classifies safety + intent (`personal` / `timetable` / `public_rag`) in a single planner pass.
   - `_n_safety_guardrail` and `_n_wellness_check` only skipped LLM classification if `_is_low_risk_timetable_sync_turn` or `_is_calendar_workflow_turn` matched exact regexes (`_CALENDAR_CONNECT_RE`, `_PHASE2_INTENT_RE`, `_required_calendar_tool`) or `_has_pending_phase2_task_for_turn` detected an active thread task.
   - `_n_timetable_read` (`_timetable_read_single`) matched strictly via `is_own_timetable_query` (`_OWN_SCHEDULE_PAT`), `is_own_timetable_followup` (`_FOLLOWUP_SCHEDULE_TURN_RE` + `_FOLLOWUP_SCHEDULE_CTX_RE`), and `is_cohort_timetable_query` (`_TIMETABLE_WORD_PAT` + `PUBLIC_PROGRAMME_OVERRIDE_PAT` / `_SECTION_PAT`).
   - `_n_personal_tools` (`_personal_tools_single`) matched strictly via `_should_route_to_phase2`, `_required_calendar_tool`, `_is_calendar_connect_intent`, `_is_calendar_unsync_intent`, `_is_timetable_edit_intent`, and `_is_timetable_edit_confirmation`.
3. **Structured Phase 2–4 Intent Extractor (`server/rag/pipeline/timetable/intent_extractor.py`)**:
   - Invoked **only** after `_should_route_to_phase2` already accepted the query in `_n_personal_tools` → `TimetableAgent.run` → `planner_orchestrator.run_phase2_calendar_turn`.
   - `extract_calendar_intent` calls `InferenceRouter.call_with_rotation(..., utility=True)` with JSON mode, coerces aliases via `_coerce_llm_intent_payload`, validates `ExtractedIntent` (Pydantic v2), and runs `_apply_deterministic_guards` (`_MASS_DELETE_RE`, `_DURATION_HINT_RE`, `_DATE_HINT_RE`, ambiguous 12h clock checks, active-task confirm/cancel shortcuts). On transport or schema failure, it degrades immediately to `_deterministic_fallback_intent`.

```mermaid
flowchart TD
    Q["User Query + History + Identity"] --> GC["_n_greeting_check"]
    GC -->|"Not greeting"| SG["_n_safety_guardrail<br/>(skips only if deterministic calendar/sync regex)"]
    SG -->|"OFF_TOPIC"| OT["OFF_TOPIC_RESPONSE (short-circuit)"]
    SG -->|"SAFE"| WC["_n_wellness_check"]
    WC --> UN["_n_understand"]
    UN --> PF["_n_profile_fast_path"]
    PF --> TR["_n_timetable_read<br/>Regex: is_own_timetable_query / followup / cohort"]
    TR -->|"Matched"| TA1["TimetableAgent (SCOPE_PERSONAL / PUBLIC_TIMETABLE)"]
    TR -->|"Unmatched (typos, synonyms, Hinglish)"| PT["_n_personal_tools<br/>Regex: _should_route_to_phase2 / _required_calendar_tool / edit"]
    PT -->|"Matched Phase 2–4"| PO["planner_orchestrator → intent_extractor.extract_calendar_intent"]
    PT -->|"Matched Phase 1"| TA2["_run_calendar_tool / TimetableAgent(SCOPE_PERSONAL_ACTIONS)"]
    PT -->|"Unmatched (fell through!)"| CL["_n_classify (PersonalQueryClassifier)"]
    CL -->|"PERSONAL"| PD["_n_personal_data → ERP unavailable boilerplate"]
    CL -->|"PUBLIC"| PR["_n_public_rag → RetrievalPipeline (empty/unrelated)"]
```

---

## 2. Existing Supported Intent Catalog

Grounded directly in `planning_schemas.py` (`CalendarIntentType`, `ActionType`), `tool_registry.py`, `calendar_mcp_client.py`, `agent.py`, `intent_extractor.py`, `planner_orchestrator.py`, and `calendar_query_normalizer.py` (`NormalizedIntentType` / `SUPPORTED_INTENT_CATALOG`), AURA supports **33 actionable intents** plus **2 safe terminal states** (`NEEDS_CLARIFICATION`, `UNKNOWN_INTENT`) = **35 closed enum values**:

| Standardized Intent | Domain | Backend Execution Target | Required Entities / Preconditions | Optional Entities | Role / Confirmation / Policy Rules |
|---|---|---|---|---|---|
| `GET_MY_SCHEDULE` | `timetable` | `TimetableAgent` (`get_my_timetable` / `get_my_teaching_schedule` / `check_my_schedule`) or Phase 2 read plan | Authenticated (`student` or `faculty`) | `date`, `date_range_start`, `date_range_end`, `time`, `course_name_or_code` | Guest → `@dau.ac.in` sign-in prompt; Read-only |
| `GET_NEXT_CLASS` | `timetable` | `TimetableAgent` (`get_my_timetable` / `get_my_teaching_schedule`) | Authenticated (`student` or `faculty`) | `date` (defaults IST today) | Uses IST `_current_context_message` |
| `GET_COHORT_TIMETABLE` | `timetable` | `TimetableAgent(SCOPE_PUBLIC_TIMETABLE)` → `get_cohort_timetable` | Named cohort (`cohort_program` / `cohort_branch` / `cohort_year` / `cohort_sem` / `cohort_sec`) | `cohort_year`, `cohort_sem`, `cohort_sec`, `cohort_branch`, `cohort_program` | Allowed for student/faculty; falls back to RAG if missing |
| `FIND_FREE_TIME` | `both` | `planner_orchestrator` → `plan_builder` → `slot_engine.find_free_slots` | `duration_minutes` (5–720) AND (`date` or `date_range_start`) | `time`, `time_end`, `slot_filter_period`, `ignore_saved_preferences` | Read-only; never invents missing dates/durations |
| `CHECK_CONFLICTS` | `both` | `planner_orchestrator` → `slot_engine.detect_conflicts` / `check_my_schedule` | Authenticated (`student` or `faculty`) | `date`, `date_range_start`, `date_range_end`, `time`, `duration_minutes` | Read-only |
| `CREATE_STUDY_PLAN` | `both` | `planner_orchestrator` → `plan_builder` → `CREATE_CALENDAR_EVENT` | `event_name` / `course_name_or_code`, `duration_minutes`, (`session_count` or `date_range_end`) | `date_range_start`, `date_range_end`, `session_count`, `save_to_google_calendar` | Student only for writes; confirmation + GCal write scope |
| `SCHEDULE_STUDY_SESSION` | `calendar` | `planner_orchestrator` → `CREATE_CALENDAR_EVENT` | `event_name`, `duration_minutes` (or explicit start–end window) | `date`, `time`, `time_end`, `save_to_google_calendar` | Student only; conflict check + confirmation required |
| `MULTI_STEP_SCHEDULING` | `calendar` | `planner_orchestrator` (plan modification / confirmation / show plan) | Active pending `TaskRecord` | `followup_action`, `target_reference`, `date`, `time` | Confirmation evaluated on `raw_query` |
| `RESCHEDULE_EVENT` | `calendar` | `planner_orchestrator` → `UPDATE_CALENDAR_EVENT` | `target_reference` / `event_name` (if ambiguous/missing → clarify) | `new_date`, `new_start_time`, `duration_minutes` | Student only; ambiguous 12h time clarifies AM vs PM |
| `CANCEL_EVENT` | `calendar` | `planner_orchestrator` → `DELETE_CALENDAR_EVENT` (or cancel active plan) | Specific `target_reference` / `event_name` or active plan | `date` | Bulk deletion (`"Delete everything"`) → `UNKNOWN_INTENT` |
| `CREATE_REMINDER` | `calendar` | `planner_orchestrator` → `CREATE_REMINDER_EVENT` | `event_name`, `date`, `time` | `duration_minutes` | Student only; confirmation required |
| `CONNECT_CALENDAR` | `calendar` | `_personal_tools_single` → `/settings/calendar` CTA | Authenticated `student` | — | Deterministic CTA, no LLM/MCP call |
| `CALENDAR_STATUS` | `calendar` | `TimetableAgent._run_calendar_tool("calendar_status")` | Authenticated `student` | — | Read-only |
| `SYNC_TIMETABLE` | `both` | `sync_timetable_to_calendar` / `preview_timetable_sync` | Authenticated `student`; bare `"sync it"` without context clarifies | — | Never bypasses GCal link check |
| `UNSYNC_TIMETABLE` | `both` | `_personal_tools_single` confirmation → `unsync_timetable_from_calendar` | Authenticated `student` | — | First turn always prompts confirmation |
| `UPDATE_TIMETABLE` | `timetable` | `TimetableAgent(SCOPE_PERSONAL_ACTIONS)` → `update_my_timetable` | `timetable_edit_kind` (`add` / `replace` / `remove`), class/day/time | `course_name_or_code`, `slot_filter_day`, `time`, `time_end` | Student personal override only; official timetable immutable |
| `UNDO_TIMETABLE_CHANGE` | `timetable` | `TimetableAgent(SCOPE_PERSONAL_ACTIONS)` → `undo_timetable_change` | Authenticated `student` | `target_reference` | Reverts personal override only |
| `MANAGE_ELECTIVES` | `timetable` | `TimetableAgent` → `get_available_electives` / `save_my_elective_selections` | Authenticated `student` | `course_name_or_code` | Saving selections is confirmation-gated |
| `SET_COHORT` | `timetable` | `TimetableAgent(SCOPE_PERSONAL_ACTIONS)` → `set_my_cohort` | Authenticated `student`; `cohort_year` / `cohort_sem` / `cohort_sec` | `cohort_year`, `cohort_sem`, `cohort_sec` | Confirmation-gated |
| `MANAGE_PREFERENCES` | `calendar` | `planner_orchestrator._handle_phase3_intent` → `preference_service` | Authenticated user | `target_reference` (`view` / `reset` / `reset_learned`) | Allowlisted preference keys only |
| `CONFIGURE_AUTOMATION` | `calendar` | `planner_orchestrator._handle_phase3_intent` → `preference_service` | Authenticated user | `target_reference` (`show` / `disable` / `set`) | Level 3 gated by server config |
| `CREATE_GOAL` | `calendar` | `planner_orchestrator._handle_phase3_intent` → `goal_engine` | `duration_minutes` (15–20000) or `session_count` | `event_name`, `date`, `date_range_end` | Student only; approval required (`eff_level < 2`) |
| `MANAGE_GOAL` | `calendar` | `planner_orchestrator._handle_phase3_intent` → `goal_store` / `goal_engine` | `goal_action` (`status`/`pause`/`resume`/`cancel`/`update`/`approve`/`reject`) | `goal_ref`, `date`, `duration_minutes` | Student only; uniquely resolves goal or clarifies |
| `REPLAN_GOAL` | `calendar` | `planner_orchestrator._handle_phase3_intent` → `goal_engine.replan_goal` | Authenticated `student` | `goal_ref` | Student only |
| `OPTIMIZE_SCHEDULE` | `both` | `planner_orchestrator._handle_phase3_intent` → `analyze_schedule_optimization` | Authenticated user | `date_range_start`, `date_range_end` | Read-only schedule health & workload recommendations |
| `FIND_FACULTY_AVAILABILITY` | `calendar` | `planner_orchestrator._handle_phase4_intent` → `availability_service` | `faculty_query` | `date`, `slot_filter_day`, `slot_filter_period`, `duration_minutes` | Privacy-stripped Free/Busy office-hour slots |
| `BOOK_APPOINTMENT` | `calendar` | `planner_orchestrator._handle_phase4_intent` → `booking_service` | `faculty_query` | `date`, `time`, `slot_filter_day`, `slot_filter_period`, `duration_minutes`, `selected_slot_index` | Policy working hours & faculty approval preserved; confirmation required |
| `FIND_COMMON_SLOTS` | `calendar` | `planner_orchestrator._handle_phase4_intent` → `availability_service` | `participant_queries` (`>= 1`) | `date_range_start`, `date_range_end`, `duration_minutes`, `slot_filter_day`, `slot_filter_period` | Privacy-safe opaque busy spans |
| `SCHEDULE_GROUP_MEETING` | `calendar` | `planner_orchestrator._handle_phase4_intent` → `CREATE_GROUP_MEETING` | `participant_queries` | `date`, `time`, `duration_minutes`, `event_name` | Confirmation required |
| `MANAGE_APPOINTMENT` | `calendar` | `planner_orchestrator._handle_phase4_intent` → `booking_service` | `booking_action` (`status` / `confirm` / `reschedule` / `cancel`) | `appointment_id`, `faculty_query`, `new_date`, `new_start_time` | Cutoff & confirmation rules preserved |
| `MANAGE_FACULTY_AVAILABILITY` | `calendar` | `planner_orchestrator._handle_phase4_intent` | Authenticated `faculty` | `slot_filter_day`, `time`, `duration_minutes` | Faculty only |
| `LIST_SHARED_EVENTS` | `calendar` | `planner_orchestrator._handle_phase4_intent` → `shared_events_service` | Authenticated user | `target_reference` | Visibility-filtered shared campus events / RSVP |
| `CREATE_SHARED_EVENT` | `calendar` | `planner_orchestrator._handle_phase4_intent` → `shared_events_service` | Faculty or Admin + `event_name` | `date`, `time`, `duration_minutes` | **Faculty/Admin only** (students rejected) |
| `NEEDS_CLARIFICATION` | `unknown` | Return `clarification_question` without executing tools | Ambiguous referent (`"Move it"`), bare `"Yes"`, ambiguous 12h time (`"to 5"`), or missing fields | `missing_fields`, `clarification_question` | Never executes tools |
| `UNKNOWN_INTENT` | `unknown` / `non_calendar` | Safe `UNSUPPORTED_REQUEST` refusal or `non_calendar` fallthrough | Unsupported ops (room booking, official timetable edits, bulk deletion, other student's calendar) or non-calendar | `reason` | Never invents tools or operations |

---

## 3. Identified Limitations in the Legacy Pipeline

Inspecting `aura_chat_graph.py`, `agent.py`, and `intent_extractor.py` revealed five structural failure modes:

1. **Upstream Regex Gatekeeping Blocked `intent_extractor.py` from Ever Running**: Although `intent_extractor.py` already used an LLM for Phase 2–4 extraction, `_n_timetable_read` and `_n_personal_tools` only reached it when deterministic regexes (`_OWN_SCHEDULE_PAT`, `_PHASE2_INTENT_RE`, `_CALENDAR_CONNECT_RE`, `_TIMETABLE_EDIT_RE`) matched first. Queries with typos or unfamiliar phrasing never reached `TimetableAgent` or `planner_orchestrator`.
2. **Spelling Sensitivity**: Common or unseen typos such as `"Show my calender"`, `"Show tommorow's time table"`, `"When is my next lectur?"`, `"Add a meetng"`, `"Show my schedual"`, `"reschedul my apointment"`, and `"cancell my remnder"` failed regex boundaries (`\bschedule\b`, `\bcalendar\b`, `\blecture\b`).
3. **Synonym, Conversational, Abbreviation & Hinglish Gaps**: Queries like `"Tell me my academic plan for today"`, `"Show me today's stuff"`, `"When do I get a break?"`, `"Do I have anything tomorrow?"`, `"tmrw cls"`, `"Export my class routine to Google Calendar"`, and `"kal kya hai mera"` (outside narrow regex arms) missed deterministic routing.
4. **False `OFF_TOPIC` Short-Circuits & ERP/RAG Misclassification**: Unrecognized calendar/timetable queries were frequently flagged as `Verdict.OFF_TOPIC` by `_n_safety_guardrail` (returning `OFF_TOPIC_RESPONSE`) or fell through `_n_personal_tools` into `_n_classify`, where `PersonalQueryClassifier` labeled them `PERSONAL` (emitting `"Personal grades, attendance, CGPA and fee records are unavailable in AURA..."`) or `PUBLIC` (failing in RAG retrieval).
5. **Conservative Fallback Loss**: Inside `intent_extractor.extract_calendar_intent`, when primary extraction returned `CLARIFICATION_REQUIRED` on noisy conversational queries, `_deterministic_fallback_intent` could not recover semantics.

---

## 4. New Hybrid Normalization Architecture

The new design adds `CalendarQueryNormalizer` as a **hybrid deterministic-first + plausibility-gated** layer inside `_n_timetable_read` and `_n_personal_tools` (and `_n_plan_turn` when `AURA_UNIFIED_PLANNER=true`), with `OFF_TOPIC` deferral in `_n_safety_guardrail`.

```mermaid
flowchart TD
    Q["User Query + History + Active Task + Identity"] --> GC["_n_greeting_check"]
    GC --> SG["_n_safety_guardrail<br/>(Explicit privacy & UNSAFE always block immediately)"]
    SG -->|"OFF_TOPIC & NOT jailbreak &<br/>is_calendar_or_timetable_candidate()"| DEF["Defer OFF_TOPIC<br/>state['calendar_off_topic_deferred'] = True"]
    SG -->|"OFF_TOPIC (non-calendar or jailbreak)"| OT["Return OFF_TOPIC_RESPONSE"]
    SG -->|"SAFE"| WC["_n_wellness_check (tight existing bypass only)"]
    DEF --> WC
    WC --> UN["_n_understand"] --> PF["_n_profile_fast_path"]
    PF --> TR["_n_timetable_read"]

    subgraph HYBRID ["Hybrid Calendar / Timetable Dispatch (Memoized once per turn in AuraState)"]
        TR --> FP1{"Step 1: Deterministic Fast-Path<br/>(is_own_timetable_query / followup / cohort /<br/>_should_route_to_phase2 / calendar / edit)"}
        FP1 -->|"Matched (0 extra LLM calls)"| EXEC1["Existing TimetableAgent / Orchestrator"]
        FP1 -->|"Unmatched"| GATE{"Step 2: Domain Plausibility Gate<br/>is_calendar_or_timetable_candidate()"}
        GATE -->|"False (CGPA, fees, hostel, syllabus, clubs, weather)"| RESTORE1["Restore deferred OFF_TOPIC if set,<br/>else fall through to _n_classify → RAG/ERP"]
        GATE -->|"True"| NORM["Step 3: CalendarQueryNormalizer.normalize()<br/>1. Deterministic Pre-Guards<br/>2. Thread-safe LRU+TTL Cache<br/>3. InferenceRouter(utility=True)<br/>4. Pydantic + Catalog + Anti-Hallucination Post-Guards"]
        NORM -->|"non_calendar or degraded"| RESTORE2["Restore deferred OFF_TOPIC if set,<br/>else fall through to _n_classify"]
        NORM -->|"UNKNOWN_INTENT (unsupported op)"| UNSUP["Safe UNSUPPORTED refusal<br/>(no tool execution)"]
        NORM -->|"NEEDS_CLARIFICATION"| CLAR["Guest gate if guest, else<br/>return clarification_question"]
        NORM -->|"GET_MY_SCHEDULE / GET_NEXT_CLASS /<br/>GET_COHORT_TIMETABLE"| TA["Guest/role gate → TimetableAgent.run<br/>(query=normalized_query, raw_query=query, normalized_intent=norm)"]
        NORM -->|"Phase 1–4 Action"| PT["_n_personal_tools<br/>Guest/role/confirm gates → CTA / _run_calendar_tool /<br/>planner_orchestrator (via extracted_intent_from_normalized)"]
    end
```

### 4.1 `NormalizedCalendarQuery` & Supporting Schemas (`calendar_query_normalizer.py`)

- `NormalizedIntentType(str, Enum)`: Closed 35-value catalog (`33` actionable intents + `NEEDS_CLARIFICATION` + `UNKNOWN_INTENT`).
- `NormalizedEntities(BaseModel)` (`extra="ignore"`): Typed fields (`date`, `date_range_start`, `date_range_end`, `time`, `time_end`, `new_date`, `new_start_time`, `duration_minutes` `[5..20000]`, `session_count` `[1..200]`, `event_name`, `course_name_or_code`, `faculty_query`, `participant_queries`, `appointment_id`, `goal_ref`, `goal_action`, `booking_action`, `timetable_edit_kind`, `cohort_program`, `cohort_branch`, `cohort_year` `[1..6]`, `cohort_sem` `[1..12]`, `cohort_sec`, `slot_filter_day`, `slot_filter_period`, `selected_slot_index` `[>=0]`, `save_to_google_calendar`, `ignore_saved_preferences`, `followup_action`, `target_reference`).
- `NormalizationRequest(BaseModel)`: `original_query`, `role`, `history`, `active_task_summary`, `now_ist`.
- `NormalizedCalendarQuery(BaseModel)` (`extra="forbid"`): `domain`, `intent`, `normalized_query`, `entities`, `needs_clarification`, `clarification_question`, `reason`, `missing_fields`, `confidence` `[0.0..1.0]`, `original_query`, `source` (`"deterministic"|"llm"|"cache"|"fallback"`), `provider`, `latency_ms`, `cache_hit`, `degraded`, `error_reason`.
- `NormalizerMetrics`: Thread-safe counters (`total_calls`, `llm_calls`, `cache_hits`, `degraded_failures`, `total_latency_ms`, `avg_latency_ms`, `cache_hit_rate`, `prompt_tokens`, `completion_tokens`).

### 4.2 Domain Plausibility Gate (`is_calendar_or_timetable_candidate`)

Isolates Calendar & Timetable from all unrelated AURA domains before any LLM call:
- **Hard Exclusions** (returns `False` unless a pending active Phase 2 task claims the turn):
  - Non-calendar AURA markers: `cgpa`, `gpa`, `cpi`, `grades`, `attendance`, `fee`, `fees`, `fee schedule`, `hostel`, `admissions`, `placements`, `scholarships`, `convener(s)`, `anti-ragging`, `curriculum`, `syllabus`, `prerequisites`, `transcripts`, `library hours`, `academic calendar`, `exam schedule`, `exam timetable`, `winter/summer/semester break`, `vacations`.
  - University exam PDF markers (`mid-sem`, `end-sem`) unless paired with personal study/calendar cues (`study plan`, `schedule`, `free time`, `google calendar`).
  - Club queries (`club`) unless paired with scheduling cues (`meeting`, `event`, `calendar`, `schedule`, `workshop`, `seminar`).
  - Empty queries, greetings (`is_greeting_or_meta`), and bare confirmations (`"Yes"`, `"Ok"`, `"Confirm"`) lacking confirmation context in recent history or an active task.
- **Inclusions** (when not excluded):
  - `folder_plan["intent"] == "timetable"` or pending `active_task`.
  - `_CALENDAR_INCLUSION_CUES_RE` (calendar/timetable words, common typos `calender`/`schedual`/`lectur`/`meetng`/`tommorow`, abbreviations `tmrw`/`cls`/`acad`, Hinglish `kal`/`aaj`/`kab`/`mera`, `"what's next"`, `"after <hour>"`, `"break"` with schedule verbs).
  - `_CORE_CALENDAR_STEMS_RE` and bounded Levenshtein fuzzy token matcher (`_levenshtein <= 2` on tokens `>= 5` chars against `_FUZZY_TARGETS`, guarded by `_FUZZY_FALSE_FRIENDS` such as `"feeling"`, `"section"`, `"election"`, `"weather"`, `"letter"`).
  - `_UNSUPPORTED_CANDIDATE_RE` (room booking, official timetable edits, bulk lecture deletion, accessing another student's calendar) so the normalizer explicitly emits a safe `UNKNOWN_INTENT` refusal.
  - Contextual anaphora (`"move it"`, `"delete that"`, `"do that again"`, `"the next one"`) when recent history (`<= 4` turns) contains calendar context.

### 4.3 Validation, Security & Anti-Hallucination Guards

1. **Prompt Injection Neutralization**: `_sanitize_delimiters` replaces injected `<query>`, `<conversation_history>`, `<active_task>` tags with `[tag]`; recent history is capped at `<= 4` turns (`<= 400` chars each), active task summary at `<= 800` chars.
2. **Closed Catalog & Arbitrary Tool Rejection**: Rejects LLM payloads containing `"tool"`, `"tool_name"`, `"function"`, or `"action_type"` (`reason="arbitrary_tool_rejected"`), and coerces any `intent` outside `NormalizedIntentType` to `UNKNOWN_INTENT` (`reason="unsupported_or_unknown_intent"`). Never exposes `erp_id` or `confirm` in schemas.
3. **Deterministic Pre-Guards** (`_apply_deterministic_pre_guards`, 0 LLM calls):
   - Empty query → `NEEDS_CLARIFICATION` (`empty_query`).
   - Unsupported ops (`_check_unsupported_reason`: bulk delete excluding `UNSYNC_TIMETABLE`, official university timetable edit, classroom/venue booking, other student's private calendar) → `UNKNOWN_INTENT` with explicit `reason`.
   - Bare `"Yes"` / `"Confirm"` without pending task or confirmation prompt → `NEEDS_CLARIFICATION` (`no_pending_confirmation`).
   - Ambiguous anaphora (`"Move it"`, `"Delete that"`, `"Show me the next one"`, `"Do that again"`) without resolvable referent → `NEEDS_CLARIFICATION` (`ambiguous_anaphora`).
4. **Anti-Hallucination Post-Guards** (`_validate_and_post_guard`):
   - Strips LLM-invented `duration_minutes` when `_DURATION_HINT_RE` does not match `cleaned_query`, and clears invented `date`/`date_range_*` on `FIND_FREE_TIME` when `_DATE_HINT_RE` does not match.
   - Clears `event_name` and forces `needs_clarification=True` on vague `"Schedule/Add/Create something..."` (`_VAGUE_TARGET_RE`).
   - Detects unqualified 12h clock times (`_detect_ambiguous_12h_hour`, e.g., `"Shift my event to 5"`, `"Am I free after 3?"`) and clears guessed `time`/`new_start_time`, forcing AM vs PM clarification (`"Did you mean 5:00 AM or 5:00 PM?"`).
   - Forces `needs_clarification=True` (`low_confidence`) whenever `confidence < 0.55` on an actionable intent.

### 4.4 Bounded Thread-Safe LRU + TTL Cache

- Implemented with `threading.Lock` + `OrderedDict` (`AURA_CALENDAR_NORM_CACHE_SIZE=256`, `AURA_CALENDAR_NORM_CACHE_TTL=300` seconds).
- Cache key is `sha256` over `(casefolded whitespace-collapsed query, role, ist_date, has_active + intent/status, sha256 of last <= 4 turns)`. Including `ist_date` prevents `"tomorrow"`/`"today"` from crossing IST midnight.
- Only successful non-degraded LLM results (`source == "llm" and not degraded`) are cached; personal calendar events, timetable rows, `erp_id`, and tokens are never stored.

---

## 5. Files Created

| File | Lines | Purpose |
|---|---:|---|
| `server/rag/pipeline/timetable/calendar_query_normalizer.py` | 1,690 | Core semantic normalizer: `NormalizedIntentType` (35 values), `SUPPORTED_INTENT_CATALOG`, Pydantic v2 schemas, `NormalizerMetrics`, `is_calendar_or_timetable_candidate`, deterministic pre/post guards, LRU+TTL cache, `InferenceRouter` integration, and module singleton helpers |
| `server/rag/eval/calendar_normalization_eval.py` | 1,072 | Section 12 evaluation harness with 61-case multi-paraphrase dataset covering spelling, synonyms, Hinglish, abbreviations, Phase 1–4 ops, ambiguity, unsupported, non-calendar, deterministic regressions, and simulated provider faults (`--live` and `--format json\|markdown`) |
| `server/rag/pipeline/tests/test_calendar_query_normalizer.py` | 1,456 | Comprehensive Section 11 A–H unit, security, provider failover, cache isolation, LangGraph integration, and multi-turn conversation test suite |
| `server/rag/pipeline/tests/test_calendar_normalization_eval.py` | 105 | Automated pytest gate verifying dataset coverage, Section 12 offline metrics, env restoration, and Markdown report rendering |

---

## 6. Files Modified

`git diff --stat` across the 4 modified existing files (`+972 insertions / -61 deletions`):

| File | Total Lines | Diff Delta | Purpose |
|---|---:|---:|---|
| `server/rag/pipeline/aura_chat_graph.py` | 2,384 | `+473 / -30` | Declared `AuraState` fields (`normalized_calendar_query`, `calendar_off_topic_deferred`), `OFF_TOPIC` deferral & restoration across all non-handled exits, hybrid dispatch in `_timetable_read_single`, `_personal_tools_single_impl`, and `_n_plan_turn` |
| `server/rag/pipeline/timetable/intent_extractor.py` | 1,950 | `+367 / -18` | `extracted_intent_from_normalized` adapter, `normalized_intent` fast-path in `extract_calendar_intent`, and normalizer fallback when LLM extraction yields `CLARIFICATION_REQUIRED` |
| `server/rag/pipeline/timetable/agent.py` | 1,106 | `+88 / -9` | Backward-compatible `raw_query` and `normalized_intent` kwargs on `TimetableAgent.run`, Phase 1 vs Phase 2–4 intent routing separation, `auth_query` preservation for confirmation/undo gates |
| `server/rag/pipeline/timetable/planner_orchestrator.py` | 4,112 | `+44 / -4` | Optional `raw_query` and `normalized_intent` kwargs on `run_phase2_calendar_turn`, `auth_query` enforcement for policy Q&A/confirmations/bulk-delete checks, zero-duplicate-LLM conversion via `extracted_intent_from_normalized` |

---

## 7. Detailed Explanation of Important Changes

1. **`server/rag/pipeline/aura_chat_graph.py`**:
   - Added declared `AuraState` keys `normalized_calendar_query: Any` and `calendar_off_topic_deferred: bool` (initialized in `chat()`, reset per sub-question in `_tool_lane`).
   - Added `_n_safety_guardrail` deferral: if `QueryGuardrail.classify` returns `Verdict.OFF_TOPIC`, the query is not compound, does not match `_PHASE2_JAILBREAK_HINT_RE`, and passes `is_calendar_or_timetable_candidate`, `calendar_off_topic_deferred` is set to `True` instead of short-circuiting immediately.
   - Added `_restore_deferred_off_topic(state)` on every unhandled exit path of `_timetable_read_single`, `_n_personal_tools`, and `_personal_tools_single` so non-calendar or degraded queries never bypass `OFF_TOPIC_RESPONSE` into `_n_classify` or `_n_public_rag`.
   - `_normalize_calendar_turn_if_candidate(graph_self, state)` memoizes normalization once per turn, enforces `is_greeting_or_meta`, `is_pure_profile_query`, `ResponsePrivacyFilter.check_explicit_privacy_request`, and `is_calendar_or_timetable_candidate` before calling `normalize_calendar_query`.
   - `_call_timetable_agent_run` passes `raw_query` and `normalized_intent` when `use_norm=True` with a `TypeError` fallback for test stubs lacking `**kwargs`.
   - In `_n_plan_turn` (`AURA_UNIFIED_PLANNER=true`), `off_topic` or `public_rag` plans for plausible calendar candidates are only rerouted to `personal` after `_is_confirmed_calendar_norm(norm)` confirms a non-degraded calendar/timetable intent.

2. **`server/rag/pipeline/timetable/agent.py`**:
   - Extended `TimetableAgent.run` with `raw_query: Optional[str] = None, normalized_intent: Optional[Any] = None`.
   - Uses `auth_query = raw_query if raw_query is not None else query` for all authorization, confirmation (`_is_timetable_edit_confirmation`), `_should_route_to_phase2`, `_required_calendar_tool`, and `undo_timetable_change` checks.
   - Prevents Phase 1 intents (`_PHASE1_INTENT_NAMES`) from accidentally matching `_should_route_to_phase2` on normalized English phrasing, while routing `_PHASE2_TO_4_INTENT_NAMES` directly into `planner_orchestrator.run_phase2_calendar_turn`.
   - Maps normalized `CALENDAR_STATUS` and `SYNC_TIMETABLE` in `SCOPE_PERSONAL_ACTIONS` to `_run_calendar_tool` directly without requiring a redundant tool-selection LLM turn.

3. **`server/rag/pipeline/timetable/planner_orchestrator.py`**:
   - Extended `run_phase2_calendar_turn` with `raw_query: Optional[str] = None, normalized_intent: Optional[Any] = None`.
   - Evaluates `_answer_booking_or_policy_question`, `_EXPLICIT_CONFIRM_PHRASE_RE`, `intent_extractor._CONFIRM_ONLY_RE`, and `_BULK_DELETE_RE` strictly against `auth_query = raw_query or query`.
   - When `normalized_intent` is usable, calls `intent_extractor.extracted_intent_from_normalized(...)` directly, avoiding a second `extract_calendar_intent` LLM call.

4. **`server/rag/pipeline/timetable/intent_extractor.py`**:
   - Added `extracted_intent_from_normalized(norm, raw_query, *, now_ist, active_task=None) -> ExtractedIntent` (with `_resolve_norm_date` and `_valid_hhmm`), mapping all 35 `NormalizedIntentType` values into `ExtractedIntent` and passing the result through `_apply_deterministic_guards(..., raw_q or objective, ...)` so all date/duration/confirmation/bulk-delete rules apply identically.
   - Updated `extract_calendar_intent` to short-circuit cleanly when `normalized_intent` is supplied, and to invoke `normalize_calendar_query` only when primary LLM extraction returns `CLARIFICATION_REQUIRED` for a plausible candidate (never after a provider/validation failure, preserving immediate `_deterministic_fallback_intent`).

---

## 8. Provider Integration Details

The normalizer reuses `server/rag/pipeline/inference_router.py` directly with zero duplicate HTTP/OpenAI clients and zero hardcoded keys:

- **Primary & Fallback Routing (`InferenceRouter.call_with_rotation(..., max_retries=2, utility=True)`)**:
  - `utility=True` sorts Groq first (`GROQ_UTILITY_MODEL` defaulting to `openai/gpt-oss-20b`) ahead of Gemini (`GEMINI_UTILITY_MODEL` / `GEMINI_MODEL` defaulting to `gemini-3.6-flash`, or `gemini-3.1-flash-lite` when configured).
  - User BYOK keys from `pipeline.llm_context.current_user_keys()` take precedence over platform keys (`GROQ_API_KEY`, `GEMINI_API_KEY`).
- **Request Parameters**:
  - `response_format={"type": "json_object"}`, `temperature=0.0`, `max_tokens=750`, `extra_body={**InferenceRouter.minimal_reasoning(), "aura_single_attempt": True}`.
  - `InferenceRouter._Completions.create` translates `aura_reasoning="minimal"` to `reasoning_effort="low"` for Groq `gpt-oss` models and `"minimal"`/`"low"` for Gemini 3.x (adding `_GEMINI_THINKING_HEADROOM` automatically).
- **Timeouts, Retries & Circuit Breakers**:
  - Uses `LLM_CONNECT_TIMEOUT` (`5.0s` default) and `LLM_UTILITY_READ_TIMEOUT` (`12.0s` default), clamped against `model_call_budget.consume_call()` remaining request deadline.
  - Bounded `max_retries=2`; immediately rotates across providers on HTTP `429`, `500`, `502`, `503`, `504`, `401`, `403`, `404`, `413`, and `APIConnectionError`, with circuit-breaker cooldowns for platform keys and API key redaction in logs.
- **Budget & Failure Handling**:
  - `ModelBudgetExceeded` is caught **before** generic exception handlers, recorded in `NormalizerMetrics`, and immediately re-raised so request cancellations/deadlines are respected.
  - `RAGPipelineError`, JSON/Pydantic validation errors, and unexpected exceptions call `query_diagnostics.record_degraded("calendar.normalizer_failed")`, log a warning, increment `NormalizerMetrics.degraded_failures`, and return a safe `NormalizedCalendarQuery(domain="unknown", intent=UNKNOWN_INTENT, source="fallback", degraded=True, error_reason=...)`.

---

## 9. Before / After Query Examples

| Category | User Query | Before (Legacy Pipeline) | After (Hybrid Semantic Normalizer) |
|---|---|---|---|
| **Spelling Mistake** | `"Show my calender"` | Missed `_OWN_SCHEDULE_PAT`; often flagged `OFF_TOPIC` or failed in `_n_classify` | `GET_MY_SCHEDULE` (`timetable`) → `"Show my timetable"` → `TimetableAgent(SCOPE_PERSONAL)` |
| **Spelling + Relative Date** | `"Show tommorow's time table"` | Missed `_OWN_SCHEDULE_PAT` due to `tommorow` | `GET_MY_SCHEDULE` (`date="tomorrow"`) → IST tomorrow's timetable |
| **Spelling (Next Class)** | `"When is my next lectur?"` | Missed `_OWN_SCHEDULE_PAT`; fell through to RAG | `GET_NEXT_CLASS` (`timetable`) → next upcoming lecture in IST |
| **Spelling (Create Event)** | `"Add a meetng"` | Missed `_PHASE2_INTENT_RE` | `SCHEDULE_STUDY_SESSION` (`calendar`, `event_name="meeting"`) → planner clarification/plan |
| **Synonym** | `"Tell me my academic plan for today"` | Missed `_OWN_SCHEDULE_PAT`; misrouted to curriculum RAG | `GET_MY_SCHEDULE` (`date="today"`) → today's personal timetable |
| **Synonym (Sync)** | `"Export my class routine to Google Calendar"` | Missed `_CALENDAR_KEYWORD_RE` (`routine` not `timetable`) | `SYNC_TIMETABLE` (`both`) → `sync_timetable_to_calendar` |
| **Conversational** | `"When do I get a 1 hr break today?"` | Missed `_PHASE2_INTENT_RE` (`break` unsupported by regex) | `FIND_FREE_TIME` (`date="today"`, `duration_minutes=60`) → `slot_engine.find_free_slots` |
| **Hinglish / Abbrev** | `"kal kya hai mera"` / `"tmrw cls"` | Bare `"kal kya hai mera"` lacked `schedule`/`class` token; missed regex | `GET_MY_SCHEDULE` (`date="tomorrow"`) → tomorrow's schedule |
| **Ambiguity (Time)** | `"Shift my event to 5"` | Either missed regex or risked guessing 5 PM | `RESCHEDULE_EVENT`, `needs_clarification=True`, `new_start_time=None` → `"Did you mean 5:00 AM or 5:00 PM?"` |
| **Ambiguity (Bare Confirm)** | `"Yes"` (no pending task) | Passed through or failed unpredictably | `NEEDS_CLARIFICATION` (`no_pending_confirmation`) — never executes writes |
| **Unsupported Request** | `"Book a classroom for 100 people"` | Fell through to RAG/policy retrieval | `UNKNOWN_INTENT` (`room_booking_unsupported`) → clear unsupported refusal |
| **Unrelated Domain** | `"What is my CGPA?"` / `"Hostel fees"` | ERP refusal / RAG retrieval | Excluded by `is_calendar_or_timetable_candidate` (**0 normalizer LLM calls**) → unchanged baseline path |

---

## 10. Test Cases and Execution Results (Section 11 A–H)

Executed against the live codebase (`PYTHON_DOTENV_DISABLED=1`):

```bash
cd /Users/meetvirugama/AURA/server/rag && \
PYTHON_DOTENV_DISABLED=1 \
PYTHONPATH=/Users/meetvirugama/AURA/server:/Users/meetvirugama/AURA/server/rag \
INTERNAL_JWT_SECRET=test-internal-secret-for-auth-middleware \
INTERNAL_RESOLVE_SECRET=test-resolve-secret \
../.venv/bin/pytest \
  pipeline/tests/test_calendar_query_normalizer.py \
  pipeline/tests/test_calendar_normalization_eval.py \
  -q --tb=short
```

**Observed Output:** `119 passed in 1.28s`.

| Section 11 Group | Test Coverage Verified |
|---|---|
| **Schema, Catalog & Cache** | 35/35 `NormalizedIntentType` coverage in `SUPPORTED_INTENT_CATALOG`; `extra="forbid"` rejects `confirm`/`erp_id`; prompt-injection tag neutralization; entity clamping/coercion; LRU eviction, TTL expiration, IST-date/role/history/active-task cache isolation, zero caching of degraded outputs |
| **A. Spelling** | `"Show my calender"`, `"Show tommorow's time table"`, `"When is my next lectur?"`, `"Add a meetng"`, `"Show my schedual"`, unseen typos (`"reschedul my apointment"`, `"cancell my remnder"`), and fuzzy false-friend exclusions (`"feeling"`, `"section"`, `"election"`, `"weather"`) |
| **B. Synonyms** | `"Show my timetable"`, `"Show my schedule"`, `"What classes do I have?"`, `"List my lectures"`, `"Tell me my academic plan for today"`, `"Export my class routine to Google Calendar"` |
| **C. Semantic / Hinglish / Abbrev** | `"Do I have anything tomorrow?"`, `"What's next?"`, `"Show me today's stuff"`, `"Any lectures in the morning?"`, `"When do I get a break?"` (verifying anti-hallucination clears unstated duration/date), `"kal kya hai mera"`, `"aaj ka schedule batao"`, `"tmrw cls"`, voice-transcription style phrasing |
| **D. Ambiguity** | `"Move it"`, `"Delete that"`, `"Show me the next one"`, `"Do that again"`, `"Yes"`, `"Confirm"` (0 LLM calls via deterministic pre-guards); `"Shift my event to 5"` & `"Am I free after 3?"` (AM/PM clarification); `"Schedule something tomorrow"` (vague target clarification); `confidence < 0.55` clarification; context-unlocked `"Yes"` and `"Move it"` |
| **E. Unsupported Intents** | `"Book a classroom for 100 people"`, `"Reserve an auditorium for seminar"`, `"Change the official university timetable"`, `"Cancel every lecture"`, `"Delete everything"`, `"Access another student's private calendar"`, `UNSYNC_TIMETABLE` exemption from bulk delete, and rejection of arbitrary LLM `"tool"` / unknown `"BOOK_CLASSROOM"` intents |
| **F. Provider Failures** | Groq `429`, `500`, `503`, `APIConnectionError` → Gemini failover; Gemini outage leaving Groq primary unaffected; both providers down (`<= 2` attempts, `calendar.normalizer_failed` diagnostic); missing API keys; malformed JSON & `<think>` + code-fence stripping; `httpx.ReadTimeout`; `ModelBudgetExceeded` propagation; `non_calendar` coercion |
| **G. Regression & Domain Isolation** | 0 normalizer LLM calls on existing deterministic queries; unrelated AURA domains excluded (`CGPA`, `hostel fees`, `syllabus`, `club convener`, `weather`, `mid-sem exams`, `academic calendar`); `calendar_off_topic_deferred` restoration on `non_calendar`, degraded fallback, guest/admin exits; `AURA_UNIFIED_PLANNER=true` reroute & preservation; guest `@dau.ac.in` gate & faculty write blocks; zero duplicate `extract_calendar_intent` LLM calls |
| **H. Multi-Turn Conversations** | Ambiguous query → AM/PM clarification → resolution; correction (`"Actually make it 4 PM"`); post-cancel `"Yes"` safe refusal; context switching (`timetable` → `hostel fees` [0 normalizer calls] → `next lectur?`) |

---

## 11. Regression Test Results

Full combined run across all 16 pre-existing Calendar/Timetable/Router/Black-box regression suites plus the 2 new normalizer/evaluation suites:

```bash
cd /Users/meetvirugama/AURA/server/rag && \
PYTHON_DOTENV_DISABLED=1 \
PYTHONPATH=/Users/meetvirugama/AURA/server:/Users/meetvirugama/AURA/server/rag \
INTERNAL_JWT_SECRET=test-internal-secret-for-auth-middleware \
INTERNAL_RESOLVE_SECRET=test-resolve-secret \
../.venv/bin/pytest \
  pipeline/tests/test_timetable_read_routing.py \
  pipeline/tests/test_personal_tools_routing.py \
  pipeline/tests/test_calendar_phase1_reliability.py \
  pipeline/tests/test_calendar_phase2_planner.py \
  pipeline/tests/test_calendar_phase2_integration.py \
  pipeline/tests/test_calendar_phase2_gcal_mcp.py \
  pipeline/tests/test_calendar_phase3_goals.py \
  pipeline/tests/test_calendar_phase3_preferences_optimizer.py \
  pipeline/tests/test_calendar_phase4_mcp_chat.py \
  pipeline/tests/test_calendar_connect_prompt.py \
  pipeline/tests/test_check_my_schedule.py \
  pipeline/tests/test_timetable_tools.py \
  pipeline/tests/test_timetable_date_context.py \
  pipeline/tests/test_wave5_calendar_regressions.py \
  pipeline/tests/test_inference_router.py \
  ../tests/test_black_box_qa_regressions.py \
  pipeline/tests/test_calendar_query_normalizer.py \
  pipeline/tests/test_calendar_normalization_eval.py \
  -q --tb=short
```

| Suite Slice | Pre-Edit Baseline | Post-Integration Observed | Delta / Regressions |
|---|---:|---:|---|
| 16 Pre-existing Regression Suites (`test_timetable_read_routing.py` … `test_black_box_qa_regressions.py`) | `343 passed, 9 skipped` *(9 Postgres-gated skips)* | `343 passed, 9 skipped` | **0 regressions** |
| 2 New Normalizer & Eval Suites (`test_calendar_query_normalizer.py`, `test_calendar_normalization_eval.py`) | — | `119 passed` | All new tests passing |
| **Combined Total (18 Files)** | `343 passed, 9 skipped` | **`462 passed, 9 skipped in 6.29s`** | **0 failures, 0 regressions** |

---

## 12. Latency, Token/Cost, and Section 12 Evaluation Metrics

Two distinct evaluation runs are reported separately below: (1) the **full 61-case offline deterministic evaluation** (verified on the final tree) and (2) a **bounded 12-case live Groq probe** against real `openai/gpt-oss-20b`.

### 12.1 Offline Deterministic Evaluation (61-Case Dataset — Live Command Output)

```bash
cd /Users/meetvirugama/AURA/server/rag && \
PYTHON_DOTENV_DISABLED=1 \
PYTHONPATH=/Users/meetvirugama/AURA/server:/Users/meetvirugama/AURA/server/rag \
../.venv/bin/python eval/calendar_normalization_eval.py --format markdown
```

- **Cases Passed:** `61 / 61` (End-to-End Success: **100.00%** under mocked provider responses & injected fault scenarios)

| Section 12 Metric | Offline Deterministic Value |
|---|---:|
| Intent Classification Accuracy | `100.00%` |
| Semantic Normalization Accuracy | `100.00%` |
| Spelling Correction Success Rate | `100.00%` |
| False Positive Rate | `0.00%` |
| Unsupported Intent Rejection Accuracy | `100.00%` |
| Clarification Accuracy | `100.00%` |
| Existing Intent Regression Rate | `0.00%` |
| Provider Failure Recovery Rate | `100.00%` |
| LLM Invocation Rate (non-fault turns) | `60.71%` |
| Cache Hit Rate (incl. 5-query repeat probe) | `8.47%` |
| Avg Normalization Latency (ms) | `1.253 ms` |
| Token Usage (prompt / completion) | `5,125 / 1,968` |
| Estimated Cost (USD, `$0.10/1M` in, `$0.30/1M` out) | `$0.001103` |

**Offline Outcome Breakdown:**
- `correct_intent_incorrect_entities`: `0`
- `incorrect_intent`: `0`
- `unsupported_accepted`: `0`
- `correct_clarification`: `8`
- `incorrect_clarification`: `0`
- `downstream_failure`: `0`
- `plausibility_or_fastpath_skips`: `12`

### 12.2 Bounded Live Groq Probe (12-Case Subset against `openai/gpt-oss-20b`)

Executed via `calendar_normalization_eval.py --live --limit 12` using `server/.env` `GROQ_API_KEY` (`12` dataset cases + `5` cache-probe repeats = `17` live Groq calls; `GEMINI_API_KEY` unset):

| Metric | Observed Live Probe Value | Notes |
|---|---:|---|
| Cases Passed (Live Subset) | `10 / 12` (pre-ISO-alias check) → **`11 / 12` (`91.67%`)** | With exact IST ISO `'2026-12-15'` recognized for `"tomorrow"` in `_entities_match` |
| False Positive Rate | **`0.00%`** | Zero non-calendar or unsupported false acceptances |
| Spelling Correction Success Rate | **`100.00%`** | All typo cases in subset (`calender`, `tommorow`, `schedual`, `lectur`) normalized cleanly |
| Cache Hit Rate (incl. 5 repeats) | **`22.73%`** | `5 / 22` total probe calls served from LRU+TTL cache |
| Downstream Adapter Failures | **`0`** | `extracted_intent_from_normalized` succeeded on all resolved intents |
| Provider 429 Recovery | **Automatic (`InferenceRouter`)** | Recovered automatically from free-tier Groq HTTP `429` retry-after backoffs |
| Token Usage (prompt / completion) | `40,544 / 4,471` | Across 17 live `openai/gpt-oss-20b` calls (~$0.10/1M in, $0.30/1M out) |
| Estimated Total Cost (USD) | **`~$0.005396`** | ~$0.000317 per live LLM call |
| Avg Normalization Latency (ms) | **`10,323.28 ms`** | Inflated by Groq free-tier HTTP `429` `retry-after` backoff sleeps during rapid burst |

**Honest Live Accuracy Note:** Because bare `"What's next?"` (without prior conversation history) was conservatively flagged by `openai/gpt-oss-20b` as `NEEDS_CLARIFICATION`, live accuracy on the 12-case subset is **91.67% (`11 / 12`)** rather than 100%.

---

## 13. Known Limitations

1. **Free-Tier Groq `429` Latency Spikes**: Under rapid burst traffic with a single free-tier `GROQ_API_KEY` and `GEMINI_API_KEY` unset, Groq rate-limit backoffs (`retry-after`) spike average live normalization latency to ~10.3s. Configuring a fallback `GEMINI_API_KEY` enables sub-second cross-provider rotation on `429`.
2. **Bare Context-Free Ambiguous Prompts (`"What's next?"`)**: Without prior conversation history, the live model may conservatively return `NEEDS_CLARIFICATION` rather than assuming `GET_NEXT_CLASS` (which is safe behavior, though less eager than deterministic `"when is my next class"`).
3. **Compound Multi-Domain Queries**: Queries combining a calendar typo with a non-calendar RAG question in the same message (where `looks_compound(query)` is `True`) rely on `_n_understand` splitting first; if a sub-question was not split cleanly, only single-clause calendar candidates trigger normalization in `_n_plan_turn`.
4. **In-Memory Per-Process Cache**: `_CACHE` is an in-process `OrderedDict` (not shared across multiple Uvicorn/Gunicorn workers), though cache misses safely recompute via `InferenceRouter`.
5. **Single-Provider Active Configuration in `server/.env`**: `GEMINI_API_KEY` is currently unset in `server/.env`, meaning live cross-provider Groq→Gemini failover only activates when `GEMINI_API_KEY` (or a user BYOK Gemini key) is supplied.

---

## 14. Deployment & Configuration Requirements

### Required & Optional Environment Variables (`server/.env`)

| Variable | Required? | Default | Purpose |
|---|---|---|---|
| `GROQ_API_KEY` | **Required** (unless user BYOK or Gemini set) | — | Primary `utility=True` provider (`GROQ_UTILITY_MODEL=openai/gpt-oss-20b`) |
| `GEMINI_API_KEY` | Recommended (Fallback) | — | Automatic cross-provider failover on Groq `429`/`5xx`/outage |
| `GROQ_UTILITY_MODEL` | Optional | `openai/gpt-oss-20b` | Utility model override for Groq |
| `GEMINI_UTILITY_MODEL` | Optional | `gemini-3.6-flash` | Utility model override for Gemini (e.g. `gemini-3.1-flash-lite`) |
| `AURA_CALENDAR_NORM_CACHE_SIZE` | Optional | `256` | Max LRU cache entries (`0` disables caching) |
| `AURA_CALENDAR_NORM_CACHE_TTL` | Optional | `300` | Cache entry TTL in seconds (`0` disables caching) |
| `AURA_UNIFIED_PLANNER` | Optional | `false` | Both `false` (default) and `true` are supported by `AuraChatGraph` |
| `LLM_CONNECT_TIMEOUT` / `LLM_UTILITY_READ_TIMEOUT` | Optional | `5.0` / `12.0` | Per-attempt connection and utility read timeouts (seconds) |

No database migrations, frontend changes, or new pip packages are required.

---

## 15. Rollback Plan

Because the enhancement is additive and isolated behind deterministic fast-paths and `is_calendar_or_timetable_candidate`, rollback is minimal and low-risk:

1. **Emergency Zero-LLM-Normalizer Bypass (Config/Patch)**: Setting `AURA_CALENDAR_NORM_CACHE_SIZE=0` disables caching only; to disable normalizer invocation immediately while keeping all deterministic paths intact, make `_normalize_calendar_turn_if_candidate` in `server/rag/pipeline/aura_chat_graph.py` return `None` (and skip the `CLARIFICATION_REQUIRED` fallback branch in `intent_extractor.py`).
2. **Full Git Revert of Integration & Normalizer**:
   ```bash
   git checkout -- \
     server/rag/pipeline/aura_chat_graph.py \
     server/rag/pipeline/timetable/agent.py \
     server/rag/pipeline/timetable/intent_extractor.py \
     server/rag/pipeline/timetable/planner_orchestrator.py
   rm -f \
     server/rag/pipeline/timetable/calendar_query_normalizer.py \
     server/rag/eval/calendar_normalization_eval.py \
     server/rag/pipeline/tests/test_calendar_query_normalizer.py \
     server/rag/pipeline/tests/test_calendar_normalization_eval.py \
     docs/calendar/SEMANTIC_QUERY_NORMALIZATION.md
   ```
3. **Post-Rollback Verification**: Re-run the 16 baseline pytest files in Section 11 to confirm `343 passed, 9 skipped`.
