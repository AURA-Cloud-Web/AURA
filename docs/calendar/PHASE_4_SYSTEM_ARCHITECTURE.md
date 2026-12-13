# Phase 4 System Architecture: Multi-User Calendar Intelligence & Coordination

This document describes the end-to-end architecture of AURA's **Phase 4 University-Wide Calendar Intelligence & Multi-User Coordination** subsystem, built incrementally on top of Phase 1 (Google Calendar OAuth & Timetable Sync), Phase 2 (Stateful Planning & Verified Execution), and Phase 3 (Scheduling Preferences, Goals & Proactive Monitor).

---

## 1. End-to-End Architecture Overview

Phase 4 spans the Next.js App Router frontend + BFF proxy layer (`aura/`), the FastAPI REST/SSE backend (`server/api/`), the LangGraph chat pipeline (`server/rag/pipeline/aura_chat_graph.py`), the `TimetableAgent` / `planner_orchestrator` stateful planning engine, the `gcal_server` MCP tool surface, domain services (`directory_service`, `availability_service`, `booking_service`, `shared_events_service`, `notification_coordinator`), and persistence across PostgreSQL 18.0 (`btree_gist` exclusion constraints), Google Calendar API v3, Web Push, and SSE.

```mermaid
flowchart TD
    UI["Next.js App Router UI (Student/Faculty Dashboards, Settings, Chat)"]
    Cards["Chat Cards (CalendarPlanCard & BookingConfirmationCard)"]
    SW["Service Worker Push (aura/app/sw.ts)"]
    BFF["Next.js BFF Routes (aura/app/api/calendar/* & /api/chat)"]
    AuthGate["NextAuth Session + Internal HS256 JWT Minting"]

    FastAPI["FastAPI Backend (server/api/routes/calendar_routes.py & chat_routes.py)"]
    SSE["Unified SSE Stream & Coordinator Bus (notification_coordinator.py)"]
    Graph["AuraChatGraph._n_personal_tools (aura_chat_graph.py)"]

    Agent["TimetableAgent (agent.py)"]
    Orch["planner_orchestrator.py (Multi-Turn Slot Negotiation & Action Cards)"]
    Intent["intent_extractor.py (Groq/Gemini/Deterministic Guard)"]
    Builder["plan_builder.py (Plan Hash & Alternatives)"]
    Executor["plan_executor.py (claim_task_execution + claim_action_receipt)"]
    Verifier["plan_verifier.py (Post-Write Verification)"]

    MCPClient["calendar_mcp_client.py (Role-Gated Discovery & Dispatch)"]
    MCPServer["gcal_server.py (FastMCP Server)"]

    DirSvc["directory_service.py (Identity & Relationship Checks)"]
    AvailSvc["availability_service.py (Free/Busy + Group Scoring)"]
    BookSvc["booking_service.py (Booking Lifecycle & Sync)"]
    SharedSvc["shared_events_service.py (University Events & RSVPs)"]
    GoalMon["goal_monitor.py (SKIP LOCKED Background Retries)"]

    TaskStore["task_store.py (gcal_agent_tasks & Action Receipts)"]
    BookStore["booking_store.py (Advisory Locks & Booking State)"]
    PG["PostgreSQL 18.0 (migrations 020–025 + btree_gist exclusion)"]
    GCal["Google Calendar API v3 (OAuth Vault, freeBusy/events.list, Batch CRUD)"]
    WebPush["Web Push VAPID Delivery (notifier.py)"]

    UI -->|"REST / SSE"| BFF
    Cards -->|"calendarAction / chat turn"| BFF
    BFF --> AuthGate
    AuthGate -->|"Signed Bearer JWT"| FastAPI

    FastAPI -->|"/calendar/*"| DirSvc
    FastAPI -->|"/calendar/*"| AvailSvc
    FastAPI -->|"/calendar/*"| BookSvc
    FastAPI -->|"/calendar/*"| SharedSvc
    FastAPI -->|"/calendar/events (SSE)"| SSE
    FastAPI -->|"/chat/*"| Graph

    Graph -->|"Phase 2–4 & calendarAction"| Agent
    Agent -->|"Stateful workflow"| Orch
    Agent -.->|"Read-only MCP queries"| MCPClient
    Orch --> Intent
    Orch --> DirSvc
    Orch --> AvailSvc
    Orch --> Builder
    Orch --> TaskStore
    Orch -->|"Confirmed mutation"| Executor
    Orch --> BookSvc
    Orch --> SharedSvc

    Executor --> TaskStore
    Executor --> Verifier
    Executor --> MCPClient
    Executor --> BookSvc
    Executor --> SharedSvc
    MCPClient --> MCPServer

    BookSvc --> BookStore
    BookSvc --> AvailSvc
    BookSvc --> SSE
    BookSvc --> GCal
    SharedSvc --> BookStore
    SharedSvc --> SSE
    SharedSvc --> GCal
    AvailSvc -->|"Opaque busy spans"| GCal
    AvailSvc --> BookStore
    GoalMon -->|"Re-plan & retries"| Executor
    GoalMon --> SSE

    BookStore --> PG
    TaskStore --> PG
    SSE --> PG
    SSE -->|"Best-effort VAPID push"| WebPush
    WebPush --> SW
    Verifier --> GCal
```

---

## 2. Core Architectural Principles & Phase 1–3 Reuse

Rather than building a parallel chatbot or duplicate storage engine for Phase 4, every capability reuses and extends existing Phase 1–3 infrastructure:

1. **Single Conversational State Machine (`AuraChatGraph` -> `TimetableAgent` -> `planner_orchestrator`)**:
   - `AuraChatGraph._personal_tools_single` (`server/rag/pipeline/aura_chat_graph.py`) evaluates `_should_route_to_phase2(...)` across `query`, `history`, `thread_id`, and `calendar_action`.
   - Phase 4 triggers (`Prof.`, `Dr.`, `office hours`, `appointment`, `booking`, `common slots`, `shared events`, `group meeting`, `bkg_*`, or structured `calendarAction` payloads) are gated by role: students (`SCOPE_PERSONAL_ACTIONS`), faculty on Phase 2–4 scheduling turns (`SCOPE_PERSONAL`), and admins on explicit Phase 4 turns, while `guest` accounts receive sign-in guidance.
   - If an explicit Phase 4 booking/scheduling call raises inside `TimetableAgent.run(...)`, `AuraChatGraph` catches the failure (`AURA-GRAPH-004`) and returns an explicit booking error response rather than falling through silently to general campus RAG.

2. **AST-Verified Separation of LLM Planning vs. Execution (`test_write_tool_removal.py`)**:
   - `ToolRegistry` (`server/rag/pipeline/timetable/tool_registry.py`) and `TimetableAgent` expose **only read-only calendar/timetable tools** (`get_faculty_availability`, `find_common_meeting_slots`, `get_booking_status`, `get_shared_events`, etc.).
   - All calendar/booking writes are strictly isolated behind `planner_orchestrator`, `plan_executor.execute_plan(...)`, `booking_service`, `shared_events_service`, and REST endpoints in `calendar_routes.py`.
   - Every mutating chat workflow binds an immutable `plan_hash` and `plan_revision` in `gcal_agent_tasks` (`task_store.py`) and requires explicit confirmation via `BookingConfirmationCard` / `CalendarPlanCard` (`calendarAction`) or confirmed follow-up before `claim_task_execution(...)` (`READY -> RUNNING`) executes writes.

3. **Role-Gated MCP Discovery (`calendar_mcp_client.py` & `gcal_server.py`)**:
   - `calendar_mcp_client.calendar_mcp_tools_for_role(role, include_phase2=..., include_phase4=...)` filters MCP tools per user role (`student`, `faculty`, `admin`, `guest`).
   - Mutating MCP tools in `gcal_server.py` (`confirm_appointment`, `reschedule_appointment`, `cancel_appointment`, `propose_appointment`, `create_group_meeting`) validate verified identity, enforce `_validate_phase4_call(..., confirm=..., require_confirm=...)` confirmation flags, and delegate directly to `booking_service` rather than invoking Google HTTP endpoints directly.

4. **Non-Blocking Verification & Resilient Sync (`plan_verifier.py` & `goal_monitor.py`)**:
   - `booking_service.confirm_booking` and `reschedule_booking` follow Phase 2's **write-then-verify** rule via `_verify_google_event_match` -> `writer.verify_single_event(...)`, keeping `verification_status` honest (`unverified`, `local_only`, `verified`, `mismatch`, `failed`).
   - `notification_coordinator.py` persists notifications in `gcal_notifications` with unique `idempotency_key`, releases DB connections prior to outbound Web Push calls (`notifier.send_push`), records `verified_at` strictly on confirmed push success, and schedules bounded exponential retries `(60s, 240s, 900s)` up to `MAX_ATTEMPTS = 3`, serviced periodically by `goal_monitor.run_monitoring_tick()`.

---

## 3. Module & Service Class Relationships

```mermaid
classDiagram
    class TimetableAgent {
        +run(query, identity, history, tool_scope, thread_id, calendar_action, status_callback) dict
    }

    class PlannerOrchestrator {
        +handle_calendar_turn(query, identity, history, thread_id, calendar_action, status_callback) dict
        +confirm_task_for_user(task_id, identity, expected_revision, expected_plan_hash) dict
        +cancel_task_for_user(task_id, erp_id) dict
        -_handle_direct_booking_reschedule_action(calendar_action, identity, task, now_ist) dict
        -_handle_slot_selection_turn(task, extracted, identity, now_ist) dict
    }

    class IntentExtractor {
        +extract_calendar_intent(query, role, now_ist, active_task, history) ExtractedIntent
        -_coerce_llm_intent_payload(raw_data) dict
        -_deterministic_fallback_intent(query, now_ist, active_task, source) ExtractedIntent
    }

    class PlanBuilder {
        +compute_plan_hash(plan) str
        +validate_plan(plan, identity) void
        +build_booking_proposal_plan(...) ActionPlan
    }

    class PlanExecutor {
        +execute_plan(task_or_id, identity, expected_revision, expected_plan_hash) PlanExecutionResult
        -_execute_phase4_action(action, identity, ident_dict, params, task_id, idempotency_key) dict
    }

    class PlanVerifier {
        +verify_execution(task_record, outcomes) VerificationOutcome
        -_verify_google_event(erp_id, calendar_id, event_id) dict
    }

    class TaskStore {
        +create_task(plan, thread_id) TaskRecord
        +get_task(task_id, erp_id, include_expired) TaskRecord
        +claim_task_execution(task_id, erp_id, expected_revision, expected_plan_hash) TaskRecord
        +claim_action_receipt(idempotency_key, task_id, erp_id, action_id, action_type) tuple
        +finalize_action_receipt(idempotency_key, erp_id, status, ...) void
    }

    class DirectoryService {
        +search_directory(requester_identity, query, role, limit) list
        +resolve_faculty(query, requester_identity, allow_ambiguous) DirectoryParticipant
        +resolve_participants(requester_identity, queries) list
        +verify_relationship_or_availability_access(requester_identity, faculty_erp_id) tuple
    }

    class AvailabilityService {
        +get_faculty_availability(faculty_erp_id, start_date, end_date, duration_minutes, requester_identity) dict
        +get_participant_availability(participant, start_dt, end_dt, include_google_calendar) ParticipantAvailability
        +find_common_meeting_slots(availabilities, start_dt, end_dt, duration_minutes, ...) dict
        +suggest_faculty_slots(faculty_erp_id, start_dt, end_dt, duration_minutes, requester_identity) list
    }

    class BookingService {
        +propose_booking(actor_identity, booking_type, title, start_at_iso, end_at_iso, ...) AppointmentRecord
        +confirm_booking(actor_identity, booking_id, expected_revision, sync_to_google, ...) AppointmentRecord
        +reschedule_booking(actor_identity, booking_id, new_start_at_iso, new_end_at_iso, ...) AppointmentRecord
        +cancel_booking(actor_identity, booking_id, expected_revision, reason, sync_to_google) AppointmentRecord
        +list_bookings_for_user(actor_identity, status, limit) list
        +get_booking_detail(actor_identity, booking_id) AppointmentRecord
    }

    class BookingStore {
        +create_appointment(...) tuple
        +begin_booking_transition(booking_id, actor_erp_id, target_status, expected_revision, ...) AppointmentRecord
        +finalize_booking_state(booking_id, actor_erp_id, action, new_status, ...) AppointmentRecord
        +update_appointment_details(booking_id, actor_erp_id, expected_revision, ...) AppointmentRecord
        +list_booking_audit_log(booking_id, erp_id) list
        +get_effective_policy(faculty_erp_id, department) BookingPolicy
    }

    class SharedEventsService {
        +create_shared_event(actor_identity, title, event_type, visibility, start_at, end_at, ...) SharedEventRecord
        +update_shared_event(actor_identity, event_id, patch, sync_to_google) SharedEventRecord
        +list_shared_events(actor_identity, visibility, category, from_date, to_date) list
        +rsvp_shared_event(actor_identity, event_id, rsvp_status) SharedEventRecord
    }

    class NotificationCoordinator {
        +notify_user(erp_id, kind, title, body, booking_id, shared_event_id, idempotency_key) UnifiedNotificationRecord
        +notify_booking_participants(booking, actor_erp_id, event_kind, title, body) list
        +process_pending_notification_retries(limit) int
        +publish_sse_event(erp_id, payload) void
    }

    class GoalMonitor {
        +run_monitoring_tick(now, limit) dict
    }

    TimetableAgent --> PlannerOrchestrator : delegates Phase 2–4 turns
    PlannerOrchestrator --> IntentExtractor : parses intent & slot filters
    PlannerOrchestrator --> DirectoryService : resolves faculty & peers
    PlannerOrchestrator --> AvailabilityService : computes slots & alternatives
    PlannerOrchestrator --> PlanBuilder : hashes & builds ActionPlan
    PlannerOrchestrator --> TaskStore : persists multi-turn TaskRecord
    PlannerOrchestrator --> PlanExecutor : executes confirmed plans
    PlanExecutor --> TaskStore : claims task & receipts
    PlanExecutor --> PlanVerifier : verifies Google Calendar state
    PlanExecutor --> BookingService : mutates appointments
    PlanExecutor --> SharedEventsService : manages shared events
    BookingService --> AvailabilityService : fresh pre-write conflict check
    BookingService --> BookingStore : advisory locks & ACID state
    BookingService --> NotificationCoordinator : emits booking alerts
    SharedEventsService --> BookingStore : persists events & RSVPs
    SharedEventsService --> NotificationCoordinator : broadcasts event alerts
    GoalMonitor --> PlanExecutor : runs due goal re-plans
    GoalMonitor --> NotificationCoordinator : retries push & alerts
```

---

## 4. Layer Inventory & Key Responsibilities

| Layer | Primary Files | Responsibilities |
| :--- | :--- | :--- |
| **Next.js UI** | `aura/components/features/chat-ui/BookingConfirmationCard.tsx`, `CalendarPlanCard.tsx`, `ChatShell.tsx`; `aura/components/features/dashboard/{BookingsDashboardPanel,BookingCardItem,BookingProposalForm,GroupMeetingSchedulerModal,SharedEventsPanel,FacultyCalendarDashboard,StudentAcademicDashboard}.tsx`; `aura/components/features/settings/{FacultyCalendarConnectCard,FacultyAvailabilityPanel,SchedulingPreferencesPanel,AutomationPolicySelector}.tsx` | Role-aware dashboards (`student` tabs vs `faculty` appointments/rules/shared events), multi-turn chat action cards (`type: "booking"` & `"calendar_plan"`), client reschedule time-range calculation, SSE badge updates, audit drawer. |
| **Next.js Hooks & Client** | `aura/hooks/{use-aura-chat,use-calendar-bookings,use-faculty-availability,use-shared-events,use-google-calendar-sync,use-scheduling-preferences,use-scheduling-goals}.ts`; `aura/lib/api/calendar-bookings-client.ts`; `aura/lib/chat-types.ts` | Manages optimistic state, dispatches `calendarAction` decisions, subscribes to `/api/calendar/events`, normalizes response payloads (`audit_log`, `shared_event_id`, `scope` / `can_write_calendar`). |
| **Next.js BFF & SW** | `aura/app/api/calendar/**/route.ts`, `aura/lib/api/calendar-proxy.ts`, `aura/app/api/chat/route.ts`, `aura/app/api/auth/history/route.ts`, `aura/app/sw.ts` | NextAuth session validation, Zod request validation (`startAt`/`endAt`/`planHash`, `reason` max 500, participant key normalization), HS256 internal JWT forwarding via `proxyCalendarRequest`, Service Worker Web Push handlers. |
| **FastAPI & SSE** | `server/api/routes/{calendar_routes,chat_routes,timetable_routes}.py`, `server/api/schemas.py` | Enforces RBAC + IDOR checks (`_require_phase4_user`), exposes `/calendar/directory/*`, `/slots/*`, `/availability/*`, `/policies`, `/bookings/*`, `/shared-events/*`, `/notifications/*` (including SSE diff stream), and `/chat/*` streaming. |
| **LangGraph & Agent** | `server/rag/pipeline/aura_chat_graph.py`, `server/rag/pipeline/timetable/{agent,planner_orchestrator,intent_extractor,plan_builder,plan_executor,plan_verifier,task_store}.py` | Intent extraction with noisy LLM enum coercion (`_coerce_llm_intent_payload`), multi-turn slot refinement (`TaskRecord` revisioning), atomic `claim_task_execution` + `claim_action_receipt` execution, and post-write verification. |
| **MCP Tooling** | `server/rag/mcp_servers/gcal_server.py`, `server/rag/pipeline/timetable/calendar_mcp_client.py` | Exposes Phase 1–4 tools over FastMCP, enforces role visibility (`student`/`faculty`/`admin`) and confirmation guards, and executes in-process or stdio/HTTP MCP calls safely. |
| **Phase 4 Domain Services** | `server/rag/pipeline/timetable/{directory_service,availability_service,booking_service,booking_store,booking_schemas,shared_events_service,notification_coordinator}.py` | Identity/relationship verification, privacy-preserving availability intersection & group slot ranking, ACID booking state machine, shared university events, and idempotent push/SSE notifications. |
| **Google Calendar & PG 18.0** | `server/rag/pipeline/google_calendar/{client,reader,writer,token_vault}.py`, `server/db/migrations/025_calendar_phase4_coordination.sql` | Encrypted OAuth token vault (`SCOPE_READONLY` vs opt-in `SCOPE_EVENTS`), `events.list` fallback when `/freeBusy` returns `403`, batch Google Calendar CRUD (`sendUpdates="all"`, Meet links, ETag `If-Match`), and PostgreSQL `btree_gist` exclusion constraints. |
