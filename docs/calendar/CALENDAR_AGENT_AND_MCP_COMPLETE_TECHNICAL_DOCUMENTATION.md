# AURA — Calendar Agent & Model Context Protocol (MCP) Complete Technical Documentation

> **Analysis Scope & Methodology**: Strictly read-only static analysis of `/Users/meetvirugama/AURA` conducted on **2026-12-01**. Every file path, module, class, function/method signature, configuration key, environment variable name, SQL migration/table/column, HTTP/SSE contract, Mermaid edge, and test case in this document was verified directly against source files (`*.py`, `*.ts`, `*.tsx`, `*.sql`, `*.json`, `*.yml`, `Dockerfile*`, `.env.example`, and prompt markdown files). Unimplemented, partial, or mismatched features are explicitly labeled. No actual secrets, API keys, passwords, or OAuth tokens are exposed—only environment variable names and `<REDACTED>` placeholders appear.

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Project Overview](#2-project-overview)
3. [Technology Stack](#3-technology-stack)
4. [Overall Project Architecture](#4-overall-project-architecture)
5. [Complete Project Structure](#5-complete-project-structure)
6. [Calendar Agent Architecture](#6-calendar-agent-architecture)
7. [Calendar Agent File-by-File Explanation](#7-calendar-agent-file-by-file-explanation)
8. [Calendar Agent Execution Flow](#8-calendar-agent-execution-flow)
9. [Calendar Features](#9-calendar-features)
10. [MCP Architecture](#10-mcp-architecture)
11. [MCP Server Implementation](#11-mcp-server-implementation)
12. [MCP Client Implementation](#12-mcp-client-implementation)
13. [MCP File-by-File Explanation](#13-mcp-file-by-file-explanation)
14. [MCP Tools Documentation](#14-mcp-tools-documentation)
15. [Calendar Agent and MCP Integration](#15-calendar-agent-and-mcp-integration)
16. [API and External Services](#16-api-and-external-services)
17. [Database and Data Models](#17-database-and-data-models)
18. [Authentication and Security](#18-authentication-and-security)
19. [Configuration and Environment Setup](#19-configuration-and-environment-setup)
20. [Error Handling](#20-error-handling)
21. [Testing Analysis](#21-testing-analysis)
22. [Architecture and Sequence Diagrams](#22-architecture-and-sequence-diagrams)
23. [File Dependency Mapping](#23-file-dependency-mapping)
24. [Issues and Improvement Recommendations](#24-issues-and-improvement-recommendations)
25. [Conclusion and Technical Summary](#25-conclusion-and-technical-summary)
26. [Glossary of Important Terms](#26-glossary-of-important-terms)
27. [Phase 2 — Agentic Calendar Planner, Slot Optimization, Execution & Verification Architecture](#27-phase-2--agentic-calendar-planner-slot-optimization-execution--verification-architecture)
    - [27.1 Phase 2 Architecture](#271-phase-2-architecture)
    - [27.2 Existing vs. New Components](#272-existing-vs-new-components)
    - [27.3 File-by-File Implementation Explanation](#273-file-by-file-implementation-explanation)
    - [27.4 Planner Workflow](#274-planner-workflow)
    - [27.5 Plan Schema](#275-plan-schema)
    - [27.6 Task Lifecycle and State Transitions](#276-task-lifecycle-and-state-transitions)
    - [27.7 Conflict Detection Algorithm](#277-conflict-detection-algorithm)
    - [27.8 Slot Ranking Algorithm](#278-slot-ranking-algorithm)
    - [27.9 Execution and Confirmation Workflow](#279-execution-and-confirmation-workflow)
    - [27.10 Verification Workflow](#2710-verification-workflow)
    - [27.11 Security Boundaries](#2711-security-boundaries)
    - [27.12 API and SSE Contracts](#2712-api-and-sse-contracts)
    - [27.13 Database Changes and Migrations](#2713-database-changes-and-migrations)
    - [27.14 Sequence Diagrams](#2714-sequence-diagrams)
    - [27.15 Class and Component Diagrams](#2715-class-and-component-diagrams)
    - [27.16 Test Strategy](#2716-test-strategy)
    - [27.17 Test Cases and Results](#2717-test-cases-and-results)
    - [27.18 Coverage Report](#2718-coverage-report)
    - [27.19 Known Limitations](#2719-known-limitations)
    - [27.20 Future Improvements](#2720-future-improvements)
28. [Phase 3 — Autonomous Calendar Intelligence, Proactive Scheduling & Adaptive Planning Architecture](#28-phase-3--autonomous-calendar-intelligence-proactive-scheduling--adaptive-planning-architecture)
    - [28.1 Phase 3 Overview](#281-phase-3-overview)
    - [28.2 Existing versus New Architecture](#282-existing-versus-new-architecture)
    - [28.3 File-by-File Implementation Details](#283-file-by-file-implementation-details)
    - [28.4 Goal Model](#284-goal-model)
    - [28.5 Preference Model](#285-preference-model)
    - [28.6 Goal Lifecycle Diagram](#286-goal-lifecycle-diagram)
    - [28.7 Monitoring Workflow](#287-monitoring-workflow)
    - [28.8 Adaptive Replanning Sequence Diagram](#288-adaptive-replanning-sequence-diagram)
    - [28.9 Scheduling Optimization Algorithm](#289-scheduling-optimization-algorithm)
    - [28.10 Automation Policy Design](#2810-automation-policy-design)
    - [28.11 Execution and Recovery Flow](#2811-execution-and-recovery-flow)
    - [28.12 Database Schema and Migrations](#2812-database-schema-and-migrations)
    - [28.13 API and SSE Contracts](#2813-api-and-sse-contracts)
    - [28.14 Frontend Component Details](#2814-frontend-component-details)
    - [28.15 Security Architecture](#2815-security-architecture)
    - [28.16 Test Strategy](#2816-test-strategy)
    - [28.17 Test Case Inventory](#2817-test-case-inventory)
    - [28.18 Test Execution Results](#2818-test-execution-results)
    - [28.19 Coverage Report](#2819-coverage-report)
    - [28.20 Known Limitations](#2820-known-limitations)
    - [28.21 Deployment and Environment Changes](#2821-deployment-and-environment-changes)
    - [28.22 Future Improvements](#2822-future-improvements)

---

## 1. Executive Summary

**AURA** (*Academic University Resource Assistant* / *"AURA · DAU Assistant"*) is a Next.js 16 Progressive Web App (`aura/`), Python 3.11 FastAPI + LangGraph backend (`server/`), standalone embedding/reranking microservice (`services/embedding-reranker/`), PostgreSQL + Redis + Pinecone data stack, and Google Calendar Model Context Protocol (`FastMCP`) integration built for Dhirubhai Ambani University (DAU).

This report documents the full repository architecture with an in-depth, developer-level analysis of AURA's **Calendar Agent** and **MCP integration**.

### 1.1 Key Architectural Findings

1. **What the Calendar Agent Actually Is**:
   - There is **no** standalone file named `calendar_agent.py`. Instead, the Calendar Agent is **`TimetableAgent`** (`server/rag/pipeline/timetable/agent.py`), orchestrated by two dedicated nodes in `AuraChatGraph` (`server/rag/pipeline/aura_chat_graph.py`): `_n_timetable_read` (read-only personal and public cohort lookups) and `_n_personal_tools` (student-scoped timetable mutations and Google Calendar workflows).
   - `TimetableAgent` is the **only** LLM tool-calling agent remaining in AURA's chat graph. It combines **10 native PostgreSQL timetable tools** (`server/rag/pipeline/timetable/tool_registry.py` -> `service.py`) with **4 Google Calendar MCP tools** (`calendar_mcp_client.py` -> `server/rag/mcp_servers/gcal_server.py` -> `google_calendar/timetable_sync.py`).
   - Alongside conversational chat, the subsystem includes REST/OAuth routes (`server/api/routes/calendar_routes.py`, `timetable_routes.py`), an encrypted SQLite Token Vault (`token_vault.py`), a `multipart/mixed` `/batch/calendar/v3` recurring event writer (`writer.py`), an async `ThreadPoolExecutor` job runner (`sync_job.py`, `sync_status.py`), a 60-second SQLite retry/DLQ worker (`retry_queue.py`), a nightly UTC auto-sync timer (`scheduler.py`), a 10-minute pre-class Web Push scheduler (`notifier.py` -> `aura/app/sw.ts`), and Next.js BFF proxies + React dashboard/settings UIs.

2. **Hybrid MCP Architecture (In-Process SDK Invocation vs. `stdio`)**:
   - `server/rag/mcp_servers/gcal_server.py` instantiates `FastMCP("aura-google-calendar", instructions=load_calendar_mcp_system_prompt())` (`mcp>=1.26,<2`), registers **4 `@mcp.tool()` functions** (`calendar_status`, `preview_timetable_sync`, `sync_timetable_to_calendar`, `unsync_timetable_from_calendar`), **zero** MCP Resources, and **zero** MCP Prompts, and provides a `main()` entrypoint calling `mcp.run(transport="stdio")` for external MCP hosts.
   - At runtime inside AURA's FastAPI backend, however, **no subprocess, `stdio_client`, SSE, or Streamable HTTP MCP transport is used**. Instead, `server/rag/pipeline/timetable/calendar_mcp_client.py` imports `gcal_server` directly and bridges synchronous `TimetableAgent` execution to `await gcal_server.mcp.list_tools()` and `await gcal_server.mcp.call_tool(...)` using a short-lived daemon `threading.Thread` + `asyncio.run(...)` per call, caching tool definitions in `_discovered` under `threading.Lock()`.
   - Notably, MCP `sync_timetable_to_calendar` invokes `timetable_sync.apply(..., async_mode=False)` (blocking inline sync without `gcal_sync_jobs` or `gcal_audit_log` rows), whereas `POST /calendar/timetable/sync` runs `async_mode=True` (HTTP `202` + `ThreadPoolExecutor`).

3. **Security Trust Boundaries & Deterministic Write Gating**:
   - **Identity Injection Boundary**: `gcal_server.py` tools accept `erp_id: str` and perform no internal auth verification. `calendar_mcp_client._public_schema()` strips `"erp_id"` from JSON schemas exposed to the LLM, and `_make_handler()` discards any model-supplied `erp_id`/`request_context` before injecting `erp_id` exclusively from the HS256 JWT-verified `identity` (`server/api/auth.py::require_identity`).
   - **Deterministic Bypass & LLM Write Exclusion**: Unambiguous calendar status, sync, and confirmed unsync queries bypass the LLM entirely via `_required_calendar_tool()` -> `_run_calendar_tool()`. Even when the LLM is invoked, `TimetableAgent.run()` strips `sync_timetable_to_calendar` and `unsync_timetable_from_calendar` from `allowed_names`, and forces explicit confirmation checks (`_is_timetable_edit_confirmation`, `_is_calendar_unsync_intent`) before mutating either PostgreSQL `timetable_overrides` or Google Calendar.
   - **Role-Differentiated OAuth & Fernet Vault**: Students authorize `calendar.events` (read/write); faculty authorize `calendar.readonly`. OAuth CSRF state tokens use distinct JWT claims (`iss="aura-api"`, `aud="aura-gcal-oauth"`, `typ="gcal_oauth_state"`) with an allowlisted `return_to` redirect (`{"/", "/dashboard", "/settings/calendar"}`), and tokens are encrypted with Fernet (`GOOGLE_CALENDAR_VAULT_KEY`) inside SQLite (`0o700` dir, `0o600` file).

4. **Operational Readiness & Critical Findings**:
   - **Feature-Flagged Off in Render Blueprint**: `render.yaml` sets `AURA_CALENDAR_SYNC_ENABLED="false"`, causing `sync_router` endpoints to return HTTP `503` and `calendar_mcp_tools()` to return `[]`.
   - **SQLite Vault Path & Import-Time Binding Mismatch**: `token_vault.py`, `sync_status.py`, and `audit_log.py` default `GOOGLE_CALENDAR_VAULT_DB` to `/var/lib/aura/gcal_tokens.db`, whereas `server/rag/.env.example` and `.github/deploy/` Compose files configure `/var/lib/aura/google_calendar_vault.db`; additionally, `sync_status.py` and `audit_log.py` bind `_DB_PATH` at module import time (as `writer.py` does for `GOOGLE_CALENDAR_SEMESTER_END`).
   - **Multi-Worker & Ephemeral Container Risk**: `server/Dockerfile` runs `--workers 2` Gunicorn workers, each starting its own `notifier`, `google_calendar.scheduler`, `gcal-retry-worker`, and `ThreadPoolExecutor`, risking duplicate SQLite polling and `database is locked` contention; ephemeral containers without the `aura-vault:/var/lib/aura` mount lose OAuth tokens and synced event mappings on restart.
   - **`current_lab_group` Omission Across Non-REST Paths**: `AuraChatGraph` omits `current_lab_group` in `identity_payload` (and `/api/chat` omits `currentLabGroup` from the chat JWT), `gcal_server.py::_identity()` omits it on MCP syncs, and `scheduler.py` / `service.find_slots_starting_in()` omit it for nightly sync and push reminders—causing `get_effective_timetable` to run with `lab_group=None` and silently exclude `lab_group`-tagged lab rows (while REST `GET /timetable/me` honors it).
   - **Sync Engine, Scheduler & Disconnect Defects**: `retry_queue._process_due_retries()` always sends `POST` (even for failed `PATCH` updates), hardcodes `holidays=[]`, ignores `exam_calendar_id`, retries `CalendarNotLinked` 4 times, and relies on `ON CONFLICT DO NOTHING` without a `UNIQUE(erp_id, slot_key)` constraint; `writer.unsync_all()` and stale deletion ignore `exam_calendar_id`; `scheduler._run_nightly_sync()` silently defaults unconfigured students to Year 1 Sem 1 Sec A; `DELETE /calendar/disconnect` calls `unsync_all()` without `try/except` (failing with `500` if Google revoked the token); `GET /calendar/calendars` calls `calendarList` which fails (`403`/`502`) under `calendar.events`-only student tokens; `calendar_mcp_client._discovered` locks in `[]` permanently if first discovery fails.
   - **Unimplemented / Stubbed Surfaces**: Two-way webhook sync (`gcal_webhook_channels` DDL exists with no Watch API or receiver), `sync_policy="merge"` (falls through identically to `"overwrite"`), ad-hoc event/meeting creation, attendee management, faculty slot booking (`BookingConfirmationCard` legacy frontend artifact with no backend producer), frontend UI for `/calendar/preferences`, `/calendar/calendars`, `/calendar/audit`, `/calendar/timetable/sync/preview`, and `/calendar/slots/{faculty_erp_id}`, and `aura/app/settings/privacy/page.tsx` ("Coming soon").

---

## 2. Project Overview

### 2.1 What AURA Is
**AURA** (*"AURA · DAU Assistant"*, defined in `aura/app/layout.tsx` and `aura/public/manifest.json`) is a full-stack **Progressive Web App (PWA)** and multi-tier AI assistant built for **Dhirubhai Ambani University (DAU, formerly DA-IICT)** in Gandhinagar. It pairs a Next.js 16 App Router frontend (`aura/`) with a Python 3.11 FastAPI + LangGraph backend (`server/`), an optional GPU embedding/reranking microservice (`services/embedding-reranker/`), a PostgreSQL 15/16 application database (`server/db/`), Redis caching/deduplication, Pinecone vector search, and a Model Context Protocol (`FastMCP`) integration for Google Calendar (`server/rag/mcp_servers/gcal_server.py`).

### 2.2 Problems Solved Across User Personas
AURA serves four distinct caller roles (`BROAD_ROLES = {"student", "faculty", "admin", "guest"}` in `server/api/auth.py` and 13 fine-grained effective roles in `ALL_ROLES`):

1. **Students (`student`)**:
   - **Institutional & Academic Navigation**: Answers questions about academic requirements, course policies, exam rules, scholarships, placements, hostel rules, and faculty profiles from the markdown knowledge corpus (`data/`), with inline clickable citations opening the underlying markdown document (`aura/components/features/chat-ui/DocumentViewerSheet.tsx` -> `GET /documents/{doc_path:path}`).
   - **Personal Schedule & Elective/Lab Resolution**: Resolves a student's effective weekly timetable from cohort master schedules (`timetable_master`), elective selections (`student_elective_selections`), lab group assignments (`current_lab_group`), and personal overrides (`timetable_overrides`), both in the dashboard (`StudentAcademicDashboard.tsx` -> `GET /timetable/me`) and conversationally via `TimetableAgent` (`_n_timetable_read` / `_n_personal_tools`).
   - **Google Calendar Synchronization & Class Reminders**: Enables one-way sync of recurring weekly class schedules (with holiday `EXDATE` exclusions and configurable reminders) into the student's own Google Calendar via OAuth2 and MCP tools (`gcal_server.py`), alongside browser/PWA Web Push notifications 10 minutes before class (`notifier.py` + `aura/app/sw.ts`).
   - **Quota & BYOK Control**: Allows students to attach personal Gemini or Groq API keys (`user_llm_keys`, `aura/app/settings/api-keys/page.tsx`) to raise their daily question allowance from `AURA_QUOTA_NO_KEY` (default `3`/day) to `AURA_QUOTA_OWN_KEY` (default `20`/day).
2. **Faculty (`faculty` and fine-grained coordinator/convenor/dean roles)**:
   - **Teaching Schedule Aggregation**: Aggregates every row matching the faculty member's resolved initials (`user_identity_map.faculty_initials` matched against `timetable_master.faculty_name` in `pipeline/timetable/service.py`) into a read-only weekly teaching schedule (`GET /timetable/me` and conversational `get_my_teaching_schedule`).
   - **Read-Only Google Calendar Integration**: Supports `calendar.readonly` OAuth linking (`token_vault.py`) so `meetings_service.get_my_meetings()` (`GET /calendar/meetings`) can merge personal Google Calendar events into the faculty dashboard (`aura/components/ui/faculty-dashboard.tsx`), while `slot_service.get_available_slots()` computes 30-minute free windows (`09:00`–`18:00` IST) for authorized shared-course/BTP students (`GET /calendar/slots/{faculty_erp_id}`).
   - **Role-Scoped Document & ERP Access**: Fine-grained `role_bindings` (e.g., `faculty_coord:{program_id}`, `class_advisor:{dept}:{batch}`, `course_instructor:{code}`, `dean_students`, `dean_faculty`, `dean_academic`, `registrar`) control access to restricted documents (`internal_policies/`) and, when `ERP_DB_HOST` is configured, read-only ERP records via `AccessControlGate`.
3. **Administrators (`admin` -> `admin_staff` / `superadmin`)**:
   - **RBAC Binding & Identity Governance**: Admin dashboard (`aura/app/dashboard/admin-client.tsx`, `AdminAccessManager.tsx`, `server/api/routes/admin_routes.py`) manages `role_bindings` grants/revocations and user access status (`user_identity_map.is_active`).
   - **Observability, Query Tracing & Bug Triage**: Inspects per-stage latencies (`latency_logs`), full query execution traces and soft-failure diagnostics (`query_trace_logs`, `QueryTraceDashboard.tsx`), user activity stats (`UserActivityStats.tsx`), and triages user-submitted bug reports (`bug_reports`, `BugReportsDashboard.tsx`).
4. **Unauthenticated Guests (`guest`)**:
   - Can ask public university questions anonymously without Google SSO (`aura/app/api/chat/route.ts` mints dual HMAC-bound guest cookies via `aura/lib/auth/guest-identity.ts`), subject to the `AURA_QUOTA_NO_KEY` daily cap and strict `guest_gate` isolation from personal/restricted data.

### 2.3 Core Capabilities (Verified in Code)
| Capability | Implementation Status | Verified Entry Points & Modules |
|---|---|---|
| **Hybrid RAG Academic Q&A** | Implemented | `RetrievalPipeline` (`server/rag/pipeline/retrieval/retrieval_pipeline.py`), Pinecone dense + `BM25Okapi` sparse + `EntityRetriever` + RRF + `Reranker` + `AnswerGenerator` + `ResponsePrivacyFilter` |
| **Personal Timetable, Electives, Lab Groups & Overrides** | Implemented | `server/rag/pipeline/timetable/service.py`, `agent.py`, `tool_registry.py`, `timetable_routes.py`, `StudentAcademicDashboard.tsx`, `TimetableCard.tsx`, `TimetableEditModal.tsx`, `TimetableSetupCard.tsx` |
| **Google Calendar Sync via MCP** | Implemented (feature-flagged off in `render.yaml`) | `server/rag/mcp_servers/gcal_server.py` (`FastMCP`), `calendar_mcp_client.py`, `server/rag/pipeline/google_calendar/*`, `calendar_routes.py`, `aura/app/settings/calendar/page.tsx` (`AURA_CALENDAR_SYNC_ENABLED`) |
| **Web Push Class Reminders ("10 min before class")** | Implemented (runs in `api.py` startup; omitted in `app.py`) | `server/rag/pipeline/timetable/notifier.py`, `push_router` (`/push/*`), `aura/hooks/use-push-notifications.ts`, `aura/app/sw.ts` |
| **Speech-to-Text (STT) Voice Input** | Implemented (No TTS exists) | `POST /api/speech` (`aura/app/api/speech/route.ts`) -> `POST /speech` (`server/api/api.py` / `speech_routes.py`) -> `server/rag/pipeline/speech.py` (local `openai-whisper` or Groq `whisper-large-v3-turbo`). **Text-to-Speech (TTS) is not implemented anywhere in the repository.** |
| **Campus Pulse (Peer Reviews & Hostel Issues)** | Implemented (feature-flagged off by default) | `AURA_CAMPUS_PULSE_ENABLED` (`server/rag/pipeline/campus_pulse/*`), `018_campus_pulse.sql` |
| **BYOK LLM API Keys & Quota Tiers** | Implemented | `server/rag/pipeline/user_llm_keys.py`, `llm_key_routes.py`, `rate_limiter.py`, `aura/app/settings/api-keys/page.tsx` |
| **Bug Reporting & Admin Triage** | Implemented (screenshots gated by `AURA_BUG_REPORT_SCREENSHOTS`) | `bug_report_routes.py`, `BugReportModal.tsx`, `BugReportsDashboard.tsx`, `009_bug_reports.sql`, `012_bug_reports_admin.sql` |
| **Query Tracing & Diagnostics** | Implemented | `server/rag/pipeline/query_logger.py`, `query_diagnostics.py`, `admin_routes.py`, `013_query_trace_logs.sql`, `017_query_trace_diagnostics.sql` |
| **ERP Personal Records (CGPA/Grades/Attendance/Fees)** | Conditional on external ERP DB | `server/rag/erp_connector.py` (`_mode = "unavailable"` when `ERP_DB_HOST` is unset; returns `PERSONAL_RECORDS_UNAVAILABLE_RESPONSE`) |
| **Faculty Privacy / Data-Sharing Controls UI** | Unimplemented ("Coming soon" stub) | `aura/app/settings/privacy/page.tsx` explicitly states UniRP privacy APIs are not ready yet |

---

## 3. Technology Stack

### 3.1 Frontend & PWA (`aura/package.json`)
- **Language & Runtime**: TypeScript `5.7.3`, Node.js `22` (`.github/workflows/ci.yml`, `aura/Dockerfile` `node:22-alpine`), React `^19` (`react`, `react-dom`).
- **Framework**: Next.js `16.4.6` (`next` App Router with `output: "standalone"` in `aura/next.config.mjs`, `--webpack` build flag for Serwist compatibility).
- **Authentication & Security**: `next-auth` `^4.24.14` (Google OAuth + dev-only gated `CredentialsProvider`), `jsonwebtoken` `^9.0.3` (`@types/jsonwebtoken` `^9.0.10`), `zod` `^4.6.6`.
- **PWA & Service Worker**: `@serwist/next` `^9.5.11`, `serwist` `^9.5.11`.
- **UI, Styling & Visualization**: Tailwind CSS `^4.2.0` (`@tailwindcss/postcss` `^4.2.0`), `tw-animate-css` `^1.4.0`, `shadcn` `^4.8.0` (`@base-ui/react` `^1.5.0`, `class-variance-authority` `^0.7.1`, `clsx` `^2.1.1`, `tailwind-merge` `^3.3.1`), `lucide-react` `^1.16.0`, `sonner` `^2.0.7`, `recharts` `^3.9.2`, `framer-motion` `^12.40.0`, `gsap` `^3.15.0` (`@gsap/react` `^2.1.2`), `react-textarea-autosize` `^8.5.9`.
- **Markdown & Sanitization**: `react-markdown` `^10.1.0`, `remark-gfm` `^4.0.1`, `rehype-sanitize` `^6.0.0`.
- **Chat Streaming & Telemetry**: `aura/hooks/use-aura-chat.ts` reads `/api/chat` with native `fetch` and a custom `parseSSEStream` parser, with no AI SDK package; `@vercel/analytics` `1.6.1` (rendered conditionally when `process.env.VERCEL === '1'`).
- **Frontend Testing & Linting**: `vitest` `^4.1.10`, `@vitejs/plugin-react` `^6.0.3`, `jsdom` `^29.1.1`, `@testing-library/react` `^16.3.2`, `@testing-library/dom` `^10.4.1`, `@testing-library/jest-dom` `^6.9.1`, `@playwright/test` `1.61.0`, `eslint` `^9.39.4`, `eslint-config-next` `^16.4.6`.

### 3.2 Backend API, RAG & Agent Stack (`server/requirements.txt`, `server/requirements-lite.txt`, `server/rag/requirements.txt`)
- **Language & Runtime**: Python `3.11` (`python:3.11-slim` in `server/Dockerfile` and `server/Dockerfile.render`; `.github/workflows/ci.yml`).
- **Web Framework & ASGI/WSGI Servers**: `fastapi`, `uvicorn`, `gunicorn` (configured with `UvicornWorker` and `server/gunicorn.conf.py`), `pydantic`, `python-multipart`, `httpx`.
- **Agent Orchestration & LLM Frameworks**:
  - `langgraph` (`StateGraph`, `END` in `server/rag/pipeline/aura_chat_graph.py`).
  - `langchain>=1.4,<2`, `langchain-core>=1.7,<2`, `langchain-classic>=1.0.8,<2`, `langchain-text-splitters>=1.1,<2`, `langsmith>=0.14,<1`.
  - **MCP SDK**: `mcp>=1.26,<2` (`FastMCP` in `server/rag/mcp_servers/gcal_server.py`).
- **LLM Inference Transport & Providers**:
  - **`openai` Python SDK** (`from openai import OpenAI, APIStatusError, APIConnectionError` in `server/rag/pipeline/inference_router.py` and `server/rag/pipeline/speech.py`).
  - *Verification note*: Separate `groq`, `google-genai`, or `openrouter` Python SDKs are **not** in `requirements*.txt` and are **not** imported. Instead, `InferenceRouter` routes OpenAI-compatible HTTP calls to **Google Gemini** (`https://generativelanguage.googleapis.com/v1beta/openai`, default `GEMINI_MODEL=gemini-3.6-flash`, utility `GEMINI_UTILITY_MODEL` falling back to `GEMINI_MODEL` in code unless configured, e.g. `gemini-3.1-flash-lite` in `server/rag/.env.example` and `render.yaml`) and **Groq** (`https://api.groq.com/openai/v1`, default `GROQ_MODEL=openai/gpt-oss-120b`, utility `GROQ_UTILITY_MODEL=openai/gpt-oss-20b`), with optional self-hosted **vLLM** (`vllm/vllm-openai:latest`, `Qwen/Qwen3-32B-AWQ`) defined in `.github/deploy/node2/docker-compose.yml` and `node3/docker-compose.yml`.
- **Retrieval, Embeddings, Reranking & Speech**:
  - **Vector Store**: `pinecone>=10,<11` (`server/rag/pipeline/retrieval/pinecone_client.py`) supporting local/remote embeddings or Pinecone Inference (`llama-text-embed-v2`).
  - **Sparse & Fuzzy Retrieval**: `rank-bm25` (`BM25Okapi`), `rapidfuzz>=3.5.0`, `numpy`.
  - **Full Stack (`server/requirements.txt`)**: `sentence-transformers`, `transformers`, `torch`, `openai-whisper` (+ system `ffmpeg` in `server/Dockerfile`).
  - **Lite Stack (`server/requirements-lite.txt`, used by `server/Dockerfile.render` for 512 MB hosts)**: Omits `torch`, `sentence-transformers`, `transformers`, and `openai-whisper`; requires `EMBEDDING_PROVIDER=pinecone`, `RERANKER_MODE=off`, and `SPEECH_PROVIDER=groq`.
- **Security, Auth, Notifications & Utilities**: `PyJWT`, `cryptography` (`Fernet` / `MultiFernet` for `user_llm_keys.py` and `token_vault.py`), `bcrypt`, `requests`, `beautifulsoup4`, `pywebpush` (VAPID Web Push), `python-dotenv`, `PyYAML`, `prometheus-client`.
- **Backend Testing & Static Checking**: `pytest`, `httpx` (`TestClient`), `pyrightconfig.json`.

### 3.3 Standalone Embedding & Reranker Microservice (`services/embedding-reranker/requirements.txt`)
- `fastapi>=0.100.0`, `uvicorn[standard]>=0.22.0`, `pydantic>=2.0.0`, `requests>=2.28.0`, `prometheus-client>=0.17.0`.
- `sentence-transformers>=2.2.2`, `transformers>=4.30.0`, `torch>=2.0.0` (defaults to `BAAI/bge-base-en-v1.5` in `app/main.py`, overridden in `.github/deploy/node4/docker-compose.yml` to `BAAI/bge-m3` and `BAAI/bge-reranker-v2-m3` on CUDA).

### 3.4 Persistence, Infrastructure & CI/CD Tooling
- **Databases & Caches**:
  - **PostgreSQL**: `postgres:15-alpine` (`docker-compose.yml` local dev on port `5434:5432`), `postgres:16-alpine` (`.github/deploy/docker-compose.prod.yml` & `node1/docker-compose.yml`), `postgres:16` (CI `fresh-database` job), or managed Supabase session pooler (`render.yaml`). Driver: `psycopg2-binary`.
  - **SQLite (WAL mode)**: Python `sqlite3` for `GOOGLE_CALENDAR_VAULT_DB` (`gcal_tokens`, `gcal_synced_events`, `gcal_retry_queue`, `gcal_dlq`, `gcal_webhook_channels`, `gcal_sync_jobs`, `gcal_audit_log`).
  - **Redis**: `redis>=5.0.0` (`redis:7-alpine` in prod/node1 compose, or Upstash `rediss://` in `render.yaml`) for daily quota counters, Web Push dedup (`SETNX`), response caching, and Campus Pulse cache invalidation.
  - **Pinecone**: Serverless cosine index (`pinecone>=10,<11`) for dense chunk vectors (alongside legacy `qdrant/qdrant:latest` service definition in `.github/deploy/node4/docker-compose.yml`).
- **Reverse Proxy, Observability & Hosting**:
  - **NGINX**: `nginx:1.27-alpine` (`.github/deploy/nginx/nginx.conf`) with TLS termination, NAT-aware `limit_conn`/`limit_req` shedding, and SSE unbuffered proxying.
  - **Monitoring**: `prom/prometheus:latest`, `grafana/grafana:latest`, `quay.io/martinhelmich/prometheus-nginxlog-exporter:v1.11.0`.
  - **Deploy Targets**: Vercel (frontend) + Render free tier (`render.yaml` + `server/Dockerfile.render`) OR 4-node Docker Compose cluster (`.github/deploy/node1`–`node4`).
  - **CI/CD & Load Testing**: GitHub Actions (`.github/workflows/*.yml`), `locust` scripts in `loadtest/`.

---

## 4. Overall Project Architecture

AURA follows a layered, BFF-mediated architecture where the browser never holds long-lived backend credentials or calls internal resolution endpoints directly.

### 4.1 Layer-by-Layer Breakdown

#### 1. Frontend & BFF Layer (`aura/`)
- **App Router Pages**:
  - `/` (`aura/app/page.tsx`) renders `ChatShell` (`ChatShell.tsx`) for chat, voice input, citation viewing, and inline calendar/timetable action cards.
  - `/login` (`aura/app/login/page.tsx`) initiates Google OAuth (`@dau.ac.in` domain-enforced in `aura/lib/auth/options.ts`) or anonymous guest continuation.
  - `/dashboard` (`aura/app/dashboard/page.tsx`) branches by `session.user.role`: guests redirect to `/`, `student` renders `StudentAcademicDashboard`, and `faculty`/`admin` render `DashboardShell` (faculty schedule + meetings, or admin panels).
  - `/settings` (`aura/app/settings/page.tsx`) links to `/settings/calendar` (rendered for `student` only in UI), `/settings/api-keys`, and `/settings/privacy` (stub).
- **Session & Route Gate (`aura/proxy.ts`)**:
  - Validates the NextAuth JWT cookie (`getToken`). Static assets, `/api/auth`, `/offline`, and `PUBLIC_API_PATHS` (`/api/chat`, `/api/documents`, `/api/memory`) bypass the gate so anonymous guests can chat and view public citations. All other pages redirect unauthenticated users to `/login` and unauthenticated `/api/*` calls receive `401`.
- **BFF API Proxy Routes (`aura/app/api/**`)**:
  - Every route reads the NextAuth session via `getServerSession(authOptions)` (or mints dual HMAC-bound guest cookies in `/api/chat` via `guest-identity.ts`), signs a short-lived (`15m`) HS256 internal JWT (`aura/lib/auth/internal-jwt.ts` with `iss: "aura-next"`, `aud: "aura-api"`), and proxies to `BACKEND_URL`.
- **Service Worker (`aura/app/sw.ts`)**:
  - Built with `@serwist/next` (precaching `/offline`). Explicitly registers a `NetworkOnly` rule for all same-origin `/api/*` routes before `defaultCache` so authenticated API responses are never cached in `CacheStorage`, and handles `push` / `notificationclick` events (`tag: "aura-timetable-reminder"`).

#### 2. Edge & Backend API Layer (`server/api/`)
- **NGINX Edge (`.github/deploy/nginx/nginx.conf`)**:
  - Terminates TLS, denies `/backend/internal` and `/backend/metrics` (returning `404`), proxies `/api/chat` (SSE, `proxy_buffering off`, `proxy_read_timeout 180s`), `/api/speech` (`25m` body cap), `/api/auth`, and `/` to `aura:3000`, and exposes `/backend/*` to `backend:8000` for non-browser/OAuth callback traffic (e.g., `GOOGLE_CALENDAR_REDIRECT_URI=https://aura.dau.ac.in/backend/calendar/callback`).
- **Dual FastAPI Entrypoints — Critical Divergence (`server/api/api.py` vs `server/api/app.py`)**:
  - **Production Container Entrypoint (`server/api/api.py`)**: Loaded by `server/Dockerfile` (`gunicorn api.api:app -k uvicorn.workers.UvicornWorker`), `server/Dockerfile.render` (`uvicorn api.api:app`), and local CLI (`uvicorn api.api:app --reload`). Uses `create_public_api()` (which adds `PeerRateLimit` when `AURA_IP_REQUESTS_PER_MINUTE > 0`), adds `prometheus_request_middleware`, inline `log_latency_middleware` (note: **only** logs `/chat`, skipping `/chat/stream`), `CORSMiddleware`, and `SecurityHeadersMiddleware` (pure-ASGI). Mounts 11 routers (`identity`, `admin`, `calendar`, `timetable`, `push`, `profile`, `chat`, `memory`, `history`, `llm_key`, `bug_report`), defines `/speech`, `/health`, `/health/detail`, `/documents/{doc_path:path}`, and dev-only `/metrics` inline, and attaches `@app.on_event("startup")` / `shutdown` hooks that start `pipeline.timetable.notifier.start_scheduler()` and (when `calendar_sync_enabled()`) `pipeline.google_calendar.scheduler.start_scheduler()`.
  - **Secondary App Factory (`server/api/app.py`)**: Defines `create_app()` with an `@asynccontextmanager _lifespan` and `register_latency_middleware` (which logs both `/chat` and `/chat/stream`), mounts `speech_router` and `health_router` in addition to the 11 routers above, but **omits** `/documents/{doc_path:path}`, `/metrics`, `notifier.start_scheduler()`, and `google_calendar.scheduler.start_scheduler()`.
- **Request Authentication & Context (`server/api/auth.py`, `server/api/request_context.py`)**:
  - `require_identity` verifies the HS256 JWT (`iss="aura-next"`, `aud="aura-api"`, `options={"require": ["exp"]}`), returning an `Identity` dataclass. `chat_routes.py::_resolve_request()` then resolves `effective_role` via `role_bindings` (`resolve_effective_role`), resolves `AcademicScope` (`AcademicScopeResolver`), loads user BYOK keys (`load_keys`), and checks Campus Pulse draft state.

#### 3. AI/RAG & Agent Layer (`server/rag/`)
- **Facade (`server/rag/rag.py`)**: `AURA.chatbot` lazily instantiates `AuraChatGraph` (`server/rag/pipeline/aura_chat_graph.py`), warmed on a background daemon thread at startup (`warm_aura_in_background()` unless `AURA_WARMUP=0`).
- **`AuraChatGraph` Node Topology (`server/rag/pipeline/aura_chat_graph.py`)**:
  - **Standard Flow (`AURA_UNIFIED_PLANNER=false` and `AURA_CAMPUS_PULSE_ENABLED=false`, default in `render.yaml` & `server/Dockerfile.render`)**:
    1. `greeting_check` (entry point) — deterministic canned greeting/meta replies.
    2. `safety_guardrail` — `QueryGuardrail.classify()`, skipped for deterministic `_is_low_risk_timetable_sync_turn` turns; splits compound off-topic checks via `scope_recheck`.
    3. `wellness_check` — `WellnessGuardrail.check()`, bypassed when `_is_calendar_workflow_turn()` is true.
    4. `understand` — `QueryUnderstanding.understand()` resolves follow-ups and splits compound messages into `state["questions"]` (skipped for non-compound personal action turns so regex write gates evaluate exact user text).
    5. `profile_fast_path` — answers pure identity queries without RAG/ERP.
    6. `timetable_read` (`_n_timetable_read`) — deterministic `is_own_timetable_query` (`SCOPE_PERSONAL`) or `is_cohort_timetable_query` (`SCOPE_PUBLIC_TIMETABLE`) routed to `TimetableAgent.run()`. Supports compound `_tool_lane` so remaining sub-questions flow downstream.
    7. `personal_tools` (`_n_personal_tools`) — student-only gated path for calendar connect/sync/unsync, timetable overrides, elective selections, and cohort changes. Intercepts connect/initial-unsync intents deterministically (`action_required`) and delegates tool execution to `TimetableAgent.run(..., tool_scope=SCOPE_PERSONAL_ACTIONS)`.
    8. `classify` — `PersonalQueryClassifier.classify()` (parallel `_classify_many` + `merge_classifications` for compound queries).
    9. `guest_gate` — blocks `PERSONAL`/`MIXED`/`AGGREGATE` for `guest`.
    10. `strict_guardrail` — fail-closed safety check for personal/aggregate queries.
    11. `personal_data` — `AccessControlGate` + `AuditLog` + `ERPConnector` (when `ERP_DB_HOST` is set) + `ERPContextBuilder`.
    12. `public_rag` — `RetrievalPipeline.get_context()` / `get_multi_context()` (or `retrieve_planned()` when `folder_plan` exists).
    13. `generate` -> `END` — `AnswerGenerator.generate()` (with `on_delta` streaming), `ResponsePrivacyFilter`, `filter_sources_by_citations`, and `strip_sources_marker`.
  - **Unified Planner / Campus Pulse Flow (`AURA_UNIFIED_PLANNER=true` or `AURA_CAMPUS_PULSE_ENABLED=true`)**:
    - When `pulse_enabled()` is true, `pulse_confirm` becomes the entry point (handling pending review/issue confirmation drafts) before `greeting_check`.
    - `greeting_check` routes to `plan_turn` (`_n_plan_turn`) instead of `safety_guardrail`.
    - `_n_plan_turn` runs a crisis regex fast-check (`WellnessGuardrail._fallback_check`), calls `self.pipeline.planner.plan_turn()`, enforces safety/off-topic/wellness verdicts, routes Campus Pulse intents to `pulse_contribute` / `pulse_read`, **short-circuits pure `public_rag` directly to `public_rag`** (setting `folder_plan`, `questions`, `rag_questions`), and otherwise calls `allow_tool_workflow()` and routes to `safety_guardrail` (when `plan["intent"] != "public_rag"` or `_has_personal_action_signal()` is true).
- **`TimetableAgent` & MCP Layer**:
  - `TimetableAgent` (`server/rag/pipeline/timetable/agent.py`) binds 10 native timetable tools (`tool_registry.py`) and 4 student-scoped Google Calendar MCP tools (`calendar_mcp_client.py` -> `gcal_server.py`) inside a single-process thread-bridged SDK invocation (`await gcal_server.mcp.list_tools()` / `call_tool()`).
- **RAG Retrieval & Reranking**:
  - Combines Pinecone dense search (`Retriever.embed_query` via Pinecone Inference, remote `EMBEDDING_SERVICE_URL`, or local `BAAI/bge-base-en-v1.5`), local `BM25Okapi` sparse search (`metadata.json`), `EntityRetriever` (`entity_index.json`), RRF fusion, and `Reranker` (remote `RERANKER_SERVICE_URL`, local `BAAI/bge-reranker-v2-m3`, or bypassed when `RERANKER_MODE=off`).

#### 4. Embedding & Reranker Microservice (`services/embedding-reranker/app/main.py`)
- Standalone FastAPI app on port `8001` exposing `/embed`, `/rerank`, `/health`, and `/metrics`.
- Guards GPU/CPU inference with `threading.Semaphore(MAX_CONCURRENT_INFERENCE)` (default `4`), bounded waiter queue (`INFERENCE_MAX_QUEUE=16`, `INFERENCE_QUEUE_TIMEOUT=5s`), and a `MAX_REQUEST_BYTES` (`1 MiB`) HTTP middleware.

#### 5. Persistence Layer
- **PostgreSQL (`AUTH_DB_URL`)**: Identities, RBAC bindings, audit logs, academic scope, canonical & override timetables, electives, push subscriptions/logs, BYOK LLM keys, bug reports, latency/query trace logs, chat history snapshots, user memories, and Campus Pulse tables.
- **SQLite Token Vault (`GOOGLE_CALENDAR_VAULT_DB`)**: Fernet-encrypted Google OAuth tokens, user calendar preferences, synced event mappings/hashes, sync jobs, retry queue, dead-letter queue, audit log, and unused webhook channel table.
- **Redis (`REDIS_URL`)**: Daily per-identity and platform quota reservation, Web Push reminder dedup (`SETNX`), response cache (`response_cache.py`), and user memory/Campus Pulse caching (degrades gracefully to in-memory stores in single-worker dev).
- **Pinecone + Local Artifacts**: Dense vectors in Pinecone; `server/rag/pipeline/vector_store/{metadata.json, entity_index.json, manifest.json}` on local disk for BM25 and entity retrieval.

#### 6. External Services
- **Google OAuth2**: NextAuth workspace login (`@dau.ac.in`) + Calendar OAuth (`https://accounts.google.com/o/oauth2/v2/auth`, `https://oauth2.googleapis.com/token`, `https://oauth2.googleapis.com/revoke`).
- **Google Calendar v3 REST & Batch API**: `/calendar/v3/calendars/{id}/events`, `/batch/calendar/v3` (`multipart/mixed` up to 50 ops/batch), `/calendar/v3/users/me/calendarList`.
- **LLM & Speech Providers**: Gemini OpenAI-compat API, Groq OpenAI-compat API (chat + Whisper STT), Pinecone Inference API (`llama-text-embed-v2`), Web Push endpoints (browser push services via `pywebpush`/VAPID).

### 4.2 End-to-End Application Execution Flow (Chat Turn)
1. **Browser (`aura/hooks/use-aura-chat.ts`)**: User submits a prompt. The hook appends the message optimistically, slices the unsummarized history tail (`prepareBackendHistory`), and sends `POST /api/chat` with `{question, history, summary, threadId, studentProfile}`.
2. **Next.js Proxy & BFF (`aura/proxy.ts` -> `aura/app/api/chat/route.ts`)**: `/api/chat` is in `PUBLIC_API_PATHS` so `proxy.ts` lets it through. `handleChatPost()` validates the body with Zod, reads `getServerSession(authOptions)` (or mints dual HMAC guest cookies), signs an HS256 internal JWT (`signInternalJwt`, 15m TTL, `iss: "aura-next"`, `aud: "aura-api"`), and forwards `POST ${BACKEND_URL}/chat/stream` with `Authorization: Bearer <jwt>`.
3. **FastAPI Gateway (`server/api/api.py` -> `server/api/routes/chat_routes.py::chat_stream`)**:
   - `PeerRateLimit` checks the per-identity/per-peer RPM cap.
   - `require_identity` verifies the HS256 internal JWT.
   - `_prepare_request` resolves `effective_role`, `AcademicScope`, Campus Pulse pending state, and decrypts any BYOK `UserLLMKeys`.
   - Checks shared public `ResponseCache` (if eligible); on miss, acquires `chat_queue_lock` (bounded by `CHAT_QUEUE_WAIT_TIMEOUT=8s`, shedding with `503 Retry-After: 5`) and reserves daily identity + platform quota in Redis (`_chat_reservation`).
4. **LangGraph Orchestrator (`AuraChatGraph.chat`)**:
   - Runs `ConversationMemory.prepare()` and `UserMemoryStore.get()` (if `AURA_INJECT_USER_MEMORY=true`), binds `UserLLMKeys` into `ContextVar`, and invokes `self._graph.invoke(initial_state)` under `model_call_budget`.
   - Depending on the message, the graph exits early at `greeting_check`, `safety_guardrail`, `wellness_check`, `profile_fast_path`, `timetable_read` (`TimetableAgent`), `personal_tools` (`TimetableAgent` + `calendar_mcp_client` -> `gcal_server.mcp`), `guest_gate`, or proceeds through `personal_data` / `public_rag` (`RetrievalPipeline`) -> `generate` (`AnswerGenerator` streaming tokens via `on_delta`).
5. **SSE Stream & BFF Relay (`chat_routes.py` -> `aura/app/api/chat/route.ts`)**:
   - `event_source()` streams JSON SSE lines (`text-delta`, `summary-update`, `profile-update`, `citations`, `personal-data-flag`, `timetable-changed`, `calendar-action`, `thread-continuation`, `quota`, `error`, and `[DONE]`) via `_ChatStream` (cancelling the worker thread if the client disconnects).
   - `relaySseEvent()` in `/api/chat/route.ts` normalizes `citations` keys (`start_line` -> `startLine`, `end_line` -> `endLine`) and forwards all other SSE events verbatim.
   - `chat_stream` records `query_trace_logs` asynchronously and commits/refunds the Redis quota reservation.
6. **UI Rendering (`use-aura-chat.ts` -> `MessageList.tsx` -> `Message.tsx`)**:
   - Appends `text-delta` chunks live, renders citation pills (`DocumentViewerSheet`), dispatches `window` event `"aura:timetable-changed"` on `timetable-changed`, renders `ConnectCalendarCard` / `TimetableSyncConfirmationCard` / `TimetableSyncCard` on `calendar-action`, updates rolling thread `summary`, and redacts `is_personal_data` message bodies before `chat_history` PostgreSQL persistence.

---

## 5. Complete Project Structure

### 5.1 Verified Directory Tree (`/Users/meetvirugama/AURA`)

```text
/Users/meetvirugama/AURA/
├── AGENTS.md / CLAUDE.md / README.md / LICENSE / RELEASES.md
├── AURA_AI_IMPLEMENTATION.md / AURA_LAUNCH_PLAN.md / AURA_NOTES_FOR_PARTH.md
├── REVIEW_FIXES.md / UNIFIED_RAG_IMPLEMENTATION.md / UPLOADED_FIXES.md
├── .dockerignore
├── .releaserc.json
├── docker-compose.yml                  # Local PostgreSQL 15 Alpine (port 5434:5432)
├── pyrightconfig.json                  # Extra paths for ingestion/chunking
├── render.yaml                         # Render free-tier web service blueprint
│
├── .github/
│   ├── CODEOWNERS
│   ├── deploy/
│   │   ├── .env.prod.example
│   │   ├── README.md
│   │   ├── docker-compose.prod.yml     # Single-host full prod stack (nginx/aura/backend/pg/redis/prom/grafana)
│   │   ├── nginx.conf & nginx/nginx.conf
│   │   ├── monitoring/                 # prometheus.yml, grafana-*.yml, dashboards/, nginxlog-exporter.hcl
│   │   ├── node1/                      # Node 1 compose + .env.node1.example (edge + apps + pg + redis)
│   │   ├── node2/                      # Node 2 compose + .env.node2.example (vLLM GPU 1)
│   │   ├── node3/                      # Node 3 compose + .env.node3.example (vLLM GPU 2)
│   │   ├── node4/                      # Node 4 compose + .env.node4.example (Qdrant + embedding-reranker + prom/grafana)
│   │   └── scripts/                    # deploy-apps.sh, deploy-cluster.sh, deploy-node2..4.sh, lib/remote.sh
│   ├── scripts/                        # prepare_memory_metadata.py, render_memory_probe.py
│   └── workflows/                      # ci.yml, cd.yml, evaluate-corpus.yml, ingest-corpus.yml, release.yml, render-memory.yml, setup-pinecone-index.yml
│
├── aura/                               # Next.js 16.4.6 PWA Frontend & BFF
│   ├── .dockerignore / .env.example / Dockerfile
│   ├── components.json / eslint.config.mjs / next.config.mjs / postcss.config.mjs / tsconfig.json
│   ├── package.json / package-lock.json / pnpm-lock.yaml / pnpm-workspace.yaml
│   ├── playwright.config.ts / vitest.config.ts / vitest.setup.ts
│   ├── proxy.ts                        # Next.js request auth gate
│   ├── app/
│   │   ├── globals.css / layout.tsx / page.tsx / providers.tsx / sw.ts
│   │   ├── dashboard/                  # page.tsx, dashboard-shell.tsx, admin-client.tsx, loading.tsx, error.tsx
│   │   ├── login/page.tsx
│   │   ├── offline/page.tsx
│   │   ├── settings/                   # page.tsx, api-keys/page.tsx, calendar/page.tsx, privacy/{page,loading,error}.tsx
│   │   └── api/
│   │       ├── admin/                  # bindings/[bindingId], bug-reports/{,stats,[id],[id]/screenshot}, latency, queries/{,stats,[id]}, stats/users, users/{access,[erpId]/bindings}
│   │       ├── auth/                   # [...nextauth], guest, history, token
│   │       ├── bug-report/route.ts
│   │       ├── calendar/               # connect, disconnect, meetings, status, timetable/sync
│   │       ├── chat/route.ts
│   │       ├── documents/route.ts
│   │       ├── memory/route.ts
│   │       ├── profile/                # cohort, cohort-options
│   │       ├── push/                   # subscribe, vapid-public-key
│   │       ├── settings/llm-keys/      # route.ts, [provider]/route.ts
│   │       ├── speech/route.ts
│   │       └── timetable/              # me, electives, changes/{,[id]}
│   ├── components/
│   │   ├── features/
│   │   │   ├── chat-ui/                # ChatShell, Composer, Header, Sidebar, MessageList, Message, CalendarConfirmationCard, TimetableSyncCard, TimetableSyncConfirmationCard, calendar-sync-presentation.ts, DocumentViewerSheet, BugReportModal, ProfileModal, StudentDashboard, FacultyDashboard, EmptyState, InstallPromptBanner, StreamingIndicator
│   │   │   ├── dashboard/              # StudentAcademicDashboard, TimetableCard, TimetableEditModal, TimetableSetupCard, AdminAccessManager, BugReportsDashboard, QueryTraceDashboard, UserActivityStats, DashboardSkeleton
│   │   │   └── onboarding/             # CohortOnboarding.tsx
│   │   └── ui/                         # Legacy/base UI primitives (faculty-dashboard.tsx, message.tsx, button.tsx, etc.)
│   ├── hooks/                          # use-aura-chat.ts, use-calendar-sync-status.ts, use-cohort-profile.ts, use-document-viewer.tsx, use-electives.ts, use-google-calendar-sync.ts, use-llm-keys.ts, use-push-notifications.ts, use-pwa-install.ts, use-timetable-editor.ts, use-timetable.ts
│   ├── lib/                            # api/{backend,http-error,llm-keys-proxy}.ts, auth/{chat-storage,guest-identity,internal-jwt,options,secrets}.ts, db/chat-db.ts, api-error.ts, auth-client.ts, chat-history.ts, chat-types.ts, document-cache.ts, errors.ts, llm-keys-types.ts, toast.ts, utils.ts
│   ├── public/                         # manifest.json, icons, aura-logo.svg
│   └── tests/                          # Vitest unit tests + e2e/smoke.spec.ts
│
├── server/                             # Python 3.11 FastAPI Backend, DB & RAG
│   ├── .dockerignore / Dockerfile / Dockerfile.render / README.md
│   ├── gunicorn.conf.py / requirements.txt / requirements-lite.txt
│   ├── api/
│   │   ├── __init__.py / api.py / app.py / auth.py / deps.py / schemas.py
│   │   ├── academic_scope_persist.py / document_access.py / request_context.py
│   │   ├── metrics.py / metrics_multiproc.py
│   │   ├── faculty_emails.json / faculty_initials.json
│   │   ├── middleware/                 # latency.py, public_api.py, security_headers.py
│   │   └── routes/                     # admin_routes.py, bug_report_routes.py, calendar_routes.py, chat_routes.py, health_routes.py, history_routes.py, identity_routes.py, llm_key_routes.py, memory_routes.py, speech_routes.py, timetable_routes.py
│   ├── db/
│   │   ├── __init__.py / connection.py / migrate.py
│   │   ├── import_timetable.py / seed_identity_map.py / chat_history.py
│   │   ├── migrations/                 # 000_create_aura_app.sql .. 018_campus_pulse.sql (20 files)
│   │   ├── scripts/                    # cleanup_legacy_timetable_rows.sql, grant_admin_access.sql
│   │   └── seeds/                      # admin_access.csv, grant_admin_access.sql, seed_campus_entities.py
│   ├── pipeline/query_logger.py        # Legacy/shim logger path
│   ├── rag/
│   │   ├── .env.example / pytest.ini / rag.py / requirements.txt / README.md / 03_database_schema.md / retrieval_metrics.md
│   │   ├── access_control.py / audit_log.py / audit_log_archiver.py / erp_connector.py / erp_context_builder.py / generate_cluster_csv.py / institution_resolver.py / personal_query_classifier.py / privacy_filter.py
│   │   ├── config/institution_aliases.json
│   │   ├── eval/                       # Baseline, RAGAS, phase5 probes & datasets
│   │   ├── mcp_servers/                # __init__.py, gcal_server.py
│   │   ├── p&q/                        # calendar_mcp_system_prompt.md
│   │   └── pipeline/
│   │       ├── aura_chat.py / aura_chat_graph.py / config.json / exceptions.py
│   │       ├── india_time.py / inference_router.py / langchain_runtime.py / latency_tracker.py / llm_context.py / model_call_budget.py / multi_question.py / observability.py / prompt_loader.py / query_diagnostics.py / query_logger.py / rate_limiter.py / redis_client.py / sampling.py / speech.py / token_budget.py / user_llm_keys.py
│   │       ├── campus_pulse/           # entities.py, moderator.py, nodes.py, retriever.py, store.py
│   │       ├── generation/             # answer_generator.py, grounding_notices.py
│   │       ├── google_calendar/        # audit_log.py, change_detector.py, client.py, meetings_service.py, retry.py, retry_queue.py, revoke.py, scheduler.py, slot_service.py, sync_job.py, sync_status.py, timetable_sync.py, token_vault.py, writer.py
│   │       ├── guardrails/             # query_guardrail.py, wellness_guardrail.py
│   │       ├── ingestion/              # build_entity_index.py, build_retrieval_bundle.py, sync_db.py, sync_incremental.py, chunking/, embeddings/
│   │       ├── memory/                 # cache_scope.py, conversation_memory.py, history_hygiene.py, history_window.py, postgres_memory.py, response_cache.py, user_memory.py, tests/
│   │       ├── personal_data/          # tracking_store.py
│   │       ├── prompts/                # answer_context.py, retrieval.py
│   │       ├── retrieval/              # artifacts.py, bm25_retriever.py, context_builder.py, entity_retriever.py, folder_planner.py, langchain_retrievers.py, multi_query.py, pinecone_client.py, planned_retrieval.py, query_planner.py, query_rewriter.py, query_understanding.py, rbac.py, relevance.py, reranker.py, retrieval_pipeline.py, retriever.py, rrf.py, topic_query.py
│   │       ├── timetable/              # agent.py, calendar_mcp_client.py, notifier.py, service.py, tool_registry.py, xlsx_parser.py
│   │       ├── vector_store/           # entity_index.json, manifest.json, metadata.json
│   │       └── tests/                  # 80+ unit test modules
│   ├── scripts/                        # import_timetable_xlsx.py, import_lab_timetable.py, import_timetable_from_json.py, generate_timetables.py, build_faculty_initials.py, load_timetable.sql, benchmark_stt.py, validate_auth.py, etc.
│   └── tests/                          # API, DB migration, launch, ingestion & probe tests
│
├── services/
│   └── embedding-reranker/
│       ├── Dockerfile / requirements.txt
│       └── app/                        # __init__.py, main.py
│
├── data/                               # University markdown corpus + raw Excel timetable
│   ├── academics/ (incl. timetable/, lab/, course policies/, academic_calendar/, academic_requirements/, programs_of_study/, leadership/, accreditation/, careers/, procurement/)
│   ├── achievements/, administration/, admissions/, alumni/, announcements/, careers/, cep/, events/, faculty/, governance/, infrastructure/, internal_policies/, news_articles/, notices/, people/, placements/, policies/, research/, student_faculty/, student_services/
│   └── time_table/Lecture_TT_Autumn2026-27_v9.xlsx
│
├── scripts/                            # Corpus auditing, formatting, ingestion & Pinecone setup scripts
├── loadtest/                           # loadtest_inference_router.py, loadtest_nginx.py
├── registry/                           # URL Collections.xlsx
└── reports/                            # phase2/, phase3/, phase4/, phase5/, phase6/ evaluation & checkpoint reports
```

### 5.2 Key Folders, Configurations, Entry Points & Scripts Responsibility Table

| Path | Category | Responsibility |
|---|---|---|
| `docker-compose.yml` | Root Config | Spins up local PostgreSQL 15 (`postgres:15-alpine`, DB `aura_auth`, user `aura_app`, host port `5434`). |
| `render.yaml` | Deploy Blueprint | Configures Render free-tier Docker web service `aura-backend` (`server/Dockerfile.render`, `/health/ready` check) and holds the live settings, `AURA_CALENDAR_SYNC_ENABLED` among them. |
| `pyrightconfig.json` | Tooling Config | Adds `server/rag/pipeline/ingestion` and `chunking` to Pyright module search paths. |
| `aura/next.config.mjs` | Frontend Config | Enables `output: "standalone"`, `@serwist/next` (`app/sw.ts` -> `public/sw.js`), and strict CSP/HSTS/Permissions-Policy security headers. |
| `aura/proxy.ts` | Frontend Entry / Middleware | Enforces NextAuth JWT session gating for pages/APIs while permitting public/guest access to `/api/chat`, `/api/documents`, `/api/memory`, and static assets. |
| `aura/app/api/chat/route.ts` | BFF Entrypoint | Validates chat payloads, handles NextAuth or dual-cookie guest identity, mints HS256 internal JWT, and proxies/normalizes `/chat/stream` SSE events. |
| `aura/app/sw.ts` | PWA Service Worker | Forces `NetworkOnly` on all `/api/*` requests and renders Web Push class reminders (`push` / `notificationclick`). |
| `server/Dockerfile` & `server/gunicorn.conf.py` | Backend Container | Runs `gunicorn api.api:app -k uvicorn.workers.UvicornWorker` with Prometheus multiprocess directory lifecycle hooks (`on_starting`, `child_exit`). |
| `server/Dockerfile.render` | Lite Container | Builds 512 MB-compatible image (`requirements-lite.txt`, Pinecone Inference + Groq STT + `RERANKER_MODE=off`), runs `python db/migrate.py` then single-worker `uvicorn api.api:app`. |
| `server/api/api.py` | Primary Backend Entrypoint | Instantiates `create_public_api()`, registers middlewares, mounts 11 routers + inline `/speech`, `/health`, `/documents`, `/metrics`, and starts timetable notifier + Google Calendar schedulers. |
| `server/api/app.py` | Secondary App Factory | Alternative `create_app()` with `_lifespan`, `register_latency_middleware`, `speech_router`, `health_router` — omits `/documents`, `/metrics`, and background schedulers. |
| `server/rag/rag.py` | RAG Facade | Exposes `AURA.ask()`, lazily instantiating `AuraChatGraph`. |
| `server/rag/pipeline/aura_chat_graph.py` | Orchestrator | LangGraph `StateGraph` orchestrating guardrails, understanding, `TimetableAgent`, access control, ERP, Campus Pulse, RAG, and generation. |
| `server/rag/mcp_servers/gcal_server.py` | MCP Server | Defines `FastMCP("aura-google-calendar")` and its 4 `@mcp.tool()` calendar sync tools (plus `stdio` `main()`). |
| `services/embedding-reranker/app/main.py` | ML Microservice | Serves `SentenceTransformer` embeddings (`/embed`) and cross-encoder reranking (`/rerank`) on port `8001` with semaphore backpressure and Prometheus metrics. |
| `server/db/migrate.py` | DB Runner | Applies unrecorded `.sql` files from `server/db/migrations/` in sorted order and records them in `_migrations`. |
| `server/scripts/*` & `scripts/*` | Operational Scripts | Excel/JSON/PDF timetable importers (`import_timetable_xlsx.py`, `import_lab_timetable.py`, `generate_timetables.py`), faculty initials builder, corpus formatting/auditing, Pinecone setup & ingestion (`execute_ingestion.py`). |
| `.github/workflows/*.yml` | CI/CD Pipelines | `ci.yml` (`fresh-database`, `frontend`, `backend`, `phase5-focused`), `cd.yml` (4-node self-hosted cluster deploy), corpus ingestion/eval, Pinecone index setup, semantic release. |
| `.github/deploy/*` | Cluster Deploy | Compose stacks, NGINX edge configs, Prometheus/Grafana provisioning, and rsync/SSH deploy scripts for Nodes 1–4 and single-host `prod`. |

---

## 6. Calendar Agent Architecture

### 6.1 What the Calendar Agent Actually Is

In AURA, there is **no** standalone file named `calendar_agent.py`. Instead, the "Calendar Agent" is a **composite subsystem** centered on `TimetableAgent` (`server/rag/pipeline/timetable/agent.py`), orchestrated by the LangGraph state machine `AuraChatGraph` (`server/rag/pipeline/aura_chat_graph.py`), and backed by two complementary tool layers plus a background synchronization engine:

1. **Orchestration Layer (`AuraChatGraph` in `server/rag/pipeline/aura_chat_graph.py`)**:
   - `_n_plan_turn` (when `AURA_UNIFIED_PLANNER=true` or `AURA_CAMPUS_PULSE_ENABLED=true`): runs before legacy guardrails, short-circuits pure `public_rag` turns directly to `public_rag`, and calls `allow_tool_workflow()` (raising the per-request LLM call budget from `3` to `10`) when `plan["intent"] != "public_rag"` or `_has_personal_action_signal(...)` matches.
   - `_n_safety_guardrail` & `_n_wellness_check`: deterministic allow-lists (`_is_low_risk_timetable_sync_turn`, `_is_calendar_workflow_turn`) bypass unnecessary LLM safety/wellness classification on unambiguous calendar/sync/connect turns so crisis/safety models do not false-positive on phrases like `"connect my google calendar"` or `"do it for me"`.
   - `_n_timetable_read` (`_timetable_read_single`): handles read-only personal timetable lookups (`SCOPE_PERSONAL`) and named-cohort master timetable lookups (`SCOPE_PUBLIC_TIMETABLE`) via `TimetableAgent.run(...)`.
   - `_n_personal_tools` (`_personal_tools_single`): handles student-scoped timetable mutations (`update_my_timetable`, `undo_timetable_change`, `save_my_elective_selections`, `set_my_cohort`) and Google Calendar workflows (OAuth connect CTA, status, preview, sync, unsync confirmation/execution) via `SCOPE_PERSONAL_ACTIONS`.
   - `_tool_lane`: handles compound (multi-question) messages by iterating sub-questions through `_timetable_read_single` or `_personal_tools_single`, collecting tool answers into `state["prefix_parts"]` and merging `action_required` / `timetable_changed` into `state["result_extras"]`, while leaving unanswered sub-questions for `classify` -> `public_rag` -> `generate`.

2. **Agent Core (`TimetableAgent` in `server/rag/pipeline/timetable/agent.py`)**:
   - The **only** LLM tool-calling agent remaining in AURA's chat graph (all general university policy/document queries go through grounded RAG).
   - Enforces a strict grounding invariant: if the LLM produces prose without calling any tool (`not msg.tool_calls`), `TimetableAgent.run()` returns `used_tools=False`, causing `AuraChatGraph` to discard the ungrounded prose and fall through or fail safely.

3. **Dual-Mode Tool Layer**:
   - **10 Native PostgreSQL Timetable Tools** (`server/rag/pipeline/timetable/tool_registry.py` -> `service.py`): directly read/write AURA's PostgreSQL tables (`timetable_master`, `timetable_overrides`, `student_elective_selections`, `user_identity_map`).
   - **4 Google Calendar MCP Tools** (`server/rag/pipeline/timetable/calendar_mcp_client.py` -> `server/rag/mcp_servers/gcal_server.py` -> `server/rag/pipeline/google_calendar/timetable_sync.py`): exposed via `FastMCP` (`mcp>=1.26,<2`) and invoked in-process by `calendar_mcp_client.py` over a synchronous-to-async daemon thread bridge.

4. **Background Sync, Push Notification, and Direct REST Layer**:
   - `server/rag/pipeline/google_calendar/*`: encrypted SQLite Token Vault (`token_vault.py`), Google OAuth2 refresh/read client (`client.py`), batch recurring event writer (`writer.py`), async `ThreadPoolExecutor` job runner (`sync_job.py` + `sync_status.py`), retry + Dead Letter Queue worker (`retry.py` + `retry_queue.py`), append-only audit log (`audit_log.py`), OAuth revocation (`revoke.py`), nightly UTC auto-sync (`scheduler.py`), faculty 30-min availability calculator (`slot_service.py`), and owner meeting reader (`meetings_service.py`).
   - `server/rag/pipeline/timetable/notifier.py`: independent Web Push ("10 minutes before class") asyncio scheduler backed by Redis SETNX + PostgreSQL `notification_log` and `push_subscriptions`.
   - Direct REST routes (`server/api/routes/calendar_routes.py`, `server/api/routes/timetable_routes.py`) and Next.js BFF proxies (`aura/app/api/calendar/*`, `aura/app/api/timetable/*`, `aura/app/api/push/*`, `aura/app/api/profile/*`) powering the dashboard, Settings > Calendar UI, and SSE chat cards.

### 6.2 Why It Exists & Problems Solved

- **Personalization without ERP write access**: DAU's ERP DB (`ERPConnector`) is strictly read-only and does not store per-student timetable overrides or custom classes. `timetable_master` + `timetable_overrides` + `student_elective_selections` in AURA's PostgreSQL database let students personalize sections, lab groups, electives, and individual class overrides safely scoped to `identity.erp_id`.
- **Deterministic interval & date arithmetic**: Small/medium instruction-tuned LLMs running with minimal reasoning (`InferenceRouter.minimal_reasoning()`) frequently miscompute weekday offsets and time-range overlaps (`"am I free Friday 2-4pm"`). `TimetableAgent` delegates this to `check_my_schedule` in Python (`_slots_overlap`) and injects fresh IST wall-clock context (`_current_context_message()`) on every turn.
- **Role-differentiated Google Calendar integration**:
  - Students get `calendar.events` write access to push their effective timetable as weekly `RRULE` events with `EXDATE` holiday support and popup reminders, while **never** letting the LLM choose which `erp_id` or calendar is modified.
  - Faculty get `calendar.readonly` access so `slot_service.py` can derive 30-minute free windows (without exposing event titles) and `meetings_service.py` can retrieve their own meetings.
- **Two-channel reminder architecture**: Students can either sync classes to Google Calendar (letting Google handle cross-device native alarms) or subscribe to AURA's Web Push reminders (`notifier.py` -> `sw.ts`).

### 6.3 Dual-Mode Design, Deterministic Gates, and Write-Tool Safety

AURA separates **intent routing**, **confirmation**, and **identity binding** from the LLM:

1. **Deterministic Calendar Gate (`_required_calendar_tool`)**:
   - In `TimetableAgent.run()`, when `tool_scope != SCOPE_PUBLIC_TIMETABLE`, `_required_calendar_tool(query, history)` runs **before** `_call_llm`.
   - It pins unambiguous intents (`calendar_status`, `sync_timetable_to_calendar`, and confirmed `unsync_timetable_from_calendar`) directly to `_run_calendar_tool(...)`, bypassing the LLM for both tool selection and response phrasing (`_phrase_calendar_result`).
   - Connect intents (`_is_calendar_connect_intent`) and first-time unsync intents (`_is_calendar_unsync_intent`) are intercepted even earlier in `AuraChatGraph._personal_tools_single`, returning deterministic `action_required` SSE payloads (`connect_required` or `confirmation_required`) without calling `TimetableAgent`.

2. **Write-Tool Gating (`allowed_names`)**:
   - Even when `TimetableAgent.run()` reaches `_call_llm`, it builds `allowed_names` dynamically:
     ```python
     allowed_names = {t.name for t in self._selected_tools(identity["role"], tool_scope)}
     # Calendar writes are dispatched only by the deterministic intent gate above.
     allowed_names.difference_update({"sync_timetable_to_calendar", "unsync_timetable_from_calendar"})
     if tool_scope != SCOPE_PERSONAL_ACTIONS:
         allowed_names.difference_update(TIMETABLE_MUTATING_TOOL_NAMES)
     if not re.search(r"\b(?:undo|revert)\b", query, re.IGNORECASE):
         allowed_names.discard("undo_timetable_change")
     ```
   - Thus, the LLM can **never** call `sync_timetable_to_calendar` or `unsync_timetable_from_calendar` directly (only `preview_timetable_sync` and `calendar_status` are callable by the LLM), and in `SCOPE_PERSONAL` / `SCOPE_PUBLIC_TIMETABLE` it cannot call any of the 4 `TIMETABLE_MUTATING_TOOL_NAMES`.

3. **Confirmation Regex Gate**:
   - For `update_my_timetable`, `save_my_elective_selections`, and `set_my_cohort`, `TimetableAgent.run()` strips any LLM-supplied `confirm` argument (`args.pop("confirm", None)`) and sets `args["confirm"] = True` **only** when `_is_timetable_edit_confirmation(query, history)` matches both `_CONFIRMATION_RE` on the user's literal `query` and `_TIMETABLE_EDIT_CONFIRMATION_CONTEXT_RE` on the previous assistant turn.
   - Without `confirm=True`, the tool handler returns `{"status": "confirmation_required", ...}`, which `_confirmation_action_required` turns into an inline `CalendarConfirmationCard` (`provider: "aura_timetable", action: "edit_timetable"`).

4. **Identity Trust Boundary**:
   - Native tools never declare `erp_id` in their JSON schemas and read `identity` solely from the verified JWT payload.
   - MCP tools on `gcal_server.py` accept `erp_id: str`, so `calendar_mcp_client.py` strips `erp_id` from `_public_schema()` before showing schemas to the LLM and injects `erp_id = timetable_service.field(identity, "erp_id")` inside `_make_handler()` while discarding any model-supplied `erp_id`.

5. **Batch Cap & Feature Flag**:
   - If the LLM emits more than `4` tool calls in one turn (`len(msg.tool_calls) > 4`), `TimetableAgent.run()` rejects the entire batch before executing any side effects.
   - When `calendar_sync_enabled()` (`AURA_CALENDAR_SYNC_ENABLED=true`, plus required production secrets) is `False`, `calendar_mcp_tools()` returns `[]`, `_personal_tools_single` returns `CALENDAR_UNAVAILABLE`, and `sync_router` in `calendar_routes.py` raises HTTP `503`.

---

## 7. Calendar Agent File-by-File Explanation

### 7.1 `server/rag/pipeline/timetable/` Package

#### `server/rag/pipeline/timetable/__init__.py`
- **Purpose**: Package marker and architectural docstring describing AURA's self-owned student timetable subsystem (`timetable_master` + `timetable_overrides`) and pointing to `agent.py`.
- **Imports / Classes / Functions**: None (9-line docstring-only module).

#### `server/rag/pipeline/timetable/agent.py`
- **Purpose**: Implements `TimetableAgent`, deterministic routing/intent/confirmation regex gates, prompt construction, tool schema selection, write-gating, batch limiting, tool dispatch, deterministic calendar phrasing, and structured frontend CTA builders.
- **Imports & Explanation**:
  - `datetime`, `json`, `logging`, `os`, `re`, `typing.Any`, `typing.Optional`, `zoneinfo.ZoneInfo`: standard library for IST clock injection, JSON tool argument parsing, regex gates, and logging.
  - `dotenv.load_dotenv`: ensures `.env` variables are loaded when `TimetableAgent()` initializes.
  - `..inference_router.InferenceRouter`: central LLM client with key/model rotation (`model_name()`, `minimal_reasoning()`, `call_with_rotation()`).
  - `..prompt_loader.load_calendar_mcp_system_prompt`: loads `server/rag/p&q/calendar_mcp_system_prompt.md`.
  - `.tool_registry` (`TIMETABLE_PUBLIC_TOOL_NAMES`, `TIMETABLE_TOOL_REGISTRY`, `timetable_tools_for_role`): native PostgreSQL timetable tools.
  - `.calendar_mcp_client` (`calendar_mcp_registry`, `calendar_mcp_tools_for_role`): in-process Google Calendar MCP tool wrappers.
  - `personal_query_classifier.PUBLIC_PROGRAMME_OVERRIDE_PAT`: shared regex detecting explicit programme/branch/year/sem/section names so queries like `"my timetable for ICT 1st Yr Sec A"` route to cohort lookup instead of personal lookup.
- **Module-Level Constants & Variables**:
  - `TIMETABLE_MUTATING_TOOL_NAMES`: `{"update_my_timetable", "undo_timetable_change", "set_my_cohort", "save_my_elective_selections"}`.
  - `_AGENT_MAX_TOKENS`: `int(os.getenv("AURA_AGENT_MAX_TOKENS", "900"))`.
  - `CALENDAR_MCP_SYSTEM_PROMPT`: string loaded at import time via `load_calendar_mcp_system_prompt()`.
  - `_IST = ZoneInfo("Asia/Kolkata")`.
  - `PERSONAL_SYSTEM_PROMPT`, `PUBLIC_TIMETABLE_SYSTEM_PROMPT`: role/scope system prompts (`PERSONAL_SYSTEM_PROMPT` concatenates `CALENDAR_MCP_SYSTEM_PROMPT`).
  - `SCOPE_PERSONAL = "personal"`, `SCOPE_PERSONAL_ACTIONS = "personal_actions"`, `SCOPE_PUBLIC_TIMETABLE = "public_timetable"`.
  - `_CONNECT_THEN_SYNC_MESSAGE`: deterministic connect prompt string.
  - Regex patterns: `_DAY_OR_RELATIVE`, `_OWN_SCHEDULE_PAT`, `_NON_SCHEDULE_INTENT_PAT`, `_TIMETABLE_WORD_PAT`, `_NON_CLASS_SCHEDULE_PAT`, `_SECTION_PAT`, `_CALENDAR_STATUS_RE`, `_CALENDAR_SYNC_RE`, `_CALENDAR_SYNC_FOLLOWUP_RE`, `_CALENDAR_SYNC_CONTEXT_RE`, `_TIMETABLE_SYNC_DETAILS_CONTEXT_RE`, `_TIMETABLE_DETAILS_FETCH_RE`, `_TIMETABLE_EDIT_RE`, `_CONFIRMATION_RE`, `_CALENDAR_CONFIRMATION_CONTEXT_RE`, `_CALENDAR_UNSYNC_RE`, `_CALENDAR_UNSYNC_CONFIRMATION_CONTEXT_RE`, `_TIMETABLE_EDIT_CONFIRMATION_CONTEXT_RE`.
- **Functions**:
  - `_current_context_message() -> dict`: builds `{"role": "system", "content": "Current date and time: ... IST..."}` fresh per call so relative terms (`today`, `tomorrow`, `next class`) resolve accurately.
  - `is_own_timetable_query(query: str) -> bool`: matches `_OWN_SCHEDULE_PAT` while excluding `PUBLIC_PROGRAMME_OVERRIDE_PAT` and `_NON_SCHEDULE_INTENT_PAT` (e.g., `"choosing my classes"` stays in RAG).
  - `is_cohort_timetable_query(query: str) -> bool`: matches `_TIMETABLE_WORD_PAT`, excludes `_NON_CLASS_SCHEDULE_PAT` (exam/event schedules stay in RAG), and requires `PUBLIC_PROGRAMME_OVERRIDE_PAT` or `_SECTION_PAT`.
  - `_connect_action_required(tool_results: list[dict]) -> dict | None`: returns `{"type": "connect_required", "provider": "google_calendar", "connect_path": "/settings/calendar", "reason": "sync_timetable", "message": _CONNECT_THEN_SYNC_MESSAGE}` if any tool result has `status == "calendar_not_connected"`.
  - `_confirmation_action_required(tool_results: list[dict], tool_names: list[str]) -> dict | None`: returns `{"type": "confirmation_required", "provider": "aura_timetable", "action": "edit_timetable", ...}` for `update_my_timetable`, `save_my_elective_selections`, `set_my_cohort` when `status == "confirmation_required"`, or `{"type": "confirmation_required", "provider": "google_calendar", "action": "sync_timetable", "event_count": count, ...}` for `preview_timetable_sync` / `sync_timetable_to_calendar`.
  - `_phrase_calendar_result(tool_name: str, result: dict) -> str`: deterministic user-facing copy for `calendar_status`, `preview_timetable_sync`, `sync_timetable_to_calendar`, `unsync_timetable_from_calendar`, `calendar_not_connected`, and `error` results. Note that `preview_timetable_sync` fallback phrasing (`"This will create or update {count} recurring weekly events on your Google Calendar — one per class. Confirm to proceed."`) preserves `"Google Calendar ... Confirm ... proceed"` so `_CALENDAR_CONFIRMATION_CONTEXT_RE` triggers on the next turn.
  - `_previous_assistant(history: list[dict]) -> str`: returns last assistant message text from `history`.
  - `_is_timetable_edit_intent(query: str) -> bool`, `_is_timetable_edit_confirmation(query: str, history: list[dict]) -> bool`, `_is_calendar_unsync_intent(query: str) -> bool`, `_required_calendar_tool(query: str, history: list[dict]) -> str | None`: deterministic intent and confirmation classifiers. Notice `_is_calendar_unsync_intent` yields to `_is_timetable_edit_intent` unless `"from/off ... google calendar"` is present, preventing `"remove my 5pm class"` from being misrouted as a calendar unsync.
  - `_assistant_tool_call_message(msg) -> dict`: preserves `call.model_dump(exclude_none=True)` (including Gemini `extra_content.thought_signature`) when replaying tool calls to the follow-up LLM turn.
- **Class `TimetableAgent`**:
  - `__init__(self)`: loads dotenv and binds `self.model = InferenceRouter.model_name()`.
  - `_call_llm(self, messages, tools=None, tool_choice=None) -> Any`: invokes `InferenceRouter.call_with_rotation(..., max_retries=3, utility=True)` with `temperature=0.0`, `max_tokens=_AGENT_MAX_TOKENS`, `extra_body=InferenceRouter.minimal_reasoning()`.
  - `_selected_tools(role: str, tool_scope: str) -> list` (static): returns `[get_cohort_timetable]` for `SCOPE_PUBLIC_TIMETABLE`, otherwise `timetable_tools_for_role(role) + calendar_mcp_tools_for_role(role)`.
  - `_tool_schemas(self, role: str, tool_scope: str = SCOPE_PERSONAL) -> list[dict]`: converts selected `Tool` objects into OpenAI function-calling schema dicts.
  - `run(self, query: str, identity: dict, history: Optional[list] = None, request_context=None, tool_scope: str = SCOPE_PERSONAL) -> dict`:
    1. Slices `history` to last 6 turns, constructs `messages` with `system`, `_current_context_message()`, history, and user query.
    2. Checks `tool_schemas`; returns `used_tools=False` if empty.
    3. If `tool_scope != SCOPE_PUBLIC_TIMETABLE`, evaluates `_required_calendar_tool(query, history)`. If non-None, checks `pipeline.model_call_budget.remaining_seconds()` and delegates to `_run_calendar_tool(...)`.
    4. Calls `_call_llm(messages, tools=tool_schemas, tool_choice="auto")`. If no `tool_calls`, returns `used_tools=False`.
    5. Computes `allowed_names` (stripping calendar writes, stripping `TIMETABLE_MUTATING_TOOL_NAMES` outside `SCOPE_PERSONAL_ACTIONS`, and stripping `undo_timetable_change` unless `"undo"`/`"revert"` is in `query`).
    6. Rejects batches with `len(msg.tool_calls) > 4`.
    7. Executes each tool call: parses JSON args, pops and conditionally sets `confirm=True` for edit tools via `_is_timetable_edit_confirmation`, tries `tool.handler(identity, request_context=request_context, **args)` with `TypeError` fallback to `tool.handler(identity, **args)`.
    8. Calls `_call_llm` a second time with tool results to generate the natural-language answer, computes `action_required` and `timetable_changed` flags, and returns `{"answer": ..., "sources": [], "used_tools": True, "tool_succeeded": succeeded, ...}`.
  - `_run_calendar_tool(self, tool_name: str, identity: dict) -> dict`: looks up `tool` in `calendar_mcp_registry()`, checks `identity["role"] in tool.allowed_roles`, executes `tool.handler(identity)`, logs errors, phrases output via `_phrase_calendar_result`, and attaches `action_required` if present.
- **Core Execution Snippet (`server/rag/pipeline/timetable/agent.py:579-601`)**:
  ```python
  if tool_scope != SCOPE_PUBLIC_TIMETABLE:
      # Calendar tools take no model-chosen arguments, so a decided
      # calendar intent runs without asking the model to emit a call.
      required_tool = _required_calendar_tool(query, history)
      if required_tool:
          from pipeline.model_call_budget import remaining_seconds
          remaining_seconds()
          return self._run_calendar_tool(required_tool, identity)

  response = self._call_llm(
      messages=messages,
      tools=tool_schemas,
      tool_choice="auto",
  )
  msg = response.choices[0].message

  if not msg.tool_calls:
      # Prose without a tool call is not grounded in any data.
      return {"answer": msg.content or "", "sources": [], "used_tools": False}

  allowed_names = {t.name for t in self._selected_tools(identity["role"], tool_scope)}
  # Calendar writes are dispatched only by the deterministic intent gate above.
  allowed_names.difference_update({"sync_timetable_to_calendar", "unsync_timetable_from_calendar"})
  # ... lines 602-640 strip edit/undo tools when out of scope, reject >4 tool calls, and execute allowed handlers
  ```
- **Error Handling**: `json.JSONDecodeError` defaults to `{}`; `TypeError` on handler kwargs returns `{"error": "Invalid arguments for this tool."}`; unexpected exceptions log and return `{"error": str(e)}` to the follow-up LLM (or generic soft message in `_phrase_calendar_result`).

#### `server/rag/pipeline/timetable/tool_registry.py`
- **Purpose**: Defines the 10 native timetable `Tool` definitions, their JSON schemas, role allowlists, and thin handler wrappers around `service.py` and `timetable_sync.resync_if_linked`.
- **Imports**: `dataclasses.dataclass`, `typing.Callable`, `datetime`, `.service`, `..google_calendar.timetable_sync`.
- **Dataclass `Tool`**:
  - Fields: `name: str`, `description: str`, `parameters: dict`, `category: str` (`"read" | "derived" | "write"`), `allowed_roles: list[str]`, `handler: Callable`.
- **Handlers & Tools**:
  1. `get_my_timetable` (`read`, `["student"]`): `_handle_get_my_timetable` -> `service.get_effective_timetable(identity)`.
  2. `get_cohort_timetable` (`read`, `["student", "faculty"]`): `_handle_get_cohort_timetable` -> `service.get_timetable_for_cohort(year, sem, sec, branch, program)`. Also in `PUBLIC_TOOL_NAMES`.
  3. `list_my_timetable_changes` (`read`, `["student"]`): `_handle_list_my_timetable_changes` -> `{"changes": service.list_my_changes(identity)}`.
  4. `update_my_timetable` (`write`, `["student"]`): `_handle_update_my_timetable`. Pops `confirm` (default `False`) and `request_context`. If `not confirm`, returns `{"status": "confirmation_required", "preview": ..., "message": ..., "cohort": ...}`. Otherwise calls `service.apply_change(identity, **kwargs)` and `timetable_sync.resync_if_linked(identity)` as `result["calendar_sync"]`, returning `{"status": "applied", **result}`.
  5. `undo_timetable_change` (`write`, `["student"]`): `_handle_undo_timetable_change`. Requires `override_id`; calls `service.clear_change(identity, override_id)` + `timetable_sync.resync_if_linked(identity)`.
  6. `get_my_teaching_schedule` (`read`, `["faculty"]`): `_handle_get_faculty_timetable` -> `service.get_faculty_timetable(identity)`.
  7. `check_my_schedule` (`derived`, `["student", "faculty"]`): `_handle_check_my_schedule` -> `service.check_my_schedule(identity, now=datetime.datetime.now(service._IST), **kwargs)`.
  8. `get_available_electives` (`read`, `["student"]`): `_handle_get_available_electives` -> `service.get_available_electives(identity)`.
  9. `save_my_elective_selections` (`write`, `["student"]`): `_handle_save_my_elective_selections`. Requires non-empty `course_codes` (note: handler rejects empty `course_codes` at line 134, even though `service.save_elective_selections` supports `[]` as a reset on the REST path); if `not confirm`, returns `confirmation_required`; otherwise calls `service.save_elective_selections(identity, course_codes)`.
  10. `set_my_cohort` (`write`, `["student"]`): `_handle_set_my_cohort`. If `not confirm`, returns `confirmation_required`; otherwise calls `service.update_student_cohort(identity, year, sem, sec, lab_group)`.
- **Module Variables & Functions**:
  - `TOOL_REGISTRY: dict[str, Tool]` (all 10 tools keyed by name).
  - `PUBLIC_TOOL_NAMES: frozenset[str] = frozenset({"get_cohort_timetable"})`.
  - `tools_for_role(role: str) -> list[Tool]`.
- **Error Handling**: Every handler catches `service.TimetableError` and returns `{"error": str(e)}`.

#### `server/rag/pipeline/timetable/service.py`
- **Purpose**: Authoritative PostgreSQL timetable resolution, override merging, overlap validation, free/busy calculation, elective management, cohort updates, and scheduler slot matching.
- **Imports**: `datetime`, `logging`, `os`, `re`, `dataclasses.dataclass`, `typing.Optional`, `zoneinfo.ZoneInfo`, `db.connection as db_conn` (and lazy import of `api.routes.identity_routes._infer_role_and_cohort`).
- **Module-Level Constants & Helpers**:
  - `CURRENT_SEMESTER_LABEL = os.getenv("CURRENT_SEMESTER_LABEL", "").strip()`: logs warning if empty; when set, filters `timetable_master.semester_label = %s` in `get_master_rows`, `get_all_elective_rows`, and `update_student_cohort` (note: `get_faculty_rows` and `get_timetable_for_cohort` do **not** filter by `CURRENT_SEMESTER_LABEL`).
  - `DAY_NAMES`, `VALID_SESSION_TYPES = {"lecture", "lab", "tutorial"}`, `_IST = ZoneInfo("Asia/Kolkata")`, `_TIME_RE`.
  - `COURSE_BRANCH_MAP: dict[str, set[str]]`: verified Year 2/Sem 3 and Year 3/Sem 5 course-code-to-branch map for untagged Core rows.
  - `_validate_time`, `_to_minutes`, `_slots_overlap`, `day_name`, `parse_day`, `_fmt_time`, `_field` (aliased as `field`), `_normalize_dept`.
  - Dataclass `_CohortLookup(role, erp_id, current_year, current_sem, current_sec)` for background jobs without a JWT `Identity`.
  - Exceptions: `TimetableError(message, status_code=400)` and `TimetableForbiddenError(message)` (`status_code=403`).
- **Key Functions & Logic**:
  - `_resolve_faculty_initials(identity)`: checks `identity.faculty_initials`, then `user_identity_map.faculty_initials`, then `_infer_role_and_cohort(email)`.
  - `_resolve_dept(identity)`: checks `identity.dept`, then `user_identity_map.dept`, then `_infer_role_and_cohort(email)`.
  - `_narrow_by_dept(rows, dept)` and `_narrow_by_course_branch_map(rows, dept)` and `_exclude_electives(rows)`.
  - `_require_cohort(identity, *, allow_incomplete=False)`: verifies `role == "student"`, reads `(current_year, current_sem, current_sec, email)` from `user_identity_map`, falls back to `identity` fields and `_infer_role_and_cohort`. Raises `TimetableError` if incomplete unless `allow_incomplete=True`.
  - `get_master_rows(year, sem, sec, dept=None, lab_group=None)`: queries `timetable_master` where `year=%s AND sem=%s AND (sec IS NULL OR sec='' OR sec=%s) AND (lab_group IS NULL OR lab_group='' OR lab_group=%s)` (+ `semester_label` if set), then `_narrow_by_dept`.
  - `get_overrides(erp_id)`: queries active rows from `timetable_overrides` (`is_active = TRUE`).
  - `get_all_elective_rows(year, sem)`: queries `timetable_master` where `(course_type ILIKE '%Elective%' OR program ILIKE '%Elective%') AND year = 0 AND sem = 0` (+ `semester_label` if set). Note: `year`/`sem` parameters are currently unused in the SQL `WHERE` clause because imported electives use `year=0, sem=0`.
  - `get_effective_timetable(identity) -> dict`:
    - Resolves cohort (`allow_incomplete=True`). If `year is None or sem is None`, returns `{"cohort": ..., "timetable": [], "is_common": True, "needs_configuration": True, "electives_configured": False}`.
    - Reads `lab_group = _field(identity, "current_lab_group")` (**never** queries `user_identity_map.current_lab_group` from DB). When `lab_group` is `None`, `get_master_rows` passes `lab_group or ""` into `AND (lab_group IS NULL OR lab_group = '' OR lab_group = %s)`, which excludes `lab_group`-tagged lab rows.
    - Fetches master rows -> `_narrow_by_course_branch_map` -> `_exclude_electives`.
    - Loads `selected_ids` from `student_elective_selections`; if `len(selected_ids) > 0`, merges matching rows from `get_all_elective_rows`.
    - Applies `remove`, `replace`, and `add` overrides from `timetable_overrides`, sorts by `(day_of_week, start_time)`, and returns `{"cohort", "electives_configured", "timetable", "is_common": sec is None, "needs_configuration": sec is None or not electives_configured}`.
    ```python
    # server/rag/pipeline/timetable/service.py:533-540
    lab_group = _field(identity, "current_lab_group")

    # An empty section matches only the classes shared across sections.
    rows = get_master_rows(year, sem, sec or "", dept, lab_group)
    rows = _exclude_electives(_narrow_by_course_branch_map(rows, dept))
    master_rows = {row["id"]: row for row in rows}

    overrides = get_overrides(erp_id) if erp_id else []
    ```
  - `apply_change(identity, kind, day=None, start_time=None, end_time=None, course_code=None, course_name=None, session_type=None, room=None, faculty_name=None, note=None) -> dict`:
    - Validates `kind`, `session_type`, 24-hour times, and `end > start`.
    - For `replace`/`remove`, looks up `master_id = _find_master_id(...)` (`status_code=404` if not found). Note: `_find_master_id` (`lines 607-618`) calls `get_master_rows(year, sem, sec)` without `dept`/`lab_group` and never checks `get_all_elective_rows`, so `replace`/`remove` overrides cannot match `year=0` electives or `lab_group`-tagged lab rows.
    - For `add`/`replace`, checks `_slots_overlap` against `get_effective_timetable(identity)` (skipping the `master_id` being replaced) and raises `TimetableError(..., status_code=409)` on conflict.
    - Inserts into `timetable_overrides` and returns `get_effective_timetable(identity)`.
  - `clear_change(identity, override_id)`: soft-deletes (`SET is_active = FALSE`) scoped by `WHERE id = %s AND erp_id = %s`, returns `get_effective_timetable(identity)`.
  - `find_slots_starting_in(erp_id, minutes_from_now, now=None)`: computes IST target `HH:MM` and `weekday()`, loads `(current_year, current_sem, current_sec, role)` from `user_identity_map` (omitting `current_lab_group`), constructs `_CohortLookup`, calls `get_effective_timetable`, and filters matching slots (meaning Web Push reminders also miss `lab_group`-specific lab sessions).
  - `get_faculty_rows(faculty_name)` & `get_faculty_timetable(identity)`: case-insensitive exact or slash-delimited (`SS/VS`) match on `timetable_master.faculty_name`.
  - `check_my_schedule(identity, day=None, start_time=None, end_time=None, now=None)`: supports `student` and `faculty`, resolves `"today"` / `"tomorrow"` / weekday in IST, requires both or neither of `start_time`/`end_time`, and returns `{"day", "classes", "window"?, "free"?, "conflicts"?}`.
  - `get_timetable_for_cohort(year=None, sem=None, sec=None, branch=None, program=None)`: infers `sem` from IST month if only `year` is given (`7..12 -> year*2-1`, else `year*2`), defaults `sec` to `'A'`, soft-filters by `branch`/`program` (falling back to unfiltered rows if empty), raises 404 `TimetableError` if no rows exist.
  - `get_available_electives(identity)` & `save_elective_selections(identity, course_codes)`: groups electives by `course_code`; `save_elective_selections` runs an atomic `DELETE` + N `INSERT`s inside `with db_conn.get_conn() as conn:` (or resets when `course_codes` is empty) and returns the updated `get_effective_timetable`.
  - `update_student_cohort(identity, year=None, sem=None, sec=None, lab_group=None)`: validates target `(year, sem, sec)` exists in `timetable_master` (`404` if not), updates `user_identity_map`, mutates `identity` in-place, and returns `{"status": "updated", "cohort": ..., "message": ..., "timetable": ...}`.
  - *(Note: `update_student_cohort`'s annotation uses `Union[Identity, Dict[str, Any]]` and `Dict[str, Any]` without importing `Union`, `Identity`, `Dict`, `Any`, which is benign at runtime only because `from __future__ import annotations` defers evaluation.)*

#### `server/rag/pipeline/timetable/notifier.py`
- **Purpose**: Background asyncio scheduler delivering Web Push ("10 minutes before class") reminders via VAPID/`pywebpush`.
- **Imports**: `asyncio`, `datetime`, `json`, `logging`, `os`, `db.connection as db_conn`, `..redis_client`, `.service`.
- **Module Variables**: `REMINDER_MINUTES_BEFORE` (`10`), `SCHEDULER_INTERVAL_SECONDS` (`60`), `VAPID_PRIVATE_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_CONTACT_EMAIL`, `_scheduler_task`.
- **Functions**:
  - `_get_active_subscriptions()`: queries `push_subscriptions WHERE is_active = TRUE`.
  - `send_push(subscription, title, body, url="/dashboard") -> bool`: calls `pywebpush.webpush(...)`; on HTTP `404`/`410` `WebPushException`, deactivates the subscription in `push_subscriptions`.
  - `_already_notified(erp_id, class_date, start_time, course_code) -> bool`: fast-path dedup via `redis_client.set_if_not_exists(key, ttl_seconds=6*3600)`; when `not redis_client.available()`, falls back to querying PostgreSQL `notification_log`.
  - `_record_sent(...)`: `INSERT INTO notification_log ... ON CONFLICT DO NOTHING`.
  - `run_scheduler_tick(now=None) -> int`: skips weekends (`now.weekday() >= 5`), groups active subscriptions by `erp_id`, calls `service.find_slots_starting_in`, filters to `session_type in ("lecture", "lab")`, deduplicates, sends Web Push, and records in `notification_log`.
  - `_scheduler_loop()`, `start_scheduler()`, `stop_scheduler()`: asyncio task lifecycle wired into `api/api.py` (not `api/app.py`).

#### `server/rag/pipeline/timetable/xlsx_parser.py`
- **Purpose**: Offline/CLI `openpyxl` parser supporting both V1 (Winter 2026, 6 cols/day, sheet `"Time-Table"`) and V2 (Autumn 2026, 3 cols/day, sheet `"Lecture (Update)"`) DAU Excel workbooks into `TimetableRecord` dataclasses.
- **Imports**: `json`, `logging`, `re`, `sys`, `dataclasses` (`asdict`, `dataclass`, `field`), `pathlib.Path`, `typing.Optional`, lazy `openpyxl` and `csv`/`argparse`.
- **Key Structures & Functions**:
  - `DAY_COLUMNS_V1`, `DAY_COLUMNS_V2`, `DAY_OF_WEEK`, `TIME_SLOT_RE`, `SECTION_RE`, `BATCH_RE`, `BATCH_V2_YEAR_RE`, `BATCH_V2_CORE_RE`, `CODE_SECTION_RE`, `ROMAN_MAP`.
  - Dataclass `TimetableRecord`: 17 fields (`batch_raw`, `program`, `branch`, `semester`, `year`, `day`, `day_of_week`, `start_time`, `end_time`, `course_code`, `course_name`, `section`, `credits`, `course_type`, `session_type`, `faculty_initials`, `room`).
  - `parse_timetable(xlsx_path, sheet_name="Time-Table") -> list[TimetableRecord]`: auto-detects V1 vs V2 (`_parse_v2_3col`).
  - `_parse_v2_3col`: parses PM times (`is_pm or int(hour) < 6`), resolves batch headers in column C3 (`_parse_batch_v2`), extracts section from code (`"IC101 (A)"`), marks `course_type = "Elective"` when batch is `"Elective"`, and infers `"lab"` from either `course_code` or `room` containing `"lab"`.
  - `student_view`, `faculty_view`, `to_dicts`, `summary`, `_cli`.

#### `server/rag/pipeline/timetable/calendar_mcp_client.py`
- **Purpose**: In-process MCP client bridging synchronous `TimetableAgent` calls to async `gcal_server.mcp` (`FastMCP`) via a daemon `threading.Thread` + `asyncio.run(...)`. Strips `erp_id` from LLM schemas and injects `erp_id` from verified JWT `identity` at dispatch time. Caches discovered tools in `_discovered` under `_lock` when `calendar_sync_enabled()` is `True`.
- **Cross-Reference**: Deep-dived in **Section 12** (MCP Client Implementation), **Section 13** (MCP File-by-File Explanation), and **Section 15** (Calendar Agent and MCP Integration).

---

### 7.2 `server/rag/pipeline/google_calendar/` Package (All 15 Files)

#### `server/rag/pipeline/google_calendar/__init__.py`
- **Purpose**: Feature flag gate and fallback message shared by chat, REST routes, MCP client, and startup scheduler.
- **Functions & Constants**:
  - `calendar_sync_enabled() -> bool`: returns `False` if `AURA_CALENDAR_SYNC_ENABLED` (default `"true"`) != `"true"`. In production (`ENV` or `AURA_ENV` in `{"prod", "production"}`), additionally requires `GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`, and `GOOGLE_CALENDAR_VAULT_KEY` to be non-empty.
  - `CALENDAR_UNAVAILABLE`: `"Google Calendar sync is not available yet. You can still view your timetable in AURA."`.

#### `server/rag/pipeline/google_calendar/token_vault.py`
- **Purpose**: SQLite + Fernet encrypted storage for per-user Google OAuth tokens, calendar preferences, synced event IDs/hashes, and DDL creation for `gcal_retry_queue`, `gcal_dlq`, and `gcal_webhook_channels`.
- **Imports**: `os`, `json`, `sqlite3`, `pathlib.Path`, `cryptography.fernet.Fernet`.
- **Constants & Exceptions**: `SCOPE_READONLY = "https://www.googleapis.com/auth/calendar.readonly"`, `SCOPE_EVENTS = "https://www.googleapis.com/auth/calendar.events"`, `CalendarNotLinked`.
- **Internal Helpers**:
  - `_fernet() -> Fernet`: reads `GOOGLE_CALENDAR_VAULT_KEY` lazily; raises `RuntimeError` if unset.
  - `_connect() -> sqlite3.Connection`: reads `GOOGLE_CALENDAR_VAULT_DB` lazily (default `/var/lib/aura/gcal_tokens.db`), creates parent dir `mode=0o700`, enables `PRAGMA journal_mode=WAL`, creates `gcal_tokens`, `gcal_synced_events`, `gcal_retry_queue`, `gcal_dlq`, `gcal_webhook_channels`, runs idempotent `_add_column_if_missing` migrations, and attempts `os.chmod(db_path, 0o600)`.
- **Public API**:
  - `store_tokens(erp_id, access_token, refresh_token, token_expiry, scope=SCOPE_READONLY)`: encrypts JSON `{access_token, refresh_token, token_expiry}` with Fernet and upserts into `gcal_tokens`.
  - `get_tokens(erp_id) -> dict`: decrypts `encrypted_blob`, attaches `scope`; raises `CalendarNotLinked` if missing.
  - `get_scope(erp_id) -> str | None`, `has_write_scope(erp_id) -> bool`, `is_linked(erp_id) -> bool`.
  - `unlink_calendar(erp_id)`: deletes from `gcal_tokens` and `gcal_synced_events`.
  - `get_synced_event_map(erp_id) -> dict[str, tuple[str, str | None]]`, `record_synced_event(erp_id, slot_key, google_event_id, slot_hash=None)`, `forget_synced_event(erp_id, slot_key)`.
  - `get_preferences(erp_id) -> dict`: returns `{calendar_id, timezone, sync_policy, reminders: list[int], exam_calendar_id}` (defaults: `"primary"`, `"Asia/Kolkata"`, `"overwrite"`, `[30, 10]`, `None`).
  - `update_preferences(erp_id, **kwargs)`: updates allowlisted preference columns (`preferred_calendar_id`, `preferred_timezone`, `sync_policy`, `reminder_minutes`, `exam_calendar_id`).

#### `server/rag/pipeline/google_calendar/client.py`
- **Purpose**: OAuth2 token refresh and read-only Google Calendar event listing.
- **Imports**: `os`, `time` (unused), `datetime`, `requests`, `.token_vault.*`.
- **Constants**: `GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"`, `GOOGLE_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events"`.
- **Functions**:
  - `_google_client_id()`, `_google_client_secret()`: lazy env readers.
  - `_refresh_access_token(erp_id, refresh_token, current_scope) -> str`: `POST` to `GOOGLE_TOKEN_URL` (`grant_type=refresh_token`), computes UTC `expiry`, and persists via `store_tokens(..., scope=current_scope)` so a student's `SCOPE_EVENTS` grant is never downgraded.
  - `_get_valid_access_token(erp_id) -> str` (aliased as `get_valid_access_token`): refreshes if within 5 minutes of `token_expiry`.
  - `get_events_on_date(erp_id, date) -> list[dict]`: `GET` `primary` calendar events for `[day_start, day_end]` in `Asia/Kolkata` (`singleEvents=True`, `orderBy="startTime"`), returning `[{"summary", "start", "end", "is_busy"}]` where `is_busy = item.get("transparency", "opaque") != "transparent"`.

#### `server/rag/pipeline/google_calendar/writer.py`
- **Purpose**: The **only** module in AURA that writes/deletes events in Google Calendar.
- **Imports**: `json`, `logging`, `os`, `datetime`, `uuid`, `zoneinfo`, `typing.Callable` (unused), `requests`, `.client.get_valid_access_token`, `.token_vault.*`, `.change_detector.*`, `.retry.*`.
- **Module-Level Variables**:
  - `_EVENTS_URL`, `_BATCH_URL = "https://www.googleapis.com/batch/calendar/v3"`, `_BATCH_LIMIT = 50`.
  - `_SEMESTER_END = os.environ.get("GOOGLE_CALENDAR_SEMESTER_END", "")` — **bound at module import time**, not lazily.
  - `_RRULE_DAY = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]`.
  - `_COLOR_MAP`: maps `lecture` (`"9"`), `lab` (`"2"`), `tutorial` (`"5"`), `elective` (`"6"`), `exam` (`"11"`), `workshop` (`"3"`), `seminar` (`"7"`).
  - Exception: `CalendarWriteError`.
- **Internal Helpers**:
  - `_semester_end_date() -> datetime.date`: validates `_SEMESTER_END` ISO date or raises `CalendarWriteError`.
  - `_slot_key(slot) -> str`: `str(slot["id"])`.
  - `_next_occurrence(day_of_week, start_time, end_time, tz)`: computes first upcoming `DTSTART`/`DTEND` in `tz` (advancing 7 days if today's start time has already passed).
  - `_build_exdates(holidays)`: formats `\nEXDATE;VALUE=DATE:YYYYMMDD,...`.
  - `_event_body(slot, *, tz, reminders, holidays, cal_id)`: builds Google event JSON with `RRULE:FREQ=WEEKLY;BYDAY=...;UNTIL=...`, optional `EXDATE`, popup reminders, `colorId`, and `extendedProperties.private = {"aura_slot_key": ..., "aura_managed": "true"}`.
  - `_batch_upsert(operations, access_token) -> dict[str, dict]`: constructs `multipart/mixed` HTTP batch body (<= 50 ops), executes via `with_backoff(..., operation="batch_upsert")`, parses `Content-ID` (stripping Google's `"response-"` prefix), inner HTTP status, and JSON body.
  - `_filter_slots(slots, scope, subject_code=None, tz="Asia/Kolkata")`: handles `full`, `today`, `this_week` (remaining days `range(today.weekday(), 7)` in `tz`), and `subject`.
- **Public Functions**:
  - `sync_timetable(erp_id, timetable_slots, *, holidays=None, scope="full", subject_code=None) -> dict`:
    - Loads `get_preferences(erp_id)` (falling back to defaults on exception), fetches token once, loads `get_synced_event_map(erp_id)`, filters slots.
    - Builds `PATCH` ops for existing `key` when `slots_changed(s_hash, stored_hash)` is `True` and `policy != "skip"`. (**Note**: `"merge"` is not handled specially—it falls through to `PATCH`, behaving identically to `"overwrite"`.)
    - Routes `session_type == "exam"` to `exam_cal_id` when set.
    - Executes `_batch_upsert` in chunks of 50; on `404` during `update`, recreates the event via direct `POST` to `meta["target_cal"]`; collects `failed_slots` for `retry_queue`.
    - When `scope == "full"`, deletes stale `existing` keys not in `seen_keys`. (**Bug**: stale deletion uses `cal_id`, not `exam_cal_id`, so stale exam events in a separate exam calendar would fail or 404.)
    - Returns `{"created", "updated", "skipped", "removed", "errors", "failed_slots"}`.
    ```python
    # server/rag/pipeline/google_calendar/writer.py:410-442
    target_cal = (
        exam_cal_id
        if exam_cal_id and slot.get("session_type") == "exam"
        else cal_id
    )
    # ... _event_body(...) construction at lines 416-422 ...
    if key in existing:
        event_id, stored_hash = existing[key]

        # Change detection: skip PATCH if content unchanged
        if not slots_changed(s_hash, stored_hash):
            skipped += 1
            continue

        # Sync policy: skip means never update existing events
        if policy == "skip":
            skipped += 1
            continue

        batch_ops.append({
            "method":     "PATCH",
            "url":        f"/calendar/v3/calendars/{target_cal}/events/{event_id}",
            "body":       body,
            "content_id": f"update_{key}",
        })
    ```
  - `unsync_all(erp_id, *, keep_events=False) -> int`:
    - If `keep_events=True`, clears `gcal_synced_events` rows without calling Google API.
    - Otherwise deletes each tracked event from `prefs.get("calendar_id", "primary")` via `with_backoff` (`DELETE`) and calls `forget_synced_event`. (**Note**: does not iterate `exam_calendar_id`.)

#### `server/rag/pipeline/google_calendar/timetable_sync.py`
- **Purpose**: Shared facade between `calendar_routes.py`, `timetable_routes.py`, `tool_registry.py`, and `gcal_server.py`.
- **Functions**:
  - `status(identity) -> dict`: `{"calendar_linked": is_linked(erp_id) and has_write_scope(erp_id)}`.
  - `preview(identity, scope="full", subject_code=None) -> dict`: verifies write link, calls `timetable_service.get_effective_timetable(identity)`, filters via `writer._filter_slots`, returns `{"status": "confirmation_required", "class_count": ..., "scope": ..., "preview": [...], "message": ...}`.
  - `apply(identity, *, scope="full", subject_code=None, async_mode=True) -> dict`: verifies write link, fetches effective timetable. If `async_mode=True` (REST route), calls `sync_job.enqueue_sync(...)` returning `{"status": "queued", "job_id": ..., "message": ...}` (or `already_running`). If `async_mode=False` (MCP tool & `resync_if_linked`), calls `writer.sync_timetable(...)` synchronously returning `{"status": "synced", **result}`.
  - `unsync(identity, *, keep_events=False) -> dict`: calls `writer.unsync_all(erp_id, keep_events=keep_events)` and returns `{"status": "unsynced", "removed": ..., "events_kept": keep_events}`.
  - `resync_if_linked(identity) -> dict`: best-effort synchronous refresh called after timetable edits/undos; returns `{"status": "not_connected"}` if not linked with write scope, and catches all exceptions into `{"status": "error", "message": str(e)}`.

#### `server/rag/pipeline/google_calendar/change_detector.py`
- **Purpose**: Content fingerprinting so unchanged timetable slots skip `PATCH` requests.
- **Functions**:
  - `slot_hash(slot: dict[str, Any]) -> str`: canonical JSON (`sort_keys=True, ensure_ascii=True`) over 8 mutable fields (`course_code`, `course_name`, `day_of_week`, `start_time`, `end_time`, `room`, `faculty_name`, `session_type`), SHA-256 truncated to 16 hex chars.
  - `slots_changed(new_hash: str, stored_hash: str | None) -> bool`: returns `True` if `stored_hash is None` or `new_hash != stored_hash`.

#### `server/rag/pipeline/google_calendar/retry.py`
- **Purpose**: Exponential backoff with full jitter and `Retry-After` support for transient Google API failures.
- **Constants & Classes**: `_RETRYABLE_STATUS = {429, 500, 502, 503, 504}`, `_RETRYABLE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded"}`, `MaxRetriesExceeded(last_exc, attempts)`.
- **Functions**:
  - `_is_retryable(exc)`: returns `True` for `HTTPError` in `_RETRYABLE_STATUS`, `403` with JSON `reason in _RETRYABLE_REASONS`, `ConnectionError`, and `Timeout`.
  - `_retry_after_seconds(exc, base_delay, attempt)`: honors numeric `Retry-After` header, else `random.uniform(0, min(base_delay * (2 ** attempt), 64.0))`.
  - `with_backoff(fn, *, max_attempts=4, base_delay=1.0, operation="google_calendar_api") -> requests.Response`: calls `fn()` + `resp.raise_for_status()`, retries transient errors up to `max_attempts`, re-raises permanent errors immediately, and raises `MaxRetriesExceeded` when exhausted.

#### `server/rag/pipeline/google_calendar/retry_queue.py`
- **Purpose**: Persistent SQLite retry queue (`gcal_retry_queue`) and Dead Letter Queue (`gcal_dlq`) processed every 60 seconds by a background daemon thread (`gcal-retry-worker`).
- **Constants**: `MAX_ATTEMPTS = 4`, `_RETRY_INTERVALS = [2, 8, 30, 120]` (minutes).
- **Functions**:
  - `enqueue_failed_slots(erp_id, failed_slots)`: inserts failed slot JSON payloads into `gcal_retry_queue` (`attempt=0`).
  - `_move_to_dlq(conn, row_id, erp_id, slot_key, payload, attempts, last_error)`: moves row to `gcal_dlq` and deletes from `gcal_retry_queue`.
  - `_process_due_retries()`: queries up to 50 due rows (`next_retry <= now`), builds `_event_body(..., holidays=[], cal_id=cal_id)`, sends `POST` via `with_backoff`, records synced event on success, or increments `attempt` / moves to `gcal_dlq` after `MAX_ATTEMPTS`. *(Note: always sends `POST` rather than `PATCH` even if the failed op was an update, hardcodes `holidays=[]`, and ignores `exam_calendar_id`.)*
  - `start_retry_worker()`: lock-guarded idempotent starter spawning daemon thread `"gcal-retry-worker"`.

#### `server/rag/pipeline/google_calendar/sync_job.py`
- **Purpose**: Asynchronous background execution for `POST /calendar/timetable/sync` using `ThreadPoolExecutor(max_workers=4, thread_name_prefix="gcal-sync")`.
- **Functions**:
  - `enqueue_sync(erp_id, timetable_slots, *, scope="full", subject_code=None, holidays=None) -> str`: rejects duplicate concurrent jobs (`has_running_job` -> `ValueError`), calls `sync_status.create_job`, and submits `_run_sync_job` to `_executor`.
  - `_run_sync_job(...)`: transitions job `PENDING -> RUNNING`, calls `sync_timetable`, enqueues `failed_slots` into `retry_queue` if any, marks `COMPLETED` or `FAILED`, and writes an entry to `audit_log`.

#### `server/rag/pipeline/google_calendar/sync_status.py`
- **Purpose**: SQLite state machine (`gcal_sync_jobs`) for sync jobs (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`).
- **Discrepancy Note**: `_DB_PATH = Path(os.environ.get("GOOGLE_CALENDAR_VAULT_DB", "/var/lib/aura/gcal_tokens.db"))` is evaluated at **module import time** (unlike `token_vault.py`, which reads it lazily in `_connect()`).
- **Functions**: `_connect`, `create_job`, `mark_running`, `mark_completed`, `mark_failed`, `mark_cancelled`, `get_job`, `get_latest_job`, `has_running_job`. *(Note: `mark_cancelled()` at lines 126–131 is unused dead code—nothing in `calendar_routes.py` or `sync_job.py` cancels jobs on disconnect; also `_connect()` does not call `os.chmod(..., 0o600)`.)*

#### `server/rag/pipeline/google_calendar/audit_log.py`
- **Purpose**: Append-only SQLite audit log (`gcal_audit_log`) for calendar operations (`connect`, `disconnect`, `sync`, `unsync`, `preview`, `revoke`, `preferences_update`).
- **Discrepancy Note**: Also binds `_DB_PATH` at **module import time** and omits `os.chmod(..., 0o600)` on `_DB_PATH`.
- **Functions**:
  - `log_action(erp_id, action, status, detail=None)`: inserts row; catches and logs all exceptions so audit failures never break user operations.
  - `get_history(erp_id, limit=50) -> list[dict]`: queries newest-first per `erp_id` and deserializes JSON `detail`.

#### `server/rag/pipeline/google_calendar/revoke.py`
- **Purpose**: Best-effort Google OAuth2 token revocation (`https://oauth2.googleapis.com/revoke`) prior to `unlink_calendar`.
- **Function**: `revoke_oauth_token(erp_id: str) -> bool`: reads tokens from vault, `POST`s `token=<refresh_token>` to `GOOGLE_REVOKE_URL`, treats HTTP `200` and `400` (already revoked/expired) as success (`True`), and swallows/logs network or unexpected status codes (`False`) so disconnect is never blocked.

#### `server/rag/pipeline/google_calendar/scheduler.py`
- **Purpose**: Nightly UTC auto-sync timer (`GCAL_AUTO_SYNC_HOUR`, default `"2"`) and startup hook for `retry_queue.start_retry_worker()`.
- **Functions**:
  - `_seconds_until_next_run(hour)`: computes seconds until next `hour:00 UTC`.
  - `_run_nightly_sync()`: queries `gcal_tokens WHERE scope = SCOPE_EVENTS`, looks up `(current_year, current_sem, current_sec)` in PostgreSQL `user_identity_map` (omitting `current_lab_group`, and falling back via `or 1` / `or 1` / `or "A"` if any column is `NULL`—which can sync Year 1 Sem 1 Sec A for unconfigured students), builds `_CohortLookup`, calls `get_effective_timetable`, enqueues full sync via `enqueue_sync`, and reschedules via `_schedule_next()`.
  - `start_scheduler()`: lock-guarded idempotent startup calling `start_retry_worker()` + `_schedule_next()`.

#### `server/rag/pipeline/google_calendar/slot_service.py`
- **Purpose**: Computes available 30-minute meeting windows (`09:00`–`18:00` IST) on a faculty member's Google Calendar without exposing private event titles.
- **Constants**: `WORK_START = time(9, 0)`, `WORK_END = time(18, 0)`, `SLOT_MINS = 30`, `_IST = timezone(+05:30)`.
- **Function**: `get_available_slots(faculty_erp_id: str, date: datetime.date) -> dict`: checks `is_linked`, calls `client.get_events_on_date`, parses busy events into IST `time` intervals, walks 30-min slots, and returns `{"faculty_erp_id", "date", "calendar_linked", "available_slots": [{"start", "end"}], "busy_count", "note"}`.

#### `server/rag/pipeline/google_calendar/meetings_service.py`
- **Purpose**: Fetches the authenticated calendar owner's own busy Google Calendar events (`summary`, `start`, `end`, `is_busy`) for dashboard schedule merging.
- **Function**: `get_my_meetings(erp_id: str, date: datetime.date) -> dict`: checks `is_linked`, calls `client.get_events_on_date`, filters to `ev.get("is_busy")`, and returns `{"erp_id", "date", "calendar_linked", "meetings": [...], "note"?}` without raising on unlinked/expired calendars.

---

### 7.3 Backend Collaborators & API Routes

#### `server/api/routes/calendar_routes.py`
- **Purpose**: FastAPI `/calendar/*` REST and OAuth2 callback endpoints. Splits into `router` (always mounted: `/calendar/slots/{faculty_erp_id}`, `/calendar/meetings`, `/calendar/status`) and `sync_router` (dependency-gated by `_require_calendar_sync`, raising `503` when `not calendar_sync_enabled()`).
- **Models**: `SyncRequest(scope="full|today|this_week|subject", subject_code=None)`, `PreferenceUpdate(calendar_id, timezone, sync_policy="overwrite|merge|skip", reminder_minutes, exam_calendar_id)`.
- **Endpoints & Logic**:
  - `GET /calendar/slots/{faculty_erp_id}?date=YYYY-MM-DD`: for `student` callers, enforces `ERPConnector` authorization (`get_shared_courses` or `get_btp_students`), returning `403` otherwise; delegates to `get_available_slots`.
  - `GET /calendar/meetings?date=YYYY-MM-DD`: allowed for `student`/`faculty`, calls `get_my_meetings(identity.erp_id, target_date)`.
  - `GET /calendar/connect?return_to=/dashboard`: allowed for `student`/`faculty`, validates `return_to` against `ALLOWED_RETURN_TO_PATHS = {"/", "/dashboard", "/settings/calendar"}`, signs a 10-minute HS256 OAuth state JWT (`iss="aura-api"`, `aud="aura-gcal-oauth"`, `typ="gcal_oauth_state"`), selects `CALENDAR_SCOPE_EVENTS` (student) or `CALENDAR_SCOPE_READONLY` (faculty), and returns `{"url": ...}` with `access_type=offline`, `prompt=consent`.
  - `GET /calendar/callback?code=...&state=...`: verifies state JWT (requiring `exp`) and sends the browser on to the site's `/api/calendar/callback`, which knows who is signed in and holds the PKCE secret of the browser that started.
  - `POST /calendar/link` (`code`, `state`, `code_verifier`): checks that the same account and browser started the link and that the state is unused, exchanges `code` at `GOOGLE_TOKEN_URL`, requires `refresh_token`, encrypts & stores tokens via `store_tokens`, auto-detects `timeZone` from `calendars/primary`, logs `"connect"` in `audit_log`, and returns `return_to`. The site then opens `{return_to}?calendar=connected`, or `?calendar=failed`.
  - `DELETE /calendar/disconnect`: for students calls `unsync_all(erp_id)` first, then `revoke_oauth_token(erp_id)`, then `unlink_calendar(erp_id)`, and logs `"disconnect"`. *(Note: `unsync_all` is not wrapped in `try/except`, so if Google revoked the refresh token externally, `get_valid_access_token()` raises `HTTPError` and blocks disconnect with HTTP `500`.)*
  - `GET /calendar/status`: returns `{"available": False, "linked": False, "can_sync_timetable": False}` if disabled, else `{"linked", "erp_id", "can_sync_timetable"?}`.
  - `GET /calendar/timetable/sync/status`: student-only; returns `get_job(job_id)` (checking ownership) or `get_latest_job(identity.erp_id)` or `{"status": "no_sync_found"}`.
  - `POST /calendar/timetable/sync/preview`: student-only; calls `timetable_sync.preview(...)` (`409` on not connected/error) and logs `"preview"`.
  - `POST /calendar/timetable/sync` (HTTP `202`): student-only; calls `timetable_sync.apply(..., async_mode=True)` (`409` on not connected / `already_running` / error).
  - `DELETE /calendar/timetable/sync?keep_events=false`: student-only; calls `timetable_sync.unsync(...)` and logs `"unsync"`.
  - `GET /calendar/preferences` & `PATCH /calendar/preferences`: student-only preference read/update.
  - `GET /calendar/calendars`: student-only; calls `https://www.googleapis.com/calendar/v3/users/me/calendarList`. *(Note: students only hold `calendar.events` scope, which lacks `calendarList` permission, causing Google to return 403/502, and line `510` embeds `str(exc)` directly in the `502` detail.)*
  - `GET /calendar/audit?limit=50`: student-only; returns `{"history": get_history(identity.erp_id, limit=limit)}`.

#### `server/api/routes/timetable_routes.py`
- **Purpose**: Exposes three FastAPI routers for direct dashboard operations:
  1. `router` (`/timetable`):
     - `GET /timetable/me`: student -> `service.get_effective_timetable(identity)`; faculty -> `service.get_faculty_timetable(identity)`.
     - `POST /timetable/me/changes` (`TimetableChangeIn`): student-only; calls `service.apply_change(...)` + `timetable_sync.resync_if_linked(identity)` (`result["calendar_sync"]`).
     - `DELETE /timetable/me/changes/{override_id}`: student-only; calls `service.clear_change(...)` + `timetable_sync.resync_if_linked(identity)`.
     - `GET /timetable/me/changes`: student-only; returns `{"changes": service.list_my_changes(identity)}`.
     - `GET /timetable/electives` & `POST /timetable/electives` (`ElectiveSelectionsIn`): student-only; calls `service.get_available_electives` / `service.save_elective_selections`. *(Note: `post_electives` does not invoke `timetable_sync.resync_if_linked(identity)`.)*
  2. `push_router` (`/push`):
     - `GET /push/vapid-public-key`: returns `{"publicKey": VAPID_PUBLIC_KEY}` or `503`.
     - `POST /push/subscribe` (`PushSubscriptionIn`): student-only; upserts `push_subscriptions` by `endpoint`.
     - `DELETE /push/subscribe?endpoint=...`: deactivates subscription scoped to `erp_id`.
  3. `profile_router` (`/profile`):
     - `GET /profile/cohort`: student-only; queries `user_identity_map` (`current_year`, `current_sem`, `current_sec`, `current_lab_group`, `is_configured`, and `cohort_key`: the saved branch, matching `branch_keys` in `/profile/cohort-options`).
     - `POST /profile/cohort` (`SaveCohortIn`): student-only; calls `service.update_student_cohort(...)` *(without calling `timetable_sync.resync_if_linked(identity)`)*.
     - `GET /profile/cohort-options`: excludes `"guest"`; aggregates distinct `(program, year, sem, sec)` from `timetable_master` *(without filtering by `CURRENT_SEMESTER_LABEL`)* with hardcoded branch lists (`BTech`, `MSc`, `MTech`).

#### `server/api/routes/chat_routes.py` (Chat & SSE Portions)
- **Purpose**: Exposes `POST /chat` (blocking) and `POST /chat/stream` (SSE).
- **Calendar/Timetable Integration**:
  - Resolves `identity` (`require_identity`) -> `identity.as_dict()` -> `get_aura().ask(...)` -> `AuraChatGraph.chat(...)`.
  - In `chat_stream` (`event_source()`), translates graph result keys into SSE frames:
    - `text-delta` (`delta`)
    - `citations`
    - `personal-data-flag` (when `result.get("is_personal_data")`)
    - `timetable-changed` (when `result.get("timetable_changed")`)
    - `calendar-action` (`{"type": "calendar-action", "action": action_required}` when `isinstance(action_required, dict)`)
    - `quota`, `error`, `summary-update`, `thread-continuation`, `data: [DONE]`.
  - Uses `_ChatStream(StreamingResponse)` with an `anyio` task group monitoring client disconnects to cancel the worker thread and refund reservations.

#### `server/api/routes/identity_routes.py` (+ `faculty_initials.json`, `faculty_emails.json`)
- **Purpose**: `GET /internal/resolve-identity` called by NextAuth at login (and periodic `refresh=true` re-validation).
- **Calendar/Timetable Role**:
  - Loads `server/api/faculty_emails.json` (570-line list of institutional email prefixes) and `server/api/faculty_initials.json` (252-line prefix-to-initials map, e.g., `"abhishek.g": "AG1"`).
  - `_infer_role_and_cohort(email)` parses 9-digit student IDs (year, sem, branch/programme) and maps faculty emails to `FAC_<PREFIX>` + `faculty_initials`.
  - `_resolve_identity` reads/provisions `user_identity_map` (including `current_year`, `current_sem`, `current_sec`, `current_lab_group`, `faculty_initials`) and backfills `faculty_initials` when missing.
  - Imported lazily by `timetable/service.py` (`_resolve_faculty_initials`, `_resolve_dept`, `_require_cohort`).

#### `server/rag/pipeline/aura_chat_graph.py` (Calendar / Timetable / Personal Nodes)
- **Purpose**: LangGraph `StateGraph` orchestrating every chat turn.
- **Calendar/Timetable Mechanisms**:
  - Safety/wellness bypasses: `_is_calendar_sync_intent`, `_is_calendar_connect_intent`, `_is_calendar_workflow_turn`, `_is_low_risk_timetable_sync_turn` protect calendar workflows from safety/wellness LLM false positives in `_n_safety_guardrail` and `_n_wellness_check`, and `_n_understand` skips query rewriting for single personal action turns (`_is_personal_action_turn`).
  - `_n_plan_turn`: when `unified_planning()` is enabled, triggers `allow_tool_workflow()` and routes to `safety_guardrail` if `plan["intent"] != "public_rag"` or `_has_personal_action_signal(...)` is `True`.
  - `_n_timetable_read` / `_timetable_read_single`: skips guests and student calendar/edit action turns; routes `is_own_timetable_query` (`SCOPE_PERSONAL`) and `is_cohort_timetable_query` (`SCOPE_PUBLIC_TIMETABLE`) to `self.timetable_agent.run(...)`. Supports resolved follow-ups (`"what about tomorrow?"`) and multi-question `_tool_lane`.
  - `_n_personal_tools` / `_personal_tools_single`: gates compound writes on `_has_personal_action_signal(state["query"], history)`, verifies `calendar_sync_enabled()`, prompts guests to sign in, directly returns `connect_required` CTA for `_is_calendar_connect_intent` and `confirmation_required` CTA for first-time `_is_calendar_unsync_intent`, and delegates everything else to `self.timetable_agent.run(..., tool_scope=SCOPE_PERSONAL_ACTIONS)`.
  - **Key Discrepancy (`current_lab_group` and cohort fields omission)**: in both `_timetable_read_single` (lines 941–945) and `_personal_tools_single` (lines 1099–1103), `identity_payload` is constructed as `{"erp_id": identity.erp_id, "role": ..., "dept": getattr(identity, "dept", None)}` (moreover, `SimpleIdentity` at lines 200–225 does not even capture `current_lab_group`, `current_sec`, or `faculty_initials`). Because `service.get_effective_timetable` reads `lab_group = _field(identity, "current_lab_group")` without querying `user_identity_map`, chat-based timetable queries run with `lab_group=None` and omit lab-group-specific rows (unlike REST `GET /timetable/me`), and `tool_registry._handle_update_my_timetable`'s preview `cohort` fields (`current_year`/`current_sem`/`current_sec`) evaluate to `None`.
  - **Code Snippet (`server/rag/pipeline/aura_chat_graph.py:1054-1112`)**:
    ```python
    if is_connect_intent:
        state["result"] = {"answer": connect_message, "sources": [], "is_personal_data": True,
                           "action_required": {"type": "connect_required", "provider": "google_calendar",
                                               "connect_path": "/settings/calendar", ...}}
        return state
    if is_unsync_intent and not required_calendar_tool:
        state["result"] = {"answer": unsync_prompt, "sources": [], "is_personal_data": True,
                           "action_required": {"type": "confirmation_required", "provider": "google_calendar",
                                               "action": "unsync_timetable", "message": unsync_prompt}}
        return state
    identity_payload = {"erp_id": identity.erp_id, "role": "student", "dept": getattr(identity, "dept", None)}
    result = self.timetable_agent.run(query=state["query"], identity=identity_payload,
                                      history=history, request_context=state.get("request_context"),
                                      tool_scope=SCOPE_PERSONAL_ACTIONS)
    ```

#### `server/rag/personal_query_classifier.py`
- **Purpose**: Classifies non-tool-handled queries into `PUBLIC`, `PERSONAL`, `MIXED`, or `AGGREGATE`.
- **Calendar/Timetable Role**: Exports `PUBLIC_PROGRAMME_OVERRIDE_PAT` (imported by `timetable/agent.py`) and `is_pure_profile_query` (imported by `aura_chat_graph.py`). Its `PERSONAL_KEYWORDS_PAT` fast-path skips queries matching `PUBLIC_PROGRAMME_OVERRIDE_PAT` so cohort timetable questions are not misclassified as `PERSONAL`.

#### `server/rag/erp_connector.py`
- **Purpose**: Read-only SQL connector (`default_transaction_read_only=on`, `SELECT`-only `_q()` guard) to the institutional ERP PostgreSQL database (`ERP_DB_HOST`).
- **Calendar/Timetable Role**: Called by `calendar_routes.py::get_faculty_slots` (`get_shared_courses(faculty_erp_id, identity.erp_id)` and `get_btp_students(faculty_erp_id)`) to authorize student access to a faculty member's free slots. Also defines `get_faculty_teaching_schedule` (used only by the legacy ERP personal-data path, distinct from `timetable/service.py::get_faculty_timetable`).

#### `server/rag/p&q/calendar_mcp_system_prompt.md` & `server/rag/pipeline/prompt_loader.py`
- **Purpose**: `prompt_loader.py` provides `lru_cache(maxsize=1)` loader `load_calendar_mcp_system_prompt()`, reading `server/rag/p&q/calendar_mcp_system_prompt.md`. Both `TimetableAgent` (`PERSONAL_SYSTEM_PROMPT`) and `gcal_server.py` (`FastMCP(..., instructions=...)`) share this exact prompt, defining tool selection rules, `calendar_not_connected` recovery, Google Calendar vs. Google Classroom disambiguation, and the no-hallucination rule.

#### `server/scripts/generate_timetables.py`
- **Purpose**: Standalone `pdfplumber`-based script that parses DAU's grid-structured timetable PDF (`Draft_TT_Autumn2026-27_v6.pdf`) into markdown files in `data/academics/timetable/` for RAG ingestion (contrasted with `xlsx_parser.py` which parses `.xlsx` files into PostgreSQL `timetable_master`).

---

### 7.4 Frontend Calendar, Timetable, Push, and Profile Files (`aura/`)

#### Next.js BFF API Routes
- **`aura/app/api/calendar/connect/route.ts`**: `GET` checks `getServerSession`, signs internal JWT (with `currentLabGroup`), allowlists `return_to` against `{"/", "/dashboard", "/settings/calendar"}`, proxies `GET /calendar/connect?return_to=...`, returns `{url}`.
- **`aura/app/api/calendar/disconnect/route.ts`**: `DELETE` proxies `DELETE /calendar/disconnect` with signed internal JWT.
- **`aura/app/api/calendar/meetings/route.ts`**: `GET ?date=YYYY-MM-DD` validates `date` present, signs minimal JWT (`role`, `erpId`, `department`), proxies `GET /calendar/meetings?date=...` (`cache: "no-store"`).
- **`aura/app/api/calendar/status/route.ts`**: `GET` proxies `GET /calendar/status` (`cache: "no-store"`), relaying `available`, `linked`, and `can_sync_timetable` verbatim.
- **`aura/app/api/calendar/timetable/sync/route.ts`**:
  - `GET`: proxies `GET /calendar/timetable/sync/status`, maps backend `PENDING|RUNNING` -> `"syncing"`, `COMPLETED` -> `"completed"`, `FAILED|CANCELLED` -> `"failed"`, anything else (`"no_sync_found"`) -> `"idle"`, returning `{state, created, updated, removed, hasWarnings}`.
  - `POST`: proxies `POST /calendar/timetable/sync` (returns HTTP `200` on Next.js side wrapping FastAPI's `202` `{status: "queued", job_id, message}`).
  - `DELETE`: proxies `DELETE /calendar/timetable/sync`.
- **`aura/app/api/timetable/me/route.ts`**: `GET` signs full internal JWT (including `email`, `currentYear`, `currentSem`, `currentSec`, `currentLabGroup`, `facultyInitials`) and proxies `GET /timetable/me`.
- **`aura/app/api/timetable/changes/route.ts`**: `GET` and `POST` proxy `/timetable/me/changes`.
- **`aura/app/api/timetable/changes/[id]/route.ts`**: `DELETE` proxies `DELETE /timetable/me/changes/{id}` (awaiting Next.js 15/16 `params: Promise<{id: string}>`).
- **`aura/app/api/timetable/electives/route.ts`**: `GET` and `POST` proxy `/timetable/electives`.
- **`aura/app/api/push/subscribe/route.ts`**: `POST` validates Web Push subscription payload with Zod (`endpoint` URL <= 2048, `keys.p256dh`, `keys.auth`, optional `user_agent`) and proxies `POST /push/subscribe`; `DELETE` validates `endpoint` query param and proxies `DELETE /push/subscribe`.
- **`aura/app/api/push/vapid-public-key/route.ts`**: `GET` checks session (401 if unauthenticated) and proxies `GET /push/vapid-public-key`.
- **`aura/app/api/profile/cohort/route.ts`**: `GET` and `POST` proxy `/profile/cohort`.
- **`aura/app/api/profile/cohort-options/route.ts`**: `GET` proxies `/profile/cohort-options`.

#### Pages & Service Worker
- **`aura/app/settings/page.tsx`**: Settings hub (`SettingsHubPage`) linking students (`session?.user?.role === "student"`) to `/settings/calendar`, plus `/settings/api-keys` and `/settings/privacy`.
- **`aura/app/settings/calendar/page.tsx`**: Student-gated Google Calendar settings page using `useGoogleCalendarSync()`. Displays loading, unavailable, not-connected (Connect button with `returnTo: "/settings/calendar"`), and connected/syncing states with `lastSync` counts (`created`, `updated`, `removed`), sync warnings, manual `Sync Timetable Now`, and `Disconnect Google Calendar` buttons. Has **no** UI for `/calendar/preferences`, `/calendar/calendars`, `/calendar/audit`, or `/calendar/timetable/sync/preview`.
- **`aura/app/sw.ts`**: Serwist Service Worker (`@serwist/next/worker`). Forces `NetworkOnly()` for all same-origin `/api/*` paths so timetable/calendar/profile responses are never served stale from CacheStorage. Registers `push` listener (parses JSON `{title, body, url}`, shows notification with `tag: "aura-timetable-reminder"`) and `notificationclick` listener (focuses existing window matching `url` or opens new window).

#### Hooks
- **`aura/hooks/use-google-calendar-sync.ts`**: Manages `CalendarSyncStatus` (`"loading" | "unavailable" | "not_connected" | "connected" | "syncing"`). Consumes `?calendar=connected` once via module-level flag + `sessionStorage` (`aura.calendar.pendingAutoSync`), re-checks `/api/calendar/status` on window `focus`/`visibilitychange`, auto-triggers `POST /api/calendar/timetable/sync` when `justConnected && status === "connected"`, and provides `connect`, `sync`, and `disconnect`. Note: `sync()` fires `POST` and treats the HTTP `202` response body (`{status: "queued", job_id, message}`) as `lastSync` without polling `/api/calendar/timetable/sync` `GET`!
- **`aura/hooks/use-calendar-sync-status.ts`**: Polls `GET /api/calendar/timetable/sync` every `1500ms` when `enabled=true` (max `3` error retries, max `5` `"idle"` polls before marking `"failed"`). Used by `TimetableSyncCard`.
- **`aura/hooks/use-timetable.ts`**: Fetches `/api/timetable/me` with `AbortController` deduplication; auto-refetches on window `focus` and on the custom DOM event `"aura:timetable-changed"`.
- **`aura/hooks/use-timetable-editor.ts`**: Wraps `POST /api/timetable/changes` (`applyChange`) and `DELETE /api/timetable/changes/:id` (`removeChange`), storing `data.calendar_sync` in `lastCalendarSync`.
- **`aura/hooks/use-electives.ts`**: Fetches `/api/timetable/electives` and saves selections via `POST /api/timetable/electives`, then refetches.
- **`aura/hooks/use-cohort-profile.ts`**: Fetches `/api/profile/cohort` + `/api/profile/cohort-options` and posts updates via `POST /api/profile/cohort`.
- **`aura/hooks/use-push-notifications.ts`**: Manages `Notification.requestPermission()`, fetches `/api/push/vapid-public-key`, subscribes via `registration.pushManager.subscribe(...)` on `/sw.js`, and syncs via `/api/push/subscribe`. *(Imported only by `StudentDashboard.tsx`, which is unreachable in the current routing.)*
- **`aura/hooks/use-aura-chat.ts`**:
  - Parses SSE events in `handleSendMessage`: `text-delta` (runs `toCalendarSyncAction(assistantText)` on streamed deltas!), `timetable-changed` (dispatches `window.dispatchEvent(new Event("aura:timetable-changed"))`), `personal-data-flag`, and `calendar-action` (sets `calendarAction = chunk.action`).
  - Redacts `is_personal_data` messages (stripping `content`, `citations`, and `calendar_action`) before saving to `localStorage` and `/api/auth/history` (`redactPersonalDataMessages`).
  - Uses `prepareBackendHistory` (`aura/lib/chat-history.ts`), which inspects `last?.calendar_action` on confirmation turns so redacted personal confirmation prompts still send a minimal non-personal synthetic context pair to trigger backend confirmation gates.

#### Chat UI & Dashboard Components
- **`aura/components/features/chat-ui/MessageList.tsx`**: Finds `latestTimetableSyncIndex`, sets `activeTimetableSync={index === latestTimetableSyncIndex}`, and passes `onCalendarSyncConfirm` (sending `"confirm"` from `ChatShell.tsx`) only to the last message when `!loading`.
- **`aura/components/features/chat-ui/Message.tsx`**: Renders `message.calendar_action` by discriminating `type`:
  - `"timetable_sync"` -> `<TimetableSyncCard>` (also hides `assistantText`)
  - `"timetable_sync_confirmation"` -> `<TimetableSyncConfirmationCard>` (also hides `assistantText`)
  - `"confirmation_required"` -> `<CalendarConfirmationCard>`
  - `"connect_required"` -> `<ConnectCalendarCard>` (inline component using `useGoogleCalendarSync()` with `returnTo: "/"`)
  - Anything else (e.g., `"booking"` or undefined) -> `<BookingConfirmationCard>` (legacy card with no backend producer).
- **`aura/components/features/chat-ui/CalendarConfirmationCard.tsx`**: Renders inline Confirm/Cancel UI for `confirmation_required` (`sync_timetable`, `unsync_timetable`, or `aura_timetable`/`edit_timetable`). Confirm calls `onConfirm()` (dispatches `"confirm"` as a chat turn); Cancel is purely local state.
- **`aura/components/features/chat-ui/TimetableSyncCard.tsx`**: Renders live polling progress/completion/failure via `useCalendarSyncStatus(active)`.
- **`aura/components/features/chat-ui/TimetableSyncConfirmationCard.tsx`**: Legacy confirmation card paired with `toCalendarSyncAction`.
- **`aura/components/features/chat-ui/calendar-sync-presentation.ts`**: `toCalendarSyncAction(response)` regex-matches `"Sync started in the background..."` -> `timetable_sync` and `"This will create or update N recurring weekly events on your Google Calendar... Confirm to proceed."` -> `timetable_sync_confirmation`. Note that on `"Sync started..."` in `use-aura-chat.ts:954`, it overwrites `assistantText` and can conflict with backend `calendar-action` SSE events when preview phrasing matches.
- **`aura/components/features/chat-ui/FacultyDashboard.tsx`** vs **`aura/components/ui/faculty-dashboard.tsx`**:
  - Active `DashboardShell` imports `chat-ui/FacultyDashboard.tsx`, which renders static prompt-shortcut buttons (`"What is my teaching schedule for today?"`, `"Set a reminder for my next department meeting"`, etc.) and makes zero API calls.
  - Legacy/unmounted `ui/faculty-dashboard.tsx` fetches `/api/timetable/me` + `/api/calendar/meetings?date=...` in parallel, merges teaching slots and Google Calendar meetings, and listens for `"aura:timetable-changed"`.
- **`aura/components/ui/message.tsx`**: Older/alternate message renderer supporting only `BookingConfirmationCard`. Unused by `MessageList.tsx`.
- **`aura/components/features/dashboard/StudentAcademicDashboard.tsx`**: Active student `/dashboard` view (`aura/app/dashboard/page.tsx`), rendering `<TimetableCard />` and quick prompts (does not render `NotificationToggle` / `usePushNotifications`).
- **`aura/components/features/chat-ui/StudentDashboard.tsx`**: Older student dashboard containing `NotificationToggle` (`usePushNotifications`), imported by `DashboardShell` only as dead branch for `role === "student"` because `dashboard/page.tsx` short-circuits students earlier.
- **`aura/components/features/dashboard/TimetableCard.tsx`**: Renders mobile day-pills and desktop weekly grid split into Core, Elective, and Lab/Tutorial bands. Shows `"Synced"` badge when `calendarStatus === "connected"`, supports `Edit` mode (`TimetableEditModal`) and `Customize` wizard (`TimetableSetupCard`), and shows a setup nudge banner when `needs_configuration || is_common`.
- **`aura/components/features/dashboard/TimetableEditModal.tsx`**: Add/Edit/Remove modal using `useTimetableEditor()`. Locks `is_custom` overrides from further `replace` edits (requiring removal first) because `_find_master_id` matches original master rows.
- **`aura/components/features/dashboard/TimetableSetupCard.tsx`**: 4-step wizard (Year -> Section -> Lab Group -> Electives for Year >= 3) calling `useCohortProfile().saveCohort` and `useElectives().saveSelections`.

---

## 8. Calendar Agent Execution Flow

### 8.1 Flow A: Read Queries (Personal Timetable, Free/Busy Check, Cohort Timetable, Next Class)

1. **Client -> Proxy -> Backend**: `useAuraChat.handleSendMessage` sends `POST /api/chat` -> `aura/app/api/chat/route.ts` mints an HS256 internal JWT (`role`, `erpId`, `department`, `email` — omitting cohort/lab-group claims) -> proxies to FastAPI `POST /chat/stream` (`server/api/routes/chat_routes.py::chat_stream`).
2. **Graph Entry**: `chat_routes.py::_run` calls `get_aura().ask(...)` -> `AuraChatGraph.chat(...)`.
3. **Graph Traversal**:
   - `_n_greeting_check` -> (if `unified_planning()` is true, `_n_plan_turn` detects personal intent and calls `allow_tool_workflow()`, routing to `safety_guardrail`) -> `_n_safety_guardrail` -> `_n_wellness_check` -> `_n_understand` (resolves follow-ups like `"what about tomorrow?"` into `standalone_query`) -> `_n_profile_fast_path` (passes through unless pure identity query) -> `_n_timetable_read`.
4. **Routing inside `_timetable_read_single`**:
   - Skips if `role` is `guest` or if student query matches `_is_calendar_workflow_turn` / `_is_timetable_edit_intent` / `_is_timetable_edit_confirmation`.
   - Matches `is_own_timetable_query(query)` -> `tool_scope = SCOPE_PERSONAL`, or `is_cohort_timetable_query(query)` -> `tool_scope = SCOPE_PUBLIC_TIMETABLE`.
   - Builds `identity_payload = {"erp_id": identity.erp_id, "role": tool_role, "dept": getattr(identity, "dept", None)}` (omitting `current_lab_group`) and calls `self.timetable_agent.run(...)`.
5. **Inside `TimetableAgent.run`**:
   - Builds `[PERSONAL_SYSTEM_PROMPT (or PUBLIC_TIMETABLE_SYSTEM_PROMPT), _current_context_message(), ...history[-6:], user_query]`.
   - `_required_calendar_tool` returns `None`.
   - Calls `_call_llm(..., tools=tool_schemas, tool_choice="auto")`.
   - Model emits tool call: e.g. `check_my_schedule(day="Friday", start_time="14:00", end_time="16:00")`, `get_my_timetable()`, `get_my_teaching_schedule()`, or `get_cohort_timetable(sem=3, sec="A", branch="ICT")`.
   - `allowed_names` strips all write tools (`SCOPE_PERSONAL` / `SCOPE_PUBLIC_TIMETABLE`).
   - Tool handler calls `service.check_my_schedule` / `service.get_effective_timetable` / `service.get_faculty_timetable` / `service.get_timetable_for_cohort` against PostgreSQL.
   - Follow-up `_call_llm` synthesizes grounded prose (`used_tools=True, tool_succeeded=True`).
6. **SSE Return**: `chat_routes.py` emits `text-delta`, `personal-data-flag` (when `SCOPE_PERSONAL`), `quota`, and `[DONE]`.

### 8.2 Flow B: Timetable Mutation Queries (`update_my_timetable`, `undo_timetable_change`, `save_my_elective_selections`, `set_my_cohort`)

1. **Turn 1 (Preview / Confirmation Request)**:
   - User asks e.g. `"Move my Tuesday 5pm class to room LT-3"`.
   - `_n_timetable_read` skips because `_is_timetable_edit_intent(query)` is `True`.
   - `_n_personal_tools` -> `_personal_tools_single` calls `self.timetable_agent.run(..., tool_scope=SCOPE_PERSONAL_ACTIONS)`.
   - `TimetableAgent.run` keeps `TIMETABLE_MUTATING_TOOL_NAMES` in `allowed_names` (keeping `undo_timetable_change` only if `"undo"`/`"revert"` appears in `query`).
   - LLM calls `update_my_timetable(kind="replace", day="Tuesday", start_time="17:00", room="LT-3")`.
   - `TimetableAgent` runs `args.pop("confirm", None)` -> `_is_timetable_edit_confirmation(query, history)` is `False` -> `_handle_update_my_timetable` sees `confirm=False` and returns `{"status": "confirmation_required", "preview": ..., "message": ...}`.
   - `_confirmation_action_required` produces `{"type": "confirmation_required", "provider": "aura_timetable", "action": "edit_timetable", ...}`.
   - `chat_routes.py` emits `text-delta`, `personal-data-flag`, and `calendar-action`. Frontend `Message.tsx` renders `<CalendarConfirmationCard>`.
2. **Turn 2 (User Confirms)**:
   - User clicks `Confirm` (or types `"yes"`). `ChatShell.handleCalendarSyncConfirm` calls `handleSendMessage("confirm")`.
   - `prepareBackendHistory` in `aura/lib/chat-history.ts` replaces the redacted personal confirmation turn with `"Confirm to apply the requested timetable change."`.
   - `_personal_tools_single` passes `_is_timetable_edit_confirmation("confirm", history) == True` -> invokes `TimetableAgent.run(..., tool_scope=SCOPE_PERSONAL_ACTIONS)`.
   - `TimetableAgent` injects `args["confirm"] = True` into the write tool call.
   - `_handle_update_my_timetable` calls `service.apply_change(...)` (validates time, finds `master_id`, checks `_slots_overlap`, inserts into `timetable_overrides`), then calls `timetable_sync.resync_if_linked(identity)` (`async_mode=False`).
   - `TimetableAgent.run` sets `out["timetable_changed"] = True`.
   - `chat_routes.py` emits `{"type": "timetable-changed"}`, causing `use-aura-chat.ts` to dispatch `window.dispatchEvent(new Event("aura:timetable-changed"))` so `TimetableCard` refetches `/api/timetable/me`.

### 8.3 Flow C: Google Calendar Connect / Status / Preview / Sync / Unsync via Chat

1. **Connect Flow (`"connect my google calendar"`)**:
   - `_n_safety_guardrail` & `_n_wellness_check` bypass LLM classifiers via `_is_low_risk_timetable_sync_turn` and `_is_calendar_workflow_turn`.
   - `_personal_tools_single` matches `_is_calendar_connect_intent(query)` and **short-circuits without calling `TimetableAgent`**: returns `action_required = {"type": "connect_required", "provider": "google_calendar", "connect_path": "/settings/calendar", ...}`.
   - `Message.tsx` renders `<ConnectCalendarCard>`, whose button calls `useGoogleCalendarSync().connect({ returnTo: "/" })` -> `GET /api/calendar/connect?return_to=/` -> Google OAuth consent -> `/calendar/callback` -> redirect `/?calendar=connected` -> `useGoogleCalendarSync` consumes flag and auto-triggers `POST /api/calendar/timetable/sync`.
2. **Status / Direct Sync Flow (`"is my calendar connected?"` / `"sync my timetable to google calendar"`)**:
   - `_personal_tools_single` invokes `TimetableAgent.run(..., tool_scope=SCOPE_PERSONAL_ACTIONS)`.
   - `_required_calendar_tool(query, history)` deterministically returns `"calendar_status"` or `"sync_timetable_to_calendar"`.
   - `TimetableAgent._run_calendar_tool` looks up the tool in `calendar_mcp_registry()`, injects `erp_id` inside `calendar_mcp_client._make_handler`, bridges via thread + `asyncio.run` to `gcal_server.mcp.call_tool(...)`, which calls `timetable_sync.status` or `timetable_sync.apply(..., async_mode=False)`.
   - If unlinked, `result` is `{"status": "calendar_not_connected", ...}`, `_phrase_calendar_result` returns `_CONNECT_THEN_SYNC_MESSAGE`, and `_connect_action_required` emits `calendar-action` (`type: "connect_required"`).
   - If linked, `writer.sync_timetable` executes synchronous `/batch/calendar/v3` upserts and `_phrase_calendar_result` formats `"Done — your timetable is synced to Google Calendar (X created, Y updated, Z removed)."`.
3. **Preview Flow**:
   - If LLM calls `preview_timetable_sync` (allowed in `allowed_names`), `timetable_sync.preview` returns `{"status": "confirmation_required", "class_count": N, "message": "This will create or update N recurring weekly events... Confirm to proceed."}`.
   - `_confirmation_action_required` attaches `action_required` (`provider: "google_calendar", action: "sync_timetable", event_count: N`). Note: `use-aura-chat.ts` also runs `toCalendarSyncAction(assistantText)` on `text-delta`, which matches the same preview text as `timetable_sync_confirmation`.
4. **Unsync Flow (`"remove my classes from google calendar"`)**:
   - Turn 1: `_personal_tools_single` matches `is_unsync_intent and not required_calendar_tool` -> deterministically returns `confirmation_required` (`action: "unsync_timetable"`).
   - Turn 2 (`"confirm"`): `_required_calendar_tool` matches `_CALENDAR_UNSYNC_CONFIRMATION_CONTEXT_RE` -> returns `"unsync_timetable_from_calendar"` -> `_run_calendar_tool` calls `gcal_server.unsync_timetable_from_calendar` -> `timetable_sync.unsync` -> `writer.unsync_all`.

### 8.4 Flow D: Direct Settings / Dashboard REST Sync Flow

1. **Settings > Calendar (`aura/app/settings/calendar/page.tsx`)**:
   - Mount calls `useGoogleCalendarSync().checkStatus()` -> `GET /api/calendar/status` -> FastAPI `GET /calendar/status`.
   - Clicking `Sync Timetable Now` calls `sync()` -> `POST /api/calendar/timetable/sync` -> FastAPI `POST /calendar/timetable/sync` (`202 Accepted`) -> `timetable_sync.apply(..., async_mode=True)` -> `sync_job.enqueue_sync(...)` -> `ThreadPoolExecutor` (`_run_sync_job`) -> `writer.sync_timetable` -> `sync_status.mark_completed` + `audit_log.log_action` + `retry_queue.enqueue_failed_slots`.
   - `TimetableSyncCard` (when triggered via chat `"Sync started in the background..."` pattern) uses `useCalendarSyncStatus`, polling `GET /api/calendar/timetable/sync` -> FastAPI `GET /calendar/timetable/sync/status` every `1500ms`.
2. **Dashboard Inline Edit (`TimetableCard` -> `TimetableEditModal`)**:
   - `useTimetableEditor.applyChange` / `removeChange` -> `POST /api/timetable/changes` or `DELETE /api/timetable/changes/:id` -> FastAPI `timetable_routes.py` -> `service.apply_change` / `service.clear_change` -> `timetable_sync.resync_if_linked(identity)` (synchronous Google Calendar refresh if linked) -> returns updated timetable + `calendar_sync` summary.

### 8.5 End-to-End Data Flow (Storage -> Python -> JSON/SSE -> React)

```
PostgreSQL (AUTH_DB_URL)                        SQLite Token Vault (GOOGLE_CALENDAR_VAULT_DB)
  user_identity_map                               gcal_tokens (Fernet encrypted OAuth + prefs)
  timetable_master                                gcal_synced_events (erp_id, slot_key -> event_id, slot_hash)
  timetable_overrides                             gcal_sync_jobs / gcal_retry_queue / gcal_dlq / gcal_audit_log
  student_elective_selections                     gcal_webhook_channels (unused)
  push_subscriptions / notification_log
         │                                                 │
         ▼                                                 ▼
Python Domain Layer                             Google Calendar Sync Engine
  service.py (slot dicts)                         timetable_sync.py -> writer.py (multipart /batch/calendar/v3)
  notifier.py (VAPID Web Push)                    slot_service.py / meetings_service.py / client.py
         │                                                 │
         └──────────────┬──────────────────────────────────┘
                        ▼
Agent / API Layer
  TimetableAgent + calendar_mcp_client -> gcal_server.py (dict results)
  FastAPI routes (/calendar/*, /timetable/*, /push/*, /profile/*, /chat/stream SSE)
                        │
                        ▼
Next.js BFF (/api/* with HS256 Internal JWT) -> React Hooks & UI
  useAuraChat (SSE: text-delta, calendar-action, timetable-changed, personal-data-flag)
  useTimetable / useTimetableEditor / useGoogleCalendarSync / useCalendarSyncStatus
  TimetableCard / TimetableEditModal / CalendarSettingsPage / Message.tsx cards
```

---

## 9. Calendar Features

> Breakdown of implemented, partial, and unimplemented Calendar Agent and Google Calendar capabilities verified in the codebase.

| Feature Category | Status | Verified Implementation & Code References | Gaps / Limitations / Unimplemented Parts |
|---|---|---|---|
| **1. Create / Add** | **Implemented (Timetable Overrides & Recurring Sync)** / **Unimplemented (Ad-hoc Single Events)** | Students can add custom recurring class overrides via chat (`update_my_timetable` `kind="add"`) or dashboard (`TimetableEditModal` -> `POST /timetable/me/changes` -> `service.apply_change`). `writer.sync_timetable` creates recurring Google Calendar events via `POST` in `/batch/calendar/v3`. | No tool or endpoint exists to create arbitrary one-off Google Calendar events, meetings, or reminders (unlike the prompt hint in `FacultyDashboard.tsx`). |
| **2. Retrieve / Read** | **Implemented** | Chat: `get_my_timetable`, `get_my_teaching_schedule`, `get_cohort_timetable`, `check_my_schedule`, `list_my_timetable_changes`, `calendar_status`, `preview_timetable_sync`. REST: `GET /timetable/me`, `/timetable/me/changes`, `/calendar/status`, `/calendar/meetings`, `/calendar/calendars`, `/calendar/preferences`, `/calendar/audit`. | `GET /calendar/calendars` fails for students because `calendar.events` scope lacks `calendarList` read access. `AuraChatGraph` omits `current_lab_group`, so chat reads miss lab-group-specific rows. |
| **3. Update / Edit** | **Implemented (Overrides & Batch PATCH)** / **Partial (`sync_policy="merge"`)** | `service.apply_change(kind="replace")` updates personal timetable slots (and auto-resyncs Google Calendar via `resync_if_linked`). `writer.sync_timetable` detects changes via `change_detector.slot_hash` and sends `PATCH` in batch (recreating on `404`). `PATCH /calendar/preferences` updates preferences. | `sync_policy="merge"` is accepted by `PreferenceUpdate` regex (`^(overwrite\|merge\|skip)$`), but `writer.py` only checks `if policy == "skip":` — `"merge"` silently behaves as `"overwrite"` with no Google `etag` check. `TimetableEditModal` locks already-customized (`is_custom`) slots from further `replace` edits. |
| **4. Delete / Unsync** | **Implemented** / **Partial (`exam_calendar_id` cleanup)** | Chat: `undo_timetable_change` (`clear_change`), `update_my_timetable(kind="remove")`, `unsync_timetable_from_calendar`. REST: `DELETE /timetable/me/changes/{id}`, `DELETE /calendar/timetable/sync?keep_events=...`, `DELETE /calendar/disconnect` (unsync + Google revoke + vault unlink). | `writer.py` stale-event deletion (lines 538–557) and `writer.unsync_all` (lines 588–605) delete only from `cal_id` (`prefs.get("calendar_id", "primary")`), ignoring `exam_calendar_id`. |
| **5. Availability & Free Slots** | **Implemented (Backend)** / **Unimplemented (Frontend UI)** | Chat: `check_my_schedule` computes free/busy windows over personal/teaching timetables using `_slots_overlap`. REST: `GET /calendar/slots/{faculty_erp_id}?date=YYYY-MM-DD` (`slot_service.get_available_slots`) returns 30-min slots (`09:00`–`18:00` IST) guarded by `ERPConnector`. | No Next.js BFF route (`/api/calendar/slots`) or frontend UI consumes `GET /calendar/slots/{faculty_erp_id}`. |
| **6. Scheduling / Booking** | **Unimplemented** | Legacy `BookingConfirmationCard` exists in `aura/components/features/chat-ui/Message.tsx` and `aura/components/ui/message.tsx`, and `CalendarActionData` defines `type?: "booking"`. | Zero backend tools, MCP tools, or REST endpoints exist to book faculty office hours or schedule appointments. |
| **7. Event Details & Meetings** | **Implemented (Backend)** / **Unused in Active Faculty UI** | `meetings_service.get_my_meetings` + `GET /calendar/meetings` + `aura/app/api/calendar/meetings/route.ts` return busy Google Calendar events (`summary`, `start`, `end`). | Only the unmounted legacy `aura/components/ui/faculty-dashboard.tsx` calls `/api/calendar/meetings`; the active `chat-ui/FacultyDashboard.tsx` shows static prompt shortcuts. |
| **8. Date / Time Zones** | **Implemented** | Timetable/notifier/slot calculations use `ZoneInfo("Asia/Kolkata")` (`_IST`). `calendar_routes.py` auto-detects the user's Google Calendar `timeZone` on OAuth callback into `preferred_timezone`, and `writer.py` builds `start`/`end` datetimes + `_filter_slots` in `prefs["timezone"]`. | `writer._SEMESTER_END` (`GOOGLE_CALENDAR_SEMESTER_END`) and `service.CURRENT_SEMESTER_LABEL` are read at module import time; `client.get_events_on_date` hardcodes `Asia/Kolkata` rather than reading `preferred_timezone`. |
| **9. Recurring Events** | **Implemented** | `writer._event_body` creates weekly recurring events with `RRULE:FREQ=WEEKLY;BYDAY={MO..SU};UNTIL={YYYYMMDD}T235959Z` and optional `EXDATE;VALUE=DATE:...` holiday exclusions. | `holidays` is an optional parameter on `sync_timetable` / `enqueue_sync`, and no caller (`timetable_sync.apply`, `scheduler._run_nightly_sync`, `retry_queue._process_due_retries`) currently passes a university holiday list. |
| **10. Attendees** | **Unimplemented** | `CalendarActionData.attendees` and `BookingConfirmationCard` display fields exist on the frontend. | `writer._event_body` never sets `"attendees"` on Google Calendar events; AURA only syncs single-user personal class events. |
| **11. Synchronization & Notifications** | **Implemented (One-Way Sync + Push)** / **Unimplemented (Two-Way Webhooks)** | Manual REST async sync (`sync_job.py` + `sync_status.py`), chat synchronous MCP sync (`gcal_server.py`), edit-triggered auto-resync (`resync_if_linked`), nightly UTC sync (`scheduler.py`), retry + DLQ (`retry_queue.py`), and Web Push 10-min reminders (`notifier.py` + `sw.ts`). | **Two-way sync is unimplemented**: `gcal_webhook_channels` table is created in `token_vault.py`, but no Google Watch API registration or webhook receiver exists. On the frontend, `NotificationToggle` (`usePushNotifications`) is in `StudentDashboard.tsx`, which is unreachable for students via `/dashboard`, and `/settings/calendar` lacks UI for preferences, calendar selection, or audit logs. |

---

## 10. MCP Architecture

This section separates **general Model Context Protocol (MCP) concepts** from **AURA's concrete MCP implementation** as verified in `server/rag/mcp_servers/gcal_server.py`, `server/rag/pipeline/timetable/calendar_mcp_client.py`, `server/rag/pipeline/timetable/agent.py`, `server/rag/pipeline/google_calendar/__init__.py`, `server/requirements.txt`, and `server/requirements-lite.txt`.

### 10.1 General MCP Protocol Concepts vs. AURA's Concrete Implementation

| Dimension | General MCP Specification Concept | AURA's Concrete Implementation (Verified) |
|---|---|---|
| **SDK / Protocol Version** | JSON-RPC 2.0 client–server protocol supporting capability negotiation, tools, resources, and prompts. | Uses Python package `mcp>=1.26,<2` (`server/requirements.txt:49`, `server/requirements-lite.txt:37`) via `from mcp.server import FastMCP` (`server/rag/mcp_servers/gcal_server.py:17`). |
| **Host** | Application container (IDE, desktop app, or backend orchestrator) that manages LLM calls, client sessions, and security boundaries. | `TimetableAgent` (`server/rag/pipeline/timetable/agent.py`) inside `AuraChatGraph` (`server/rag/pipeline/aura_chat_graph.py`), hosted in the FastAPI backend. |
| **MCP Client** | Protocol client maintaining a 1:1 session with a server over a transport (`stdio`, SSE, or Streamable HTTP), performing `tools/list` and `tools/call`. | **Adapter module only**: `server/rag/pipeline/timetable/calendar_mcp_client.py` acts as an **in-process adapter** rather than a transport-level `mcp.ClientSession`. |
| **MCP Server** | Standalone or embedded process exposing Tools, Resources, Prompts, and optional `instructions`. | `mcp = FastMCP(name="aura-google-calendar", instructions=load_calendar_mcp_system_prompt())` in `server/rag/mcp_servers/gcal_server.py:22-25`. |
| **Primitives Registered** | MCP supports **Tools** (executable functions), **Resources** (URI-addressed read data), **Prompts** (reusable message templates), plus server `instructions`. | Registers **only 4 MCP Tools** (`@mcp.tool()`) and **server `instructions`**. **Zero MCP Resources** (`@mcp.resource`) and **zero MCP Prompts** (`@mcp.prompt`) are registered anywhere in the repository. |
| **Transports** | Standard transports: `stdio` (subprocess stdin/stdout), SSE (deprecated HTTP+SSE), and Streamable HTTP. | **Hybrid design**: `gcal_server.py:main()` (`lines 67-68`) implements `mcp.run(transport="stdio")` for external MCP hosts, **but AURA's runtime backend never spawns a subprocess, never uses `stdio_client`, and never uses SSE or Streamable HTTP**. Instead, `calendar_mcp_client.py` imports `gcal_server` directly and invokes `gcal_server.mcp.list_tools()` and `gcal_server.mcp.call_tool(name, arguments)` **in-process**. |
| **Session Lifecycle** | Persistent stateful session initialized with `initialize` / `notifications/initialized` handshake. | **Stateless per-call SDK invocation**: no persistent `ClientSession` exists in AURA's backend. Discovery (`list_tools`) runs once (and is cached in `_discovered`), and each tool call invokes `gcal_server.mcp.call_tool(...)` on a short-lived worker thread. |

### 10.2 Why AURA Uses In-Process Direct SDK Invocation + Hybrid `stdio` Entrypoint

As documented in `server/rag/pipeline/timetable/calendar_mcp_client.py:1-24` and `server/rag/mcp_servers/gcal_server.py:5-16`:

1. **External portability via `stdio`**: `gcal_server.py` bootstraps `sys.path` with both `server/rag` and `server` so an external MCP host (e.g., an external agent runner) can launch `python server/rag/mcp_servers/gcal_server.py` from any working directory over `stdio`.
2. **In-process runtime execution**: Inside AURA's FastAPI backend, `calendar_mcp_client.py` imports `from mcp_servers import gcal_server` (`line 34`) and calls the `FastMCP` instance methods (`await gcal_server.mcp.list_tools()` and `await gcal_server.mcp.call_tool(name, arguments)`) directly. This avoids spawning child Python processes per worker or maintaining cross-thread stdio pipes, while still routing capability discovery, JSON schema generation, argument validation, and `CallToolResult` serialization/parsing through the `mcp` SDK's `FastMCP` surface.
3. **Sync-to-async impedance bridge**: `AuraChatGraph` and `TimetableAgent` execute synchronously (inside FastAPI worker threads such as `_run()` in `chat_routes.py:634`), whereas `FastMCP.list_tools()` and `FastMCP.call_tool()` are `async` coroutines. `calendar_mcp_client._run()` (`lines 56-73`) bridges this by running each coroutine on a short-lived daemon `threading.Thread` executing `asyncio.run(...)`.

### 10.3 Trust Boundary, Feature Flag, and Role-Gating Architecture

AURA enforces a multi-layered trust boundary between the LLM, the MCP client adapter, and the MCP server:

```
  [Verified Internal JWT]
           │  (identity: erp_id, role)
           ▼
  AuraChatGraph._personal_tools_single (role == "student", calendar_sync_enabled())
           │
           ▼
  TimetableAgent (allowed_names excludes MCP write tools from LLM-driven calls;
                  _required_calendar_tool dispatches sync/unsync/status deterministically)
           │
           ▼  (LLM sees _public_schema: NO erp_id property)
  calendar_mcp_client._make_handler (TRUST BOUNDARY: pops model erp_id & request_context;
                                     injects verified identity.erp_id)
           │
           ▼  (in-process FastMCP.call_tool(name, {"erp_id": erp_id, ...}))
  gcal_server.py (NO auth check; trusts erp_id unconditionally)
           │
           ▼
  timetable_sync.* (checks SQLite token_vault is_linked / has_write_scope for erp_id)
```

Key architectural invariants:
1. **`erp_id` schema stripping and server-side injection**: Every tool on `gcal_server.py` accepts `erp_id: str` and constructs `{"role": "student", "erp_id": erp_id}` without verifying a token (`gcal_server.py:28-31`). When exposing these tools to `TimetableAgent`, `calendar_mcp_client._public_schema()` (`lines 113-126`) strips `erp_id` from both `properties` and `required` in the JSON schema, and `_make_handler()` (`lines 129-140`) discards any `erp_id` or `request_context` passed in `kwargs` before injecting `erp_id` from the JWT-verified `identity` object (`timetable_service.field(identity, "erp_id")`).
2. **Feature-flag gating (`calendar_sync_enabled()`)**: Defined in `server/rag/pipeline/google_calendar/__init__.py:5-11`, `calendar_sync_enabled()` returns `False` when `AURA_CALENDAR_SYNC_ENABLED` (default `"true"`) is not `"true"` (for example, `render.yaml` explicitly sets `AURA_CALENDAR_SYNC_ENABLED="false"`), or when running in production (`ENV` or `AURA_ENV` in `{"prod", "production"}`) without all three of `GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`, and `GOOGLE_CALENDAR_VAULT_KEY`. Both `calendar_mcp_client.calendar_mcp_tools()` (`lines 168-170`) and `AuraChatGraph._personal_tools_single()` (`aura_chat_graph.py:1024-1026`) enforce this gate.
3. **Student-only role gating**: `_ALLOWED_ROLES = ["student"]` (`calendar_mcp_client.py:50`). `calendar_mcp_tools_for_role(role)` returns `[]` for `"faculty"` or any non-`"student"` role; `AuraChatGraph._personal_tools_single()` (`line 1039`) additionally restricts the entire personal-actions lane to `role == "student"`.
4. **Write-path isolation in the LLM loop**: Even for students, `TimetableAgent.run()` (`agent.py:601`) strips `sync_timetable_to_calendar` and `unsync_timetable_from_calendar` from `allowed_names` so the LLM can only invoke `calendar_status` or `preview_timetable_sync`. Calendar writes execute solely via the deterministic intent/confirmation gate (`_required_calendar_tool` -> `_run_calendar_tool`).

---

## 11. MCP Server Implementation

File: `server/rag/mcp_servers/gcal_server.py` (72 lines)

### 11.1 `sys.path` Bootstrap and Package Naming

Lines `1-16` prepare the import environment regardless of the working directory from which an external MCP host launches the script:

```python
_RAG_ROOT = Path(__file__).resolve().parents[1]     # .../server/rag
_SERVER_ROOT = Path(__file__).resolve().parents[2]  # .../server
for _root in (_RAG_ROOT, _SERVER_ROOT):
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
```

- **Why both roots**: AURA splits Python packages across two roots—`pipeline` and `personal_query_classifier` live under `server/rag`, whereas `db` and `api` live under `server`.
- **Package naming safeguard**: As noted in lines `9-10`, the directory is intentionally named `mcp_servers` (not `mcp`) so it never shadows the installed `mcp` SDK package (`from mcp.server import FastMCP` on line `17`).

### 11.2 `FastMCP` Server Initialization & Shared Instructions

Lines `17-25`:

```python
from mcp.server import FastMCP  # noqa: E402  (after sys.path bootstrap)

from pipeline.google_calendar import timetable_sync  # noqa: E402
from pipeline.prompt_loader import load_calendar_mcp_system_prompt  # noqa: E402

mcp = FastMCP(
    name="aura-google-calendar",
    instructions=load_calendar_mcp_system_prompt(),
)
```

- **Server identifier**: `"aura-google-calendar"`.
- **Server `instructions`**: Loaded once at module import time via `load_calendar_mcp_system_prompt()` (`server/rag/pipeline/prompt_loader.py:8-14`, `@lru_cache(maxsize=1)`), reading `server/rag/p&q/calendar_mcp_system_prompt.md`. An external MCP host connecting over `stdio` receives these instructions during MCP initialization, while AURA's in-process `TimetableAgent` also embeds the exact same prompt text into `PERSONAL_SYSTEM_PROMPT` (`agent.py:48, 109`).

### 11.3 `_identity(erp_id: str)` Helper

Lines `28-31`:

```python
def _identity(erp_id: str) -> dict:
    """Minimal identity the timetable/calendar services accept. Cohort
    (year/sem/sec) is resolved downstream from user_identity_map by erp_id."""
    return {"role": "student", "erp_id": erp_id}
```

- Constructs the minimal dictionary expected by `pipeline.google_calendar.timetable_sync` and `pipeline.timetable.service`.
- Note that `_identity` omits `current_year`, `current_sem`, `current_sec`, and `current_lab_group`; downstream `timetable_service.get_effective_timetable(identity)` queries PostgreSQL `user_identity_map` for `(current_year, current_sem, current_sec)` (`service.py:346-365`), **but** reads `lab_group = _field(identity, "current_lab_group")` (`service.py:533`) without querying `user_identity_map.current_lab_group`. Consequently, MCP `preview_timetable_sync` and `sync_timetable_to_calendar` also run with `lab_group=None`, silently omitting `lab_group`-tagged lab sessions for students who have a lab group configured.

### 11.4 `@mcp.tool()` Registration and Synchronous Delegation

Lines `34-65` register all four tools on `mcp` using `@mcp.tool()`:

1. `calendar_status(erp_id: str) -> dict` (`lines 34-38`) -> `timetable_sync.status(_identity(erp_id))`
2. `preview_timetable_sync(erp_id: str) -> dict` (`lines 41-46`) -> `timetable_sync.preview(_identity(erp_id))`
3. `sync_timetable_to_calendar(erp_id: str) -> dict` (`lines 49-57`) -> `timetable_sync.apply(_identity(erp_id), async_mode=False)`
4. `unsync_timetable_from_calendar(erp_id: str) -> dict` (`lines 60-64`) -> `timetable_sync.unsync(_identity(erp_id))`

Implementation characteristics:
- All four functions are **synchronous `def` functions** (not `async def`). `FastMCP` wraps synchronous tool functions for async `call_tool()` dispatch.
- `sync_timetable_to_calendar` explicitly passes `async_mode=False`, forcing `timetable_sync.apply()` to execute `writer.sync_timetable()` **inline and synchronously** rather than enqueuing a background `sync_job` worker (contrast with `POST /calendar/timetable/sync`, which defaults to `async_mode=True`).

### 11.5 Request/Response Serialization

- **Inputs**: Each tool accepts a single required parameter `erp_id: str`. `FastMCP` derives a JSON Schema (`{"type": "object", "properties": {"erp_id": {"title": "Erp Id", "type": "string"}}, "required": ["erp_id"]}`) from the Python type annotation and uses each function's docstring as the MCP tool `description`.
- **Outputs**: Every tool returns a Python `dict` directly from `timetable_sync`. Because the `@mcp.tool()` decorators do not specify a structured output schema (`structured_output`), `FastMCP` serializes the returned `dict` into a JSON-encoded text block inside `CallToolResult.content[0].text`, leaving `structured_content` as `None` (documented in `calendar_mcp_client.py:85-89`).

### 11.6 Error Handling and Missing Feature-Flag Check

`server/rag/mcp_servers/gcal_server.py` contains **no `try/except` blocks**, **no `calendar_sync_enabled()` check**, and **no reference to `CALENDAR_UNAVAILABLE`**:
- If `gcal_server.py` is run standalone over `stdio` with `AURA_CALENDAR_SYNC_ENABLED="false"`, the server still starts, registers all four tools, and accepts `call_tool` requests (feature-flag gating is enforced only in `calendar_mcp_client.py` and `aura_chat_graph.py`).
- Error handling is delegated entirely to `timetable_sync` (`server/rag/pipeline/google_calendar/timetable_sync.py`):
  - `timetable_sync.preview()` and `timetable_sync.apply()` check `is_linked(erp_id)` / `has_write_scope(erp_id)` (returning `{"status": "calendar_not_connected", ...}`) and catch `TimetableError` (returning `{"status": "error", "message": str(e)}`). `apply(..., async_mode=False)` also catches `CalendarWriteError` (`{"status": "error", "message": str(e)}`) and `CalendarNotLinked` (`{"status": "calendar_not_connected", ...}`).
  - **Unhandled exception gaps inside `timetable_sync`**:
    - `timetable_sync.status()` (`line 36-39`) does not wrap `is_linked` / `has_write_scope` in `try/except`; a SQLite/vault error raises an unhandled exception.
    - `timetable_sync.unsync()` (`lines 136-146`) checks `is_linked(erp_id)` (not `has_write_scope(erp_id)`) and does not catch exceptions raised by `writer.unsync_all()` (for example `CalendarNotLinked`, `RuntimeError` if `GOOGLE_CALENDAR_CLIENT_ID`/`SECRET`/`VAULT_KEY` is missing, or `requests.HTTPError` during OAuth token refresh).
    - When invoked through `FastMCP.call_tool()`, unhandled Python exceptions are caught by `FastMCP` and returned in a `CallToolResult` with `is_error=True`.

### 11.7 Authentication, Authorization, and `stdio` Startup (`main()`)

- **Authentication & Authorization**: `gcal_server.py` performs **zero authentication or authorization**. It does not verify JWTs, check user roles, or validate who is requesting an `erp_id`. Security relies entirely on the caller: in-process `calendar_mcp_client.py` enforces JWT-verified `erp_id` injection and `student` role gating; an external `stdio` MCP host would have to enforce its own identity boundary.
- **Startup entrypoint (`lines 67-72`)**:
  ```python
  def main() -> None:
      mcp.run(transport="stdio")


  if __name__ == "__main__":
      main()
  ```
  Running `python server/rag/mcp_servers/gcal_server.py` (or invoking `main()`) starts the blocking `FastMCP` `stdio` JSON-RPC event loop.

---

## 12. MCP Client Implementation

File: `server/rag/pipeline/timetable/calendar_mcp_client.py` (184 lines)

### 12.1 Sync-to-Async Event Loop Bridge (`_run`)

Lines `56-73` bridge the synchronous `AuraChatGraph` / `TimetableAgent` execution model to `FastMCP`'s async coroutine methods (`list_tools`, `call_tool`):

```python
def _run(make_coro: Callable[[], Awaitable[Any]]) -> Any:
    """Run an async coroutine to completion from synchronous code, whether or
    not the calling thread already has a running event loop. The coroutine is
    built inside the worker so it is bound to that thread's loop."""
    box: dict[str, Any] = {}

    def _worker() -> None:
        try:
            box["result"] = asyncio.run(make_coro())
        except BaseException as exc:  # noqa: BLE001 -- re-raised on the caller thread
            box["error"] = exc

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    t.join()
    if "error" in box:
        raise box["error"]
    return box["result"]
```

Key design details:
- Accepts a **coroutine factory** (`Callable[[], Awaitable[Any]]`) rather than an already-created coroutine object so the coroutine is instantiated inside `_worker()` and bound cleanly to `asyncio.run(...)`'s fresh event loop.
- Always spawns a new **daemon** `threading.Thread` and blocks via `t.join()`, avoiding `RuntimeError: asyncio.run() cannot be called from a running event loop` if invoked from a thread with an active loop (and avoiding cross-thread event-loop sharing).
- Captures `BaseException` (not just `Exception`) and re-raises it synchronously on the caller thread.

### 12.2 Capability / Tool Discovery & Cache-Lock-In Edge Case

Discovery and caching live in lines `52-53`, `76-77`, and `143-184`:

- `_list_mcp_tools()` (`lines 76-77`): `return await gcal_server.mcp.list_tools()`
- `_build_tools()` (`lines 143-162`):
  - Calls `_run(_list_mcp_tools)` inside `try ... except Exception:`. On any `Exception`, logs `logger.exception("Google Calendar MCP tool discovery failed; agent will run without them")` and returns `[]`.
  - Maps each returned MCP tool `t` to a native `Tool` dataclass (`server/rag/pipeline/timetable/tool_registry.py:23-30`) with:
    - `name = t.name`
    - `description = t.description or ""`
    - `parameters = _public_schema(getattr(t, "input_schema", None) or getattr(t, "inputSchema", None))`
    - `category = "write" if t.name in _WRITE_TOOLS else "read"` (`_WRITE_TOOLS = frozenset({"sync_timetable_to_calendar", "unsync_timetable_from_calendar"})`)
    - `allowed_roles = list(_ALLOWED_ROLES)` (`["student"]`)
    - `handler = _make_handler(t.name)`
- `calendar_mcp_tools()` (`lines 165-176`):
  ```python
  def calendar_mcp_tools() -> list[Tool]:
      from pipeline.google_calendar import calendar_sync_enabled
      if not calendar_sync_enabled():
          return []
      global _discovered
      if _discovered is None:
          with _lock:
              if _discovered is None:
                  _discovered = _build_tools()
      return _discovered
  ```
- **Role & registry wrappers**:
  - `calendar_mcp_tools_for_role(role: str)` (`lines 179-180`): filters `calendar_mcp_tools()` where `role in t.allowed_roles` (returns `[]` for `"faculty"` or `"guest"`).
  - `calendar_mcp_registry()` (`lines 183-184`): returns `{t.name: t for t in calendar_mcp_tools()}`.

**Critical Cache-Lock-In Edge Case**:
1. If `calendar_sync_enabled()` is `False`, `calendar_mcp_tools()` returns `[]` **before** checking or mutating `_discovered` (`None`).
2. However, if `calendar_sync_enabled()` is `True` and the first `_build_tools()` call fails (catching an `Exception` inside `_build_tools()` and returning `[]`) or receives an empty tool list from `list_tools()`, `_discovered` is set to `[]` (`_discovered is not None`). Because the double-checked lock only checks `if _discovered is None:`, **every subsequent call in that worker process returns `[]` permanently without ever retrying discovery**, until the Python process restarts.
3. Conversely, if `calendar_mcp_tools()` succeeds while `calendar_sync_enabled()` is `True` and later an env flag disables it at runtime, `calendar_sync_enabled()` is checked *before* `_discovered`, so it cleanly stops returning tools.

### 12.3 Schema Sanitization (`_public_schema`)

Lines `113-126`:

```python
def _public_schema(input_schema: dict[str, Any] | None) -> dict[str, Any]:
    props = {
        key: {k: v for k, v in spec.items() if k != "title"}
        for key, spec in (input_schema or {}).get("properties", {}).items()
        if key != "erp_id"
    }
    schema: dict[str, Any] = {"type": "object", "properties": props}
    required = [r for r in (input_schema or {}).get("required", []) if r != "erp_id"]
    if required:
        schema["required"] = required
    return schema
```

- Removes `"erp_id"` from both `properties` and `required`.
- Strips Pydantic/FastMCP `"title"` metadata keys from remaining property dicts to produce clean OpenAI/Gemini tool-calling JSON schemas.
- For all 4 current `gcal_server` tools (whose sole parameter is `erp_id`), `_public_schema` produces `{"type": "object", "properties": {}}` with no `"required"` key.

### 12.4 Argument Passing & Identity Injection (`_make_handler`)

Lines `129-140`:

```python
def _make_handler(tool_name: str) -> Callable[..., dict[str, Any]]:
    def handler(identity: Any, **kwargs: Any) -> dict[str, Any]:
        # Trust boundary: never let the model choose the erp_id, and ignore the
        # orchestrator's request_context (the MCP tools don't take it).
        kwargs.pop("erp_id", None)
        kwargs.pop("request_context", None)
        erp_id = timetable_service.field(identity, "erp_id")
        if not erp_id:
            return {"error": "No erp_id on the verified identity; cannot sync calendar."}
        return _run(lambda: _call_mcp_tool(tool_name, {"erp_id": erp_id, **kwargs}))

    return handler
```

- **Security enforcement**: Explicitly pops `"erp_id"` (so an attacker/LLM prompt injection supplying `{"erp_id": "OTHER_STUDENT"}` is silently discarded) and `"request_context"` (injected by `TimetableAgent.run()` at `agent.py:636`, which MCP tools do not accept).
- Reads `erp_id` via `timetable_service.field(identity, "erp_id")`, supporting both `dict` identities (used by `TimetableAgent`) and `api.auth.Identity` objects.
- Fails closed with `{"error": "No erp_id on the verified identity; cannot sync calendar."}` if `erp_id` is empty/missing.

### 12.5 Tool Invocation & Result Parsing (`_call_mcp_tool`, `_parse_result`)

Lines `80-110`:

```python
async def _call_mcp_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await gcal_server.mcp.call_tool(name, arguments)
    return _parse_result(name, result)
```

`_parse_result(name, result)` handles multiple `mcp` SDK return shapes (`CallToolResult`, plain `dict`, or `list` of content blocks):
1. If `isinstance(result, dict)`: returns `result` directly.
2. Checks `structured = getattr(result, "structured_content", None)` (snake_case attribute on Python `mcp` SDK `CallToolResult`): if `isinstance(structured, dict)`, returns `structured`.
3. Extracts `content = getattr(result, "content", None)` (falling back to `result` if `isinstance(result, list)`), and reads `text = getattr(content[0], "text", "") if content else ""`.
4. Checks `if getattr(result, "is_error", False):` (snake_case): logs `logger.error("Google Calendar MCP tool %s failed: %s", name, text)` and returns `{"error": text or f"MCP tool {name} failed."}`. Note the comment on lines `103-104`: because `TimetableAgent._phrase_calendar_result()` converts any `{"error": ...}` dict into a generic `"Please try again in a moment."` message, this `logger.error` line is the primary diagnostic trace in server logs.
5. Otherwise parses `json.loads(text)`; on `JSONDecodeError` or `TypeError`, returns `{"result": text}`.

### 12.6 Session Management and Failure / Reconnection Handling

- **Session management**: None. Because AURA invokes `gcal_server.mcp` in-process rather than spawning a child process over `stdio`, there is no `ClientSession`, no transport initialization handshake, no heartbeat/ping, and no reconnection state machine.
- **Failure handling**:
  - **Discovery errors** (`_build_tools`): `Exception` is caught, logged with stack trace, and degrades gracefully to `[]` (leaving `_discovered = []`, see §12.2).
  - **Invocation errors**: `_call_mcp_tool` and `handler` do **not** catch Python exceptions raised by `gcal_server.mcp.call_tool()` or `_run()`. Instead:
    - If `FastMCP.call_tool()` catches the exception and returns `CallToolResult(is_error=True, ...)`, `_parse_result` converts it into `{"error": ...}`.
    - If `_run()` raises an exception to the caller, `TimetableAgent.run()` (`agent.py:646-648`) and `TimetableAgent._run_calendar_tool()` (`agent.py:699-701`) catch `Exception` and wrap it as `{"error": str(e)}`.

---

## 13. MCP File-by-File Explanation

### 13.1 `server/rag/mcp_servers/__init__.py`

- **Size**: `0` bytes (empty file).
- **Purpose**: Marks `server/rag/mcp_servers/` as a regular Python package so `from mcp_servers import gcal_server` resolves cleanly from `server/rag/`.

### 13.2 `server/rag/mcp_servers/gcal_server.py` (72 lines)

| Line Range | Block / Symbol | Behavior & Role |
|---|---|---|
| `1-16` | `sys.path` bootstrap (`_RAG_ROOT`, `_SERVER_ROOT`) | Inserts `server/rag` and `server` at the front of `sys.path` so imports work when launched standalone from any CWD. |
| `17-25` | `FastMCP` setup (`mcp`) | Imports `FastMCP`, `timetable_sync`, and `load_calendar_mcp_system_prompt`; instantiates `mcp = FastMCP(name="aura-google-calendar", instructions=load_calendar_mcp_system_prompt())`. |
| `28-31` | `_identity(erp_id: str)` | Builds `{"role": "student", "erp_id": erp_id}` for `timetable_sync`. |
| `34-38` | `calendar_status(erp_id)` | `@mcp.tool()` returning `timetable_sync.status(_identity(erp_id))`. |
| `41-46` | `preview_timetable_sync(erp_id)` | `@mcp.tool()` returning `timetable_sync.preview(_identity(erp_id))`. |
| `49-57` | `sync_timetable_to_calendar(erp_id)` | `@mcp.tool()` calling `timetable_sync.apply(_identity(erp_id), async_mode=False)`. |
| `60-64` | `unsync_timetable_from_calendar(erp_id)` | `@mcp.tool()` returning `timetable_sync.unsync(_identity(erp_id))`. |
| `67-72` | `main()` & `__main__` guard | Calls `mcp.run(transport="stdio")` for external MCP hosts. |

### 13.3 `server/rag/pipeline/timetable/calendar_mcp_client.py` (184 lines)

| Line Range | Block / Symbol | Behavior & Role |
|---|---|---|
| `1-39` | Module docstring & imports | Explains MCP rationale, trust boundary, and sync-to-async bridging; imports `gcal_server`, `timetable_service`, and `Tool`. |
| `45-53` | Constants & cache (`_WRITE_TOOLS`, `_ALLOWED_ROLES`, `_discovered`, `_lock`) | Tags `sync_timetable_to_calendar` and `unsync_timetable_from_calendar` as `"write"`; restricts `_ALLOWED_ROLES = ["student"]`; initializes `_discovered = None` and `_lock = threading.Lock()`. |
| `56-73` | `_run(make_coro)` | Executes an async coroutine factory on a daemon `threading.Thread` via `asyncio.run(...)` and re-raises any `BaseException` on the caller thread. |
| `76-82` | `_list_mcp_tools()`, `_call_mcp_tool()` | Thin async wrappers around `gcal_server.mcp.list_tools()` and `gcal_server.mcp.call_tool(name, arguments)`. |
| `85-110` | `_parse_result(name, result)` | Normalizes `dict`, `structured_content`, or `content[0].text` (`CallToolResult`), handling `is_error` and JSON decoding. |
| `113-126` | `_public_schema(input_schema)` | Strips `erp_id` from `properties`/`required` and removes `"title"` metadata before LLM exposure. |
| `129-140` | `_make_handler(tool_name)` | Creates `Tool.handler(identity, **kwargs)` that strips model-supplied `erp_id`/`request_context`, extracts `erp_id` from `identity`, and dispatches `_call_mcp_tool`. |
| `143-162` | `_build_tools()` | Runs `_list_mcp_tools` (catching `Exception` -> `[]`) and builds `list[Tool]`. |
| `165-184` | `calendar_mcp_tools()`, `calendar_mcp_tools_for_role()`, `calendar_mcp_registry()` | Feature-flag-gated (`calendar_sync_enabled()`) double-checked cache accessor, role filter, and name-indexed dict helper. |

### 13.4 `server/rag/p&q/calendar_mcp_system_prompt.md` (56 lines)

Defines shared behavioral policy for both the LLM (`PERSONAL_SYSTEM_PROMPT`) and external MCP hosts (`FastMCP.instructions`):
- **Lines `1-14`**: Declares calendar MCP tools as the source of truth taking precedence over generic personal-data/RAG rules; explicitly forbids generic refusals or routing calendar requests to crisis counseling, safety refusals, public RAG, or ERP student-records.
- **Lines `16-43`**: Intent-to-tool rules:
  - Connect/link/authorize requests -> client Connect CTA (`Settings > Calendar` fallback), never ERP lookup.
  - Connection-status questions -> `calendar_status`.
  - Explicit sync/add/export requests -> `sync_timetable_to_calendar` immediately (explicit request is authorization; do not ask for section/electives or second confirmation).
  - Short affirmatives (`"yes"`, `"do it for me"`, `"please"`, `"go ahead"`, `"please do it"`) after a connect/sync prompt -> stay on calendar workflow (`sync_timetable_to_calendar` or connect CTA).
  - Explicit dry-run requests -> `preview_timetable_sync`.
  - Removal requests -> ask for explicit confirmation before calling `unsync_timetable_from_calendar`.
- **Lines `45-56`**: Handling `calendar_not_connected` (instruct to connect in `Settings > Calendar`, stop, do not retry); distinguishing **Google Calendar** from **Google Classroom**; prohibiting inventing or requesting `erp_id`, credentials, tokens, or event counts.

### 13.5 `server/rag/pipeline/prompt_loader.py` (14 lines)

```python
_PROMPTS_DIR = Path(__file__).resolve().parents[1] / "p&q"


@lru_cache(maxsize=1)
def load_calendar_mcp_system_prompt() -> str:
    prompt_path = _PROMPTS_DIR / "calendar_mcp_system_prompt.md"
    prompt = prompt_path.read_text(encoding="utf-8").strip()
    if not prompt:
        raise RuntimeError(f"Calendar MCP system prompt is empty: {prompt_path}")
    return prompt
```

- Resolves `server/rag/p&q/calendar_mcp_system_prompt.md`, caches it with `@lru_cache(maxsize=1)`, strips whitespace, and raises `RuntimeError` if empty.

### 13.6 MCP Touchpoints in `server/rag/pipeline/timetable/agent.py`

- **Lines `21, 27-30, 48, 109`**: Imports `load_calendar_mcp_system_prompt`, `calendar_mcp_registry`, and `calendar_mcp_tools_for_role`; appends `CALENDAR_MCP_SYSTEM_PROMPT` into `PERSONAL_SYSTEM_PROMPT`.
- **Lines `223-263`**: `_connect_action_required()` emits `{"type": "connect_required", "provider": "google_calendar", "connect_path": "/settings/calendar", "reason": "sync_timetable", ...}` whenever any tool result has `status == "calendar_not_connected"`. `_confirmation_action_required()` emits `{"type": "confirmation_required", "provider": "google_calendar", "action": "sync_timetable", "event_count": count, ...}` for `preview_timetable_sync` / `sync_timetable_to_calendar` returning `status == "confirmation_required"` (as well as `aura_timetable` edit confirmations).
- **Lines `266-314`**: `_phrase_calendar_result(tool_name, result)` deterministically renders user-facing text for `calendar_not_connected`, `"error" in result`, and all 4 MCP tool results without calling an LLM.
- **Lines `317-481`**: Deterministic calendar regex gates (`_CALENDAR_STATUS_RE`, `_CALENDAR_SYNC_RE`, `_CALENDAR_SYNC_FOLLOWUP_RE`, `_CALENDAR_SYNC_CONTEXT_RE`, `_TIMETABLE_SYNC_DETAILS_CONTEXT_RE`, `_TIMETABLE_DETAILS_FETCH_RE`, `_CONFIRMATION_RE`, `_CALENDAR_CONFIRMATION_CONTEXT_RE`, `_CALENDAR_UNSYNC_RE`, `_CALENDAR_UNSYNC_CONFIRMATION_CONTEXT_RE`) and `_required_calendar_tool(query, history)` which pins supported requests directly to `"calendar_status"`, `"sync_timetable_to_calendar"`, or `"unsync_timetable_from_calendar"`.
- **Lines `531-550`**: `_selected_tools(role, tool_scope)` merges `timetable_tools_for_role(role) + calendar_mcp_tools_for_role(role)` for non-public scopes; `_tool_schemas()` converts each `Tool` to OpenAI function-calling schema.
- **Lines `579-619`**: In `run()`, if `tool_scope != SCOPE_PUBLIC_TIMETABLE` and `_required_calendar_tool(query, history)` matches, `TimetableAgent` bypasses `_call_llm` and executes `self._run_calendar_tool(required_tool, identity)`. Otherwise, on the LLM tool-calling path, line `601` strips `{"sync_timetable_to_calendar", "unsync_timetable_from_calendar"}` from `allowed_names`, and line `616` looks up `TIMETABLE_TOOL_REGISTRY.get(name) or calendar_mcp_registry().get(name)`.
- **Lines `688-718`**: `_run_calendar_tool(tool_name, identity)` looks up `calendar_mcp_registry().get(tool_name)`, verifies `identity["role"] in tool.allowed_roles`, invokes `tool.handler(identity)`, catches `Exception` -> `{"error": str(e)}`, logs `"error" in result`, and builds `{answer, sources: [], used_tools: True, tool_succeeded, action_required?}`.

### 13.7 MCP Touchpoints in `server/rag/pipeline/google_calendar/timetable_sync.py` (172 lines)

`timetable_sync.py` is the shared orchestration facade between FastAPI REST routes (`calendar_routes.py`), timetable override resyncs (`tool_registry.py`, `timetable_routes.py`), and `gcal_server.py`:
- **`status(identity)` (`lines 36-39`)**: Returns `{"calendar_linked": is_linked(erp_id) and has_write_scope(erp_id)}`.
- **`preview(identity, scope="full", subject_code=None)` (`lines 42-82`)**: Validates link + `calendar.events` write scope, fetches `timetable_service.get_effective_timetable(identity)`, filters via `writer._filter_slots`, and returns `{"status": "confirmation_required", "class_count": ..., "scope": ..., "preview": [...], "message": ...}`.
- **`apply(identity, *, scope="full", subject_code=None, async_mode=True)` (`lines 85-133`)**: Validates link + write scope, fetches `effective["timetable"]`, and branches:
  - `async_mode=True` (REST route): calls `sync_job.enqueue_sync(...)` -> `{"status": "queued", "job_id": ..., "message": ...}` (or `already_running`).
  - `async_mode=False` (MCP `sync_timetable_to_calendar` & `resync_if_linked`): calls `writer.sync_timetable(...)` inline -> `{"status": "synced", **result}` (catching `CalendarWriteError` and `CalendarNotLinked`).
- **`unsync(identity, *, keep_events=False)` (`lines 136-146`)**: Checks `is_linked(erp_id)` -> `{"status": "calendar_not_connected"}` if false; else calls `writer.unsync_all(erp_id, keep_events=keep_events)` and returns `{"status": "unsynced", "removed": removed, "events_kept": keep_events}`.

---

## 14. MCP Tools Documentation

### 14.1 Complete Specification of All 4 MCP Tools

#### 1. `calendar_status`
- **Location**: `server/rag/mcp_servers/gcal_server.py:34-38`
- **MCP Description (docstring)**: `"Report whether this student has connected Google Calendar with write access. Returns {\"calendar_linked\": bool}."`
- **Purpose**: Checks whether the authenticated student has an active Google Calendar OAuth token in SQLite (`gcal_tokens`) with `SCOPE_EVENTS` (`https://www.googleapis.com/auth/calendar.events`) write scope.
- **Category & Role**: `category="read"`, `allowed_roles=["student"]` (`calendar_mcp_client.py:45-50, 157-158`).
- **Raw MCP Server Input Schema**: `{"type": "object", "properties": {"erp_id": {"title": "Erp Id", "type": "string"}}, "required": ["erp_id"]}`
- **LLM-Visible Stripped Schema (`_public_schema`)**: `{"type": "object", "properties": {}}`
- **Internal Function Called**: `timetable_sync.status({"role": "student", "erp_id": erp_id})` (`timetable_sync.py:36-39`) -> `token_vault.is_linked(erp_id) and token_vault.has_write_scope(erp_id)`.
- **Execution Logic**: Queries `gcal_tokens` for `erp_id` and checks `scope == "https://www.googleapis.com/auth/calendar.events"`.
- **Output Structure**: `{"calendar_linked": bool}`
- **Error Handling**: `timetable_sync.status()` has no `try/except`; SQLite/OS exceptions propagate to `FastMCP.call_tool()` (`is_error=True`) or `TimetableAgent` (`{"error": str(e)}`).
- **Callers**:
  1. `TimetableAgent._run_calendar_tool("calendar_status", identity)` when `_CALENDAR_STATUS_RE` matches (`agent.py:456-457`).
  2. LLM tool-calling in `TimetableAgent.run()` (`allowed_names` permits `calendar_status`).
  3. External `stdio` MCP host calling `calendar_status(erp_id=...)`.

#### 2. `preview_timetable_sync`
- **Location**: `server/rag/mcp_servers/gcal_server.py:41-46`
- **MCP Description (docstring)**: `"Dry run: show how many class events WOULD be created/updated on the student's Google Calendar, without writing anything. Call this first and relay the count to the user before syncing."`
- **Purpose**: Computes a dry-run preview of the student's effective weekly timetable slots without calling the Google Calendar API.
- **Category & Role**: `category="read"`, `allowed_roles=["student"]`.
- **Raw MCP Server Input Schema**: `{"type": "object", "properties": {"erp_id": {"title": "Erp Id", "type": "string"}}, "required": ["erp_id"]}`
- **LLM-Visible Stripped Schema (`_public_schema`)**: `{"type": "object", "properties": {}}`
- **Internal Function Called**: `timetable_sync.preview({"role": "student", "erp_id": erp_id})` (`timetable_sync.py:42-82`), with default `scope="full"`, `subject_code=None`.
- **Execution Logic**:
  1. Verifies `is_linked(erp_id)` and `has_write_scope(erp_id)`.
  2. Calls `timetable_service.get_effective_timetable(identity)` (PostgreSQL `timetable_master` + `student_elective_selections` + `timetable_overrides`).
  3. Filters via `writer._filter_slots(effective["timetable"], "full", None)`.
  4. Formats each slot into `{day, start, course_code, session_type}`.
- **Output Structure**:
  - Not connected / missing write scope: `{"status": "calendar_not_connected", "message": "..."}`
  - Timetable lookup error (`TimetableError`): `{"status": "error", "message": str(e)}`
  - Success:
    ```json
    {
      "status": "confirmation_required",
      "class_count": 12,
      "scope": "full",
      "preview": [
        {"day": "Monday", "start": "09:00", "course_code": "IT301", "session_type": "lecture"}
      ],
      "message": "This will create or update 12 recurring weekly events on your Google Calendar — one per class — with popup reminders, running until the end of the semester. Confirm to proceed."
    }
    ```
- **Error Handling**: Catches `timetable_service.TimetableError` -> `{"status": "error", "message": ...}`. Returns `"calendar_not_connected"` if unlinked or read-only.
- **Callers**:
  1. LLM tool-calling in `TimetableAgent.run()` (note: `_required_calendar_tool()` never returns `"preview_timetable_sync"`; explicit sync phrases map straight to `sync_timetable_to_calendar`). When invoked by the LLM, `_confirmation_action_required()` attaches `action_required: {"type": "confirmation_required", "provider": "google_calendar", "action": "sync_timetable", "event_count": class_count, ...}` if `status == "confirmation_required"`.
  2. External `stdio` MCP host.

#### 3. `sync_timetable_to_calendar`
- **Location**: `server/rag/mcp_servers/gcal_server.py:49-57`
- **MCP Description (docstring)**: `"Create/update recurring weekly events for every class on the student's current AURA timetable -- with popup reminders, running until the end of the semester. An explicit sync request authorizes the write, so no separate preview confirmation is required. Returns status 'synced' with created/updated/removed counts, or 'calendar_not_connected' if the student hasn't linked write access."`
- **Purpose**: Synchronizes the student's effective weekly timetable into their Google Calendar as recurring weekly events (`RRULE:FREQ=WEEKLY;BYDAY=...;UNTIL=...`) with popup reminders.
- **Category & Role**: `category="write"` (`_WRITE_TOOLS` at `calendar_mcp_client.py:46`), `allowed_roles=["student"]`.
- **Raw MCP Server Input Schema**: `{"type": "object", "properties": {"erp_id": {"title": "Erp Id", "type": "string"}}, "required": ["erp_id"]}`
- **LLM-Visible Stripped Schema (`_public_schema`)**: `{"type": "object", "properties": {}}`
- **Internal Function Called**: `timetable_sync.apply({"role": "student", "erp_id": erp_id}, async_mode=False)` (`timetable_sync.py:85-133`).
- **Step-by-Step Execution Logic**:
  1. Checks `is_linked(erp_id) and has_write_scope(erp_id)`.
  2. Resolves `timetable_service.get_effective_timetable(identity)` -> `slots = effective["timetable"]`.
  3. Because `async_mode=False`, **bypasses `sync_job.enqueue_sync()`** and directly invokes `writer.sync_timetable(erp_id, slots, scope="full", subject_code=None)`:
     - Reads user preferences (`gcal_tokens`), refreshes/loads OAuth access token (`client.get_valid_access_token`), loads `gcal_synced_events`.
     - Computes `slot_hash` per slot, skips unchanged hashes (`slots_changed`) or `sync_policy == "skip"`, and builds `POST`/`PATCH` operations in chunks of `50` (`_BATCH_LIMIT`) sent to `https://www.googleapis.com/batch/calendar/v3` with `with_backoff` retry.
     - Re-creates `404` deleted events via direct `POST`, and deletes stale events (slots removed from timetable) via `DELETE`.
     - **Important side-effect difference vs. REST `POST /calendar/timetable/sync`**: Because `sync_job._run_sync_job()` is bypassed, MCP syncs do **not** write `gcal_sync_jobs` rows (`sync_status.py`), do **not** log to `gcal_audit_log` (`audit_log.py`), do **not** enqueue `failed_slots` into `gcal_retry_queue`, and do **not** guard against concurrent `has_running_job(erp_id)`.
- **Output Structure**:
  - Not connected / missing write scope: `{"status": "calendar_not_connected", "message": "Google Calendar is not connected for writing."}` (or `"Google Calendar is not connected."` on `CalendarNotLinked`)
  - Error: `{"status": "error", "message": str(e)}` (from `TimetableError` or `CalendarWriteError`)
  - Success:
    ```json
    {
      "status": "synced",
      "created": 12,
      "updated": 0,
      "skipped": 0,
      "removed": 0,
      "errors": [],
      "failed_slots": []
    }
    ```
- **Error Handling**: `timetable_sync.apply` catches `TimetableError`, `CalendarWriteError`, and `CalendarNotLinked`. Notice that if `writer.sync_timetable` returns partial slot failures in `errors` / `failed_slots` without raising `CalendarWriteError`, `timetable_sync.apply` still returns `status: "synced"` (and `_phrase_calendar_result` reports `created`/`updated`/`removed` counts without surfacing `errors`).
- **Callers**:
  1. **Deterministic gate only inside AURA**: `TimetableAgent.run()` -> `_required_calendar_tool()` -> `TimetableAgent._run_calendar_tool("sync_timetable_to_calendar", identity)`. **Blocked from LLM tool-calling** by `allowed_names.difference_update({"sync_timetable_to_calendar", "unsync_timetable_from_calendar"})` (`agent.py:601`).
  2. External `stdio` MCP host.

#### 4. `unsync_timetable_from_calendar`
- **Location**: `server/rag/mcp_servers/gcal_server.py:60-64`
- **MCP Description (docstring)**: `"Remove every timetable event AURA previously created on the student's Google Calendar. Returns status 'unsynced' with the count removed."`
- **Purpose**: Deletes all Google Calendar events previously created by AURA (tracked in `gcal_synced_events`) and clears their tracking rows.
- **Category & Role**: `category="write"` (`_WRITE_TOOLS` at `calendar_mcp_client.py:46`), `allowed_roles=["student"]`.
- **Raw MCP Server Input Schema**: `{"type": "object", "properties": {"erp_id": {"title": "Erp Id", "type": "string"}}, "required": ["erp_id"]}`
- **LLM-Visible Stripped Schema (`_public_schema`)**: `{"type": "object", "properties": {}}`
- **Internal Function Called**: `timetable_sync.unsync({"role": "student", "erp_id": erp_id})` (`timetable_sync.py:136-146`), with default `keep_events=False`.
- **Step-by-Step Execution Logic**:
  1. Checks `is_linked(erp_id)` (note: unlike `status`/`preview`/`apply`, it does **not** check `has_write_scope(erp_id)`).
  2. Calls `writer.unsync_all(erp_id, keep_events=False)`:
     - Reads `prefs.get("calendar_id", "primary")` (note: ignores `exam_calendar_id`).
     - Fetches `get_valid_access_token(erp_id)`.
     - Loops over `get_synced_event_map(erp_id)` and issues `DELETE https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events/{event_id}` wrapped in `with_backoff`, calling `forget_synced_event(erp_id, key)` after each successful delete.
- **Output Structure**:
  - Not linked: `{"status": "calendar_not_connected"}`
  - Success: `{"status": "unsynced", "removed": int, "events_kept": False}`
- **Error Handling**: `writer.unsync_all()` catches `MaxRetriesExceeded` per event and logs a warning without failing the whole loop; however, `timetable_sync.unsync()` does not catch `CalendarNotLinked`, `RuntimeError`, or `requests.HTTPError` from `get_valid_access_token()`.
- **Callers**:
  1. **Deterministic confirmation gate only inside AURA**: First-time removal requests are intercepted by `AuraChatGraph._personal_tools_single` (`aura_chat_graph.py:1078-1097`) which asks for confirmation and attaches `action_required: {"type": "confirmation_required", "provider": "google_calendar", "action": "unsync_timetable", ...}`. Only after a subsequent confirmation message (`"yes"`, `"confirm"`, etc.) does `_required_calendar_tool()` return `"unsync_timetable_from_calendar"` (`agent.py:450-452`), dispatched by `_run_calendar_tool()`. **Blocked from LLM tool-calling** by `allowed_names.difference_update(...)` (`agent.py:601`).
  2. External `stdio` MCP host.

---

### 14.2 Coexistence with the 10 Native `TOOL_REGISTRY` Tools & Write-Tool Removal History

`TimetableAgent._selected_tools(role, tool_scope)` (`agent.py:531-537`) combines **10 native timetable tools** from `server/rag/pipeline/timetable/tool_registry.py:404-411` with the **4 MCP tools** from `calendar_mcp_client.py`:

| Source | Tool Name | Category | `allowed_roles` | `SCOPE_PUBLIC_TIMETABLE` | `SCOPE_PERSONAL` | `SCOPE_PERSONAL_ACTIONS` | LLM-Callable in `run()` |
|---|---|---|---|---|---|---|---|
| Native (`tool_registry.py`) | `get_cohort_timetable` | `read` | `["student", "faculty"]` | Yes | Yes | Yes | Yes |
| Native (`tool_registry.py`) | `get_my_timetable` | `read` | `["student"]` | No | Yes | Yes | Yes |
| Native (`tool_registry.py`) | `list_my_timetable_changes` | `read` | `["student"]` | No | Yes | Yes | Yes |
| Native (`tool_registry.py`) | `get_my_teaching_schedule` | `read` | `["faculty"]` | No | Yes | Yes | Yes |
| Native (`tool_registry.py`) | `check_my_schedule` | `derived` | `["student", "faculty"]` | No | Yes | Yes | Yes |
| Native (`tool_registry.py`) | `get_available_electives` | `read` | `["student"]` | No | Yes | Yes | Yes |
| Native (`tool_registry.py`) | `update_my_timetable` | `write` | `["student"]` | No | Stripped from `allowed_names` | Yes (confirm-gated) | Yes (1st call previews) |
| Native (`tool_registry.py`) | `undo_timetable_change` | `write` | `["student"]` | No | Stripped from `allowed_names` | Yes (requires `undo`/`revert` in query) | Yes (when `undo`/`revert`) |
| Native (`tool_registry.py`) | `save_my_elective_selections` | `write` | `["student"]` | No | Stripped from `allowed_names` | Yes (confirm-gated) | Yes (1st call previews) |
| Native (`tool_registry.py`) | `set_my_cohort` | `write` | `["student"]` | No | Stripped from `allowed_names` | Yes (confirm-gated) | Yes (1st call previews) |
| MCP (`gcal_server.py`) | `calendar_status` | `read` | `["student"]` | No | Yes | Yes | Yes (also deterministic gate) |
| MCP (`gcal_server.py`) | `preview_timetable_sync` | `read` | `["student"]` | No | Yes | Yes | Yes |
| MCP (`gcal_server.py`) | `sync_timetable_to_calendar` | `write` | `["student"]` | No | Stripped from `allowed_names` | Stripped from `allowed_names` | **No** (deterministic gate only) |
| MCP (`gcal_server.py`) | `unsync_timetable_from_calendar` | `write` | `["student"]` | No | Stripped from `allowed_names` | Stripped from `allowed_names` | **No** (deterministic confirmation gate only) |

**Why old write tools were removed (`test_write_tool_removal.py` & `calendar_mcp_client.py`)**:
- `calendar_mcp_client.py:10-11` notes that the native `sync_timetable_to_google_calendar` tool was removed so Google Calendar sync is exposed solely through the MCP adapter (`gcal_server.py`).
- `server/rag/pipeline/tests/test_write_tool_removal.py` enforces an AST static-analysis guard across `GUARDED_DIRS = ("google_calendar",)`: any `.post(`, `.put(`, `.patch(`, `.delete(`, `.insert(`, `.update(`, or `.write(` call in `pipeline/google_calendar/*.py` fails unless explicitly allowlisted in `ALLOWED_HTTP_WRITE_MODULES` (`client.py`: `{"post"}`, `writer.py`: `{"post", "delete"}`, `revoke.py`: `{"post"}`, `retry_queue.py`: `{"post"}`).
- Two verified gaps exist in this guard: (1) `.github/workflows/ci.yml` excludes it via `--ignore=pipeline/tests/test_write_tool_removal.py`, and (2) `GUARDED_DIRS` inspects only `google_calendar/`, not `timetable/` or `mcp_servers/`.

---

## 15. Calendar Agent and MCP Integration

This section traces the complete end-to-end integration connecting the LangGraph orchestrator (`AuraChatGraph`), `TimetableAgent`, `calendar_mcp_client`, `gcal_server`, `timetable_sync`, the Google Calendar subsystems, FastAPI SSE streaming, and the Next.js chat UI.

### 15.1 End-to-End Request Lifecycle (Graph -> Agent -> MCP -> Calendar -> UI)

1. **Frontend Dispatch (`aura/hooks/use-aura-chat.ts:892-906`, `aura/lib/chat-history.ts:21-69`)**:
   - When the student sends a message (or clicks Confirm on `CalendarConfirmationCard` / `TimetableSyncConfirmationCard`, which sends `"confirm"` via `onCalendarSyncConfirm`), `prepareBackendHistory()` builds the conversation tail.
   - Notably, while `prepareBackendHistory` normally strips turns flagged `is_personal_data`, when `question` matches `_CONFIRMATION_RE` and the last assistant message carries a pending `calendar_action` (`timetable_sync_confirmation` or `confirmation_required`), lines `43-53` rewrite that pair into synthetic non-personal control turns (`"Manage my Google Calendar timetable."` -> `"Confirm to sync your timetable to Google Calendar."` / `"Confirm to remove AURA timetable events from Google Calendar."`) so the backend's confirmation gate still receives the required context.
   - Next.js `POST /api/chat` (`aura/app/api/chat/route.ts`) mints an HS256 internal JWT (`aura/lib/auth/internal-jwt.ts`) and proxies to FastAPI `POST /chat/stream` (`server/api/routes/chat_routes.py:561`).

2. **FastAPI SSE Stream & Worker (`server/api/routes/chat_routes.py:621-853`)**:
   - `require_identity` decodes the internal JWT into `Identity`.
   - `_run()` calls `get_aura().ask(...)`, invoking `AuraChatGraph`.

3. **`AuraChatGraph` Pre-Routing & Guardrail Bypasses (`server/rag/pipeline/aura_chat_graph.py`)**:
   - `_n_greeting_check` (`line 505`): passes non-greeting requests onward (or to `_n_plan_turn` if `unified_planning()` is enabled; in `_n_plan_turn` line `418`, if `plan["intent"] != "public_rag"` or `_has_personal_action_signal()` is true, it calls `allow_tool_workflow()` and routes to `safety_guardrail`).
   - `_n_safety_guardrail` (`lines 431-483`): calls `_is_low_risk_timetable_sync_turn(query, history)` (`lines 177-197`). Allow-listed connect, status, unsync, explicit sync, and post-connect follow-up phrases bypass the LLM safety guardrail so the classifier cannot false-positive on them (while jailbreak-flavored phrasings still hit `self.guardrail.classify`).
   - `_n_wellness_check` (`lines 485-503`): calls `_is_calendar_workflow_turn(query, history)` (`lines 156-174`), bypassing the wellness distress LLM on connect/unsync/calendar tool turns (preventing false positives on `"connect..."` or `"do it for me"`).
   - `_n_understand` (`lines 566-620`): skips LLM query rewriting when `AuraChatGraph._is_personal_action_turn(query, history)` is true and `not looks_compound(query)` (`lines 586-589`). Preserving the user's exact phrasing ensures deterministic regex gates see unmodified words; compound messages are split so non-calendar sub-questions still reach RAG.
   - `_n_profile_fast_path` (`lines 766-861`): skipped for calendar requests.
   - `_n_timetable_read` (`lines 879-982`): `_timetable_read_single` explicitly yields student calendar workflow turns (`_is_calendar_workflow_turn`, `_is_timetable_edit_intent`, `_is_timetable_edit_confirmation`) at `lines 922-927` so they pass directly to `_n_personal_tools` rather than being consumed by timetable-read lookup.

4. **`AuraChatGraph._n_personal_tools` & `_personal_tools_single` (`aura_chat_graph.py:984-1145`)**:
   - For multi-question turns (`len(questions) > 1`), `_n_personal_tools` checks `_has_personal_action_signal()` on the raw `state["query"]` (`lines 989-992`) before invoking `_tool_lane`, preventing an LLM-split sub-question from inventing a write action.
   - Inside `_personal_tools_single`:
     - **Feature flag check (`lines 1024-1026`)**: If `is_calendar_action and not calendar_sync_enabled()`, returns `CALENDAR_UNAVAILABLE` immediately (`no action_required`).
     - **Guest check (`lines 1028-1037`)**: Returns sign-in prompt if `role == "guest"`.
     - **Role check (`line 1039`)**: Returns untouched `state` if `role != "student"`.
     - **OAuth Connect intercept (`lines 1054-1071`)**: If `is_connect_intent` (`_CALENDAR_CONNECT_RE`), returns a deterministic `connect_required` `action_required` payload **without calling `TimetableAgent` or any MCP tool** (OAuth initiation is a UI/REST redirect flow, not an MCP tool).
     - **First-time Unsync confirmation intercept (`lines 1078-1097`)**: If `is_unsync_intent and not required_calendar_tool`, returns a deterministic confirmation prompt and `action_required: {"type": "confirmation_required", "provider": "google_calendar", "action": "unsync_timetable", ...}` **without calling `TimetableAgent` or `unsync_timetable_from_calendar`**.
     - **Agent dispatch (`lines 1099-1112`)**: Builds `identity_payload = {"erp_id": identity.erp_id, "role": "student", "dept": getattr(identity, "dept", None)}` (note: `current_lab_group` is omitted here) and calls `self.timetable_agent.run(..., tool_scope=SCOPE_PERSONAL_ACTIONS)`.

5. **`TimetableAgent` Tool Selection & Execution (`server/rag/pipeline/timetable/agent.py:530-718`)**:
   - `_tool_schemas("student", SCOPE_PERSONAL_ACTIONS)` (`lines 531-550`) merges the 10 native tools (`timetable_tools_for_role("student")` -> 9 student-allowed native tools) with `calendar_mcp_tools_for_role("student")` (the 4 MCP tools with `erp_id` stripped by `_public_schema()`).
   - **Deterministic MCP Path (`lines 579-586`, `688-718`)**:
     - `_required_calendar_tool(query, history)` checks:
       1. Confirmation (`_CONFIRMATION_RE`) after unsync prompt -> `"unsync_timetable_from_calendar"`
       2. Confirmation (`_CONFIRMATION_RE`) after sync/connect prompt -> `"sync_timetable_to_calendar"`
       3. Status query (`_CALENDAR_STATUS_RE`) -> `"calendar_status"`
       4. Follow-up `"fetch them from my timetable"` after section/elective sync prompt -> `"sync_timetable_to_calendar"`
       5. Timetable edit intent (`_is_timetable_edit_intent`) -> `None` (lets LLM path handle `update_my_timetable`)
       6. First-time unsync (`_CALENDAR_UNSYNC_RE`) -> `None`
       7. Explicit sync (`_CALENDAR_SYNC_RE`) or post-connect/post-sync follow-up (`_CALENDAR_SYNC_FOLLOWUP_RE`) -> `"sync_timetable_to_calendar"`
     - When `required_tool` is non-`None`, `TimetableAgent.run()` checks `remaining_seconds()` (`model_call_budget`) and calls `self._run_calendar_tool(required_tool, identity)` — **never calling the LLM**.
     - `_run_calendar_tool()` looks up the tool in `calendar_mcp_registry()`, calls `tool.handler(identity)`, receives the parsed `dict`, phrases `answer = _phrase_calendar_result(tool_name, result)`, and computes `action_required = _connect_action_required([result]) or _confirmation_action_required([result], [tool_name])`.
   - **LLM Tool-Calling Fallback (`lines 588-686`)**:
     - If `_required_calendar_tool` returns `None` (e.g., `"show me what syncing would change first"` or a timetable edit), `TimetableAgent.run()` calls `self._call_llm(messages, tools=tool_schemas, tool_choice="auto")`.
     - `allowed_names` (`line 601`) removes `{"sync_timetable_to_calendar", "unsync_timetable_from_calendar"}`, leaving only `calendar_status` and `preview_timetable_sync` reachable by the LLM.
     - If the LLM calls `preview_timetable_sync`, `calendar_mcp_client._make_handler()` accepts `**kwargs` and pops `request_context` directly (`calendar_mcp_client.py:134`) without triggering `TimetableAgent`'s `TypeError` fallback, runs `_call_mcp_tool`, and returns the preview `dict`. `_confirmation_action_required()` then attaches `action_required` for the inline Confirm button.

6. **In-Process MCP Execution & Downstream Calendar Stack**:
   - `calendar_mcp_client._make_handler()` injects `erp_id` from `identity` -> `_run()` spawns daemon thread -> `asyncio.run(_call_mcp_tool(...))` -> `await gcal_server.mcp.call_tool(name, {"erp_id": erp_id})` -> `gcal_server` calls `timetable_sync.*` -> `token_vault` (SQLite + Fernet) / `timetable.service` (PostgreSQL) / `client` (OAuth refresh) / `writer` (Google Calendar Batch v3 `/batch/calendar/v3`, `gcal_synced_events`).
   - Result `dict` is serialized by `FastMCP` to `CallToolResult.content[0].text` -> parsed by `_parse_result()` -> returned to `TimetableAgent`.

7. **SSE `calendar-action` Delivery & Client UI Continuation (`chat_routes.py:810-812`, `aura/hooks/use-aura-chat.ts:951-1014`, `Message.tsx:181-201`)**:
   - `AuraChatGraph._personal_tools_single` propagates `action_required` onto `state["result"]`.
   - `chat_routes.py:810-812` emits `data: {"type": "calendar-action", "action": <action_required>}\n\n` over SSE (alongside `text-delta` and `personal-data-flag`).
   - In `use-aura-chat.ts`, line `1007-1014` stores `chunk.action` as `calendarAction` on the assistant `ChatMessage` (while lines `951-957` also inspect streamed `text-delta` via `toCalendarSyncAction(assistantText)`).
   - `Message.tsx` renders:
     - `type === "connect_required"` -> `<ConnectCalendarCard />` (`Message.tsx:410-469`), whose button invokes `useGoogleCalendarSync().connect({ returnTo: "/" })` -> `/api/calendar/connect` -> Google OAuth consent -> callback redirects to `/?calendar=connected` -> `useGoogleCalendarSync` automatically fires `POST /api/calendar/timetable/sync` via `sessionStorage` (`aura.calendar.pendingAutoSync`).
     - `type === "confirmation_required"` -> `<CalendarConfirmationCard />` (`CalendarConfirmationCard.tsx:25-148`), whose **Confirm** button invokes `onCalendarSyncConfirm`, sending `"confirm"` back through `use-aura-chat.ts` into `AuraChatGraph` -> `_required_calendar_tool` -> MCP `sync_timetable_to_calendar` or `unsync_timetable_from_calendar`.

---

## 16. API and External Services

AURA exposes two primary HTTP surfaces:
1. **Next.js BFF (Backend-for-Frontend) API routes** under `aura/app/api/*`, which authenticate browser sessions via NextAuth (`getServerSession(authOptions)`), mint short-lived HS256 internal JWTs (`signInternalJwt` in `aura/lib/auth/internal-jwt.ts`), and proxy requests to FastAPI (`BACKEND_URL`).
2. **FastAPI Backend routes** under `server/api/routes/*`, mounted by both `server/api/api.py` (the production Gunicorn/Uvicorn entrypoint) and `server/api/app.py` (the factory module). In production NGINX (`.github/deploy/nginx/nginx.conf`), FastAPI is also mounted at `/backend/` for non-browser clients and Google OAuth callbacks (`/backend/calendar/callback`), while `/backend/internal` and `/backend/metrics` return `404` at the public edge.

### 16.1 FastAPI Endpoints (`server/api/routes/*`)

#### A. Google Calendar Routes (`server/api/routes/calendar_routes.py`)
`router = APIRouter(prefix="/calendar", tags=["calendar"])`. Routes on `sync_router` inherit `dependencies=[Depends(_require_calendar_sync)]`, which raises `HTTP 503` with `CALENDAR_UNAVAILABLE` if `calendar_sync_enabled()` returns `False`.

| Method | Path | Router | Auth / Dependency | Request Model / Params | Success Response & Status | Error Responses |
|---|---|---|---|---|---|---|
| `GET` | `/calendar/slots/{faculty_erp_id}` | `router` | `require_identity` (`student` checks `ERPConnector.get_shared_courses` + `get_btp_students`) | Path: `faculty_erp_id` (`1..64`); Query: `date` (`YYYY-MM-DD`, len 10) | `200`: `get_available_slots()` dict (`faculty_erp_id`, `date`, `calendar_linked`, `available_slots`, `busy_count`, `note`) | `400` bad date; `401`/`403` if student not enrolled with or BTP-guided by faculty |
| `GET` | `/calendar/meetings` | `router` | `require_identity` (`student` or `faculty`) | Query: `date` (`YYYY-MM-DD`, len 10) | `200`: `get_my_meetings()` dict (`erp_id`, `date`, `calendar_linked`, `meetings`, optional `note`) | `400` bad date; `403` non-student/faculty |
| `GET` | `/calendar/status` | `router` | `require_identity` (`student` or `faculty`) | None | `200`: `{"available": False, "linked": False, "can_sync_timetable": False}` when disabled; else `{"linked": bool, "erp_id": str, "can_sync_timetable"?: bool}` | `403` non-student/faculty |
| `GET` | `/calendar/connect` | `sync_router` | `require_identity` (`student` or `faculty`) + `_require_calendar_sync` | Query: `return_to` (default `"/dashboard"`, validated against `ALLOWED_RETURN_TO_PATHS`) | `200`: `{"url": "https://accounts.google.com/o/oauth2/v2/auth?..."}` | `403` role; `500` missing `GOOGLE_CALENDAR_CLIENT_ID` or `INTERNAL_JWT_SECRET`; `503` sync disabled |
| `GET` | `/calendar/callback` | `sync_router` | Signed `state` JWT (`GCAL_OAUTH_STATE_*`) + `_require_calendar_sync` (no Bearer) | Query: `code` (`1..2048`), `state` (`1..4096`) | `307 RedirectResponse` to `{PROD_FRONTEND_ORIGIN}/api/calendar/callback` | `400` expired/invalid state; `500` missing `INTERNAL_JWT_SECRET`; `503` sync disabled |
| `POST` | `/calendar/link` | `sync_router` | `require_identity` (the account that started the link) + `_require_calendar_sync` | Body: `code`, `state`, `code_verifier` | `200`: `{"return_to": ...}` | `400` other account or browser, used or expired state, token exchange failure, missing `refresh_token`; `500` missing OAuth creds / `GOOGLE_CALENDAR_VAULT_KEY`; `503` sync disabled |
| `DELETE` | `/calendar/disconnect` | `sync_router` | `require_identity` (`student` or `faculty`) + `_require_calendar_sync` | None | `200`: `{"status": "disconnected"}` (students trigger `unsync_all` first, then `revoke_oauth_token`, then `unlink_calendar`) | `403` role; `503` sync disabled |
| `GET` | `/calendar/timetable/sync/status` | `sync_router` | `require_identity` (`student` only) + `_require_calendar_sync` | Query: `job_id: str \| None` | `200`: job dict from `gcal_sync_jobs` or `{"status": "no_sync_found"}` | `403` non-student or `job["erp_id"] != identity.erp_id`; `503` sync disabled |
| `POST` | `/calendar/timetable/sync/preview` | `sync_router` | `require_identity` (`student` only) + `_require_calendar_sync` | Body: `SyncRequest` (`scope`: `full\|today\|this_week\|subject`, `subject_code`) | `200`: `{"status": "confirmation_required", "class_count": int, "scope": str, "preview": [...], "message": str}` | `403` non-student; `409` `calendar_not_connected` or timetable error; `503` sync disabled |
| `POST` | `/calendar/timetable/sync` | `sync_router` | `require_identity` (`student` only) + `_require_calendar_sync` | Body: `SyncRequest` (defaults `scope="full"`) | `202`: `{"status": "queued", "job_id": str, "message": str}` | `403` non-student; `409` not connected / `already_running` / error; `503` sync disabled |
| `DELETE` | `/calendar/timetable/sync` | `sync_router` | `require_identity` (`student` only) + `_require_calendar_sync` | Query: `keep_events: bool = False` | `200`: `{"status": "unsynced", "removed": int, "events_kept": bool}` (or `{"status": "calendar_not_connected"}`) | `403` non-student; `503` sync disabled |
| `GET` | `/calendar/preferences` | `sync_router` | `require_identity` (`student` only) + `_require_calendar_sync` | None | `200`: `{"calendar_id": str, "timezone": str, "sync_policy": str, "reminders": list[int], "exam_calendar_id": str \| None}` | `403` non-student; `409` `CalendarNotLinked`; `503` sync disabled |
| `PATCH` | `/calendar/preferences` | `sync_router` | `require_identity` (`student` only) + `_require_calendar_sync` | Body: `PreferenceUpdate` (`calendar_id`, `timezone`, `sync_policy`, `reminder_minutes`, `exam_calendar_id`) | `200`: `{"status": "updated", "preferences": {...}}` | `403` non-student; `409` not linked; `503` sync disabled |
| `GET` | `/calendar/calendars` | `sync_router` | `require_identity` (`student` only) + `_require_calendar_sync` | None | `200`: `{"calendars": [{"id", "summary", "primary"}]}` | `403` non-student; `409` not connected with write scope; `502` upstream Google API failure; `503` sync disabled |
| `GET` | `/calendar/audit` | `sync_router` | `require_identity` (`student` only) + `_require_calendar_sync` | Query: `limit: int = 50` (`1..200`) | `200`: `{"history": [{"id", "erp_id", "action", "status", "detail", "ts"}]}` | `403` non-student; `503` sync disabled |

#### B. Timetable, Push, and Profile Routes (`server/api/routes/timetable_routes.py`)
Defines three routers: `router` (`/timetable`), `push_router` (`/push`), and `profile_router` (`/profile`).

| Method | Path | Auth / Dependency | Request Model / Params | Success Response & Status | Error Responses |
|---|---|---|---|---|---|
| `GET` | `/timetable/me` | `require_identity` (`student` or `faculty`) | None | `200`: `get_effective_timetable` (student) or `get_faculty_timetable` (faculty) | `403` non-student/faculty; `TimetableError.status_code` (`400`/`404`/`409`) |
| `POST` | `/timetable/me/changes` | `require_identity` (`student`) | Body: `TimetableChangeIn` (`kind`, `day`, `start_time`, `end_time`, `course_code`, `course_name`, `session_type`, `room`, `faculty_name`, `note`) | `200`: override result + `calendar_sync: resync_if_linked(identity)` | `403` non-student; `TimetableError.status_code` |
| `DELETE` | `/timetable/me/changes/{override_id}` | `require_identity` (`student`) | Path: `override_id: str` | `200`: cleared result + `calendar_sync: resync_if_linked(identity)` | `403` non-student; `TimetableError.status_code` |
| `GET` | `/timetable/me/changes` | `require_identity` (`student`) | None | `200`: `{"changes": [...]}` | `403` non-student; `TimetableError.status_code` |
| `GET` | `/timetable/electives` | `require_identity` (`student`) | None | `200`: `{"cohort": {...}, "electives_configured": bool, "electives": [...]}` | `403` non-student; `TimetableError.status_code` |
| `POST` | `/timetable/electives` | `require_identity` (`student`) | Body: `ElectiveSelectionsIn` (`course_codes: list[str]`) | `200`: `save_elective_selections()` result | `403` non-student; `TimetableError.status_code` |
| `GET` | `/push/vapid-public-key` | None (public to authenticated BFF) | None | `200`: `{"publicKey": str}` | `503` when `VAPID_PUBLIC_KEY` unset |
| `POST` | `/push/subscribe` | `require_identity` (`student`) | Body: `PushSubscriptionIn` (`endpoint`, `keys.{p256dh, auth}`, `user_agent`) | `200`: `{"status": "subscribed"}` | `403` non-student |
| `DELETE` | `/push/subscribe` | `require_identity` | Query: `endpoint` (`1..2048`) | `200`: `{"status": "unsubscribed"}` | `401` missing JWT |
| `GET` | `/profile/cohort` | `require_identity` (`student`) | None | `200`: `{"erp_id", "current_year", "current_sem", "current_sec", "current_lab_group", "cohort_key", "is_configured"}` | `403` non-student |
| `POST` | `/profile/cohort` | `require_identity` (`student`) | Body: `SaveCohortIn` (`program`, `year`, `semester`, `section`, `branch`, `lab_group`) | `200`: `update_student_cohort()` result | `403` non-student; `TimetableError.status_code` |
| `GET` | `/profile/cohort-options` | `require_identity` (`student`, `faculty`, `admin`; guests excluded) | None | `200`: `{"options": [{"program", "branches", "years": [{"year", "semesters", "sections"}]}]}` | `403` guests/unauthorized roles |

#### C. Chat Routes (`server/api/routes/chat_routes.py`)
`router = APIRouter(tags=["chat"])`.

| Method | Path | Auth / Dependency | Request Model | Response & Headers | Error Responses |
|---|---|---|---|---|---|
| `POST` | `/chat` | `require_identity` | `ChatRequest` (`question`, `history`, `summary`, `threadId`, `userProfile`, `studentProfile`) | `200` JSON: `answer`, `sources`, `is_personal_data`, `quota_remaining`, `quota_limit`, `memory`, optional `action_required`, `timetable_changed` | `413` `AURA-CTX-001` (`Cache-Control: no-store`); `429` quota (`Retry-After`, `X-Quota-Scope`); `499` `CLIENT_DISCONNECTED`; `503` `KEY_LOAD_FAILED` (`X-Error-Code`) / `RAG_PIPELINE_ERROR` (`Retry-After`, `Cache-Control: no-store`) / queue timeout; `504` deadline |
| `POST` | `/chat/stream` | `require_identity` | `ChatRequest` | `200` `text/event-stream` (`_ChatStream`). Headers: `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`, `X-Quota-Remaining`, `X-Quota-Limit` | Same HTTP pre-stream errors (`429`, `503`, `504`); mid-stream errors emit SSE `error` event + `text-delta` + `[DONE]` |

**SSE Event Formats Emitted by `POST /chat/stream`** (`_sse(payload)` formats `data: <json>\n\n`):
- `{"type": "text-delta", "delta": "<string>"}` — streamed answer tokens or full canned/tool reply.
- `{"type": "summary-update", "summary": "<string>", "foldedTurns": <int>}` — emitted when `ConversationMemory.prepare()` compacts older turns.
- `{"type": "profile-update", "profile": {"name": "<string>"}}` — emitted on name extraction.
- `{"type": "citations", "citations": [{"file", "title"?, "path"?, "startLine"?, "endLine"?, "start_line"?, "end_line"?, "visibility"?, "authorization"?}]}` — emitted on completion when sources exist.
- `{"type": "personal-data-flag"}` — emitted when `result.get("is_personal_data")` is truthy.
- `{"type": "timetable-changed"}` — emitted when `result.get("timetable_changed")` is truthy (triggers dashboard refetch).
- `{"type": "calendar-action", "action": { ... }}` — emitted when `result.get("action_required")` is a `dict` (e.g., `connect_required` or `confirmation_required`).
- `{"type": "thread-continuation", "summary": "<string>"}` — emitted on hard memory overflow (`mem_result.should_fork`).
- `{"type": "quota", "remaining": <int|null>, "limit": <int|null>, "ownKey": <bool>}` — emitted on cached hit, completion, or stream error.
- `{"type": "error", "code": "<AURA-CTX-001|REQUEST_DEADLINE|VLLM_TIMEOUT|RETRIEVAL_EMPTY|GUARDRAIL_BLOCKED|ACCESS_DENIED|SIGN_IN_REQUIRED|WELLNESS_RESPONSE|ACADEMIC_SCOPE_UNAVAILABLE|MODEL_BUDGET_EXCEEDED|RAG_PIPELINE_ERROR>"}` — emitted on worker exception or `result["status"] == "failed"`.
- `data: [DONE]\n\n` — stream terminator.

#### D. Internal Identity Route (`server/api/routes/identity_routes.py`)
`router = APIRouter(prefix="/internal", tags=["internal"])`.

| Method | Path | Auth / Dependency | Query / Headers | Success Response | Error Responses |
|---|---|---|---|---|---|
| `GET` | `/internal/resolve-identity` | `_validate_secret`: Header `X-Internal-Secret` compared with `INTERNAL_RESOLVE_SECRET` via `secrets.compare_digest` + optional `INTERNAL_RESOLVE_ALLOWLIST` IP/CIDR check on TCP peer (`request.client.host`) | Query: `email` (`3..320`), `refresh: bool = False` | `200`: `{"erp_id", "role", "department", "full_name", "current_year", "current_sem", "current_sec", "current_lab_group", "faculty_initials", "programme_unmapped"?}` | `400` non-`@dau.ac.in` domain; `403` bad secret/IP or disabled account (`refresh=False`); `404` disabled or absent account (`refresh=True`); `500` missing secret; `503` DB provisioning failure |

---

### 16.2 Next.js BFF API Routes (`aura/app/api/*`)

All Next.js BFF routes verify the browser session via `getServerSession(authOptions)` (except `/api/chat`, which falls back to HMAC-signed guest cookies), mint a 15-minute HS256 JWT with `signInternalJwt(...)`, and forward `Authorization: Bearer <token>` to `backendUrl(...)`.

| Next.js Route File | HTTP Methods | Backend Target | Key Request/Response & Error Translation |
|---|---|---|---|
| `aura/app/api/calendar/connect/route.ts` | `GET` | `GET /calendar/connect?return_to=...` | Allowlists `return_to` (`"/"`, `"/dashboard"`, `"/settings/calendar"`). Returns `200 {"url": ...}` or `401`/`502`. |
| `aura/app/api/calendar/disconnect/route.ts` | `DELETE` | `DELETE /calendar/disconnect` | Returns `200 {"status": "disconnected"}` or `401`/`502`. |
| `aura/app/api/calendar/meetings/route.ts` | `GET` | `GET /calendar/meetings?date=...` | Requires `date` query param (`400` if absent). `cache: "no-store"`. |
| `aura/app/api/calendar/status/route.ts` | `GET` | `GET /calendar/status` | Relays backend `linked`, `available`, and `can_sync_timetable` verbatim. `cache: "no-store"`. |
| `aura/app/api/calendar/timetable/sync/route.ts` | `GET`, `POST`, `DELETE` | `GET /calendar/timetable/sync/status`, `POST /calendar/timetable/sync`, `DELETE /calendar/timetable/sync` | `GET` translates backend `PENDING\|RUNNING` -> `"syncing"`, `COMPLETED` -> `"completed"`, `FAILED\|CANCELLED` -> `"failed"`, else `"idle"`, plus `{created, updated, removed, hasWarnings}`. `POST` relays `202` payload or `detail`. `DELETE` relays unsync result. |
| `aura/app/api/timetable/me/route.ts` | `GET` | `GET /timetable/me` | Includes `email` and `facultyInitials` in internal JWT. Suppresses raw 5xx bodies. `cache: "no-store"`. |
| `aura/app/api/timetable/changes/route.ts` | `GET`, `POST` | `GET /timetable/me/changes`, `POST /timetable/me/changes` | Relays JSON body on `POST`; suppresses raw 5xx bodies on `GET`. |
| `aura/app/api/timetable/changes/[id]/route.ts` | `DELETE` | `DELETE /timetable/me/changes/{id}` | Awaits Next 16 dynamic `params` and URL-encodes `id`. |
| `aura/app/api/timetable/electives/route.ts` | `GET`, `POST` | `GET /timetable/electives`, `POST /timetable/electives` | `GET` (`cache: "no-store"`) and `POST` (`{course_codes}`). |
| `aura/app/api/push/subscribe/route.ts` | `POST`, `DELETE` | `POST /push/subscribe`, `DELETE /push/subscribe?endpoint=...` | Validates `POST` body via Zod `subscribeSchema` (`endpoint` URL <=2048, `keys.p256dh` <=256, `keys.auth` <=256, `user_agent` <=1024). Validates `DELETE` `endpoint` <=2048. |
| `aura/app/api/push/vapid-public-key/route.ts` | `GET` | `GET /push/vapid-public-key` | Checks session (`401` if unauthenticated), calls backend without Bearer header. |
| `aura/app/api/profile/cohort/route.ts` | `GET`, `POST` | `GET /profile/cohort`, `POST /profile/cohort` | Fetches/saves student cohort (`program`, `year`, `semester`, `section`, `branch`, `lab_group`). |
| `aura/app/api/profile/cohort-options/route.ts` | `GET` | `GET /profile/cohort-options` | Fetches available programme/year/semester/section options. |
| `aura/app/api/chat/route.ts` | `POST` | `POST /chat/stream` | Validates body with Zod `requestSchema`; mints session JWT or HMAC guest cookies; forwards `studentProfile` as `userProfile`; relays SSE stream line-by-line while normalizing `citations` to camelCase (`startLine`/`endLine`) and passing `calendar-action`, `timetable-changed`, `personal-data-flag`, `summary-update`, `thread-continuation`, `quota`, `error`, `[DONE]` unchanged. Propagates `X-Quota-Remaining` and `X-Quota-Limit` on 200 SSE responses, plus `X-Aura-Shed-By`, `X-Quota-Scope`, and `Retry-After` on 429 responses; intercepts backend `X-Error-Code: KEY_LOAD_FAILED` and returns HTTP 503 JSON `{"error": ...}`. |

---

### 16.3 External Services & Integrations

1. **Google OAuth2 (`accounts.google.com` & `oauth2.googleapis.com`)**:
   - **NextAuth SSO**: `GoogleProvider` in `aura/lib/auth/options.ts` (`prompt: "select_account"`).
   - **Calendar Consent**: `GET https://accounts.google.com/o/oauth2/v2/auth` with `access_type=offline`, `prompt=consent`, `response_type=code`, `scope` (`calendar.events` for students, `calendar.readonly` for faculty), and signed JWT `state`.
   - **Token Exchange & Refresh**: `POST https://oauth2.googleapis.com/token` (`grant_type=authorization_code` in `calendar_routes.py`; `grant_type=refresh_token` in `client.py`).
   - **Token Revocation**: `POST https://oauth2.googleapis.com/revoke?token=<refresh_token>` (`Content-Type: application/x-www-form-urlencoded`) in `revoke.py`.
2. **Google Calendar v3 REST API (`www.googleapis.com`)**:
   - **Primary Calendar Timezone Lookup**: `GET /calendar/v3/calendars/primary` (`calendar_routes.py:315`).
   - **Calendar List**: `GET /calendar/v3/users/me/calendarList` (`calendar_routes.py:493`).
   - **Read Events**: `GET /calendar/v3/calendars/primary/events?timeMin=...&timeMax=...&singleEvents=True&orderBy=startTime` (`client.py:92-102`).
   - **Batch Upsert**: `POST https://www.googleapis.com/batch/calendar/v3` with `Content-Type: multipart/mixed; boundary=batch_aura_<12hex>` containing up to 50 inner HTTP/1.1 `POST /calendar/v3/calendars/{target_cal}/events` or `PATCH /calendar/v3/calendars/{target_cal}/events/{event_id}` sub-requests (`writer.py:180-276`).
   - **Single Event Create / Delete**: `POST /calendar/v3/calendars/{cal_id}/events` (`writer.py:508`, `retry_queue.py:149`) and `DELETE /calendar/v3/calendars/{cal_id}/events/{event_id}` (`writer.py:543, 599`).
3. **Web Push (VAPID via `pywebpush`)**:
   - `server/rag/pipeline/timetable/notifier.py` signs push payloads (`{"title", "body", "url"}`) using `VAPID_PRIVATE_KEY` and `vapid_claims={"sub": VAPID_CONTACT_EMAIL}` and delivers them to browser push endpoints stored in `push_subscriptions`. Browser-side handled in `aura/app/sw.ts` (`push` and `notificationclick`).
4. **LLM Providers (`server/rag/pipeline/inference_router.py` & `speech.py`)**:
   - **Google Gemini**: OpenAI-compatible endpoint `https://generativelanguage.googleapis.com/v1beta/openai` (`GEMINI_API_KEY`, default `GEMINI_MODEL=gemini-3.6-flash`; `GEMINI_UTILITY_MODEL` defaults to `GEMINI_MODEL` in `inference_router.py:241-242` when unset, and is explicitly set to `gemini-3.1-flash-lite` in `server/rag/.env.example` and `render.yaml`), accessed via the official `openai` Python SDK (`OpenAI(...)`).
   - **Groq**: OpenAI-compatible endpoint `https://api.groq.com/openai/v1` (`GROQ_API_KEY`, default `GROQ_MODEL=openai/gpt-oss-120b`, utility `GROQ_UTILITY_MODEL=openai/gpt-oss-20b`), also used by `speech.py` when `SPEECH_PROVIDER=groq`.
   - *Note*: Neither OpenRouter nor direct `api.openai.com` endpoints are configured or called in `InferenceRouter`; the `openai` package is used strictly as the OpenAI-compatible HTTP client SDK for Gemini and Groq.
5. **Pinecone (`server/rag/pipeline/retrieval/pinecone_client.py`)**:
   - Vector search (`pinecone>=10,<11`) with metadata filtering (`normalize_filter`, `sanitize_metadata`, `restore_metadata`), plus optional Pinecone Inference embeddings (`EMBEDDING_PROVIDER=pinecone`) and hosted reranking (`bge-reranker-v2-m3`) when configured.
6. **Redis (`server/rag/pipeline/redis_client.py` & `rate_limiter.py`)**:
   - `redis>=5.0.0` (`REDIS_URL`) used for distributed notification deduplication (`SET key "1" NX EX <ttl>`), daily question quota enforcement, and optional user memory/cache storage, with automatic cooldown-based reconnection (`REDIS_RETRY_INTERVAL_S=15`) and bounded in-memory fallback.
7. **Embedding & Reranker Microservice (`services/embedding-reranker/app/main.py`)**:
   - Standalone FastAPI microservice on port `8001` hosting `SentenceTransformer` (`EMBEDDING_MODEL_NAME`, default `BAAI/bge-base-en-v1.5`) and `AutoModelForSequenceClassification` (`RERANKER_MODEL_NAME`, default `BAAI/bge-reranker-v2-m3`).
   - Endpoints: `GET /health`, `GET /metrics` (Prometheus), `POST /embed` (`EmbedRequest` -> `EmbedResponse`), `POST /rerank` (`RerankPairRequest` -> `RerankResponse`), guarded by `MAX_CONCURRENT_INFERENCE=4` semaphore, `INFERENCE_MAX_QUEUE=16`, `INFERENCE_QUEUE_TIMEOUT=5`, and `MAX_REQUEST_BYTES=1 MiB`.

---

## 17. Database and Data Models

### 17.1 PostgreSQL Schema & Migrations

#### 17.1.1 Connection Management (`server/db/connection.py`)
- **Pool**: Lazily initializes a thread-safe `psycopg2.pool.ThreadedConnectionPool` (double-checked locking via `_pool_lock`) configured by `AUTH_DB_URL`, `AUTH_DB_POOL_MIN` (default `1`), and `AUTH_DB_POOL_MAX` (default `3`), using `psycopg2.extras.RealDictCursor`.
- **Bounded Checkout**: `get_conn()` acquires a `threading.BoundedSemaphore(AUTH_DB_POOL_MAX)` (`_checkout_slots`) with `_POOL_WAIT_SECONDS = 10` before calling `p.getconn()`, preventing immediate `PoolError` spikes under concurrent load. Commits on clean exit, rolls back on application exceptions, and closes/discards broken connections on `OperationalError` / `InterfaceError`.
- **Retries & Read Safety**: `_with_retries()` retries `OperationalError`, `PoolError`, and `InterfaceError` up to `_MAX_RETRIES = 2` times (`0.2s * (attempt + 1)` backoff). `query()` strictly enforces `sql.strip().upper().startswith("SELECT")`; `execute()` handles writes.

#### 17.1.2 Migration Runner (`server/db/migrate.py`)
- Executes `sorted(MIGRATIONS_DIR.glob("*.sql"))` sequentially against `AUTH_DB_URL` (`--db-url`), tracking applied filenames in `_migrations(filename TEXT PRIMARY KEY, applied_at TIMESTAMPTZ DEFAULT now())`. Supports `--dry-run` and `--status`. Any SQL failure rolls back and calls `sys.exit(1)` to abort server startup (`server/Dockerfile.render`).
- **Numbering Anomalies in `server/db/migrations/`**:
  - Prefix `008_*` is **missing/skipped**.
  - Prefix `004_*` is **duplicated**: `004_latency_logs_index.sql` and `004_student_profile_and_timetable.sql`.
  - Prefix `009_*` is **duplicated**: `009_bug_reports.sql` and `009_timetable_master_lab_group.sql`.
  - Because `migrate.py` orders lexicographically, all 20 files execute deterministically (`004_latency_logs_index.sql` before `004_student_profile_and_timetable.sql`; `009_bug_reports.sql` before `009_timetable_master_lab_group.sql`).

#### 17.1.3 Complete Migration Inventory (23 SQL Files, Including Phase 1)

| # | Migration File | Primary Purpose & Schema Changes | Role Grants / Revocations |
|---|---|---|---|
| 1 | `000_create_aura_app.sql` | Creates `NOLOGIN` role `aura_app` if missing. | Defines `aura_app` |
| 2 | `001_auth_schema.sql` | Creates `user_identity_map`, `role_bindings`, `audit_log` + indexes. | `aura_app`: `SELECT, INSERT, UPDATE` on `user_identity_map`, `role_bindings`; `SELECT, INSERT` on `audit_log` (append-only, `REVOKE UPDATE, DELETE`) + sequence `USAGE, SELECT` |
| 3 | `002_extend_roles.sql` | Adds `scope_context TEXT` to `audit_log`. | Inherits `001` grants |
| 4 | `003_latency_logs.sql` | Creates `latency_logs` (`guardrail_time`, `retrieval_time`, `generation_time`, `total_time`, `created_at`). | *(None explicit in file)* |
| 5 | `004_latency_logs_index.sql` | Creates `idx_latency_logs_created_at` on `latency_logs(created_at)`. | — |
| 6 | `004_student_profile_and_timetable.sql` | Adds `full_name`, `current_year`, `current_sem`, `current_sec` + `idx_identity_cohort` to `user_identity_map`; creates `timetable_master`, `timetable_overrides`, `push_subscriptions`, `notification_log`. | `aura_app`: `SELECT, INSERT, UPDATE` on `timetable_master`, `timetable_overrides`, `push_subscriptions`; `SELECT, INSERT` on `notification_log` |
| 7 | `005_student_elective_selections.sql` | Creates `student_elective_selections` + `idx_elective_sel_unique`, `idx_elective_sel_erp`. | `aura_app`: `SELECT, INSERT, DELETE` |
| 8 | `006_academic_scope.sql` | Creates `student_identity`, `student_academic_profile`, `student_academic_profile_history`, `student_enrollment_snapshot`, `student_course_enrollment`. | `aura_app`: `SELECT, INSERT, UPDATE` (except `SELECT, INSERT` on `student_academic_profile_history`) |
| 9 | `007_timetable_master_course_columns.sql` | Adds `course_type`, `program`, `batch_raw`, `branch`, `credits` (`TEXT`) to `timetable_master`. | Covered by `004` table grants |
| 10 | `009_bug_reports.sql` | Creates `bug_reports` (`erp_id` FK -> `user_identity_map`, `query_text` 1–5000 chars, `image_path`, `created_at`). | `aura_app`: `SELECT, INSERT` (`REVOKE UPDATE, DELETE`) + sequence `USAGE, SELECT` |
| 11 | `009_timetable_master_lab_group.sql` | Adds `timetable_master.lab_group VARCHAR(10)` and `user_identity_map.current_lab_group VARCHAR(10)`. | Covered by `001`/`004` grants |
| 12 | `010_faculty_initials.sql` | Adds `user_identity_map.faculty_initials TEXT`. | Covered by `001` grants |
| 13 | `011_timetable_semester_label.sql` | Adds `timetable_master.semester_label TEXT` + `idx_timetable_master_semester`. | Covered by `004` grants |
| 14 | `012_bug_reports_admin.sql` | Adds `category`, `status`, `updated_at`, `resolved_at`, `resolved_by` + status/category indexes to `bug_reports`. | `aura_app`: column-level `GRANT UPDATE (status, updated_at, resolved_at, resolved_by)` only |
| 15 | `013_query_trace_logs.sql` | Creates `query_trace_logs` + 6 indexes (`created_at`, `status`, `failure_stage`, `erp_id`, `user_role`, `(status, created_at)`). | `aura_app`: `SELECT, INSERT` |
| 16 | `014_user_llm_keys.sql` | Creates `user_llm_keys` (`(erp_id, provider)` PK, `key_cipher`, `key_hint`, `updated_at`). | `aura_app`: `SELECT, INSERT, UPDATE, DELETE` |
| 17 | `015_revoke_data_api_access.sql` | Revokes all table privileges in schema `public` from Supabase Data API roles `anon` and `authenticated` (if present). | `REVOKE ALL` from `anon`, `authenticated` |
| 18 | `016_chat_memory.sql` | Creates `chat_history` and `user_memories`. | `aura_app`: `SELECT, INSERT, UPDATE, DELETE`; revokes `PUBLIC`, `anon`, `authenticated` |
| 19 | `017_query_trace_diagnostics.sql` | Adds `diagnostics JSONB NOT NULL DEFAULT '{"attempts": [], "degraded": []}'::jsonb` to `query_trace_logs`. | Covered by `013` grants |
| 20 | `018_campus_pulse.sql` | Creates `campus_entities`, `campus_reviews`, `campus_hostel_issues`, `campus_issue_votes`, `campus_pulse_receipts`, `campus_pulse_versions` + GIN/FTS/unique indexes + seeds 4 category rows. | `aura_app`: `SELECT, INSERT, UPDATE` + sequence `USAGE`; revokes `PUBLIC`, `anon`, `authenticated` |
| 21 | `019_grants_and_bug_reports_fk.sql` / `019_tracking_flags.sql` | Adds RBAC grants / bug report FK constraints and tracking flag schema support. | `aura_app` grants updated |
| 22 | `020_google_calendar_tables.sql` | Creates PostgreSQL `gcal_tokens`, `gcal_synced_events`, `gcal_sync_jobs` (`idx_gcal_sync_jobs_active`), `gcal_retry_queue` (`UNIQUE (erp_id, slot_key)`), `gcal_dlq`, `gcal_audit_log`. | `aura_app` read/write |
| 23 | `021_gcal_synced_events_etag.sql` | *(Phase 1)* Adds `etag TEXT` column to `gcal_synced_events` for `sync_policy="merge"`. | Inherits `020` grants |
| 24 | `022_gcal_sync_jobs_heartbeat.sql` | *(Phase 1)* Adds `heartbeat_at TIMESTAMPTZ` column to `gcal_sync_jobs` (matching `triggered_at`/`completed_at` types on PostgreSQL; SQLite fallback uses `TEXT`) for active-job progress tracking and stale recovery. | Inherits `020` grants |

#### 17.1.4 PostgreSQL Table Schemas

##### Identity, RBAC & Audit Tables
- **`user_identity_map`** (`001`, `004_student_profile_and_timetable`, `009_timetable_master_lab_group`, `010`):
  - `id UUID PK DEFAULT gen_random_uuid()`, `email TEXT UNIQUE NOT NULL`, `erp_id TEXT UNIQUE NOT NULL`, `role TEXT NOT NULL CHECK (role IN ('student', 'faculty', 'admin'))`, `dept TEXT`, `is_active BOOLEAN NOT NULL DEFAULT TRUE`, `created_at TIMESTAMPTZ DEFAULT now()`.
  - Added columns: `full_name TEXT`, `current_year SMALLINT`, `current_sem SMALLINT`, `current_sec TEXT`, `current_lab_group VARCHAR(10)`, `faculty_initials TEXT`.
  - Indexes: `idx_identity_email(email)`, `idx_identity_erp_id(erp_id)`, `idx_identity_cohort(current_year, current_sem, current_sec)`.
- **`role_bindings`** (`001`):
  - `id UUID PK DEFAULT gen_random_uuid()`, `erp_id TEXT NOT NULL` (logical FK to `user_identity_map.erp_id`), `binding TEXT NOT NULL`, `granted_by TEXT`, `granted_at TIMESTAMPTZ DEFAULT now()`, `expires_at TIMESTAMPTZ`, `revoked BOOLEAN NOT NULL DEFAULT FALSE`.
  - Index: `idx_role_bindings_erp(erp_id)`.
- **`audit_log`** (`001`, `002`):
  - `id BIGSERIAL PK`, `ts TIMESTAMPTZ DEFAULT now() NOT NULL`, `erp_id TEXT NOT NULL`, `role TEXT NOT NULL`, `query_text TEXT NOT NULL`, `query_type TEXT NOT NULL`, `target_erp_id TEXT`, `access_granted BOOLEAN NOT NULL`, `denial_reason TEXT`, `erp_tables TEXT[]`, `scope_context TEXT`.
  - Append-only enforced via `REVOKE UPDATE, DELETE ON audit_log FROM aura_app`.

##### Academic Scope Tables (`006_academic_scope.sql`)
- **`student_identity`**: `erp_id TEXT PK REFERENCES user_identity_map(erp_id)`, `admission_year SMALLINT NOT NULL CHECK (2000..2100)`, `programme_id TEXT NOT NULL`, `branch_id TEXT`, `department_id TEXT`, `degree_level TEXT NOT NULL CHECK ('undergraduate'|'postgraduate'|'doctoral')`, `derivation_rule_version TEXT NOT NULL`, `identity_version INTEGER NOT NULL DEFAULT 1 CHECK (> 0)`, `resolved_at TIMESTAMPTZ NOT NULL DEFAULT now()`. Index: `idx_student_identity_programme_batch(programme_id, admission_year)`.
- **`student_academic_profile`**: `erp_id TEXT PK REFERENCES student_identity(erp_id)`, `academic_status TEXT NOT NULL CHECK ('active'|'leave'|'graduated'|'suspended'|'unknown')`, `expected_graduation_year SMALLINT CHECK (2000..2100)`, `curriculum_version TEXT`, `regulation_version TEXT`, `source_system TEXT NOT NULL`, `source_record_version TEXT`, `profile_version INTEGER NOT NULL DEFAULT 1 CHECK (> 0)`, `synced_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`. Partial index: `idx_academic_profile_active` (`WHERE academic_status = 'active'`).
- **`student_academic_profile_history`**: `erp_id TEXT NOT NULL REFERENCES student_identity(erp_id)`, `profile_version INTEGER NOT NULL CHECK (> 0)`, `academic_status TEXT NOT NULL`, `expected_graduation_year SMALLINT`, `curriculum_version TEXT`, `regulation_version TEXT`, `source_system TEXT NOT NULL`, `source_record_version TEXT`, `changed_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `change_reason TEXT NOT NULL`. `PRIMARY KEY (erp_id, profile_version)`.
- **`student_enrollment_snapshot`**: `id UUID PK`, `erp_id TEXT NOT NULL REFERENCES student_identity(erp_id)`, `academic_term TEXT NOT NULL`, `current_semester SMALLINT CHECK (1..20)`, `minor_id TEXT`, `honours_status TEXT`, `source_system TEXT NOT NULL`, `source_record_version TEXT`, `captured_at TIMESTAMPTZ`, `is_current BOOLEAN NOT NULL DEFAULT TRUE`. Unique partial index: `idx_enrollment_snapshot_current(erp_id) WHERE is_current`.
- **`student_course_enrollment`**: `snapshot_id UUID NOT NULL REFERENCES student_enrollment_snapshot(id) ON DELETE CASCADE`, `course_code TEXT NOT NULL`, `enrollment_type TEXT NOT NULL CHECK ('core'|'elective'|'minor'|'honours'|'other')`. `PRIMARY KEY (snapshot_id, course_code)`.

##### Timetable, Electives & Web Push Tables (`004`, `005`, `007`, `009`, `011`)
- **`timetable_master`**:
  - `id UUID PK DEFAULT gen_random_uuid()`, `year SMALLINT NOT NULL`, `sem SMALLINT NOT NULL`, `sec TEXT NOT NULL`, `day_of_week SMALLINT NOT NULL CHECK (0..6)`, `start_time TIME NOT NULL`, `end_time TIME NOT NULL`, `course_code TEXT NOT NULL`, `course_name TEXT NOT NULL`, `session_type TEXT NOT NULL DEFAULT 'lecture' CHECK ('lecture'|'lab'|'tutorial')`, `room TEXT`, `faculty_name TEXT`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`.
  - Extended columns: `course_type TEXT`, `program TEXT`, `batch_raw TEXT`, `branch TEXT`, `credits TEXT` (`007`), `lab_group VARCHAR(10)` (`009`), `semester_label TEXT` (`011`).
  - Indexes: `idx_timetable_master_cohort(year, sem, sec, day_of_week)`, `idx_timetable_master_semester(semester_label, year, sem, sec)`.
- **`timetable_overrides`**:
  - `id UUID PK DEFAULT gen_random_uuid()`, `erp_id TEXT NOT NULL`, `kind TEXT NOT NULL CHECK ('replace'|'add'|'remove')`, `master_id UUID REFERENCES timetable_master(id) ON DELETE CASCADE`, `day_of_week SMALLINT CHECK (0..6)`, `start_time TIME`, `end_time TIME`, `course_code TEXT`, `course_name TEXT`, `session_type TEXT CHECK ('lecture'|'lab'|'tutorial')`, `room TEXT`, `faculty_name TEXT`, `note TEXT`, `is_active BOOLEAN NOT NULL DEFAULT TRUE`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`.
  - Partial index: `idx_timetable_overrides_erp(erp_id) WHERE is_active`.
- **`student_elective_selections`** (`005`):
  - `id UUID PK DEFAULT gen_random_uuid()`, `erp_id TEXT NOT NULL`, `master_id UUID NOT NULL REFERENCES timetable_master(id) ON DELETE CASCADE`, `created_at TIMESTAMPTZ DEFAULT now()`.
  - Indexes: `UNIQUE idx_elective_sel_unique(erp_id, master_id)`, `idx_elective_sel_erp(erp_id)`.
- **`push_subscriptions`** (`004`):
  - `id UUID PK DEFAULT gen_random_uuid()`, `erp_id TEXT NOT NULL`, `endpoint TEXT UNIQUE NOT NULL`, `p256dh TEXT NOT NULL`, `auth_key TEXT NOT NULL`, `user_agent TEXT`, `is_active BOOLEAN NOT NULL DEFAULT TRUE`, `created_at TIMESTAMPTZ`, `last_seen_at TIMESTAMPTZ`.
  - Partial index: `idx_push_subscriptions_erp(erp_id) WHERE is_active`.
- **`notification_log`** (`004`):
  - `id BIGSERIAL PK`, `erp_id TEXT NOT NULL`, `class_date DATE NOT NULL`, `start_time TIME NOT NULL`, `course_code TEXT NOT NULL`, `sent_at TIMESTAMPTZ DEFAULT now()`.
  - Constraint: `UNIQUE (erp_id, class_date, start_time, course_code)`.

##### Credentials, Chat Memory, Observability & Bug Reports
- **`user_llm_keys`** (`014`): `erp_id TEXT NOT NULL`, `provider TEXT NOT NULL CHECK (provider IN ('gemini', 'groq'))`, `key_cipher TEXT NOT NULL` (Fernet ciphertext), `key_hint TEXT NOT NULL CHECK (char_length(key_hint) <= 8)`, `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`. `PRIMARY KEY (erp_id, provider)`.
- **`chat_history`** (`016`): `subject TEXT PK`, `threads JSONB NOT NULL CHECK (jsonb_typeof(threads) = 'array')`, `sync_at DOUBLE PRECISION NOT NULL` (atomic stale-write watermark in `server/db/chat_history.py`, storing up to 10 threads with `is_personal_data` messages redacted).
- **`user_memories`** (`016`): `account TEXT PK`, `content TEXT NOT NULL`, `expires_at TIMESTAMPTZ NOT NULL` (managed by `PostgresUserMemoryStore` with `pg_advisory_xact_lock`).
- **`latency_logs`** (`003`, `004_latency_logs_index`): `id SERIAL PK`, `guardrail_time`, `retrieval_time`, `generation_time`, `total_time` (`DOUBLE PRECISION NOT NULL`), `created_at TIMESTAMPTZ`. Index: `idx_latency_logs_created_at(created_at)`.
- **`query_trace_logs`** (`013`, `017`): `id UUID PK`, `created_at TIMESTAMPTZ NOT NULL`, `erp_id TEXT`, `user_role TEXT NOT NULL`, `user_dept TEXT`, `query_text TEXT NOT NULL`, `query_type TEXT`, `status TEXT NOT NULL`, `failure_stage TEXT`, `failure_reason TEXT`, `sources_fetched JSONB DEFAULT '[]'::jsonb`, `sources_count INT DEFAULT 0`, `answer_preview TEXT`, `latency_total_ms INT`, `latency_guardrail_ms INT`, `latency_retrieval_ms INT`, `latency_generation_ms INT`, `is_personal_data BOOLEAN DEFAULT FALSE`, `diagnostics JSONB NOT NULL DEFAULT '{"attempts": [], "degraded": []}'::jsonb`.
- **`bug_reports`** (`009_bug_reports`, `012`): `id SERIAL PK`, `erp_id TEXT NOT NULL REFERENCES user_identity_map(erp_id)`, `role TEXT NOT NULL`, `query_text TEXT NOT NULL CHECK (char_length(query_text) BETWEEN 1 AND 5000)`, `image_path TEXT`, `created_at TIMESTAMPTZ NOT NULL`, `category TEXT NOT NULL DEFAULT 'other' CHECK ('chat_ai'|'timetable'|'calendar'|'login_auth'|'performance'|'ui_ux'|'other')`, `status TEXT NOT NULL DEFAULT 'open' CHECK ('open'|'in_progress'|'resolved')`, `updated_at TIMESTAMPTZ NOT NULL`, `resolved_at TIMESTAMPTZ`, `resolved_by TEXT`. Indexes: `erp_id`, `created_at`, `status`, `category`. Column-level `UPDATE` grant prevents mutation of submission fields.

##### Campus Pulse Tables (`018_campus_pulse.sql`)
- **`campus_entities`**: `entity_id varchar(64) PK`, `category text NOT NULL CHECK ('course'|'food'|'hostel'|'tip')`, `code varchar(32)`, `title text NOT NULL`, `aliases text[] NOT NULL DEFAULT '{}'`, `metadata jsonb NOT NULL DEFAULT '{}'`, `created_at timestamptz`. GIN index on `aliases`, B-tree on `category`.
- **`campus_reviews`**: `review_id bigserial PK`, `entity_id varchar(64) NOT NULL REFERENCES campus_entities`, `semester_tag varchar(16) NOT NULL`, `author_hash char(64) NOT NULL`, `author_programme varchar(32)`, `author_entry_year smallint`, `overall_rating smallint NOT NULL CHECK (1..5)`, `metrics jsonb NOT NULL DEFAULT '{}'`, `body text NOT NULL CHECK (length(body) BETWEEN 10 AND 1200)`, `search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english',body)) STORED`, `upvotes integer NOT NULL DEFAULT 1`, `status text NOT NULL DEFAULT 'published'`, `created_at timestamptz`. `UNIQUE (entity_id, semester_tag, author_hash)`. Indexes: `(entity_id, status, created_at DESC)`, GIN on `search_tsv`.
- **`campus_hostel_issues`**: `issue_id bigserial PK`, `entity_id varchar(64) NOT NULL REFERENCES campus_entities`, `issue_type text NOT NULL CHECK ('wifi'|'water'|'electricity'|'hygiene'|'washing_machine'|'other')`, `location_detail varchar(128) NOT NULL`, `summary text NOT NULL CHECK (length(summary) BETWEEN 10 AND 500)`, `author_hash char(64) NOT NULL`, `confirmations integer NOT NULL DEFAULT 0`, `resolved_votes integer NOT NULL DEFAULT 0`, `status text NOT NULL DEFAULT 'open' CHECK ('open'|'resolved'|'expired')`, `created_at timestamptz`, `expires_at timestamptz NOT NULL DEFAULT now() + interval '14 days'`. Unique partial index `campus_issue_open(entity_id, issue_type) WHERE status='open'`.
- **`campus_issue_votes`**: `issue_id bigint NOT NULL REFERENCES campus_hostel_issues`, `author_hash char(64) NOT NULL`, `vote text NOT NULL CHECK ('confirm'|'resolve')`. `PRIMARY KEY (issue_id, author_hash, vote)`.
- **`campus_pulse_receipts`**: `draft_id uuid PK`, `outcome text NOT NULL`.
- **`campus_pulse_versions`**: `category text PK`, `version bigint NOT NULL DEFAULT 0` (seeded with `'course'`, `'food'`, `'hostel'`, `'tip'`).

### 17.2 SQLite Token Vault Schema (`GOOGLE_CALENDAR_VAULT_DB`)

All seven SQLite tables live in the single SQLite file configured by `GOOGLE_CALENDAR_VAULT_DB` (WAL journal mode enabled via `PRAGMA journal_mode=WAL`, parent directory created with `0o700`, DB file `chmod`ed to `0o600` in `token_vault._connect()`).

1. **`gcal_tokens`** (created/migrated in `server/rag/pipeline/google_calendar/token_vault.py:79-100`)
   - `erp_id TEXT PRIMARY KEY`
   - `encrypted_blob BLOB NOT NULL` — Fernet-encrypted JSON `{access_token, refresh_token, token_expiry}`
   - `scope TEXT NOT NULL DEFAULT 'https://www.googleapis.com/auth/calendar.readonly'`
   - `linked_at TEXT NOT NULL` — UTC SQLite `datetime('now')`
   - `preferred_calendar_id TEXT DEFAULT 'primary'`
   - `preferred_timezone TEXT DEFAULT 'Asia/Kolkata'`
   - `sync_policy TEXT DEFAULT 'overwrite'`
   - `reminder_minutes TEXT DEFAULT '30,10'`
   - `exam_calendar_id TEXT` (nullable)

2. **`gcal_synced_events`** (`token_vault.py:107-116`)
   - `erp_id TEXT NOT NULL`
   - `slot_key TEXT NOT NULL` — stringified `timetable_master.id` or `timetable_overrides.id`
   - `google_event_id TEXT NOT NULL`
   - `slot_hash TEXT` — 16-char SHA-256 hex digest from `change_detector.slot_hash()`
   - `updated_at TEXT NOT NULL`
   - `PRIMARY KEY (erp_id, slot_key)`

3. **`gcal_retry_queue`** (`token_vault.py:122-131`)
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `erp_id TEXT NOT NULL`
   - `slot_key TEXT NOT NULL`
   - `payload TEXT NOT NULL` — JSON-serialized slot dict
   - `attempt INTEGER DEFAULT 0`
   - `next_retry TEXT NOT NULL` — UTC ISO timestamp
   - `last_error TEXT`
   - *(Note: `retry_queue.py:78` executes `ON CONFLICT DO NOTHING`, though the schema in `token_vault.py` defines only `id` as `PRIMARY KEY` and no `UNIQUE(erp_id, slot_key)` constraint, unlike the test fixture in `test_gcal_writer_bugs.py:350`.)*

4. **`gcal_dlq`** (`token_vault.py:136-145`)
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `erp_id TEXT NOT NULL`
   - `slot_key TEXT NOT NULL`
   - `payload TEXT NOT NULL`
   - `attempts INTEGER NOT NULL`
   - `last_error TEXT`
   - `failed_at TEXT DEFAULT (datetime('now'))`

5. **`gcal_webhook_channels`** (`token_vault.py:150-157`) — **Schema exists, feature unimplemented** ("Phase 4 — two-way sync")
   - `erp_id TEXT PRIMARY KEY`
   - `channel_id TEXT NOT NULL`
   - `resource_id TEXT NOT NULL`
   - `expiration TEXT NOT NULL`
   - `created_at TEXT NOT NULL`

6. **`gcal_sync_jobs`** (`server/rag/pipeline/google_calendar/sync_status.py:41-56`)
   - `job_id TEXT PRIMARY KEY` — UUID4 string
   - `erp_id TEXT NOT NULL`
   - `status TEXT NOT NULL DEFAULT 'PENDING'` (`PENDING | RUNNING | COMPLETED | FAILED | CANCELLED`)
   - `scope TEXT NOT NULL DEFAULT 'full'`
   - `subject_code TEXT`
   - `triggered_at TEXT NOT NULL`
   - `started_at TEXT`
   - `completed_at TEXT`
   - `created INTEGER DEFAULT 0`
   - `updated INTEGER DEFAULT 0`
   - `skipped INTEGER DEFAULT 0`
   - `removed INTEGER DEFAULT 0`
   - `errors TEXT DEFAULT '[]'` — JSON-serialized list of strings

7. **`gcal_audit_log`** (`server/rag/pipeline/google_calendar/audit_log.py:41-54`)
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `erp_id TEXT NOT NULL`
   - `action TEXT NOT NULL` (`connect | disconnect | sync | unsync | preview | revoke | preferences_update`)
   - `status TEXT NOT NULL` (`success | failed | skipped | partial`)
   - `detail TEXT` — JSON-serialized detail dict
   - `ts TEXT NOT NULL` — UTC ISO timestamp
   - **Index**: `CREATE INDEX IF NOT EXISTS idx_audit_erp ON gcal_audit_log (erp_id, ts DESC)`

### 17.3 Application Data Models

#### 17.3.1 Pydantic Models (`server/` & Embedding Microservice)

| Module | Model | Fields & Validation |
|---|---|---|
| `server/api/schemas.py` | `HistoryTurn` | `role: str` (<=32), `content: str` (<=20,000), `is_error: bool = False`, `is_personal_data: bool = False` |
| `server/api/schemas.py` | `UserProfile` | `name` (<=200), `branch` (<=200), `year` (<=50), `semester` (<=50), `interests` (<=1000), `subjects: list[str<=100]` (<=50) |
| `server/api/schemas.py` | `ChatRequest` | `question` (1..2000), `history` (<=20 `HistoryTurn`), `summary` (<=20,000), `threadId` (<=64), `userProfile`, `studentProfile`; `resolved_profile()` returns `studentProfile or userProfile` |
| `server/api/api.py` | `HistoryTurn`, `UserProfile`, `ChatRequest` | Local duplicate definitions (lines 241–262) lacking `is_error`, `is_personal_data`, `summary`, `threadId` (used nowhere because `chat_routes.py` imports from `api.schemas`). |
| `server/api/routes/calendar_routes.py` | `SyncRequest` | `scope: str = "full"` (`^(full\|today\|this_week\|subject)$`), `subject_code: str \| None = None` |
| `server/api/routes/calendar_routes.py` | `PreferenceUpdate` | `calendar_id: str \| None`, `timezone: str \| None`, `sync_policy: str \| None` (`^(overwrite\|merge\|skip)$`), `reminder_minutes: str \| None`, `exam_calendar_id: str \| None` |
| `server/api/routes/timetable_routes.py` | `TimetableChangeIn` | `kind` (`^(replace\|add\|remove)$`), `day` (<=16), `start_time` (<=8), `end_time` (<=8), `course_code` (<=32), `course_name` (<=256), `session_type` (<=16), `room` (<=64), `faculty_name` (<=128), `note` (<=500) |
| `server/api/routes/timetable_routes.py` | `ElectiveSelectionsIn` | `course_codes: list[str]` |
| `server/api/routes/timetable_routes.py` | `PushSubscriptionKeys` | `p256dh: str` (1..256), `auth: str` (1..256) |
| `server/api/routes/timetable_routes.py` | `PushSubscriptionIn` | `endpoint: str` (1..2048), `keys: PushSubscriptionKeys`, `user_agent: str \| None` (<=512) |
| `server/api/routes/timetable_routes.py` | `SaveCohortIn` | `program: str`, `year: int`, `semester: int`, `section: str`, `branch: str \| None`, `lab_group: str \| None` |
| `services/embedding-reranker/app/main.py` | `EmbedRequest` / `EmbedResponse` | `texts: list[str<=8000]` (<=64), `normalize: bool = True` / `embeddings: list[list[float]]`, `model: str`, `dimension: int` |
| `services/embedding-reranker/app/main.py` | `RerankPairRequest` / `RerankResponse` | `pairs: list[list[str<=8000]{2,2}]` (<=64) / `scores: list[float]`, `model: str` |

---

#### 17.3.2 Python Dataclasses & TypedDicts

| Module | Class | Key Fields & Purpose |
|---|---|---|
| `server/api/auth.py` | `@dataclass Identity` | `erp_id`, `role`, `dept`, `email`, `full_name`, `current_year`, `current_sem`, `current_sec`, `current_lab_group`, `faculty_initials`; `user_id` property + `as_dict()` |
| `server/rag/pipeline/timetable/tool_registry.py` | `@dataclass Tool` | `name`, `description`, `parameters` (JSON Schema), `category` (`"read" \| "derived" \| "write"`), `allowed_roles: list[str]`, `handler: Callable` |
| `server/rag/pipeline/timetable/service.py` | `@dataclass _CohortLookup` | `role`, `erp_id`, `current_year`, `current_sem`, `current_sec` (used by `google_calendar/scheduler.py` outside HTTP requests) |
| `server/rag/pipeline/aura_chat_graph.py` | `AuraState(TypedDict)` | Holds `query`, `history`, `identity`, `request_context`, `academic_scope`, `display_profile`, `on_delta`, `on_profile_update`, `summary`, `folder_plan`, `query_type`, `classification`, `result`, `is_guardrail`, `safety_verdict`, `standalone_query`, `standalone_resolved`, `questions`, `rag_questions`, `followup_type`, `scope_recheck`, `prefix_parts`, `result_extras` |
| `server/rag/pipeline/inference_router.py` | `@dataclass(frozen=True) _Provider`, `_Candidate` | Provider config (`name`, `base_url`, `key_env`, `model_env`, `default_model`) and bound credential candidate (`provider`, `api_key`, `source`) |

---

#### 17.3.3 TypeScript Interfaces (`aura/`)

- **`aura/lib/chat-types.ts`**:
  - `CalendarActionData`: `type?: "booking" | "connect_required" | "timetable_sync" | "timetable_sync_confirmation" | "confirmation_required"`, `event_title?`, `date?`, `time?`, `attendees?`, `status?: "confirmed" | "pending" | "failed"`, `calendar_link?`, `description?`, `provider?`, `connect_path?`, `reason?`, `message?`, `event_count?`, `action?: "sync_timetable" | "unsync_timetable" | "edit_timetable"`.
  - `ChatMessage`: `role: "user" | "assistant"`, `content: string`, `timestamp?`, `is_personal_data?`, `error_code?`, `is_error?`, `calendar_action?: CalendarActionData`, `citations?: Citation[]`.
  - `Citation`: `file`, `title?`, `visibility?`, `authorization?`, `path?`, `startLine?`, `endLine?`.
  - `ChatThread`: `id`, `title`, `updatedAt?`, `summary?`, `summaryTurnCount?`, `continuedFromId?`.
  - `StudentProfile`: `name`, `program`, `year`, `interests`.
  - `UserSession`: `name`, `email`, `role?`, `department?`.
- **`aura/lib/auth/internal-jwt.ts`**:
  - `InternalJwtPayload`: `role: "student" | "faculty" | "admin" | "guest"`, `erpId`, `department?`, `email?`, `fullName?`, `currentYear?`, `currentSem?`, `currentSec?`, `currentLabGroup?`, `facultyInitials?`.
- **`aura/lib/auth/options.ts`**:
  - Module augmentations for `next-auth` (`Session["user"]`, `User`) and `next-auth/jwt` (`JWT`), plus `ErpIdentity`, `ResolveIdentityBody`, `ResolveResult`, `IdentityCacheEntry`.
- **`aura/lib/api/backend.ts`**:
  - `BackendHistoryTurn`, `BackendStudentProfile`, `BackendChatRequest`, `BackendChatResponse`.
- **`aura/hooks/*`**:
  - `use-google-calendar-sync.ts`: `CalendarSyncStatus` (`"loading" | "unavailable" | "not_connected" | "connected" | "syncing"`), `SyncResult`, `ConnectOptions`.
  - `use-calendar-sync-status.ts`: `TimetableSyncState` (`"syncing" | "completed" | "failed"`), `TimetableSyncStatus`, `CalendarSyncResponse`.
  - `use-timetable.ts`: `TimetableSlot`, `TimetableResponse`.
  - `use-timetable-editor.ts`: `TimetableChangeInput`, `CalendarSyncResult`.
  - `use-electives.ts`: `ElectiveSlot`, `ElectiveCourse`, `ElectivesResponse`.
  - `use-push-notifications.ts`: `PushStatus` (`"unsupported" | "denied" | "unsubscribed" | "subscribed" | "loading"`), `PushPending`.
  - `use-aura-chat.ts`: `StoredThread`, `ShedSignal`.

---

## 18. Authentication and Security

### 18.1 End-to-End Identity & Session Architecture

1. **Google Workspace SSO (`aura/lib/auth/options.ts`)**:
   - Users sign in via NextAuth Google OAuth (`prompt: "select_account"`).
   - `signIn` callback enforces `email.endsWith("@dau.ac.in")` (non-DAU emails redirect to `/login?error=DomainNotAllowed`).
   - NextAuth calls FastAPI `GET /internal/resolve-identity?email=...` with `X-Internal-Secret` (`requireInternalResolveSecret()`).
   - `identity_routes.py` validates `@dau.ac.in`, checks `user_identity_map`, or dynamically provisions students/faculty via `_infer_role_and_cohort()` (regex `[0-9]{9}` for students, `FACULTY_EMAILS` lookup for faculty; non-matching DAU addresses become `guest`).
   - NextAuth issues a `30-day` JWT cookie (`__Secure-next-auth.session-token` in production, `httpOnly: true`, `sameSite: "lax"`).
   - **Periodic Re-validation (`refreshedIdentity`)**: Every `IDENTITY_REFRESH_SECONDS` (default `60s`), NextAuth's `jwt()` callback calls `/internal/resolve-identity?email=...&refresh=true` (read-only lookup) so deactivated or demoted accounts are terminated (`404` -> throws inside `jwt()`, clearing the cookie) instead of persisting for 30 days.
2. **Anonymous Guest Identity (`aura/app/api/chat/route.ts` + `aura/lib/auth/guest-identity.ts`)**:
   - Unauthenticated browsers on `/api/chat` receive two HMAC-bound cookies (`GUEST_ID_COOKIE`, `GUEST_SECRET_COOKIE`) and a synthetic `erpId` (`guestErpId`) with `role: "guest"`, enabling per-browser daily quota tracking while blocking personal/timetable/calendar tools.
3. **Next.js -> FastAPI Hop (`aura/lib/auth/internal-jwt.ts` + `server/api/auth.py`)**:
   - Each BFF route signs a 15-minute `HS256` JWT using `INTERNAL_JWT_SECRET` with `iss="aura-next"` and `aud="aura-api"`.
   - `server/api/auth.py::require_identity()` verifies signature, `exp` (`options={"require": ["exp"]}`), `iss`, `aud`, `erpId` (non-empty string <= 64 chars), `role in BROAD_ROLES`, `email` (<= 320 chars), and `department` (<= 128 chars).
   - **Cross-token confusion defense**: Google Calendar OAuth state tokens use `iss="aura-api"`, `aud="aura-gcal-oauth"`, `typ="gcal_oauth_state"` (`10m` TTL), preventing state tokens from being accepted as Bearer JWTs (and vice versa).

### 18.2 Google Calendar OAuth, Encryption, & Open-Redirect Protections

- **CSRF & Open-Redirect Guard (`calendar_routes.py`)**:
  - `GET /calendar/connect` requires `require_identity` (`student` or `faculty`) and mints a `10m`-expiring HS256 JWT `state` carrying `erp_id`, `role`, `return_to`, `typ`, `iss`, `aud`.
  - `_validate_return_to()` strictly matches `ALLOWED_RETURN_TO_PATHS = {"/", "/dashboard", "/settings/calendar"}`, defaulting to `"/dashboard"` (preventing `//evil.com`, `../`, or query-injection open redirects).
  - `GET /calendar/callback` enforces `options={"require": ["exp"]}`, checks `claims["typ"] == GCAL_OAUTH_STATE_TYP`, and hands the code to the site. `POST /calendar/link` accepts it once, only from the account and browser that started, with the PKCE `code_verifier`.
- **Fernet Token Vault (`token_vault.py`)**:
  - `access_token`, `refresh_token`, and `token_expiry` are JSON-serialized and encrypted with `Fernet(GOOGLE_CALENDAR_VAULT_KEY)` before writing to `gcal_tokens.encrypted_blob`.
  - `_fernet()` fails closed with `RuntimeError("GOOGLE_CALENDAR_VAULT_KEY is not set.")` if unset (mapped to HTTP `500` in `/calendar/callback` so misconfiguration is surfaced explicitly).
  - SQLite DB parent dir is created with `0o700` and DB file `chmod`ed to `0o600`.
- **Role-Differentiated OAuth Scopes**:
  - Students request `calendar.events` (read/write); faculty request `calendar.readonly` (read-only). `has_write_scope()` verifies `scope == SCOPE_EVENTS` before any preview/sync/calendar-list call.
- **Revocation on Disconnect (`revoke.py`)**:
  - `DELETE /calendar/disconnect` (for students) first deletes AURA-created events (`unsync_all`), then sends a best-effort `POST https://oauth2.googleapis.com/revoke?token=<refresh_token>`, and finally calls `unlink_calendar(erp_id)` to purge `gcal_tokens` and `gcal_synced_events` rows.

### 18.3 Agentic & MCP Trust Boundaries

1. **`erp_id` Schema-Stripping & Injection (`calendar_mcp_client.py`)**:
   - `gcal_server.py` tools accept `erp_id: str` and trust it (to remain compatible with external stdio MCP hosts).
   - Inside AURA, `calendar_mcp_client._public_schema()` strips `"erp_id"` from `properties` and `required` before exposing JSON schemas to the LLM.
   - `_make_handler()` discards any model-supplied `erp_id` or `request_context` (`kwargs.pop("erp_id", None)`) and injects `erp_id = timetable_service.field(identity, "erp_id")` from the verified JWT.
2. **Write-Tool Removal & Confirmation Gates (`agent.py`, `aura_chat_graph.py`)**:
   - In `TimetableAgent.run()`, even when the LLM selects tools, `allowed_names.difference_update({"sync_timetable_to_calendar", "unsync_timetable_from_calendar"})` removes Google Calendar write tools from LLM-initiated dispatch.
   - `sync_timetable_to_calendar` and `unsync_timetable_from_calendar` are only dispatched by `_required_calendar_tool()`, which requires an explicit sync phrase or a confirmation turn (`_CONFIRMATION_RE`) matched against the previous assistant message.
   - Unsync requests (`_is_calendar_unsync_intent`) **never** execute on the first turn—`_personal_tools_single` forces a `confirmation_required` prompt first.
   - Timetable writes (`update_my_timetable`, `save_my_elective_selections`, `set_my_cohort`) strip any model-supplied `confirm` argument (`args.pop("confirm", None)`) and inject `confirm=True` only when `_is_timetable_edit_confirmation(query, history)` passes.
   - All `timetable/service.py` writes scope SQL `WHERE` clauses to `identity.erp_id`.
3. **Faculty Slot Access Control (`calendar_routes.py` + `erp_connector.py`)**:
   - `GET /calendar/slots/{faculty_erp_id}` checks `ERPConnector.get_shared_courses(faculty_erp_id, identity.erp_id)` and `get_btp_students(faculty_erp_id)` when a student queries a faculty member's free/busy windows, returning `403` otherwise. `slot_service.py` strips event summaries and exposes only 30-minute free windows.
4. **Client-Side Privacy Redaction & SW Cache Policy**:
   - `aura/hooks/use-aura-chat.ts` (`redactPersonalDataMessages`) replaces `is_personal_data` assistant messages with `"[Personal data — not stored]"` and strips `citations` and `calendar_action` before writing to `localStorage` or syncing to `/api/auth/history`.
   - `aura/lib/chat-history.ts` (`prepareBackendHistory`) omits `is_personal_data`, `is_error`, and failed turns from subsequent chat history payloads (preserving only sanitized control strings for live pending confirmations).
   - `aura/app/sw.ts` forces `NetworkOnly()` for all same-origin `/api/*` requests so authenticated timetable/calendar data never persists in `CacheStorage`.

### 18.4 Security Gaps & Recommendations
- **Direct `/internal/*` exposure if reverse proxy misconfigured**: If `INTERNAL_RESOLVE_ALLOWLIST` is unset and FastAPI is reachable without NGINX, only `X-Internal-Secret` protects `/internal/resolve-identity`. Always configure `INTERNAL_RESOLVE_ALLOWLIST` in production.
- **Student enrollment check on `/calendar/slots/{faculty_erp_id}` degrades to fail-closed when `ERP_DB_HOST` is unset**: Because `ERPConnector` returns `[]` when unavailable, students get `403`—safe, though undocumented in UI.
- **Unauthenticated `GET /push/vapid-public-key` on FastAPI**: Intentional (public key), protected at BFF `/api/push/vapid-public-key` by `getServerSession`.
- **Single Fernet key in `GOOGLE_CALENDAR_VAULT_KEY`**: Unlike `LLM_KEY_VAULT_KEY` (`user_llm_keys.py` uses `MultiFernet` for comma-separated key rotation), `token_vault._fernet()` only supports a single `Fernet` key, making zero-downtime key rotation impossible.

---

## 19. Configuration and Environment Setup

### 19.1 Verified Environment Variables

*(All secrets are represented by environment variable names and `<REDACTED>` placeholders only.)*

| Variable | Where Used / Defined | Default | Purpose & Notes |
|---|---|---|---|
| `AUTH_DB_URL` | `server/db/connection.py`, `server/rag/.env.example`, `render.yaml`, `.github/deploy/*` | — | PostgreSQL DSN for `user_identity_map`, `timetable_master`, `timetable_overrides`, `push_subscriptions`, etc. |
| `AUTH_DB_POOL_MIN` / `AUTH_DB_POOL_MAX` | `server/db/connection.py`, `render.yaml` | `1` / `3` | PostgreSQL connection pool sizing. |
| `REDIS_URL` | `redis_client.py`, `rate_limiter.py`, `api.py`, `app.py`, `render.yaml` | `""` (required in prod) | Redis connection (`redis://...` or `rediss://...`). |
| `REDIS_RETRY_INTERVAL_S` | `redis_client.py:31` | `15` | Cooldown before retrying failed Redis connect. |
| `ENV` / `AURA_ENV` | `public_api.py`, `google_calendar/__init__.py`, `render.yaml` | `""` | Set to `production` to enforce prod secrets, CORS, and `calendar_sync_enabled` credential checks. |
| `PROD_FRONTEND_ORIGIN` | `api.py`, `app.py`, `calendar_routes.py` | `http://localhost:3000` (required in prod) | CORS allowlist + Google OAuth post-callback redirect base URL. |
| `BACKEND_URL` | `aura/lib/api/backend.ts`, `aura/.env.example`, `.github/deploy/*` | `http://127.0.0.1:8000` | Base URL used by Next.js BFF to reach FastAPI. |
| `NEXTAUTH_URL` / `NEXTAUTH_SECRET` | `aura/lib/auth/secrets.ts`, `aura/.env.example` | `mock-nextauth-secret` in dev; throws in prod | NextAuth canonical URL and JWT cookie encryption secret (`<REDACTED>`). |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | `aura/lib/auth/secrets.ts`, `aura/.env.example` | `null` (omits Google provider) | Google Workspace SSO credentials (`<REDACTED>`). |
| `ENABLE_DEMO_ACCOUNTS` / `DEMO_*_PASSWORD` | `aura/lib/auth/options.ts`, `aura/.env.example` | `false` | Local-only demo login; hard-blocked when `NODE_ENV=production`. |
| `IDENTITY_REFRESH_SECONDS` | `aura/lib/auth/options.ts`, `aura/.env.example` | `60` | Interval for `/internal/resolve-identity?refresh=true` re-validation (`0` disables). |
| `INTERNAL_JWT_SECRET` | `aura/lib/auth/internal-jwt.ts`, `server/api/auth.py` | Dev fallback in Next; `""` (500) in FastAPI | Shared HS256 secret for Next -> FastAPI JWTs (`<REDACTED>`). |
| `INTERNAL_RESOLVE_SECRET` | `aura/lib/auth/secrets.ts`, `identity_routes.py` | `""` | Shared header secret `X-Internal-Secret` for `/internal/resolve-identity` (`<REDACTED>`). |
| `INTERNAL_RESOLVE_ALLOWLIST` | `identity_routes.py:93` | `""` | Optional comma-separated IP/CIDR allowlist for `/internal/resolve-identity`. |
| `AURA_CALENDAR_SYNC_ENABLED` | `google_calendar/__init__.py:6`, `render.yaml:58` | `"true"` (`"false"` in `render.yaml`) | Master feature flag for `sync_router` (`503`) and MCP tools (`[]`). |
| `GOOGLE_CALENDAR_CLIENT_ID` / `GOOGLE_CALENDAR_CLIENT_SECRET` | `calendar_routes.py`, `client.py`, `.github/deploy/*` | `""` | Google Calendar OAuth2 Web Client credentials (`<REDACTED>`). |
| `GOOGLE_CALENDAR_REDIRECT_URI` | `calendar_routes.py:77`, `.github/deploy/*` | `https://aura.dau.ac.in/backend/calendar/callback` | Must point to FastAPI `/calendar/callback` (with `/backend/` behind NGINX). |
| `GOOGLE_CALENDAR_VAULT_KEY` | `token_vault.py:60`, `.github/deploy/*` | `""` (raises `RuntimeError`) | Fernet key encrypting SQLite `gcal_tokens.encrypted_blob` (`<REDACTED>`). |
| `GOOGLE_CALENDAR_VAULT_DB` | `token_vault.py:68`, `sync_status.py:30`, `audit_log.py:32`, `server/rag/.env.example:46`, `.github/deploy/*` | `/var/lib/aura/gcal_tokens.db` in Python; `/var/lib/aura/google_calendar_vault.db` in `.env.example` & deploy compose | **Discrepancy**: Code default vs deploy/example path mismatch; `sync_status.py` and `audit_log.py` bind at import time while `token_vault.py` reads lazily. |
| `GOOGLE_CALENDAR_SEMESTER_END` | `writer.py:50`, `.github/deploy/node1/*` | `""` (raises `CalendarWriteError`) | `YYYY-MM-DD` bound for `RRULE UNTIL`. **Note**: read at module import time in `writer.py`. |
| `GCAL_AUTO_SYNC_HOUR` | `google_calendar/scheduler.py:31` | `2` (02:00 UTC) | Hour of day (UTC) for nightly timetable auto-sync timer. |
| `CURRENT_SEMESTER_LABEL` | `timetable/service.py:36`, `render.yaml`, `.github/deploy/node1/*` | `""` (disables semester filter + logs warning) | Active semester string matching `timetable_master.semester_label` (e.g., `Autumn 2026-27`). |
| `AURA_AUTUMN_START_MONTH` / `AURA_WINTER_START_MONTH` | `identity_routes.py:184-185`, `server/rag/.env.example` | `7` / `1` | Used to infer student year/semester from 9-digit ERP IDs in IST. |
| `TIMETABLE_REMINDER_MINUTES` / `TIMETABLE_SCHEDULER_INTERVAL_SECONDS` | `timetable/notifier.py:33-34` | `10` / `60` | Web Push reminder lead time (minutes) and poll interval (seconds). |
| `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` / `VAPID_CONTACT_EMAIL` | `timetable_routes.py:187`, `notifier.py:36-38` | `""` / `""` / `mailto:aura-admin@dau.ac.in` | Web Push VAPID keypair and `sub` claim (`<REDACTED>`). |
| `GEMINI_API_KEY` / `GROQ_API_KEY` | `inference_router.py` | `""` | Platform LLM API keys (`<REDACTED>`). |
| `GEMINI_MODEL` / `GROQ_MODEL` | `inference_router.py` | `gemini-3.6-flash` / `openai/gpt-oss-120b` | Active chat LLM model IDs (`.env.prod.example` comments `llama-3.3-70b-versatile`). |
| `GEMINI_UTILITY_MODEL` / `GROQ_UTILITY_MODEL` | `inference_router.py:241-242`, `render.yaml:64-67`, `server/rag/.env.example:66-67` | Unset -> falls back to `GEMINI_MODEL` in code (`gemini-3.1-flash-lite` in `.env.example` & `render.yaml`) / `openai/gpt-oss-20b` in code | Models for utility/routing/tool-calling calls (`aura_tier == "utility"`). |
| `LLM_KEY_VAULT_KEY` | `user_llm_keys.py`, `render.yaml` | `""` | Comma-separated Fernet keys (`MultiFernet`) for user BYOK keys in Postgres (`<REDACTED>`). |
| `AURA_AGENT_MAX_TOKENS` | `timetable/agent.py:46` | `900` | Max completion tokens for `TimetableAgent` LLM calls. |
| `AURA_UNIFIED_PLANNER` | `campus_pulse`, `aura_chat_graph.py:337`, `render.yaml:45`, `Dockerfile.render:42` | `"false"` | Enables single-planner `plan_turn` entry routing in `AuraChatGraph`. |
| `AURA_CAMPUS_PULSE_ENABLED` | `aura_chat_graph.py:327`, `server/rag/.env.example:246` | `"false"` | Enables `pulse_confirm` / `pulse_contribute` / `pulse_read` graph nodes. |
| `ERP_DB_HOST`, `ERP_DB_PORT`, `ERP_DB_NAME`, `ERP_DB_USER`, `ERP_DB_PASS` | `erp_connector.py` | unset (`unavailable` mode) | Optional read-only ERP PostgreSQL DB used by `ERPConnector` (including `get_faculty_slots` ACL). |
| `PINECONE_API_KEY`, `PINECONE_INDEX`, `PINECONE_INDEX_HOST`, `PINECONE_NAMESPACE` | `pinecone_client.py` | — | Pinecone serverless vector index configuration (`<REDACTED>`). |
| `EMBEDDING_SERVICE_URL` / `EMBEDDING_URL` / `RERANKER_SERVICE_URL` / `EMBEDDING_PROVIDER` / `RERANKER_MODE` | `services/embedding-reranker`, `Dockerfile.render`, `.env.prod.example` | `http://localhost:8001` / `pinecone` & `off` in `Dockerfile.render` | Embedding/reranking provider selection. |
| `CHAT_CONCURRENCY`, `CHAT_QUEUE_WAIT_TIMEOUT`, `WEB_CONCURRENCY` | `api.py`, `chat_routes.py`, `server/Dockerfile` | `4` (API) / `24` (prod) / `2` (Render), `2`, `2` | Per-worker chat semaphore & Gunicorn worker count. |
| `PROMETHEUS_MULTIPROC_DIR` | `gunicorn.conf.py`, `metrics_multiproc.py`, `.github/deploy/*` | unset | Shared directory on `aura-vault` for multi-worker Prometheus aggregation. |

### 19.2 Verified Run, Migration, Deployment, and Test Commands

- **Local Database & Migrations** (`docker-compose.yml`, `server/db/migrate.py`):
  - Start local Postgres 15: `docker compose up -d` (exposes port `5434:5432`, DB `aura_auth`, user `aura_app`).
  - Run SQL migrations (`000`–`018`): `cd server && python db/migrate.py`.
- **Backend Local Dev** (`server/requirements.txt`):
  - `cd server && python -m venv .venv && .venv/bin/pip install -r requirements.txt`
  - `cd server && uvicorn api.api:app --reload` (port `8000`).
- **Frontend Local Dev & Checks** (`aura/package.json`):
  - `cd aura && npm ci` (or `pnpm install`), `npm run dev` (port `3000`).
  - `npm run lint` (`eslint .`), `npm run type-check` (`tsc --noEmit`), `npm test` (`vitest run`), `npm run build` (`next build --webpack`), `npm run test:e2e` (`playwright test`), `npm run check:pwa`.
- **Docker / Production Deployments**:
  - Production Compose (`.github/deploy/docker-compose.prod.yml`): `docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod up -d --build` (mounts `aura-vault:/var/lib/aura`).
  - Node 1 Compose (`.github/deploy/node1/docker-compose.yml`): `docker compose -f deploy/node1/docker-compose.yml --env-file deploy/node1/.env up -d --build`.
  - Backend image (`server/Dockerfile`): `gunicorn api.api:app -k uvicorn.workers.UvicornWorker --workers ${WEB_CONCURRENCY:-2} --bind 0.0.0.0:${PORT} --timeout 120 ...`
  - Render Lite image (`server/Dockerfile.render` + `render.yaml`): `python db/migrate.py && exec uvicorn api.api:app --host 0.0.0.0 --port ${PORT} --timeout-keep-alive 5` (single worker, `AURA_CALENDAR_SYNC_ENABLED="false"`).
- **CI Test Commands** (`.github/workflows/ci.yml`):
  - **Fresh DB migration test**: `python -m pytest server/tests/test_fresh_migrations.py -q --tb=short` (with `AURA_TEST_POSTGRES_DSN`).
  - **Backend unit suite** (working directory `server/rag`, `PYTHONPATH=.../server:.../server/rag`):
    `pytest pipeline/tests -vv -o faulthandler_timeout=90 --tb=short --ignore=pipeline/tests/test_dls_pipeline.py --ignore=pipeline/tests/test_ingestion_metadata.py --ignore=pipeline/tests/test_write_tool_removal.py`
  - **Frontend CI**: `npm run lint && npm run type-check && npm test && npm run build`.

---

## 20. Error Handling

| Layer / Module | Handled Errors & Mechanisms | Unhandled / Partial Edge Cases & Caveats |
|---|---|---|
| **`aura_chat_graph.py`** | `_n_timetable_read` catches `Exception` (`AURA-GRAPH-003`) and degrades to `public_rag`. `_n_personal_tools` catches `Exception` (`AURA-GRAPH-004`) and degrades to `personal_data`. `chat()` catches `ModelBudgetExceeded` (`MODEL_BUDGET_EXCEEDED`), timeout/429/connection strings (`VLLM_TIMEOUT`), and generic exceptions (`AURA-GRAPH-002`) returning soft error dicts. | `chat()` builds `SimpleIdentity` only from `erp_id`, `role`, `dept` (or uses `request_context.identity`); `_n_timetable_read` and `_n_personal_tools` construct `identity_payload` with only `erp_id`, `role`, `dept`, omitting `current_lab_group`, causing silent lab-group omission rather than an explicit error. |
| **`timetable/agent.py`** | `run()` catches invalid JSON in `call.function.arguments` (defaults `{}`), `TypeError` on unexpected `request_context` (retries without it) or bad tool args (`{"error": "Invalid arguments for this tool."}`), and any tool `Exception` (`{"error": str(e)}`). Rejects >4 parallel tool calls with a polite message. `_run_calendar_tool` catches any exception and returns `_phrase_calendar_result` (`"I couldn't complete that Google Calendar action just now..."`). | If LLM returns no `tool_calls`, returns `used_tools=False` (graph discards prose). If `InferenceRouter.call_with_rotation` raises `RAGPipelineError` / `ModelBudgetExceeded`, it bubbles up to `AuraChatGraph` / `chat_routes.py`. |
| **`calendar_mcp_client.py`** | `_build_tools()` catches discovery exceptions, logs stack trace, and returns `[]`. `_parse_result()` checks `is_error`, logs tool failure, and parses JSON or returns `{"result": text}`. `_make_handler()` returns `{"error": ...}` if `erp_id` is missing. | **Cache lock-in**: `calendar_mcp_tools()` caches `_discovered = _build_tools()` once `_discovered is None`. If discovery fails once, `_discovered` is permanently `[]` for the process lifetime. Also, if `_run()` spawns a thread and `gcal_server.mcp.call_tool` raises synchronously/asynchronously outside `is_error`, it re-raises on the caller thread (`box["error"]`). |
| **`timetable/service.py`** | Validates time strings (`_TIME_RE`), day names (`parse_day`), session types (`VALID_SESSION_TYPES`), overlap conflicts (`_slots_overlap` -> `TimetableError(..., status_code=409)`), missing cohort (`status_code=400`), role mismatches (`TimetableForbiddenError`, `403`). | When `CURRENT_SEMESTER_LABEL` is unset, only logs a warning at import time and returns unfiltered multi-semester rows. |
| **`google_calendar/writer.py`** | Validates `GOOGLE_CALENDAR_SEMESTER_END` (`CalendarWriteError`), wraps `_batch_upsert`, `recreate_deleted`, `delete_stale`, and `unsync_delete` in `retry.with_backoff`, records `failed_slots` structurally on HTTP chunk/per-op failures, and recreates `404` deleted events on `meta["target_cal"]`. | `_SEMESTER_END` is bound at import time (`os.environ.get` at line 50). Stale event deletion (line 544) and `unsync_all` (line 588) always target `cal_id` (`preferred_calendar_id`), ignoring `exam_calendar_id`. `_batch_upsert` raises `CalendarWriteError` if response lacks a `Content-Type` boundary. |
| **`google_calendar/retry.py`** | `with_backoff()` retries `429`, `500/502/503/504`, `403` with `rateLimitExceeded`/`userRateLimitExceeded`, and `ConnectionError`/`Timeout` up to `max_attempts=4`, honoring `Retry-After` or full-jitter exponential backoff (`min(base * 2^attempt, 64)`). Non-retryable `400`/`401`/`404` bubble immediately. | `Retry-After` HTTP-date strings (non-numeric) fall back to exponential backoff (`except ValueError: pass`). |
| **`google_calendar/retry_queue.py`** | Moves exhausted rows (`>= MAX_ATTEMPTS=4`) to `gcal_dlq`; daemon worker catches loop exceptions so thread never dies. | **Multi-defect**: `_process_due_retries` hardcodes `holidays=[]`, ignores `exam_calendar_id`, always sends `POST` (create) rather than `PATCH` (update), and `token_vault.py` lacks `UNIQUE(erp_id, slot_key)` for `ON CONFLICT DO NOTHING`. |
| **`google_calendar/sync_job.py`** | `_run_sync_job` catches `CalendarWriteError` and generic `Exception`, updates `gcal_sync_jobs` to `FAILED`, logs to `gcal_audit_log`, and enqueues `failed_slots` to `gcal_retry_queue`. Prevents concurrent duplicate jobs via `has_running_job()`. | If the process restarts mid-sync, any job left in `PENDING` or `RUNNING` permanently blocks new syncs (`409 already_running`) because there is no startup stale-job reaper. |
| **`google_calendar/token_vault.py`** | Raises `CalendarNotLinked` when absent; raises `RuntimeError` if `GOOGLE_CALENDAR_VAULT_KEY` is missing. | If `GOOGLE_CALENDAR_VAULT_KEY` is rotated or invalid, `fernet.decrypt()` raises `cryptography.fernet.InvalidToken`, which bubbles up unhandled as a 500 in `get_tokens()`. |
| **`calendar_routes.py`** | Maps `jwt.ExpiredSignatureError`/`InvalidTokenError` to `400`, missing `GOOGLE_CALENDAR_VAULT_KEY` to `500`, `CalendarNotLinked` to `409`, upstream `/calendarList` errors to `502`, disabled flag to `503`. | `GET /calendar/calendars` fails with `502` (`403 insufficientPermissions` from Google) for students because students only hold `calendar.events` scope, not `calendar.readonly`/`calendar` required by `calendarList`. |
| **`use-google-calendar-sync.ts` & `use-calendar-sync-status.ts`** | `useGoogleCalendarSync` handles `available === false` (`"unavailable"`), reads `data.detail \|\| data.error`, clears `sessionStorage` pending auto-sync flag safely in `try/catch`. `useCalendarSyncStatus` aborts on unmount, caps consecutive poll errors (`MAX_STATUS_FAILURES=3`) and idle polls (`MAX_IDLE_POLLS=5`) before settling to `"failed"`. | In `useGoogleCalendarSync`, `sync()` sets `lastSync` from `POST /api/calendar/timetable/sync` (which returns `{"status": "queued", "job_id": ...}`), so `lastSync.created/updated/removed` are `undefined` on Settings page unless polled! Also `disconnect()` ignores non-ok HTTP status codes and unconditionally sets `"not_connected"`. |
| **`use-aura-chat.ts`** | Handles `429` shed vs quota, `503` overload/key load failures, stream truncation without `[DONE]` (`throw new Error(STREAM_ERROR_FALLBACK)`), mid-stream `error` SSE events, and rolls back blank assistant bubbles. | Runs `toCalendarSyncAction(assistantText)` on every `text-delta`, which can overwrite or race with backend `calendar-action` SSE events when preview text matches regex. |

---

## 21. Testing Analysis

### 21.1 Located Test Inventory (Verified in Repository)

#### A. Backend Calendar, MCP, Timetable & Related Tests (`server/rag/pipeline/tests/` & `server/tests/`)

| Test File | Scope & Exact Verified Test Cases |
|---|---|
| `server/rag/pipeline/tests/test_gcal_mcp_server.py` (64 lines) | `test_all_four_calendar_tools_registered`, `test_sync_delegates_to_timetable_sync_apply_with_identity`, `test_preview_does_not_call_apply`, `test_status_and_unsync_delegate`. (Mocks `timetable_sync`; exercises real `gcal_server.mcp`.) |
| `server/rag/pipeline/tests/test_calendar_mcp_client.py` (84 lines) | `test_all_four_tools_exposed_student_only`, `test_erp_id_never_in_model_facing_schema`, `test_sync_handler_injects_identity_erp_id`, `test_handler_ignores_model_supplied_erp_id`, `test_preview_does_not_apply`. |
| `server/rag/pipeline/tests/test_calendar_mcp_prompt_wiring.py` (41 lines) | `test_calendar_mcp_prompt_is_loaded_by_the_timetable_agent`, `test_calendar_mcp_prompt_overrides_generic_personal_data_refusals`. |
| `server/rag/pipeline/tests/test_calendar_connect_prompt.py` (333 lines) | `test_personal_actions_scope_excludes_erp_read_tools`, `test_connect_required_surfaced_when_calendar_not_linked`, `test_sync_request_runs_sync_deterministically`, `test_confirmation_runs_the_sync_and_carries_no_connect_action`, `test_preview_confirmation_surfaces_structured_confirm_action`, `test_no_tool_call_sets_used_tools_false`, `test_unexpected_tool_argument_becomes_a_recoverable_tool_error`, `test_confirmation_requires_sync_tool_only_after_calendar_preview`, `test_explicit_sync_request_needs_no_separate_confirmation`, `test_timetable_details_follow_up_resumes_sync_without_manual_input`, `test_academic_calendar_lookup_does_not_select_personal_calendar_tool`, `test_timetable_edits_do_not_select_calendar_tools`, `test_unsync_intent_detected_but_not_dispatched_without_confirmation`, `test_unsync_confirmation_runs_unsync_tool`, `test_confirmation_after_sync_preview_never_triggers_unsync`. |
| `server/rag/pipeline/tests/test_calendar_csrf.py` (216 lines) | `test_callback_with_valid_state`, `test_callback_with_invalid_state_signature`, `test_callback_with_expired_state`, `test_callback_return_to_chat_root`, `test_callback_missing_vault_key_returns_clear_500`, `test_google_redirect_uri_warns_on_missing_backend_prefix`, `test_callback_with_state_missing_exp_is_rejected`. |
| `server/rag/pipeline/tests/test_gcal_writer_bugs.py` (354 lines) | `_filter_slots` IST timezone & `this_week` weekday parametrization (`test_today_uses_ist_not_naive_server_local_time`, `test_this_week_scope_never_returns_every_weekday_regardless_of_today`, etc.), 404 recreate target calendar routing (`test_404_recreate_targets_the_failed_slots_own_calendar_not_the_last_built_one`, `test_404_recreate_targets_exam_calendar_when_the_exam_slot_is_the_one_that_failed`), and `enqueue_failed_slots` structured slot matching (`test_sync_timetable_reports_failed_slots_structurally`, `test_enqueue_failed_slots_queues_the_exact_failed_slot_not_a_same_code_sibling`, `test_enqueue_failed_slots_skips_a_slot_with_no_id`). |
| `server/rag/pipeline/tests/test_meetings_service.py` (57 lines) | `test_unlinked_calendar_returns_empty_meetings_no_error`, `test_linked_calendar_returns_busy_events_only`, `test_expired_token_reports_unlinked_with_note`, `test_calendar_fetch_error_does_not_raise`. |
| `server/rag/pipeline/tests/test_write_tool_removal.py` (124 lines) | AST static check over `pipeline/google_calendar/*.py` (`test_google_calendar_package_has_no_undocumented_http_write_calls`, `test_allowed_http_write_modules_are_not_stale`). **Note**: Explicitly ignored in `.github/workflows/ci.yml` (`--ignore=pipeline/tests/test_write_tool_removal.py`). |
| `server/rag/pipeline/tests/test_personal_tools_routing.py` (607 lines) | Gate matching (`_is_calendar_sync_intent`, `_is_calendar_connect_intent`, `_is_low_risk_timetable_sync_turn`, `_is_timetable_edit_intent`), wellness/safety bypasses, connect CTA without LLM, guest sign-in guidance, first-turn unsync confirmation prompt, post-connect follow-ups (`"it's not synced"`, `"do it for me"`), `AURA_CALENDAR_SYNC_ENABLED=false` guard (`test_launch_calendar_actions_never_offer_oauth`). |
| `server/rag/pipeline/tests/test_timetable_tools.py` (176 lines) | `test_effective_timetable_returns_master_when_no_overrides`, `test_apply_change_replace_only_affects_requesting_student`, `test_agent_timetable_change_accepts_orchestrator_context`, `test_clear_change_cannot_touch_another_students_override`, `test_add_new_slot_is_marked_custom_and_scoped`, `test_non_student_role_is_rejected`, `test_missing_cohort_fallback_to_common`. |
| `server/rag/pipeline/tests/test_timetable_read_routing.py` (225 lines) | `_n_timetable_read` routing, broadened own-schedule phrasings vs non-schedule exclusions, guest rejection, no-tool discard, failed cohort fallback to RAG, `check_my_schedule` & ERP unavailable behavior. |
| `server/rag/pipeline/tests/test_timetable_date_context.py` (118 lines) | Verifies fresh IST date/time system message injection in `TimetableAgent.run()` across `personal` and `public_timetable` scopes and follow-up LLM calls. |
| `server/rag/pipeline/tests/test_timetable_changed_signal.py` (109 lines) | Verifies `timetable_changed` flag and `aura_timetable` confirmation payload across `update_my_timetable`, `save_my_elective_selections`, `set_my_cohort`, errors, and reads. |
| `server/rag/pipeline/tests/test_faculty_timetable.py` (107 lines) | Tests `get_faculty_timetable` and `_resolve_faculty_initials` fallback chain (JWT -> DB -> `FACULTY_INITIALS` -> empty, student rejection). |
| `server/rag/pipeline/tests/test_check_my_schedule.py` (289 lines) | Day resolution (`today`, `tomorrow`, Sunday wrap), overlap arithmetic, malformed 24h time validation, role dispatch, `now` parameter non-spoofability. |
| `server/rag/pipeline/tests/test_elective_and_cohort_scoping.py` (136 lines) | `update_student_cohort` partial updates vs raising when unset; 2 elective scoping tests are `@pytest.mark.skip(reason="Electives are currently globally pooled (year=0, sem=0)")`. |
| `server/rag/pipeline/tests/test_notifier_and_redis_audit.py` (335 lines) | Notifier IST timezone & weekend guard, `notification_log` fallback when Redis is down, `redis_client` reconnect after cooldown & fallback purge, `tracking_store` thread safety. |
| `server/rag/pipeline/tests/test_profile_endpoints.py` (79 lines) | `get_effective_timetable` fallback to common and configured student behavior. |
| `server/rag/pipeline/tests/test_multi_question_graph.py` (520 lines) | Compound `_tool_lane` routing, `merge_classifications`, `merge_extras` (`action_required` / `timetable_changed`), off-topic per-question splitting. |
| `server/rag/pipeline/tests/test_wave5_calendar_regressions.py` | Wave 5 calendar regressions covering active-job uniqueness, vault/prefs/audit/unlink round trip, retry dedup/holidays/unlinked drop, exam calendar migration, unsync `404`/`410`, faculty overnight clamping, scope preservation on refresh, scheduler cohort safety, status ownership `403`, disabled routes (`[sqlite]` & `[postgres]`). |
| `server/rag/pipeline/tests/test_calendar_phase1_reliability.py` (750 lines) | *(Phase 1)* Identity & `current_lab_group` propagation/isolation, partial cohort chat edits & resync wiring, retry `create`/`update`/`delete`/`move` preservation, `aura_slot_key` remote duplicate recovery, permanent auth fast-DLQ, `sync_policy="merge"` `If-Match` / `412` reconciliation, cancelled-event `status="cancelled"` detection, mid-sync unlink abort, `touch_job` heartbeat & `recover_stale_jobs` audit logging, cross-worker nightly scheduler & retry claim serialization, `MultiFernet` & legacy DB migration, MCP discovery failure recovery & timeout, paraphrased confirmation & Groq follow-up synthesis fallback checks, and live PostgreSQL `etag`/`heartbeat_at`/`_claim_nightly_sync_run` verification. |
| `server/rag/pipeline/tests/test_calendar_routes_integration.py` (225 lines) | *(Phase 1)* FastAPI `TestClient(create_app())` integration + mocked Google HTTP E2E flow covering `/calendar/status`, `/preferences`, `/timetable/sync` `202` -> `/status` polling, stale removal across `exam_calendar_id`, `/calendars` `403 insufficient_scope`, `/slots` `403`/sanitized errors, `/meetings`, `/audit`, idempotent `/disconnect` & `DELETE /timetable/sync`. |
| `server/tests/test_calendar_live_api.py` (339 lines) | *(Phase 1 — `@pytest.mark.integration`)* Live Google OAuth token refresh + Google Calendar v3 round trip (**PASSED in 10.77s** during Step 4) plus live Groq LLM -> `TimetableAgent` -> FastMCP -> PostgreSQL 18.0 E2E flow (**PASSED in 96.79s**); self-skips cleanly in CI when credentials/DSN are absent. |
| `server/tests/test_launch_timetable_import.py` (67 lines) | Postgres integration test for `db.import_timetable.import_csv` (`CURRENT_SEMESTER_LABEL`, `replace_cohort=True`, malformed replacement rollback). |
| `server/tests/test_fresh_migrations.py` (69 lines) | CI Postgres test running `db/migrate.py` twice on an empty DB across Supabase role matrices (`anon`, `authenticated`). |

#### B. Frontend Calendar, Timetable & Chat History Tests (`aura/tests/`)

| Test File | Scope & Exact Verified Cases |
|---|---|
| `aura/tests/calendar-phase1-frontend.test.tsx` (195 lines) | *(Phase 1)* `/api/calendar/timetable/sync` `PENDING`/`RUNNING`/`FAILED` phase mapping without error leakage, `useGoogleCalendarSync` `queued -> running -> failed` & malformed poll handling, `TimetableSyncCard` + `CalendarSettingsPage` phase UI rendering, and `useAuraChat` structured `calendar-action` SSE precedence over `toCalendarSyncAction(assistantText)`. |
| `aura/tests/calendar-sync-routes.test.ts` & `wave4-timetable-and-calendar.test.tsx` | Next.js `/api/calendar/timetable/sync` `202` proxy + `useGoogleCalendarSync` queued poll & disconnect failure state retention, plus timetable editor/cohort hooks. |
| `aura/tests/calendar-sync-presentation.test.ts` (33 lines) | `toCalendarSyncAction` matching background sync message (`timetable_sync`), preview message (`timetable_sync_confirmation`), and leaving normal replies `undefined`. |
| `aura/tests/timetable-confirmation-card.test.tsx` (12 lines) | `CalendarConfirmationCard` rendering `"Apply timetable change?"` for `provider: "aura_timetable", action: "edit_timetable"` without mentioning Google Calendar. |
| `aura/tests/chat-history.test.ts` (70 lines) | `prepareHistorySnapshot` truncation, `prepareBackendHistory` excluding `is_personal_data` / `is_error` / `[Personal data — not stored]` and only passing safe confirmation context on the active turn. |
| `aura/tests/chat-memory-regressions.test.tsx` (151 lines) | `useAuraChat` SSE integration: excluding `personal-data-flag` and failed turns from history, safe confirmation context for `sync_timetable`/`unsync_timetable`/`edit_timetable`, interrupted stream rejection, rolling summary persistence. |
| `aura/tests/service-worker-caching.test.ts` (86 lines) | Verifies `aura/app/sw.ts` registers `NetworkOnly` for all same-origin `/api/*` routes (including `/api/calendar/status`, `/api/timetable/me`, `/api/push/subscribe`, `/api/profile/cohort`). |
| `aura/tests/e2e/smoke.spec.ts` (72 lines) & `calendar-settings.spec.ts` (83 lines) | Playwright E2E smoke suite plus *(Phase 1)* mocked `/settings/calendar` E2E specs (unavailable state, queued -> failed sync, disconnect error recovery). |

### 21.2 Remaining Test Gaps *(Updated Post-Phase 1)*

Most pre-Phase-1 unit, FastAPI `TestClient`, vault, MCP recovery, retry-queue, scheduler concurrency, PostgreSQL 18.0 (`64/64` across Phase 1, Wave 4–5, memory, timetable import, and connection pool suites), frontend hook/SSE, live Google Calendar API v3 integration tests, and live Groq LLM -> `TimetableAgent` -> FastMCP -> PostgreSQL 18.0 E2E tests (`test_calendar_live_api.py`) are verified (see `AURA_CALENDAR_PHASE_1_IMPLEMENTATION_REPORT.md` §6–§7). Remaining unexecuted/partial checks:
1. **`tests/test_fresh_migrations.py` Global Cluster Role Check**: On local PostgreSQL 18.0 (`aura_phase1_test`), migrations `000`–`022` applied twice cleanly (`snapshots[0] == snapshots[1]`), while line `55` stopped locally because pre-existing cluster-global role `aura_app` already had `rolcanlogin = True` (left untouched for user databases; CI tests fresh roles per job).
2. **Playwright Headless Browser Execution**: `calendar-settings.spec.ts` compiles cleanly in ESLint/TypeScript, while live Chromium execution awaits Playwright browser binaries (`npx playwright install chromium`) + live Next.js server.
3. **`gcal_server.main()` Subprocess `stdio` E2E**: In-process `FastMCP` server calls are tested; dedicated subprocess `stdio` client launch remains optional.

---

## 22. Architecture and Sequence Diagrams

### 22.1 Diagram 1 — Overall AURA System Architecture

```mermaid
flowchart TB
    Browser["Browser / PWA Client (React 19 + Serwist SW)"]
    NGINX["NGINX Edge Proxy (.github/deploy/nginx/nginx.conf)"]

    subgraph Frontend["Next.js 16 Frontend & BFF (aura/)"]
        NextPages["Pages: Chat, Dashboard, /settings/calendar"]
        NextAuth["NextAuth v4 (Google SSO + 60s refresh)"]
        NextBFF["BFF API Routes (/api/chat, /api/calendar/*, /api/timetable/*, /api/push/*, /api/profile/*)"]
        InternalJWT["signInternalJwt (HS256, 15m TTL)"]
    end

    subgraph Backend["FastAPI Backend (server/api/api.py)"]
        AuthMW["require_identity() (server/api/auth.py)"]
        ChatAPI["chat_routes.py (/chat, /chat/stream SSE)"]
        CalAPI["calendar_routes.py (/calendar/*)"]
        TTAPI["timetable_routes.py (/timetable/*, /push/*, /profile/*)"]
        IDAPI["identity_routes.py (/internal/resolve-identity)"]
        Sched["Schedulers: notifier.py (60s) & google_calendar/scheduler.py (02:00 UTC + retry worker)"]
    end

    subgraph AI["Agent & RAG Pipeline (server/rag/)"]
        Graph["AuraChatGraph (LangGraph StateGraph)"]
        TTAgent["TimetableAgent (timetable/agent.py)"]
        MCPClient["calendar_mcp_client.py (In-Process Thread/Asyncio Bridge)"]
        MCPServer["FastMCP Server (mcp_servers/gcal_server.py)"]
        RAG["RetrievalPipeline + AnswerGenerator"]
    end

    subgraph Storage["Databases & External Services"]
        PG[("PostgreSQL (AUTH_DB_URL)")]
        SQLite[("SQLite Token Vault (GOOGLE_CALENDAR_VAULT_DB)")]
        Redis[("Redis (REDIS_URL)")]
        Pinecone[("Pinecone Vector Index")]
        EmbedSvc["Embedding & Reranker Service (:8001)"]
        LLM["Gemini & Groq OpenAI-Compat APIs"]
        Google["Google OAuth2 & Calendar v3 REST / Batch API"]
        WebPush["Browser Push Services (VAPID / pywebpush)"]
        ERP[("ERP PostgreSQL (Optional Read-Only)")]
    end

    Browser -->|HTTPS| NGINX
    NGINX -->|"/* /api/*"| NextPages
    NGINX -->|"/api/*"| NextAuth
    NGINX -->|"/api/*"| NextBFF
    NGINX -->|"/backend/* (excl /internal, /metrics)"| Backend

    NextPages --> NextAuth
    NextPages --> NextBFF
    NextAuth -->|"X-Internal-Secret"| IDAPI
    NextBFF --> InternalJWT -->|"Bearer JWT"| AuthMW

    AuthMW --> ChatAPI & CalAPI & TTAPI
    ChatAPI --> Graph
    Graph --> TTAgent & RAG
    TTAgent --> MCPClient --> MCPServer
    MCPServer -->|"timetable_sync"| SQLite
    TTAgent -->|"timetable_service"| PG
    CalAPI --> SQLite & Google & ERP
    TTAPI --> PG & SQLite
    IDAPI --> PG
    Sched --> PG & SQLite & Redis & WebPush & Google
    RAG --> Pinecone & EmbedSvc & LLM
    TTAgent --> LLM
```

### 22.2 Diagram 2 — Calendar Agent Internal Architecture

```mermaid
flowchart LR
    subgraph Graph["AuraChatGraph (aura_chat_graph.py)"]
        Plan["_n_plan_turn (when AURA_UNIFIED_PLANNER=true)"]
        Guard["_n_safety_guardrail (bypassed on _is_low_risk_timetable_sync_turn)"]
        Well["_n_wellness_check (bypassed on _is_calendar_workflow_turn)"]
        Und["_n_understand (splits compound queries)"]
        TTRead["_n_timetable_read (is_own_timetable_query / is_cohort_timetable_query)"]
        PTools["_n_personal_tools (connect CTA / unsync confirm / personal_actions)"]
    end

    subgraph Agent["TimetableAgent (timetable/agent.py)"]
        Gate["_required_calendar_tool(query, history)"]
        Direct["_run_calendar_tool() (deterministic, no LLM)"]
        LLM["_call_llm() -> InferenceRouter (utility=True)"]
        Filter["allowed_names filter (strips calendar writes; gates timetable writes on confirm)"]
        Phrase["_phrase_calendar_result() + _connect_action_required() + _confirmation_action_required()"]
    end

    subgraph Tools["Tools & Services"]
        Native["TOOL_REGISTRY (10 tools in tool_registry.py)"]
        MCP["calendar_mcp_client (4 MCP tools)"]
        TTService["timetable/service.py (PostgreSQL)"]
        GCalSync["google_calendar/timetable_sync.py (SQLite + Google API)"]
    end

    Plan --> Guard --> Well --> Und --> TTRead --> PTools
    TTRead -->|"SCOPE_PERSONAL / SCOPE_PUBLIC_TIMETABLE"| Agent
    PTools -->|"SCOPE_PERSONAL_ACTIONS"| Agent

    Agent --> Gate
    Gate -->|"calendar tool matched"| Direct --> MCP
    Direct --> Phrase
    Gate -->|"None (timetable or preview)"| LLM --> Filter
    Filter --> Native & MCP
    Native --> TTService
    Native -->|"resync_if_linked"| GCalSync
    MCP --> GCalSync
```

### 22.3 Diagram 3 — MCP Client-Server Architecture

```mermaid
flowchart TB
    subgraph Caller["Synchronous Caller (TimetableAgent in FastAPI Worker Thread)"]
        Run["TimetableAgent.run() / _run_calendar_tool()"]
        Disc["calendar_mcp_tools() [_lock + _discovered cache]"]
        PubSchema["_public_schema() (strips erp_id from JSON Schema)"]
        Handler["_make_handler(tool_name) (pops model erp_id; injects JWT identity.erp_id)"]
        Bridge["_run(make_coro): spawns daemon Thread + asyncio.run()"]
    end

    subgraph MCPServer["In-Process FastMCP Server (server/rag/mcp_servers/gcal_server.py)"]
        FastMCP["FastMCP('aura-google-calendar', instructions=load_calendar_mcp_system_prompt())"]
        T1["@mcp.tool() calendar_status(erp_id)"]
        T2["@mcp.tool() preview_timetable_sync(erp_id)"]
        T3["@mcp.tool() sync_timetable_to_calendar(erp_id)"]
        T4["@mcp.tool() unsync_timetable_from_calendar(erp_id)"]
        Stdio["main(): mcp.run(transport='stdio') (for external MCP hosts only)"]
    end

    subgraph Core["Shared Calendar Facade (google_calendar/timetable_sync.py)"]
        Facade["status() / preview() / apply(async_mode=False) / unsync()"]
        Vault["token_vault.py (SQLite + Fernet)"]
        Writer["writer.py (/batch/calendar/v3)"]
    end

    Run --> Disc
    Disc -->|"1st call: _list_mcp_tools()"| Bridge
    Bridge -->|"await gcal_server.mcp.list_tools()"| FastMCP
    Disc --> PubSchema
    Run --> Handler -->|"call_tool(name, {erp_id})"| Bridge
    Bridge -->|"await gcal_server.mcp.call_tool()"| FastMCP
    FastMCP --> T1 & T2 & T3 & T4
    T1 & T2 & T3 & T4 --> Facade
    Facade --> Vault & Writer
```

### 22.4 Diagram 4 — Calendar Agent + MCP End-to-End Integration Sequence

```mermaid
sequenceDiagram
    actor Student
    participant UI as Chat UI (use-aura-chat.ts)
    participant BFF as Next.js (/api/chat)
    participant ChatAPI as FastAPI (/chat/stream)
    participant Graph as AuraChatGraph
    participant Agent as TimetableAgent
    participant MCPC as calendar_mcp_client
    participant MCPS as gcal_server.FastMCP
    participant Sync as timetable_sync + writer

    Student->>UI: "sync my google calendar"
    UI->>BFF: POST /api/chat
    BFF->>ChatAPI: POST /chat/stream (Bearer Internal JWT)
    ChatAPI->>Graph: ask(question, identity, request_context)
    Graph->>Graph: _n_safety_guardrail & _n_wellness_check (bypassed via low-risk / workflow checks)
    Graph->>Graph: _n_timetable_read (skipped for calendar workflow)
    Graph->>Agent: _n_personal_tools -> run(..., tool_scope="personal_actions")
    Agent->>Agent: _required_calendar_tool() -> "sync_timetable_to_calendar"
    Agent->>MCPC: _run_calendar_tool() -> tool.handler(identity)
    MCPC->>MCPC: _make_handler injects identity["erp_id"]
    MCPC->>MCPS: Thread + asyncio.run(mcp.call_tool("sync_timetable_to_calendar", {"erp_id"}))
    MCPS->>Sync: timetable_sync.apply({"role":"student","erp_id"}, async_mode=False)
    alt Calendar not linked or missing write scope
        Sync-->>Agent: {"status": "calendar_not_connected"}
        Agent-->>Graph: answer + action_required={type:"connect_required", connect_path:"/settings/calendar"}
    else Linked with calendar.events
        Sync-->>Agent: {"status": "synced", created, updated, removed}
        Agent-->>Graph: _phrase_calendar_result() ("Done — your timetable is synced...")
    end
    Graph-->>ChatAPI: result dict (is_personal_data=True)
    ChatAPI-->>BFF: SSE text-delta + personal-data-flag + [calendar-action] + quota + [DONE]
    BFF-->>UI: Relayed SSE stream
```

### 22.5 Diagram 5 — Event Creation / Timetable Sync & Batch Upsert Flow

```mermaid
flowchart TD
    Trigger["Trigger: POST /calendar/timetable/sync (async_mode=True) OR MCP sync_timetable_to_calendar (async_mode=False) OR timetable edit resync_if_linked"]
    Check{"is_linked(erp_id) and has_write_scope(erp_id)?"}
    NotConn["Return calendar_not_connected"]
    Eff["service.get_effective_timetable(identity) -> slots[]"]
    Mode{"async_mode?"}
    Enqueue["sync_job.enqueue_sync() -> HTTP 202 {job_id} + ThreadPoolExecutor(4)"]
    SyncTT["writer.sync_timetable(erp_id, slots, scope, subject_code)"]
    Prefs["Load prefs (calendar_id, exam_calendar_id, tz, reminders, policy) + get_valid_access_token()"]
    Filter["_filter_slots(slots, scope, tz) + get_synced_event_map(erp_id)"]
    Loop["For each slot: compute slot_hash(slot) & target_cal (exam_cal_id if exam)"]
    InMap{"slot_key in existing?"}
    Changed{"slots_changed() and policy != 'skip'?"}
    Skip["skipped += 1"]
    PatchOp["Queue PATCH /calendars/{target_cal}/events/{event_id}"]
    PostOp["Queue POST /calendars/{target_cal}/events"]
    Batch["Chunk <=50 ops -> _batch_upsert() via with_backoff -> POST /batch/calendar/v3"]
    Parse["Parse multipart/mixed response"]
    OK["record_synced_event(erp_id, key, gid, hash)"]
    Op404["Update 404 -> direct POST recreate on meta['target_cal']"]
    Fail["Append to errors & failed_slots -> enqueue_failed_slots() (async job)"]
    Stale["If scope=='full': DELETE stale keys on cal_id -> forget_synced_event()"]

    Trigger --> Check
    Check -->|No| NotConn
    Check -->|Yes| Eff --> Mode
    Mode -->|True| Enqueue --> SyncTT
    Mode -->|False| SyncTT
    SyncTT --> Prefs --> Filter --> Loop --> InMap
    InMap -->|Yes| Changed
    Changed -->|No| Skip
    Changed -->|Yes| PatchOp --> Batch
    InMap -->|No| PostOp --> Batch
    Batch --> Parse
    Parse -->|200/201/204| OK
    Parse -->|Update 404| Op404
    Parse -->|Error / Batch Fail| Fail
    OK & Op404 & Fail --> Stale
```

### 22.6 Diagram 6 — Timetable & Event Retrieval Flow

```mermaid
sequenceDiagram
    actor User
    participant Dash as Dashboard (StudentAcademicDashboard / Legacy ui/faculty-dashboard.tsx)
    participant BFF as Next.js (/api/timetable/me, /api/calendar/meetings)
    participant API as FastAPI (timetable_routes.py, calendar_routes.py)
    participant Chat as Chat Graph (_n_timetable_read -> TimetableAgent)
    participant TT as timetable/service.py
    participant GCal as meetings_service / client.py

    Note over User,GCal: Path A — Dashboard Direct Retrieval
    User->>Dash: Open /dashboard
    Dash->>BFF: GET /api/timetable/me
    BFF->>API: GET /timetable/me (Bearer JWT)
    alt role == "student" (StudentAcademicDashboard -> TimetableCard)
        API->>TT: get_effective_timetable(identity) -> PG master + electives + overrides
    else role == "faculty" (legacy ui/faculty-dashboard.tsx; active chat-ui/FacultyDashboard.tsx uses static prompt shortcuts)
        API->>TT: get_faculty_timetable(identity) -> PG master by faculty_initials
        Dash->>BFF: GET /api/calendar/meetings?date=YYYY-MM-DD (legacy ui/faculty-dashboard.tsx only)
        BFF->>API: GET /calendar/meetings?date=YYYY-MM-DD
        API->>GCal: get_my_meetings(erp_id, date) -> Google Events (is_busy=True)
    end
    API-->>BFF: Schedule / Meetings JSON
    BFF-->>Dash: Merged classes (+ meetings in legacy faculty UI)

    Note over User,GCal: Path B — Conversational Retrieval
    User->>Chat: "am I free Friday 2-4pm?" / "timetable for BTech ICT sem 3 sec A"
    Chat->>Chat: _n_timetable_read matches own or cohort pattern
    Chat->>TT: TimetableAgent -> check_my_schedule / get_my_timetable / get_cohort_timetable / get_my_teaching_schedule
    TT-->>Chat: Computed JSON rows / free-busy conflicts
    Chat-->>User: Grounded answer (is_personal_data=True for personal scope)
```

### 22.7 Diagram 7 — Authentication & Google Calendar OAuth Flow

```mermaid
sequenceDiagram
    actor User
    participant Browser as Browser (/settings/calendar or Chat CTA)
    participant NextAuth as NextAuth (/api/auth/*)
    participant BFF as Next.js (/api/calendar/connect)
    participant IDRoute as FastAPI (/internal/resolve-identity)
    participant CalRoute as FastAPI (/calendar/connect & /callback)
    participant Google as Google OAuth2
    participant Vault as SQLite Token Vault (Fernet)

    User->>NextAuth: Sign in with @dau.ac.in Google SSO
    NextAuth->>IDRoute: GET /internal/resolve-identity?email=... (X-Internal-Secret)
    IDRoute-->>NextAuth: {erp_id, role, department, cohort, faculty_initials}
    NextAuth-->>Browser: 30-day httpOnly Session Cookie (refreshed every 60s)

    User->>Browser: Click "Connect Google Calendar"
    Browser->>BFF: GET /api/calendar/connect?return_to=...
    BFF->>CalRoute: GET /calendar/connect (Bearer HS256 Internal JWT)
    CalRoute->>CalRoute: Sign 10m state JWT (iss=aura-api, aud=aura-gcal-oauth, erp_id, role, return_to)
    CalRoute-->>BFF: {"url": "https://accounts.google.com/o/oauth2/v2/auth?..."}
    BFF-->>Browser: {"url": "https://accounts.google.com/o/oauth2/v2/auth?..."}
    Browser->>Google: Navigate to Consent Screen (calendar.events or calendar.readonly)
    Google-->>CalRoute: 302 Callback /backend/calendar/callback?code=...&state=...
    CalRoute->>CalRoute: Verify state JWT (exp required, typ, iss, aud)
    CalRoute->>Google: POST /token (exchange code for access_token + refresh_token)
    CalRoute->>Vault: store_tokens() (Fernet-encrypted blob in gcal_tokens)
    CalRoute->>Google: GET /calendars/primary (auto-detect timezone)
    CalRoute-->>Browser: 307 Redirect {PROD_FRONTEND_ORIGIN}{return_to}?calendar=connected
    Browser->>BFF: useGoogleCalendarSync detects ?calendar=connected -> POST /api/calendar/timetable/sync
    BFF->>CalRoute: POST /calendar/timetable/sync (Bearer HS256 Internal JWT) -> 202 Queued
```

### 22.8 Diagram 8 — Error Handling, Retry Queue, DLQ & Degraded Fallback Flow

```mermaid
flowchart TD
    subgraph SyncErrors["Google Calendar Write / Sync Error Handling"]
        Call["Google API Call (writer.py / retry_queue.py)"]
        Backoff["retry.with_backoff(max_attempts=4, base_delay=1s)"]
        Retryable{"429, 5xx, 403 rateLimitExceeded, or Network Error?"}
        Wait["Sleep Retry-After or random(0, min(2^attempt, 64))"]
        Perm["Non-retryable (400/401/404) -> immediate raise / handle 404"]
        Exhaust["MaxRetriesExceeded"]
        JobFail["sync_job.py: enqueue_failed_slots() -> gcal_retry_queue (intervals 2,8,30,120m)"]
        Worker["retry_queue._process_due_retries() (60s daemon poll)"]
        DLQCheck{"attempt >= MAX_ATTEMPTS (4)?"}
        MoveDLQ["Move row to gcal_dlq (manual ops investigation)"]
        Success["record_synced_event() + delete from gcal_retry_queue"]
    end

    subgraph ChatFallbacks["Chat Agent & MCP Degraded Fallbacks"]
        MCPDisc["calendar_mcp_tools()"]
        FlagOff{"AURA_CALENDAR_SYNC_ENABLED == false?"}
        Unavail["Return CALENDAR_UNAVAILABLE / HTTP 503"]
        DiscFail["Discovery failure -> [] (cached in _discovered)"]
        MCPToolCall["MCP Tool Call (gcal_server -> timetable_sync)"]
        NotLinked["status='calendar_not_connected' -> ConnectCalendarCard CTA"]
        LLMGate["TimetableAgent.run() (no tool_calls)"]
        NoTool["used_tools=False -> Graph discards prose & falls through"]
        NodeErr["AuraChatGraph (_n_timetable_read / _n_personal_tools exception)"]
        GraphCatch["Graph node exception (AURA-GRAPH-003/004) -> degrade to RAG / personal_data"]
    end

    Call --> Backoff --> Retryable
    Retryable -->|Yes| Wait --> Call
    Retryable -->|No| Perm
    Backoff -->|All 4 fail| Exhaust --> JobFail --> Worker --> DLQCheck
    DLQCheck -->|No| Worker
    DLQCheck -->|Yes| MoveDLQ
    Worker -->|200/201| Success

    MCPDisc --> FlagOff
    FlagOff -->|Yes| Unavail
    FlagOff -->|No| DiscFail
    MCPToolCall --> NotLinked
    LLMGate --> NoTool
    NodeErr --> GraphCatch
```

### 22.9 Diagram 9 — MCP Tool Execution & `CallToolResult` Serialization Sequence

```mermaid
sequenceDiagram
    participant Agent as TimetableAgent (agent.py)
    participant MCPC as calendar_mcp_client.py
    participant Thread as Worker Thread (asyncio.run)
    participant FastMCP as gcal_server.mcp (FastMCP)
    participant Sync as timetable_sync.py

    Note over Agent,FastMCP: Phase 1 — Lazy Tool Discovery & Schema Sanitization (First Call)
    Agent->>MCPC: calendar_mcp_tools_for_role("student")
    alt _discovered is None and calendar_sync_enabled()
        MCPC->>Thread: _run(_list_mcp_tools)
        Thread->>FastMCP: await gcal_server.mcp.list_tools()
        FastMCP-->>Thread: 4 MCP Tools (inputSchema includes erp_id)
        MCPC->>MCPC: _public_schema() strips erp_id & title -> caches in _discovered
    end
    MCPC-->>Agent: List of student Tool objects

    Note over Agent,Sync: Phase 2 — Invocation & Trust-Boundary Injection
    alt Deterministic Gate (_required_calendar_tool)
        Agent->>MCPC: _run_calendar_tool -> tool.handler(identity)
    else LLM Tool Call (preview_timetable_sync / calendar_status only)
        Agent->>MCPC: tool.handler(identity, request_context=..., **llm_args)
    end
    MCPC->>MCPC: _make_handler pops erp_id & request_context; injects identity["erp_id"]
    MCPC->>Thread: _run(lambda: _call_mcp_tool(name, {"erp_id": erp_id, **kwargs}))
    Thread->>FastMCP: await gcal_server.mcp.call_tool(name, {"erp_id": erp_id})
    FastMCP->>Sync: status / preview / apply(async_mode=False) / unsync
    Sync-->>FastMCP: Python dict result
    FastMCP-->>Thread: CallToolResult(content=[TextContent(json)], structured_content=None, is_error=bool)
    Thread-->>MCPC: _parse_result(name, result) -> json.loads(text) or {"error": ...}
    MCPC-->>Agent: Grounded dict result
```

---

## 23. File Dependency Mapping

| File Path | Direct Imports (Key) | Downstream Dependencies | Upstream Callers |
|---|---|---|---|
| `server/api/api.py` | `api.auth`, `api.deps`, `api.routes.*`, `pipeline.google_calendar`, `pipeline.timetable.notifier` | All FastAPI routers, `notifier.start_scheduler()`, `google_calendar.scheduler.start_scheduler()` | `server/Dockerfile`, `server/Dockerfile.render`, `uvicorn api.api:app` |
| `server/api/app.py` | `api.deps`, `api.routes.*`, `api.middleware.*` | FastAPI routers + latency/security middleware (omits schedulers) | Secondary app factory (`create_app()`) |
| `server/api/auth.py` | `jwt`, `fastapi.security.HTTPBearer` | `INTERNAL_JWT_SECRET` verification | All protected routes (`calendar_routes`, `timetable_routes`, `chat_routes`) |
| `server/api/routes/calendar_routes.py` | `api.auth`, `pipeline.google_calendar.*`, `erp_connector` | `token_vault`, `timetable_sync`, `writer`, `revoke`, `sync_status`, `audit_log`, `slot_service`, `meetings_service`, `ERPConnector` | `api.py`, `app.py`, Next.js `/api/calendar/*` |
| `server/api/routes/timetable_routes.py` | `db.connection`, `api.auth`, `pipeline.timetable.service`, `pipeline.google_calendar.timetable_sync` | `service`, `timetable_sync.resync_if_linked`, Postgres `push_subscriptions` & `user_identity_map` | `api.py`, `app.py`, Next.js `/api/timetable/*`, `/api/push/*`, `/api/profile/*` |
| `server/api/routes/chat_routes.py` | `api.auth`, `api.deps`, `api.schemas`, `pipeline.memory.*`, `pipeline.rate_limiter`, `pipeline.user_llm_keys`, `access_control` | `get_aura().ask()`, `ConversationMemory`, `UserMemoryStore`, `ResponseCache` | `api.py`, `app.py`, `aura/app/api/chat/route.ts` |
| `server/api/routes/identity_routes.py` | `db.connection`, `api.academic_scope_persist`, `pipeline.india_time`, `faculty_emails.json`, `faculty_initials.json` | Postgres `user_identity_map` + academic scope tables | `aura/lib/auth/options.ts`, `timetable/service.py` (`_infer_role_and_cohort`) |
| `server/rag/pipeline/aura_chat_graph.py` | `langgraph`, `pipeline.timetable.agent`, `pipeline.google_calendar`, `pipeline.retrieval.*`, `pipeline.generation.*`, `erp_connector`, `access_control`, `personal_query_classifier` | `TimetableAgent`, `RetrievalPipeline`, `AnswerGenerator`, `QueryGuardrail`, `WellnessGuardrail`, `ERPConnector` | `server/rag/rag.py` (`AURA.chatbot`) |
| `server/rag/pipeline/timetable/agent.py` | `InferenceRouter`, `prompt_loader`, `tool_registry`, `calendar_mcp_client`, `personal_query_classifier` | `TOOL_REGISTRY`, `calendar_mcp_registry()`, `InferenceRouter.call_with_rotation` | `aura_chat_graph.py` (`_n_timetable_read`, `_n_personal_tools`) |
| `server/rag/pipeline/timetable/tool_registry.py` | `pipeline.timetable.service`, `pipeline.google_calendar.timetable_sync` | `service.*`, `timetable_sync.resync_if_linked` | `timetable/agent.py` |
| `server/rag/pipeline/timetable/calendar_mcp_client.py` | `mcp_servers.gcal_server`, `timetable.service`, `timetable.tool_registry`, `google_calendar.calendar_sync_enabled` | `gcal_server.mcp` (`list_tools`, `call_tool`) | `timetable/agent.py`, `test_calendar_mcp_client.py` |
| `server/rag/mcp_servers/gcal_server.py` | `mcp.server.FastMCP`, `pipeline.google_calendar.timetable_sync`, `pipeline.prompt_loader` | `timetable_sync`, `calendar_mcp_system_prompt.md` | `calendar_mcp_client.py` (in-process), external MCP stdio hosts (`main()`) |
| `server/rag/pipeline/timetable/service.py` | `db.connection`, `api.routes.identity_routes._infer_role_and_cohort` | Postgres `timetable_master`, `timetable_overrides`, `student_elective_selections`, `user_identity_map` | `timetable_routes.py`, `tool_registry.py`, `timetable_sync.py`, `notifier.py`, `scheduler.py` |
| `server/rag/pipeline/timetable/notifier.py` | `db.connection`, `pipeline.redis_client`, `timetable.service`, `pywebpush` | Postgres `push_subscriptions` & `notification_log`, Redis, Web Push endpoints | `api.py` (`start_scheduler` / `stop_scheduler`) |
| `server/rag/pipeline/google_calendar/timetable_sync.py` | `token_vault`, `timetable.service`, `writer`, `sync_job` | `writer.sync_timetable`, `writer.unsync_all`, `sync_job.enqueue_sync`, `service.get_effective_timetable` | `calendar_routes.py`, `timetable_routes.py`, `tool_registry.py`, `gcal_server.py` |
| `server/rag/pipeline/google_calendar/writer.py` | `client`, `token_vault`, `change_detector`, `retry`, `requests` | Google Calendar v3 `/batch/calendar/v3` & `/events`, `token_vault` | `timetable_sync.py`, `sync_job.py`, `retry_queue.py`, `calendar_routes.py` (`unsync_all`) |
| `server/rag/pipeline/google_calendar/token_vault.py` | `sqlite3`, `cryptography.fernet.Fernet` | SQLite file (`GOOGLE_CALENDAR_VAULT_DB`) | `client.py`, `writer.py`, `timetable_sync.py`, `retry_queue.py`, `revoke.py`, `scheduler.py`, `slot_service.py`, `meetings_service.py`, `calendar_routes.py` |
| `server/rag/pipeline/google_calendar/client.py` | `token_vault`, `requests` | `https://oauth2.googleapis.com/token`, `/calendars/primary/events` | `writer.py`, `slot_service.py`, `meetings_service.py`, `retry_queue.py`, `calendar_routes.py` |
| `server/rag/pipeline/google_calendar/sync_job.py` | `writer`, `sync_status`, `audit_log`, `retry_queue` | `ThreadPoolExecutor(4)`, `gcal_sync_jobs`, `gcal_audit_log`, `gcal_retry_queue` | `timetable_sync.py`, `scheduler.py` |
| `server/rag/pipeline/google_calendar/retry_queue.py` | `client`, `token_vault`, `writer`, `retry` | `gcal_retry_queue`, `gcal_dlq`, Google `/events` POST | `sync_job.py`, `scheduler.py` |
| `server/rag/pipeline/google_calendar/scheduler.py` | `token_vault`, `timetable.service`, `sync_job`, `retry_queue`, `db.connection` | Nightly `threading.Timer` + `start_retry_worker()` | `api.py` (`_start_timetable_scheduler`) |
| `aura/app/api/calendar/*` | `next-auth`, `@/lib/auth/options`, `@/lib/auth/internal-jwt`, `@/lib/api/backend` | FastAPI `/calendar/*` | `use-google-calendar-sync.ts`, `use-calendar-sync-status.ts`, `aura/components/ui/faculty-dashboard.tsx` |
| `aura/app/api/timetable/*`, `push/*`, `profile/*` | `next-auth`, `zod`, `@/lib/auth/internal-jwt`, `@/lib/api/backend` | FastAPI `/timetable/*`, `/push/*`, `/profile/*` | `use-timetable.ts`, `use-timetable-editor.ts`, `use-electives.ts`, `use-push-notifications.ts`, `TimetableSetupCard.tsx` |
| `aura/hooks/use-aura-chat.ts` | `@/lib/chat-types`, `@/lib/chat-history`, `calendar-sync-presentation.ts`, `@/lib/auth-client` | `/api/chat`, `/api/memory`, `/api/auth/history`, `aura:timetable-changed` event | Chat UI pages/components |
| `aura/components/features/chat-ui/Message.tsx` | `TimetableSyncCard`, `TimetableSyncConfirmationCard`, `CalendarConfirmationCard`, `useGoogleCalendarSync` | `/api/calendar/*`, `useCalendarSyncStatus` | `MessageList.tsx` |

---

## 24. Issues and Improvement Recommendations *(Updated with Wave 4–5 & Phase 1 Resolutions)*

> [!NOTE]
> The findings below record the pre-Phase-1 static audit alongside their updated resolution status on branch `meet/calendar-phase1` (`AURA_CALENDAR_PHASE_1_IMPLEMENTATION_REPORT.md` details all Phase 1 implementations and verified test results).

| Audit Item # | Resolution Status (`meet/calendar-phase1`) | Where Resolved / Remaining Note |
|---|---|---|
| **#1 Vault DB path mismatch & permissions** | **Resolved (Wave 5 + Phase 1)** | `token_vault.py` (`DEFAULT_VAULT_DB=/var/lib/aura/google_calendar_vault.db`, non-destructive legacy migration, `0o700`/`0o600` chmod, SQLite busy retries, Postgres support via `020`). |
| **#2 Multi-worker Gunicorn schedulers & retry races** | **Resolved (Wave 5 + Phase 1)** | Atomic `_claim_due_retry`, Redis/`gcal_scheduler_claims`/PG advisory lease in `scheduler.py`, atomic `notification_log` claim in `notifier.py`, `AURA_SCHEDULER_ENABLED`, clean `stop_scheduler()`/`shutdown_executor()`. |
| **#3 `current_lab_group` omitted in chat/MCP/scheduler** | **Resolved (Wave 4–5 + Phase 1)** | Propagated across `aura/app/api/chat/route.ts` -> `aura_chat_graph.py` -> `service.py` + explicit missing `lab_group` visibility. |
| **#4 `retry_queue` always POSTs, drops ops/exams/DLQ** | **Resolved (Wave 5 + Phase 1)** | Preserves `create`/`update`/`delete`/`move`, checks `aura_slot_key` remotely before `POST`, routes permanent errors (`401`/`403`/`invalid_grant`/`CalendarVaultError`) straight to `gcal_dlq`, honors `Retry-After` + jitter. |
| **#5 Exam calendar cleanup & stale deletion** | **Resolved (Wave 5 + Phase 1)** | `calendar_id` tracked on `gcal_synced_events`; failed deletes enqueue `delete`/`move` retry ops. |
| **#6 `GET /calendar/calendars` scope mismatch** | **Resolved (Phase 1 — Structured `403`)** | Returns structured HTTP `403 insufficient_scope` without widening student OAuth consent unless multi-calendar UI is enabled in Phase 2. |
| **#7 `calendar_mcp_client._discovered` cache lock-in** | **Resolved (Phase 1)** | Failures keep `_discovered=None` for automatic recovery; empty tools TTL=`60s`; `_run()` enforces timeout. |
| **#8 Nightly scheduler unconfigured cohort fallback** | **Resolved (Wave 5)** | Skips incomplete cohorts (`yr`/`sem`/`sec` missing). |
| **#9 Unguarded `unsync_all()` blocking disconnect** | **Resolved (Wave 5 + Phase 1)** | Idempotent disconnect isolates remote/revocation exceptions and unlinks cleanly. |
| **#10 `sync_policy="merge"` silent overwrite** | **Resolved (Phase 1)** | Tracks `etag`, sends batch `If-Match`, reconciles HTTP `412` preserving manual Google edits. |
| **#11 `api/app.py` omits startup schedulers** | **Resolved (Phase 1)** | Consolidated shared `start_background_services()` / `stop_background_services()` in `api/deps.py`. |
| **#12 Unimplemented Phase-4 & Missing Frontend Surfaces** | **Deferred to Phase 2** | `gcal_webhook_channels` Watch API + multi-calendar preferences UI scoped for Phase 2. |
| **#13 `useGoogleCalendarSync` `202` poll & disconnect errors** | **Resolved (Wave 4 + Phase 1)** | Polls `job_id`, distinguishes `queued`/`running`/`failed`, preserves `"connected"` on disconnect error. |
| **#14 Elective/cohort `resync_if_linked` & `_find_master_id`** | **Resolved (Wave 4 + Phase 1)** | Wired `_safe_resync_if_linked` in `tool_registry.py` (`save_my_elective_selections` & `set_my_cohort`). |
| **#15 `toCalendarSyncAction` overlap with `calendar-action` SSE** | **Resolved (Phase 1)** | `hasStructuredCalendarAction` guarantees SSE `calendar-action` strict precedence in `use-aura-chat.ts`. |
| **#16 Import-time env vars / `MultiFernet` / chmod** | **Resolved (Wave 4–5 + Phase 1)** | Lazy env resolution, `MultiFernet` rotation + `CalendarVaultError`, unified `token_vault` SQLite/PG access. |
| **#17 Raw exception strings in read/list routes** | **Resolved (Phase 1)** | Sanitized error responses across `calendar_routes.py`, `slot_service.py`, `meetings_service.py`, `timetable_sync.py`, `sync_job.py`, `writer.py`. |
| **#18 `test_write_tool_removal.py` CI exclusion & scope** | **Partially Resolved** | Executed cleanly (`2/2` pass) in local/Phase 1 sweeps; `ci.yml` left unchanged per minimal-diff policy. |
| **#19–#20 Legacy card / duplicate schemas in `api.py`** | **Open Low Priority (Non-Phase-1)** | Left untouched outside Calendar/MCP Phase 1 bugfix scope. |
| **#21 Stale `PENDING`/`RUNNING` job crash hang** | **Resolved (Phase 1)** | Added `touch_job()` heartbeat, startup `recover_stale_jobs()` + audit logging, and read-time stale checks on `get_job`/`get_latest_job`. |

*(Original detailed pre-Phase-1 audit findings retained below for historical traceability.)*

### Critical
1. **Container Ephemerality & `GOOGLE_CALENDAR_VAULT_DB` Default Path Mismatch**
   - *Evidence*: `token_vault.py:68`, `sync_status.py:30`, and `audit_log.py:32` default to `/var/lib/aura/gcal_tokens.db`, whereas `server/rag/.env.example:46` and `.github/deploy/docker-compose.prod.yml:103` / `node1/docker-compose.yml:128` set `GOOGLE_CALENDAR_VAULT_DB=/var/lib/aura/google_calendar_vault.db`. Moreover, `sync_status.py:30` and `audit_log.py:32` evaluate `os.environ.get(...)` at **module import time**, whereas `token_vault.py:68` reads it lazily inside `_connect()`. On Render (`render.yaml`), there is no persistent volume mount for `/var/lib/aura`.
   - *Impact*: If `GOOGLE_CALENDAR_VAULT_DB` is loaded after `sync_status`/`audit_log` are imported, jobs and audit logs write to `gcal_tokens.db` while tokens write to `google_calendar_vault.db`; on ephemeral containers, all OAuth tokens and event IDs are lost on restart.
   - *Recommendation*: Standardize one filename, resolve `_DB_PATH` lazily via a shared `token_vault._db_path()` helper in `sync_status.py` and `audit_log.py`, and migrate OAuth tokens/jobs/audit logs to PostgreSQL for multi-instance or ephemeral deployments.

### High
2. **Multi-Worker Gunicorn Duplicates Background Schedulers & Thread Pools**
   - *Evidence*: `server/Dockerfile:56` runs Gunicorn with `--workers ${WEB_CONCURRENCY:-2}` (`4` in `.env.node1.example`). Each worker runs `api.py`'s `@app.on_event("startup")`, spawning its own `notifier.start_scheduler()` loop, `google_calendar.scheduler.start_scheduler()` nightly `threading.Timer`, `gcal-retry-worker` daemon thread, and `ThreadPoolExecutor(max_workers=4)`.
   - *Impact*: `N` workers simultaneously poll `gcal_retry_queue` without row locking (`SELECT ... LIMIT 50` followed by individual deletes/updates), risking duplicate Google Calendar event creations, `N` nightly sync triggers, and cross-worker `sqlite3.OperationalError: database is locked` contention.
   - *Recommendation*: Run schedulers/workers in a dedicated single-replica worker process or guard queue polling with `BEGIN IMMEDIATE` / PostgreSQL `FOR UPDATE SKIP LOCKED`.
3. **`current_lab_group` Omitted Across Chat, MCP, Nightly Sync, and Push Reminders**
   - *Evidence*: `aura_chat_graph.py:941-945` (`_timetable_read_single`) and `1099-1103` (`_personal_tools_single`) construct `identity_payload = {"erp_id": identity.erp_id, "role": ..., "dept": ...}` without `current_lab_group` (while `SimpleIdentity` in `aura_chat_graph.py:200-226` omits `current_lab_group`/`current_sec` and `aura/app/api/chat/route.ts:159-164` omits `currentLabGroup` from the chat JWT). Similarly, `gcal_server.py:31` (`_identity(erp_id)`), `scheduler.py:85-91` (`_CohortLookup`), and `service.find_slots_starting_in` (`service.py:730-748`, used by `notifier.py`) omit `current_lab_group`. Meanwhile, `service.py:533` reads `lab_group = _field(identity, "current_lab_group")` without falling back to `user_identity_map`, and `get_master_rows` (`service.py:405`) filters `AND (lab_group IS NULL OR lab_group = '' OR lab_group = %s)` with `lab_group or ""`.
   - *Impact*: Students with a configured lab group (`G1`/`G2`) have their lab-group-specific lab sessions silently excluded/omitted in chat replies, MCP syncs, nightly auto-syncs, and 10-minute Web Push reminders—diverging from REST `GET /timetable/me`.
   - *Recommendation*: Forward `currentLabGroup` in `/api/chat` JWT and `SimpleIdentity`/`identity_payload`, and have `service.get_effective_timetable` fall back to `user_identity_map.current_lab_group` when missing on `identity`.
4. **`retry_queue._process_due_retries()` Always POSTs, Ignores `exam_calendar_id`, Drops Holidays, Retries Unlinked Accounts, and Lacks `UNIQUE` Constraint**
   - *Evidence*: `retry_queue.py:144-154` uses `prefs.get("calendar_id", "primary")`, passes `holidays=[]`, unconditionally calls `requests.post(_EVENTS_URL...)` even if the failed op was an `update` (`PATCH`) or an `exam` slot meant for `exam_calendar_id`, and catches `CalendarNotLinked` generically at line `163` (retrying 4 times over ~160 minutes if the user disconnected). Also `token_vault.py:122-131` creates `gcal_retry_queue` without `UNIQUE(erp_id, slot_key)` while `retry_queue.py:78` relies on `ON CONFLICT DO NOTHING`.
   - *Impact*: Retried updates create duplicate Google Calendar events, exam events land in the primary calendar, and duplicate retry rows can accumulate.
   - *Recommendation*: Store `action` (`create`/`update`), `event_id`, and `target_cal` in `gcal_retry_queue.payload`, dispatch `PATCH` when `event_id` is present, fail fast on `CalendarNotLinked`, and add `UNIQUE(erp_id, slot_key)` to `gcal_retry_queue`.
5. **`writer.unsync_all` and Stale Deletion Ignore `exam_calendar_id`**
   - *Evidence*: `writer.py:544` deletes stale events only from `cal_id`; `writer.unsync_all` (`writer.py:588`) only reads `prefs.get("calendar_id", "primary")`.
   - *Impact*: Exam events written to a separate `exam_calendar_id` receive `404` during stale cleanup or remain orphaned on the exam calendar after unsync/disconnect.
   - *Recommendation*: Persist `calendar_id` per row in `gcal_synced_events` so stale deletion and `unsync_all` always target the calendar where the event was actually created.
6. **`GET /calendar/calendars` Scope Mismatch (`calendarList` vs `calendar.events`)**
   - *Evidence*: `calendar_routes.py:227` requests `calendar.events` for students, whereas `calendar_routes.py:493` calls `GET https://www.googleapis.com/calendar/v3/users/me/calendarList`.
   - *Impact*: Google Calendar API requires `calendar.readonly` or `calendar` scope for `calendarList`; calling it with `calendar.events` only triggers `403 insufficientPermissions` (mapped to HTTP `502`).
   - *Recommendation*: Include `https://www.googleapis.com/auth/calendar.calendarlist.readonly` (or `calendar.readonly`) alongside `calendar.events` in student OAuth consent if multi-calendar selection is enabled.
7. **`calendar_mcp_client._discovered` Empty-Cache Lock-In**
   - *Evidence*: `calendar_mcp_client.py:171-176` caches `_discovered = _build_tools()` once `_discovered is None`. If `_list_mcp_tools()` fails once, `_build_tools()` returns `[]`, permanently disabling MCP tools until process restart.
   - *Recommendation*: Only cache `_discovered` when `_build_tools()` succeeds (or distinguish transient failure from empty result).
8. **Nightly Scheduler Defaults Unconfigured Students to Year 1 / Sem 1 / Sec A (`scheduler.py`)**
   - *Evidence*: `scheduler.py:88-90` constructs `_CohortLookup` using `r.get("current_year") or 1`, `r.get("current_sem") or 1`, `r.get("current_sec") or "A"`.
   - *Impact*: Any student who linked Google Calendar with `write` scope before completing cohort setup (`NULL` columns in `user_identity_map`) silently receives Year 1 Sem 1 Section A classes synced onto their Google Calendar at 02:00 UTC.
   - *Recommendation*: Skip nightly auto-sync unless all three of `current_year`, `current_sem`, and `current_sec` are non-null/configured.
9. **Unguarded `unsync_all()` Blocks `DELETE /calendar/disconnect` When Token Already Revoked**
   - *Evidence*: `calendar_routes.py:338-346` calls `unsync_all(erp_id)` directly before `revoke_oauth_token` and `unlink_calendar` with no `try/except`.
   - *Impact*: If the student revoked AURA's access in their Google Account settings (or refresh fails with `400 invalid_grant`), `unsync_all()` raises an unhandled `requests.HTTPError`, returning `500` and preventing `unlink_calendar()` from clearing the broken token locally.
   - *Recommendation*: Wrap `unsync_all(erp_id)` in `try/except` inside `disconnect_calendar()` so local revocation/unlink always succeeds.

### Medium
10. **`sync_policy="merge"` Silently Behaves Identically to `"overwrite"`**
    - *Evidence*: `calendar_routes.py:110` validates `sync_policy` as `^(overwrite|merge|skip)$`, but `writer.py:433` only checks `if policy == "skip":`. No Google `etag` check is implemented.
    - *Recommendation*: Implement `If-Match` / `etag` checking for `"merge"` or remove `"merge"` from `PreferenceUpdate` validation until implemented.
11. **`api/app.py` Omits Startup Schedulers**
    - *Evidence*: `server/api/api.py:200-215` starts both `timetable.notifier` and `google_calendar.scheduler`, whereas `server/api/app.py` (`create_app()`) omits both in `_lifespan`.
    - *Recommendation*: Align `app.py` `_lifespan` with `api.py` (or consolidate into one entrypoint).
12. **Unimplemented Phase-4 & Missing Frontend Surfaces**
    - *Evidence*: `gcal_webhook_channels` (`token_vault.py:150`) has no Watch API registration, webhook receiver, or renewal worker. Similarly, backend routes `GET/PATCH /calendar/preferences`, `GET /calendar/calendars`, `GET /calendar/audit`, `POST /calendar/timetable/sync/preview`, and `GET /calendar/slots/{faculty_erp_id}` have no Next.js `/api/calendar/*` proxy routes or frontend UI.
13. **`useGoogleCalendarSync` Reads Wrong Shape from `POST /api/calendar/timetable/sync` & Ignores Disconnect Errors**
    - *Evidence*: `use-google-calendar-sync.ts:156-166` calls `POST /api/calendar/timetable/sync`, which returns `202 {"status": "queued", "job_id": "..."}`, and sets `lastSync` directly from it—leaving `created`/`updated`/`removed` undefined on `/settings/calendar` instead of polling `GET /api/calendar/timetable/sync`. Also `disconnect()` (`lines 194-196`) sets `"not_connected"` without checking `res.ok`.
    - *Recommendation*: Poll `/api/calendar/timetable/sync` after `POST` succeeds and handle non-ok responses in `disconnect()`.
14. **Elective & Cohort Updates Do Not Trigger `resync_if_linked` (and `_find_master_id` Misses Electives/Lab Groups)**
    - *Evidence*: `timetable_routes.py` (`post_electives`, `post_cohort_profile`) and `tool_registry.py` (`save_my_elective_selections`, `set_my_cohort`) omit `timetable_sync.resync_if_linked(identity)` (unlike `POST/DELETE /timetable/me/changes`). Meanwhile `service._find_master_id()` (`service.py:609`) queries only `(year, sem, sec)` without `dept`/`lab_group` or `year=0` electives, and `GET /profile/cohort-options` (`timetable_routes.py:307`) omits `CURRENT_SEMESTER_LABEL`.
    - *Recommendation*: Trigger `resync_if_linked` after elective/cohort updates, include `get_all_elective_rows` and `lab_group` in `_find_master_id`, and filter `cohort-options` by `CURRENT_SEMESTER_LABEL`.
15. **Client-Side `toCalendarSyncAction` Regex Overlap with `calendar-action` SSE**
    - *Evidence*: `aura/hooks/use-aura-chat.ts:951` evaluates `toCalendarSyncAction(assistantText)` on every `text-delta` chunk. If a backend preview message matches `"This will create or update N recurring weekly events... Confirm to proceed."`, it sets `timetable_sync_confirmation`, which can race with or mask backend SSE `calendar-action` (`confirmation_required`).
16. **`GOOGLE_CALENDAR_SEMESTER_END` Read at Import Time, Missing `MultiFernet`, and Missing `chmod 0o600` in Auxiliary Vault Modules**
    - *Evidence*: `writer.py:50` binds `_SEMESTER_END` at import time; `token_vault._fernet()` only supports one `Fernet` key (unlike `user_llm_keys.py`'s `MultiFernet`); `sync_status.py` and `audit_log.py` omit `os.chmod(..., 0o600)` when creating the SQLite file.
17. **Raw Exception String Exposure in Calendar Read/List Error Paths**
    - *Evidence*: `calendar_routes.py:510` embeds `{exc}` in HTTP `502` `detail`, and `slot_service.py:73` / `meetings_service.py:49` return `f"Could not fetch calendar: {e}"` in JSON `note`.
    - *Recommendation*: Log the raw exception server-side and return sanitized user-facing error messages.
18. **`test_write_tool_removal.py` CI Exclusion & Scope Limitation**
    - *Evidence*: `.github/workflows/ci.yml:215` excludes `test_write_tool_removal.py`, and `GUARDED_DIRS = ("google_calendar",)` only scans `google_calendar/`, not `timetable/` or `mcp_servers/`.

### Low
19. **Legacy `BookingConfirmationCard` & Alternate `aura/components/ui/message.tsx`**
    - *Evidence*: `Message.tsx:200`, `aura/components/ui/message.tsx:217`, and `chat-types.ts:21` retain `"booking"` / `BookingConfirmationCard` artifacts with no backend producer.
20. **Duplicate `ChatRequest` / `UserProfile` / `HistoryTurn` Models in `server/api/api.py`**
    - *Evidence*: `api.py:241-262` redefines outdated copies of models already canonicalized in `server/api/schemas.py`.
21. **Stale `PENDING`/`RUNNING` Jobs After Crash & Unused `mark_cancelled()`**
    - *Evidence*: `sync_job.py:63` rejects syncs if `has_running_job()` sees `PENDING`/`RUNNING` in SQLite; a mid-sync crash never clears the row, and `sync_status.mark_cancelled()` (`sync_status.py:126`) is defined but never called anywhere (including during `DELETE /calendar/disconnect`).

---

## 25. Conclusion and Technical Summary

AURA's Calendar Agent and MCP integration form a tightly scoped, security-conscious subsystem embedded inside the `AuraChatGraph` LangGraph pipeline (`server/rag/pipeline/aura_chat_graph.py`) and backed by both PostgreSQL (cohort master timetables, per-student overrides, elective selections, Web Push subscriptions, and Google Calendar tables `020`–`022`) and an encrypted SQLite Token Vault (`server/rag/pipeline/google_calendar/token_vault.py`, canonical path `/var/lib/aura/google_calendar_vault.db`).

Architecturally, the **Calendar Agent** is implemented by `TimetableAgent` (`server/rag/pipeline/timetable/agent.py`), combining **10 native timetable tools** (`tool_registry.py`) with **4 Google Calendar MCP tools** exposed by `FastMCP("aura-google-calendar")` (`server/rag/mcp_servers/gcal_server.py`) through an **in-process MCP client adapter** (`calendar_mcp_client.py`). Rather than running a separate subprocess over `stdio` at runtime, `calendar_mcp_client.py` bridges synchronous agent execution to `gcal_server.mcp` via a bounded-timeout worker thread + `asyncio.run()`, strips `erp_id` from model-facing JSON schemas, recovers automatically from transient discovery errors, and injects verified JWT identity (`including full cohort & current_lab_group`) at dispatch. Calendar writes remain protected by deterministic confirmation gates and AST write-call invariants (`test_write_tool_removal.py`).

Following Wave 4–5 and Phase 1 hardening on branch `meet/calendar-phase1`, vault paths/encryption (`MultiFernet`), retry idempotency (`create`/`update`/`delete`/`move`, `aura_slot_key` remote duplicate recovery, fast-DLQ), `sync_policy="merge"` (`etag` / `If-Match` + `status="cancelled"` deletion handling), job heartbeat & stale crash recovery (`TIMESTAMPTZ`), cross-worker scheduler leasing (Redis, SQLite `gcal_scheduler_claims`, and PostgreSQL `pg_advisory_xact_lock` + JSONB `detail->>'run'`), `gcal_server` feature flags, sanitized errors, `TimetableAgent` paraphrased-confirmation & Groq follow-up synthesis fallbacks, and frontend `queued`/`running`/`failed` + SSE precedence are implemented and verified across mocked, SQLite, PostgreSQL 18.0, live Groq LLM, and live Google Calendar API v3 integration tests.

---

## 26. Glossary of Important Terms

- **AURA**: Academic University Resource Assistant — DAU's Next.js PWA + FastAPI + LangGraph RAG and timetable/calendar assistant.
- **`AuraChatGraph`**: LangGraph `StateGraph` orchestrator in `server/rag/pipeline/aura_chat_graph.py` managing guardrails, query understanding, timetable/calendar tool nodes, ERP retrieval, and RAG generation.
- **`CALENDAR_UNAVAILABLE`**: Standard user-facing fallback string (`"Google Calendar sync is not available yet. You can still view your timetable in AURA."`) returned when `AURA_CALENDAR_SYNC_ENABLED` is disabled.
- **`calendar_mcp_client`**: In-process MCP adapter (`server/rag/pipeline/timetable/calendar_mcp_client.py`) bridging `TimetableAgent` to `gcal_server.mcp` while enforcing the `erp_id` trust boundary.
- **`erp_id`**: Canonical institutional user identifier (9-digit student roll number, `FAC_<PREFIX>`, or `GUEST_<PREFIX>`) carried in verified NextAuth/Internal JWTs and used as the sole ownership key for all timetable and calendar mutations.
- **`EXDATE`**: RFC 5545 recurrence exception date line generated by `writer._build_exdates()` to exclude university holidays from weekly Google Calendar `RRULE`s.
- **`FastMCP`**: Official MCP Python SDK (`mcp>=1.26,<2`) server class instantiated in `server/rag/mcp_servers/gcal_server.py` to register the 4 `@mcp.tool()` calendar operations.
- **Fernet (`GOOGLE_CALENDAR_VAULT_KEY`)**: Symmetric authenticated encryption (`cryptography.fernet.Fernet`) protecting Google OAuth access and refresh tokens inside SQLite `gcal_tokens.encrypted_blob`.
- **`gcal_dlq` / `gcal_retry_queue`**: SQLite tables backing `retry_queue.py`'s 60-second background daemon worker (`MAX_ATTEMPTS = 4`) for failed Google Calendar slot writes.
- **`Internal JWT`**: Short-lived (15m) HS256 JWT minted by Next.js BFF routes (`aura/lib/auth/internal-jwt.ts`) with `iss="aura-next"`, `aud="aura-api"` and verified by FastAPI `require_identity()`.
- **`multipart/mixed` (`/batch/calendar/v3`)**: Google Calendar batch HTTP endpoint used by `writer._batch_upsert()` to bundle up to 50 `POST`/`PATCH` event operations per network request.
- **`_n_timetable_read` / `_n_personal_tools`**: LangGraph nodes in `AuraChatGraph` that route read-only schedule queries (`SCOPE_PERSONAL` / `SCOPE_PUBLIC_TIMETABLE`) and timetable/calendar actions (`SCOPE_PERSONAL_ACTIONS`) to `TimetableAgent`.
- **`RRULE`**: RFC 5545 recurrence rule (`RRULE:FREQ=WEEKLY;BYDAY=...;UNTIL=...`) bounding synced class events to `GOOGLE_CALENDAR_SEMESTER_END`.
- **`slot_hash`**: 16-hex-character SHA-256 content fingerprint (`change_detector.py`) stored in `gcal_synced_events` to skip redundant `PATCH` calls when a class has not changed.
- **`slot_key`**: Stable string identifier (`str(slot["id"])`) mapping an AURA `timetable_master` or `timetable_overrides` row to its `google_event_id` and `extendedProperties.private.aura_slot_key`.
- **`TimetableAgent`**: Tool-calling agent (`server/rag/pipeline/timetable/agent.py`) serving as AURA's Calendar & Timetable Agent.
- **`VAPID`**: Voluntary Application Server Identification keys (`VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY`) used by `notifier.py` (`pywebpush`) and `aura/app/sw.ts` for 10-minute pre-class Web Push reminders.

---

## 27. Phase 2 — Agentic Calendar Planner, Slot Optimization, Execution & Verification Architecture

Phase 2 transforms AURA's Calendar subsystem from a single-shot timetable exporter into a stateful, plan-first agentic scheduler covering Features A through I: multi-step intent extraction, read-side Google Calendar event aggregation, deterministic conflict detection, weighted free-slot optimization, DAG plan validation, SHA-256 revision-bound confirmation, idempotent MCP execution, authoritative post-execution verification, real-time SSE phase progress, and interactive plan preview cards (`CalendarPlanCard`).

All Phase 2 additions remain backward-compatible with Phase 1 one-way recurring timetable sync (`sync_timetable_to_calendar`, `unsync_timetable_from_calendar`, Settings sync UI, Web Push notifications) and satisfy the AST write-guard suite (`test_write_tool_removal.py`).

### 27.1 Phase 2 Architecture

Phase 2 separates **semantic reasoning** (structured intent extraction) from **deterministic scheduling mathematics, persistence, execution, and verification**:

1. **Routing & Admission (`AuraChatGraph`, `TimetableAgent`)**:
   - Turns matching `_should_route_to_phase2(...)` — explicit `calendarAction` card decisions, Phase 2 planning/CRUD/free-slot/conflict triggers (`_is_phase2_calendar_query`), or active thread-bound pending tasks (`_has_pending_phase2_task_for_turn`) — bypass LLM query rewriting in `_n_understand` (unless compound) and allow-list safe classifier/safety checks (`_is_low_risk_timetable_sync_turn`).
   - `_personal_tools_single` forwards `identity_payload`, `thread_id`, `calendar_action`, and `on_status` to `TimetableAgent.run(...)`, which delegates Phase 2 turns to `planner_orchestrator.run_phase2_calendar_turn(...)` while keeping Phase 1 timetable sync/unsync/edit turns on their existing fast path.
2. **Intent Understanding (`intent_extractor.py`)**:
   - `extract_calendar_intent` wraps user text, bounded history, and compact active-task metadata with XML-tag neutralization, calls `InferenceRouter.call_with_rotation(..., utility=True)` in JSON-object mode (`max_tokens=900`), validates into `ExtractedIntent`, enforces anti-hallucination and security guards (`_apply_deterministic_guards`), and degrades to `_deterministic_fallback_intent` if the LLM call fails or returns invalid JSON.
3. **Read-Before-Plan Context Retrieval (`context_retriever.py` + `google_calendar/reader.py`)**:
   - `retrieve_planning_context` reads AURA's authoritative effective timetable (`service.get_effective_timetable`), overrides (`list_my_changes`), sync map (`gcal_synced_events`), academic holidays (`AURA_ACADEMIC_HOLIDAYS`), and live Google Calendar events across `primary` plus secondary active calendars (`list_events_in_range`).
   - Every external event string is sanitized via `sanitize_untrusted_calendar_text` and summarized into an immutable `context_fingerprint` (SHA-256). Completeness (`calendar_complete`) is `True` only when Google Calendar returned `status == "ok"` across all active calendars without pagination truncation.
4. **Deterministic Slot Discovery & Conflict Engine (`slot_engine.py`)**:
   - Expands recurring timetable slots across `[range_start, range_end)` in `Asia/Kolkata`, deduplicates mirrored Google events via `aura_slot_key`, skips cancelled/transparent events and academic holidays, normalizes all-day exclusive `end.date` boundaries and overnight spans, detects overlapping `ConflictItem` records, and ranks discrete candidate windows with `_score_candidate`.
5. **Plan Compilation & Validation (`plan_builder.py`)**:
   - Compiles an `ActionPlan` containing typed `PlannedAction` nodes, explicit dependencies (`action_dependencies`), conflict metadata, alternatives, clarification prompts, and a canonical `plan_hash` (SHA-256).
   - `validate_plan` verifies step caps (`MAX_PLAN_STEPS = 12`, `MAX_MUTATION_STEPS = 8`), role boundaries (e.g., faculty read-only), schema field stripping (no LLM-supplied `erp_id`/`confirm`), acyclic dependency order via Kahn's topological sort (`topological_order`), and confirmation invariants before any plan is persisted or executed.
6. **Stateful Task Persistence & Idempotency (`task_store.py`, Migration `023`)**:
   - Persists `TaskRecord` revisions (`gcal_agent_tasks`, 24-hour TTL) and per-action execution receipts (`gcal_agent_action_receipts`) in PostgreSQL (`AUTH_DB_URL`) or SQLite (`token_vault._connect`) fallback, using PostgreSQL advisory locks to guarantee atomic confirmation and duplicate-free receipt claims.
7. **Confirmed Execution & Authoritative Verification (`plan_executor.py`, `plan_verifier.py`, `calendar_mcp_client.py`, `gcal_server.py`, `writer.py`)**:
   - Executes only `CONFIRMED` revisions whose `(confirmed_revision, confirmed_plan_hash)` and `context_fingerprint` match current authoritative state.
   - Dispatches external calendar calls through `execute_phase2_mcp_tool` into `gcal_server.py` MCP tools (`calendar_list_events`, `calendar_create_event`, `calendar_update_event`, `calendar_delete_event`) backed by `writer.py` (`create_single_event` with `aura_action_id` dedup, batch `patch_single_event` with `If-Match` `ETag` `412` protection, `delete_single_event`, `verify_single_event`).
   - Every executed mutation is post-verified (`plan_verifier.verify_action_outcome`) against live Google Calendar `events.get` (`verify_single_event`) or AURA's effective timetable/sync map before reporting `completed` or `partially_completed`.
8. **Streaming & Interactive Plan Card UI (`chat_routes.py`, `calendar_routes.py`, `use-aura-chat.ts`, `CalendarPlanCard.tsx`)**:
   - Real-time `calendar-status` SSE events update the thinking indicator across all 12 phases; final `calendar-action` payloads with `type: "calendar_plan"` render `CalendarPlanCard` with revision-locked `Confirm`, `Modify`, `Alternatives`, and `Cancel` controls that post structured `calendarAction` decisions back to `/api/chat` (and direct REST endpoints under `/calendar/tasks/{task_id}`).

---

### 27.2 Existing vs. New Components

| Layer | Existing Component (Phase 1) | Role in Phase 2 | New Phase 2 Component | Purpose |
|---|---|---|---|---|
| **Database** | `011_google_calendar_sync.sql`, `016`, `020`–`022`, `token_vault.py` | Reuses OAuth tokens, preferences, `gcal_synced_events`, `gcal_sync_audit_log`, SQLite fallback helper | `server/db/migrations/023_calendar_agent_tasks.sql` | Adds `gcal_agent_tasks` and `gcal_agent_action_receipts` tables + indexes + `aura_app` grants |
| **Google Calendar I/O** | `google_calendar/client.py`, `writer.py` (batch class sync), `timetable_sync.py` | Reuses OAuth refresh (`get_valid_access_token`), `_batch_execute`, `_get_calendar_event`, AST-guarded write boundary | `google_calendar/reader.py` + single-event CRUD methods in `writer.py` | Read-only multi-calendar event listing/normalization (`list_events_in_range`), `create_single_event`, `patch_single_event`, `delete_single_event`, `verify_single_event` |
| **MCP Server & Client** | `mcp_servers/gcal_server.py` (4 Phase 1 tools), `calendar_mcp_client.py` | Preserves Phase 1 default toolset (`include_phase2=False` by default) | 4 new MCP tools in `gcal_server.py` + Phase 2 dispatch in `calendar_mcp_client.py` | Adds `calendar_list_events`, `calendar_create_event`, `calendar_update_event`, `calendar_delete_event`; role-aware `phase2_calendar_mcp_tools_for_role` and `execute_phase2_mcp_tool` |
| **Timetable Planning Engine** | `timetable/service.py`, `timetable/agent.py`, `timetable/tools.py` | Provides `get_effective_timetable`, `list_my_changes`, local mutation tools, and Phase 1 fast path | 9 new modules in `server/rag/pipeline/timetable/`: `planning_schemas.py`, `intent_extractor.py`, `context_retriever.py`, `slot_engine.py`, `plan_builder.py`, `task_store.py`, `plan_executor.py`, `plan_verifier.py`, `planner_orchestrator.py` | End-to-end Phase 2 intent, context, slot optimization, DAG validation, revisioned persistence, controlled execution, verification, and orchestration |
| **Graph & HTTP API** | `aura_chat_graph.py`, `server/api/schemas.py`, `chat_routes.py`, `calendar_routes.py` | Extends existing FastAPI routers, `Identity` auth, rate-limiter & SSE envelope | `CalendarActionInput`, `calendar_status` SSE queue events, `TaskConfirmRequest`, `/calendar/tasks/{task_id}[/confirm\|/cancel]` | Threads `calendarAction`, `thread_id`, and `on_status` callbacks without altering non-calendar chat flows |
| **Frontend UI & Proxy** | `aura/lib/chat-types.ts`, `aura/lib/api/backend.ts`, `aura/app/api/chat/route.ts`, `aura/app/api/auth/history/route.ts`, `use-aura-chat.ts`, `use-google-calendar-sync.ts`, `Message.tsx`, `MessageList.tsx`, `ChatShell.tsx` | Preserves `ConnectCalendarCard`, `TimetableSyncCard`, history storage, and rolling memory | `aura/components/features/chat-ui/CalendarPlanCard.tsx`, `aura/components/features/chat-ui/calendar-plan-presentation.ts` | Interactive plan review/action card, 9 card phases + 12 status labels, Zod validation for `calendarAction`/`calendar_plan`, connect `reason` guard |

---

### 27.3 File-by-File Implementation Explanation

#### Backend — Database, Google Calendar & MCP Layer
1. **`server/db/migrations/023_calendar_agent_tasks.sql`**: Creates `gcal_agent_tasks` (21 columns storing task metadata, `current_plan`/`previous_plan` JSONB, revision/hash confirmation bindings, `context_fingerprint`, `execution_results`, `event_refs`, and `expires_at`), `gcal_agent_action_receipts` (13 columns keyed by deterministic `idempotency_key` with `ON DELETE CASCADE`), four indexes (`idx_gcal_agent_tasks_erp_thread`, `idx_gcal_agent_tasks_erp_status_exp`, `idx_gcal_agent_receipts_task`, `idx_gcal_agent_receipts_erp_event`), `GRANT ... TO aura_app`, and `REVOKE ALL ... FROM PUBLIC/anon/authenticated`.
2. **`server/rag/pipeline/google_calendar/reader.py`**: Implements `list_events_in_range(erp_id, start_dt, end_dt, calendar_ids=None, include_cancelled=False)`. Enumerates `calendarList` when `calendar_ids` is omitted (filtering to selected/primary calendars, or falling back to `["primary"]`), paginates via `pageToken` up to `_MAX_PAGES = 10` (`_PAGE_SIZE = 250`, `singleEvents=true`), normalizes timestamps (`_normalize_event` with `_DEFAULT_TZ = "Asia/Kolkata"`), and returns structured degraded statuses (`ok`, `not_connected`, `token_expired`, `vault_error`, `rate_limited`, `fetch_failed`, `partial`, `invalid_input`) without fabricating completeness.
3. **`server/rag/pipeline/google_calendar/writer.py`**: Adds `CalendarConflictError`, `CalendarWriteError(status_code=...)`, `_ensure_write_scope`, `_normalize_reminders`, `_find_managed_event_by_action_id`, and four single-event functions:
   - `create_single_event`: checks `_ensure_write_scope`, performs idempotent lookup by `privateExtendedProperty=aura_action_id=...`, creates non-recurring event via `POST .../calendars/{id}/events` with `extendedProperties.private` (`aura_managed=true`, `aura_kind`, `aura_task_id`, `aura_action_id`) and optional `reminders.overrides`.
   - `patch_single_event`: builds single-op RFC 2046 multipart `PATCH` payload via `_batch_execute` with optional `If-Match` `ETag`, raising `CalendarConflictError` on HTTP `412`.
   - `delete_single_event`: issues `DELETE .../events/{eventId}` and treats HTTP `404`/`410` as idempotent already-absent deletion (`deleted: True, already_absent: True`).
   - `verify_single_event`: wraps `_get_calendar_event` with refreshed credentials to fetch authoritative event state for post-write verification.
4. **`server/rag/mcp_servers/gcal_server.py`**: Registers four Phase 2 FastMCP tools (`calendar_list_events`, `calendar_create_event`, `calendar_update_event`, `calendar_delete_event`) alongside the four Phase 1 tools. Enforces `_validate_write_access(erp_id, confirm)` requiring `calendar_sync_enabled()`, explicit `confirm=True`, `is_linked(erp_id)`, and `has_write_scope(erp_id)` before calling `writer`, and translates exceptions via `_handle_write_exception`.
5. **`server/rag/pipeline/timetable/calendar_mcp_client.py`**: Keeps `calendar_mcp_tools_for_role(role, include_phase2=False)` backward-compatible for Phase 1 while exporting `phase2_calendar_mcp_tools_for_role(role)` and `execute_phase2_mcp_tool(tool_name, args, identity, confirm=False)`. Strips `_STRIPPED_SCHEMA_FIELDS = {"erp_id", "confirm"}` from LLM schemas and injects server-side `erp_id` and `confirm` at dispatch time with `_MCP_CALL_TIMEOUT_SECONDS` (`AURA_MCP_TIMEOUT_SECONDS`, default `30.0` seconds).

#### Backend — Phase 2 Planning, Execution & Orchestration Modules (`server/rag/pipeline/timetable/`)
6. **`planning_schemas.py`**: Defines all Pydantic v2 models (`ExtractedIntent`, `ConflictItem`, `ContextBundle`, `SlotSearchRequest`, `FreeSlotOption`, `SlotDiscoveryResult`, `PlannedAction`, `ActionPlan`, `TaskRecord`, `VerificationOutcome`, `ActionExecutionOutcome`, `PlanExecutionResult`, `CalendarStatusEvent`) and enumerations (`CalendarIntentType` [15], `PlanStatus` [10], `CalendarPhaseState` [12], `ActionType` [14], `ACTION_TO_TOOL_NAME`, `MUTATING_ACTION_TYPES` [10], `EXTERNAL_CALENDAR_WRITE_ACTIONS` [6], `READ_ONLY_INTENTS` [5]).
7. **`intent_extractor.py`**: Runs `extract_calendar_intent` using neutralized `<query>`, `<conversation_history>`, `<active_task>` delimiters, `InferenceRouter.call_with_rotation(_call, max_retries=3, utility=True)`, Pydantic validation, `_apply_deterministic_guards` (bulk-delete rejection, stripped keys on `timetable_edit`, anti-hallucination clearing of invented dates/durations), and `_deterministic_fallback_intent`.
8. **`context_retriever.py`**: Implements `sanitize_untrusted_calendar_text` (strips control chars, XML-like prompt tags, and instruction-override phrases; caps summary at `160`, description at `240`, location at `120` chars), `parse_academic_holidays` (`AURA_ACADEMIC_HOLIDAYS`), `compute_context_fingerprint`, and `retrieve_planning_context`.
9. **`slot_engine.py`**: Implements `build_busy_intervals`, `_intervals_overlap`, `detect_conflicts`, `_score_candidate`, `find_free_slots`, and `pick_non_overlapping_slots`.
10. **`plan_builder.py`**: Compiles `ActionPlan` objects across read-only queries, conflict checks, single events, study plans, reminders, reschedules, cancellations, timetable sync/unsync, and cohort/override updates. Implements `compute_plan_hash`, `topological_order`, `validate_plan`, `build_plan`, and `_apply_followup_to_plan` (moving/extending/shortening/removing steps, swapping alternative slots, answering clarification prompts).
11. **`task_store.py`**: Dual PostgreSQL (`AUTH_DB_URL`) / SQLite (`token_vault._connect`) task and receipt persistence with 24-hour default expiry, strict `AND erp_id = ?` ownership filtering, revision/hash-bound `confirm_task_revision`, `cancel_task`, `update_plan_revision`, `claim_action_receipt`, `finalize_action_receipt`, and `cleanup_expired_tasks`.
12. **`plan_executor.py`**: Implements `execute_plan` and `is_retryable_execution_error`. Re-checks ownership, expiration, status, `validate_plan`, `compute_plan_hash`, `CONFIRMED` revision binding, and `context_fingerprint` staleness (`strict_staleness=True`); tracks step dependencies (`SKIPPED` propagation); claims `{erp_id}:{task_id}:{revision}:{action_id}` receipts; retries transient errors on `_SAFE_RETRY_ACTIONS` (max `2` attempts); invokes `plan_verifier.verify_action_outcome`; logs `audit_log(..., "phase2_execute", ...)`; and computes `COMPLETED` / `PARTIAL` / `FAILED`.
13. **`plan_verifier.py`**: Implements `verify_action_outcome`, checking Google Calendar (`google_event_get` via `writer.verify_single_event` comparing status/summary/start/end within `60s`; `google_event_absent` confirming `None` or `status == "cancelled"`) and AURA's local timetable/sync state (`effective_timetable_check`, `sync_map_check`).
14. **`planner_orchestrator.py`**: Main Phase 2 coordinator (`run_phase2_calendar_turn`, `get_task_view_for_user`, `confirm_task_for_user`, `cancel_task_for_user`). Normalizes phases via `_PHASE_STATE_TO_FRONTEND` and `_PLAN_STATUS_TO_FRONTEND`, emits `calendar-status` SSE progress callbacks, routes `calendarAction` card payloads (`confirm`, `cancel`, `modify`, `alternatives` with optional `slotIndex`), executes read-only plans immediately, enforces student-only mutations and Google link checks, and serializes `calendar_plan` payloads (`serialize_calendar_plan`).

#### Backend — Agent, Graph & HTTP/SSE Integration
15. **`server/rag/pipeline/timetable/agent.py`**: Adds Phase 2 detection patterns (`_PHASE2_STRONG_MARKER_RE`, `_PHASE2_EXPLICIT_SYNC_ONLY_RE`, `_PHASE2_TIMETABLE_ONLY_EDIT_RE`, `_PHASE2_MASS_DELETE_RE`, `_PHASE2_INTENT_RE`, `_PHASE2_CONFIRM_OR_CANCEL_RE`, `_PHASE2_FOLLOWUP_RE`), helper predicates (`_is_phase2_calendar_query`, `_has_pending_phase2_task_for_turn`, `_should_route_to_phase2`), and dispatches Phase 2 turns inside `TimetableAgent.run` when `tool_scope != SCOPE_PUBLIC_TIMETABLE`.
16. **`server/rag/pipeline/aura_chat_graph.py`**: Extends `AuraState` with `on_status`, `thread_id`, and `calendar_action`; short-circuits `off_topic` misclassifications for Phase 2 calendar queries; skips unnecessary safety LLM round trips via `_is_low_risk_timetable_sync_turn` (unless `_PHASE2_JAILBREAK_HINT_RE` matches); bypasses `_timetable_read_single` when Phase 2 claims the turn; and enables faculty read-only Phase 2 routing inside `_personal_tools_single` while keeping guests blocked.
17. **`server/api/schemas.py`**, **`server/api/routes/chat_routes.py`**, **`server/api/routes/calendar_routes.py`**: Adds `CalendarActionInput` on `ChatRequest.calendarAction`, bypasses `shared_cache_scope` when `calendarAction` is set, emits `{"type": "calendar-status", ...}` and `{"type": "calendar-action", "action": ...}` SSE frames in `/chat/stream`, and adds `GET /calendar/tasks/{task_id}`, `POST /calendar/tasks/{task_id}/confirm`, and `POST /calendar/tasks/{task_id}/cancel`.

#### Frontend — Types, Proxy, Hooks & Components (`aura/`)
18. **`aura/lib/chat-types.ts`**, **`aura/lib/api/backend.ts`**, **`aura/app/api/chat/route.ts`**, **`aura/app/api/auth/history/route.ts`**: Adds `CalendarPlanDecision`, `CalendarStatusPhase` (12), `CalendarPlanPhase` (9), `CalendarPlanItem`, `CalendarPlanAlternative`, `CalendarPlanClarification`, `CalendarPlanVerificationSummary`, `"calendar_plan"` on `CalendarActionData`, Zod validation (`calendarActionSchema`, `historyMessageSchema`), and pass-through forwarding in `/api/chat`.
19. **`aura/hooks/use-aura-chat.ts`**, **`aura/hooks/use-google-calendar-sync.ts`**: Handles `calendar-status` SSE updates (`CALENDAR_STATUS_LABELS`), structured `calendarAction` dispatch, suppresses `setThinkingStep(undefined)` while `phase === "executing"` or `"verifying"`, and updates `useGoogleCalendarSync` (`PENDING_CONNECT_REASON_KEY`) so OAuth return auto-syncs your timetable **only** when `reason` is omitted or `"sync_timetable"` (never auto-syncing when `reason === "calendar_plan"`).
20. **`aura/components/features/chat-ui/{CalendarPlanCard.tsx,calendar-plan-presentation.ts,ChatShell.tsx,MessageList.tsx,Message.tsx}`**: Renders interactive Phase 2 plan cards with phase badges, revision indicator (`Rev N`), affected event count, conflict status pills, clarification prompts + `Reply`, `Modify` inline note form, clickable `Alternatives` chips, revision-locked `Confirm` button, `Cancel` button, verification summary, and clickable `html_link` event links; gates `connect_required` body copy on `action.reason` in `ConnectCalendarCard`.

---

### 27.4 Planner Workflow

A new turn or card follow-up flows through the Phase 2 planner pipeline as follows:

1. **Routing**: `AuraChatGraph._personal_tools_single` identifies Phase 2 eligibility via `_should_route_to_phase2` (`calendar_action` present, `_is_phase2_calendar_query`, or pending thread task).
2. **Thread & Action Dispatch (`planner_orchestrator.run_phase2_calendar_turn`)**:
   - Rejects guests or blank `erp_id`.
   - Emits `calendar-status` (`phase="planning"`).
   - If `calendar_action` (`taskId`, `planRevision`, `decision`) is present, routes directly to `_handle_calendar_action` (`confirm` / `cancel` / `modify` / `alternatives`), validating revision equality against the active `TaskRecord`.
3. **Intent Extraction (`intent_extractor.extract_calendar_intent`)**:
   - Looks up active/pending thread task (`task_store.get_active_task_for_thread`).
   - Extracts `ExtractedIntent` (`intent`, `followup_action`, target references, date/time bounds, duration, session count, reminder lead time, `save_to_google_calendar`, missing fields) using the LLM JSON extractor or deterministic fallback on failure.
   - Applies `_apply_deterministic_guards` (`_BULK_DELETE_RE` without timetable-unsync keywords -> `UNSUPPORTED_REQUEST`; strips `erp_id`/`student_id`/`role`/`confirm` from `timetable_edit`; clears hallucinated dates/durations not grounded in user text or conversation history).
4. **Follow-Up Interception & Role Gate**:
   - If a pending task exists in the thread and the query matches explicit confirmation (`_EXPLICIT_CONFIRM_PHRASE_RE`), cancel, show plan, modify, alternatives, or clarification answers, orchestrator updates/confirms/cancels that task rather than spawning a duplicate task.
   - Blocks `UNSUPPORTED_REQUEST` and non-read faculty intents (`role == "faculty"` outside `{GET_MY_SCHEDULE, GET_NEXT_CLASS, FIND_FREE_TIME, CHECK_CONFLICTS}`) before any link check.
5. **Pre-Plan Link Check for External Writes**:
   - When `_needs_google_calendar_write(extracted, role)` is `True` (student write intent where `save_to_google_calendar` is not `False` and not `UPDATE_TIMETABLE`), verifies `calendar_sync_enabled()` and live link + write scope (`_check_calendar_write_link`). Missing/unwritable links return `connect_required` (`reason="calendar_plan"`).
6. **Context Retrieval (`_retrieve_context_for_bounds`)**:
   - Resolves `[range_start, range_end)` in `Asia/Kolkata` (expanding to at least 14 days ahead for `RESCHEDULE_EVENT` / `CANCEL_EVENT`), emits `"retrieving_context"`, fetches timetable + holidays + Google Calendar events, and computes `context_fingerprint`.
7. **Deterministic Plan Compilation & Persistence (`plan_builder.build_plan`, `task_store.create_task`)**:
   - Emits `"checking_conflicts"`.
   - Builds conflict-checked actions (`PlannedAction` list), computes `plan_hash`, runs `validate_plan`, persists revision `1` (`create_task`), and:
     - **Read-only (`status == READY`, `not confirmation_required`, no `MUTATING_ACTION_TYPES`)**: executes immediately via `plan_executor.execute_plan(..., strict_staleness=False)` and returns verified results.
     - **Mutating / Ambiguous**: pauses in `WAITING_FOR_CONFIRMATION` or `WAITING_FOR_CLARIFICATION` and returns `action_required = serialize_calendar_plan(task)`.

---

### 27.5 Plan Schema

Every persisted plan conforms to `ActionPlan` (`server/rag/pipeline/timetable/planning_schemas.py`):

#### `ActionPlan` Core Fields
| Field | Type | Purpose |
|---|---|---|
| `task_id` | `str` | Unique UUID/prefixed task identifier (`task_store`) |
| `erp_id` / `user_role` | `str` | Immutable server-bound owner identity and role |
| `intent` | `CalendarIntentType` | One of 15 typed intents (`GET_MY_SCHEDULE`, `GET_NEXT_CLASS`, `FIND_FREE_TIME`, `CHECK_CONFLICTS`, `CREATE_STUDY_PLAN`, `SCHEDULE_STUDY_SESSION`, `RESCHEDULE_EVENT`, `CANCEL_EVENT`, `CREATE_REMINDER`, `SYNC_TIMETABLE`, `UNSYNC_TIMETABLE`, `UPDATE_TIMETABLE`, `MULTI_STEP_SCHEDULING`, `CLARIFICATION_REQUIRED`, `UNSUPPORTED_REQUEST`) |
| `objective` | `str` | Human-readable plan summary shown in UI and confirmation prompts |
| `date_range_start` / `date_range_end` | `str` | ISO-8601 IST search/evaluation window |
| `required_data_sources` | `list[str]` | Sources consulted (e.g., `effective_timetable`, `google_calendar`, `academic_holidays`) |
| `preconditions` / `verification_requirements` | `list[str]` | Declarative safety and post-execution verification preconditions |
| `planned_actions` | `list[PlannedAction]` | Ordered DAG steps (max `12` total, max `8` mutating) |
| `action_dependencies` | `dict[str, list[str]]` | Explicit step adjacency map (`action_id -> [upstream action_ids]`) |
| `conflict_check_required` / `conflict_check_passed` / `conflicts` | `bool` / `bool` / `list[ConflictItem]` | Conflict detection status and any detected `ConflictItem` entries (`source`: `timetable`, `google_calendar`, `holiday`, `planned_sibling`, `calendar_unavailable`) |
| `clarification_needed` / `clarification_question` | `bool` / `Optional[str]` | Set when required inputs (duration, target event disambiguation, missing slot) are incomplete |
| `confirmation_required` | `bool` | Mandatory `True` whenever `planned_actions` includes any `MUTATING_ACTION_TYPES` |
| `status` | `PlanStatus` | Current lifecycle status (`PENDING`, `READY`, `WAITING_FOR_CLARIFICATION`, `WAITING_FOR_CONFIRMATION`, `RUNNING`, `COMPLETED`, `FAILED`, `SKIPPED`, `CANCELLED`, `PARTIAL`) |
| `revision` / `plan_hash` / `context_fingerprint` | `int` / `str` / `str` | Optimistic revision counter, canonical SHA-256 of immutable step params (`compute_plan_hash`), and SHA-256 of retrieved schedule context |
| `alternatives` / `affected_count` / `warnings` | `list[FreeSlotOption]` / `int` / `list[str]` | Ranked alternative slots, mutation count, and degraded-context warnings |

#### `PlannedAction` & Tool Mapping
Each `PlannedAction` binds:
- `action_id`, `action_type` (`ActionType`), `tool_name` (checked against `ACTION_TO_TOOL_NAME[action_type]`), `description`, `input_params`, `expected_result`, `preconditions`, `dependencies`, `changes_external_state`, `requires_confirmation`, `reversible`, `verification_method` (`"google_event_get"`, `"google_event_absent"`, `"effective_timetable_check"`, `"sync_map_check"`, `"none"`), `status`, and `preview_detail`.
- `compute_plan_hash` serializes canonical JSON (`sort_keys=True`) over `{task_id, erp_id, user_role, intent, revision, actions: [{action_id, action_type, tool_name, input_params, dependencies, changes_external_state, requires_confirmation}]}` and hashes with SHA-256 so any post-preview edit invalidates prior confirmations.

---

### 27.6 Task Lifecycle and State Transitions

Phase 2 tracks two synchronized state machines:
1. **Persisted Task Lifecycle (`PlanStatus` + `confirmation_status` in `gcal_agent_tasks`)**:
   - `PENDING`: Initial transient state before validation.
   - `READY` (`confirmation_status = "NOT_REQUIRED"`): Read-only plan ready for immediate execution, or validated non-mutating study plan.
   - `WAITING_FOR_CLARIFICATION` (`confirmation_status = "PENDING"`): Missing fields, unresolvable/ambiguous event match (`RESCHEDULE_EVENT`/`CANCEL_EVENT` matching multiple candidates or zero candidates), or no conflict-free window found; user can reply or pick an alternative slot to bump `current_revision` and promote to `WAITING_FOR_CONFIRMATION`.
   - `WAITING_FOR_CONFIRMATION` (`confirmation_status = "PENDING"`): Plan with mutations validated and waiting for explicit confirmation of `(current_revision, plan_hash)`. Modifications (`modify` / `alternatives`) increment `current_revision`, store `previous_plan`, reset `confirmation_status = "PENDING"`, and clear `confirmed_revision`/`confirmed_plan_hash`/`confirmed_at`.
   - `RUNNING` (`confirmation_status = "CONFIRMED"`): Active execution under revision/hash lock (`confirm_task_revision`).
   - `COMPLETED`, `PARTIAL`, `FAILED`, `CANCELLED` (with `confirmation_status = "CANCELLED"`), and expiry (`expires_at <= now()` -> raises `TaskExpiredError` / HTTP `410`).

2. **Streaming UI Phase Lifecycle (`CalendarPhaseState` -> SSE `phase`)**:
   Normalized via `_PHASE_STATE_TO_FRONTEND` and `_PLAN_STATUS_TO_FRONTEND` into lowercase snake_case (`planning`, `retrieving_context`, `checking_conflicts`, `plan_ready`, `waiting_for_clarification`, `waiting_for_confirmation`, `executing`, `verifying`, `completed`, `partially_completed`, `failed`, `cancelled`).

```mermaid
stateDiagram-v2
    [*] --> PLANNING: User turn or card action
    PLANNING --> RETRIEVING_CONTEXT: Intent extracted and role checked
    RETRIEVING_CONTEXT --> CHECKING_CONFLICTS: Timetable and Calendar loaded
    CHECKING_CONFLICTS --> WAITING_FOR_CLARIFICATION: Missing info or ambiguous target or no free slot
    CHECKING_CONFLICTS --> WAITING_FOR_CONFIRMATION: Mutating plan ready for review
    CHECKING_CONFLICTS --> EXECUTING: Read-only plan (confirmation_required = false)
    WAITING_FOR_CLARIFICATION --> CHECKING_CONFLICTS: Clarify reply or slot pick (revision + 1)
    WAITING_FOR_CONFIRMATION --> CHECKING_CONFLICTS: Modify or alternatives (revision + 1)
    WAITING_FOR_CLARIFICATION --> CANCELLED: Cancel decision
    WAITING_FOR_CONFIRMATION --> CANCELLED: Cancel decision
    WAITING_FOR_CONFIRMATION --> EXECUTING: Confirm matching (revision, plan_hash)
    EXECUTING --> VERIFYING: Tools executed
    VERIFYING --> COMPLETED: All actions completed and verified
    VERIFYING --> PARTIALLY_COMPLETED: Mixed success or verification mismatch
    VERIFYING --> FAILED: All actions failed or blocked by staleness
    PLANNING --> FAILED: Unsupported bulk delete or faculty write
    COMPLETED --> [*]
    PARTIALLY_COMPLETED --> [*]
    FAILED --> [*]
    CANCELLED --> [*]
```

---

### 27.7 Conflict Detection Algorithm

Implemented in `server/rag/pipeline/timetable/slot_engine.py` (`build_busy_intervals`, `_intervals_overlap`, `detect_conflicts`):

1. **Busy Interval Construction (`build_busy_intervals(context, range_start, range_end, extra_busy=None)`)**:
   - **Holidays**: Skips timetable expansion on dates in `context.holidays` (from `AURA_ACADEMIC_HOLIDAYS`), emitting a full-day `"holiday"` `ConflictItem` (`00:00` to `+1 day 00:00`) for each holiday inside `[range_start.date(), range_end.date()]`.
   - **Authoritative Timetable**: Expands each `timetable_slots` entry across non-holiday dates in `[range_start.date(), range_end.date()]` matching `day` weekday in `Asia/Kolkata`, converting float/string hours (`start_hour`, `end_hour`) into timezone-aware instants and handling overnight wrap (`end_hour <= start_hour` -> `+1 day`). Records every expanded `(date_iso, slot_key)` pair in `expanded_tt_keys`.
   - **Live Google Calendar Events**: Iterates `context.calendar_events`:
     - Skips `status == "cancelled"` and `transparency == "transparent"` ("Available" / free events).
     - **Timetable Mirror Deduplication**: If `aura_managed=True` and `aura_kind == "timetable_class"` and `aura_slot_key` was already expanded on that start date in `expanded_tt_keys`, skips it so a synced lecture is never double-counted as a second conflict.
     - **All-Day & Overnight Events**: Handles `is_all_day=True` (Google Calendar exclusive `end.date` semantics: subtracts `1` day if unparsed or spans `start.date 00:00` to `end.date 00:00` clamped cleanly to `[range_start, range_end)`) and preserves multi-day/overnight ranges by keeping all busy intervals intersecting `[range_start, range_end)` rather than collapsing by single date.
     - Unparseable events generate warnings rather than silently succeeding (`expand_warnings`).
   - **Sibling Actions (`extra_busy`)**: Appends previously scheduled sessions inside the same multi-session `ActionPlan` (`source="planned_sibling"`) so multi-step plans never schedule two study blocks on top of each other.
2. **Half-Open Overlap Check (`_intervals_overlap`)**:
   - Evaluates `[a_start, a_end)` vs. `[b_start, b_end)` strictly with `a_start < b_end and b_start < a_end` (allowing exact back-to-back transitions such as `10:00–11:00` followed by `11:00–12:00` when `buffer_minutes == 0`).
3. **Buffered Conflict Detection (`detect_conflicts`)**:
   - Expands the candidate window to `[window_start - buffer_minutes, window_end + buffer_minutes)` and ignores `ignore_event_id` when evaluating reschedules of an existing event against its own prior slot.

---

### 27.8 Slot Ranking Algorithm

Implemented in `slot_engine.py` (`find_free_slots`, `_score_candidate`, `pick_non_overlapping_slots`):

1. **Search Window & Guardrails (`find_free_slots`)**:
   - Validates `range_start < range_end`, duration constraints (`5 <= duration_minutes <= 720`, respecting optional `min_duration_minutes`/`max_duration_minutes`), `work_start < work_end` (default `07:00`–`22:00`), paired `preferred_window_start < preferred_window_end`, `step_minutes` (default `30`), and `max_options` (default `10`).
   - **Fail-Closed Completeness Gate**: If `request.require_complete_calendar` is `True` and `not context.calendar_complete`, immediately returns zero options (`options=[]`, `calendar_complete=False`) with an explicit completeness warning — AURA never claims an unlinked or errored calendar is free.
   - Widens active daily bounds (`eff_work_start = min(work_start, pref_start)`, `eff_work_end = max(work_end, pref_end)`) when the user requests a preferred window outside default working hours.
2. **Candidate Generation**:
   - Walks day-by-day over `[range_start.date(), range_end.date()]`, skipping weekends when `avoid_weekends=True` and skipping academic holidays (`skip_holidays=True`).
   - Steps `cursor += timedelta(minutes=step_minutes)` for candidates fitting inside `[max(range_start, day_start), min(range_end, day_end)]`, filtering out any candidate overlapping `busy_parsed` (taking `buffer_minutes` into account via `[cand_start - buf, cand_end + buf)`).
3. **Deterministic Scoring Formula (`_score_candidate`)**:
   Each conflict-free candidate begins at base score **`50.0`**:
   - **Preferred Window Match**: `+40.0` if `preferred_start <= cand_start.time() and cand_end.time() <= preferred_end` (sets `preferred_window_match = True`), otherwise `-10.0` when a preference was specified.
   - **Daytime/Evening Ergonomics**: `+12.0` if `09:00 <= cand_start.time()` and `cand_end.time() <= 21:00`; `-8.0` if starting before `08:00` or ending after `22:00`.
   - **Earliness Decay**: `+ max(0.0, 10.0 - day_offset * 1.5)` where `day_offset = (cand_start.date() - range_start.date()).days` (decays linearly to `0` after ~7 days).
   - **Adjacent Buffer ("Breathing Room")**: Measures `breathing = min(gap_before, gap_after)` against nearby busy intervals capped at `60` minutes; adds `+ min(10.0, breathing / 6.0)` and appends `"good buffer around adjacent commitments"` when `breathing >= 30.0`.
   - Rounds score to 2 decimal places (`round(score, 2)`) and sorts descending by `score`, ascending by `start_iso`.
4. **Multi-Session Non-Overlapping Selection (`pick_non_overlapping_slots`)**:
   - Greedily selects up to `count` slots in descending score order while rejecting any slot within `[chosen_start - min_gap, chosen_end + min_gap)`, optionally limiting per-day density (`max_per_day`), then returns chosen slots sorted chronologically for readable multi-session study plans.

---

### 27.9 Execution and Confirmation Workflow

Implemented across `task_store.py`, `plan_executor.py`, `calendar_mcp_client.py`, `gcal_server.py`, and `writer.py`:

1. **Plan Hash & Confirmation Binding**:
   - At confirmation (`_handle_confirm` in `planner_orchestrator.py` or `POST /calendar/tasks/{task_id}/confirm`), `task_store.confirm_task_revision` acquires a PostgreSQL advisory lock keyed on `task_id`, verifies `erp_id` ownership, non-expiration (`expires_at > now()`), non-terminal state, and exact equality of `expected_revision == current_revision` AND `expected_plan_hash == plan_hash` (returning `409 Conflict` / `TaskRevisionMismatchError` on stale clicks or modified plans).
2. **Pre-Execution Guardrails (`plan_executor.execute_plan`)**:
   - Re-verifies `task.erp_id == identity.erp_id`, role boundaries (no faculty/guest mutations), valid `validate_plan(plan)`, matching `compute_plan_hash(plan) == plan.plan_hash`, and `CONFIRMED` binding for mutating plans.
   - **Context Staleness Check (`strict_staleness=True`)**: For plans containing `MUTATING_ACTION_TYPES`, re-runs `context_retriever.retrieve_planning_context` over `[date_range_start, date_range_end)` just before executing. If `fresh_context.context_fingerprint != plan.context_fingerprint` and the plan touches Google Calendar or timetable mutations, execution halts cleanly with `FAILED` and a refresh prompt rather than writing blindly into newly added meetings.
   - **Google Write Link Pre-Check**: For `EXTERNAL_CALENDAR_WRITE_ACTIONS`, verifies `is_linked(erp_id)` and `has_write_scope(erp_id)` immediately before dispatching tools.
3. **Dependency-Ordered Idempotent Execution Loop**:
   - Iterates `plan_builder.topological_order(plan)`.
   - **Dependency Propagation**: If any `dep_id in action.dependencies` ended in `FAILED`, `SKIPPED`, or `CANCELLED`, skips downstream dependent steps with status `SKIPPED` rather than crashing or creating orphaned follow-ups.
   - **Idempotency Receipt Claim**: For each mutating action, computes `idempotency_key = f"{erp_id}:{task.task_id}:{plan.revision}:{action.action_id}"` and calls `task_store.claim_action_receipt(...)` (`INSERT ... ON CONFLICT DO NOTHING`). If an existing receipt already finished with `status == "COMPLETED"`, replays the stored `result_payload` and skips redundant Google Calendar API writes; if `status == "RUNNING"`, skips re-entry cleanly.
   - **Safe Retry Logic**: `_run_with_safe_retry` retries at most once (max `2` total attempts) ONLY for `_SAFE_RETRY_ACTIONS` (`FETCH_TIMETABLE`, `LIST_CALENDAR_EVENTS`, `DELETE_CALENDAR_EVENT`, `UPDATE_CALENDAR_EVENT`, `CREATE_CALENDAR_EVENT`, `CREATE_REMINDER_EVENT` — where create dedup relies on `aura_action_id` lookup) on transient signals (`429`, `500`, `502`, `503`, `504`, `timeout`, `connection`), never retrying `400`, `401`, `403`, `404`, `412`, `not_connected`, or `forbidden`.
4. **Honest Status & Audit Recording**:
   - Aggregates outcomes across steps into `PlanStatus.COMPLETED` (`failed == 0 and skipped == 0`), `FAILED` (`completed == 0`), or `PARTIAL` (mixed outcomes), updates `gcal_agent_tasks` (`save_execution_state`), appends `"phase2_execute"` to `gcal_sync_audit_log`, and generates an unexaggerated user summary naming succeeded, skipped, failed, and unverified actions.

---

### 27.10 Verification Workflow

Implemented in `server/rag/pipeline/timetable/plan_verifier.py` (`verify_action_outcome`) and invoked automatically for every executed action during `execute_plan` after emitting `calendar-status` (`phase="verifying"`):

1. **Never Trust HTTP 200 Alone**:
   - A `create_calendar_event` or `update_calendar_event` returning `200`/`201` triggers `verification_method == "google_event_get"`, which calls `writer.verify_single_event(erp_id, calendar_id=..., event_id=...)` (live Google Calendar `events.get`).
   - `_compare_event_fields` checks that the fetched event is not `"cancelled"`, matches expected `summary` (trimmed), and that observed `start`/`end` instants (`dateTime` or `date`) fall within **`<= 60` seconds** of planned `start_iso`/`end_iso`. Any discrepancy marks `VerificationOutcome(verified=False, status="mismatch", discrepancies=[...])`.
2. **Deletion Verification (`"google_event_absent"`)**:
   - `delete_calendar_event` calls `writer.verify_single_event(...)` and passes ONLY when the event returns `None` (`404`/`410` handled by `_get_calendar_event`) or has `status == "cancelled"`. If the event still exists as active, `verified=False` with `status="mismatch"`.
3. **Local Timetable & Sync Map Verification**:
   - `"effective_timetable_check"` checks `service.get_effective_timetable` / `service.list_my_changes` for timetable override, undo, cohort, and elective mutations.
   - `"sync_map_check"` inspects `token_vault.get_synced_events(erp_id)` (`sync_timetable` expects non-empty map when `created > 0` or `updated > 0`; `unsync_timetable` expects `len(synced) == 0`).
4. **Plan-Level Impact on Execution Outcome**:
   - When `ver.status == "mismatch"`, `plan_executor` immediately transitions that action's status to `PlanStatus.FAILED` (`error = "; ".join(ver.discrepancies)`). When `ver.status == "unverified"`, the discrepancies are appended to warnings and `mut_verified_count < len(eval_pool)`.
   - Consequently, `plan_executor` only marks `overall_status = COMPLETED` when `completed_count == len(eval_pool)` **and** `mut_verified_count == len(eval_pool)`; partial or unverified completions degrade to `PARTIAL` (`partially_completed`) or `FAILED`, and `_serialize_verification_summary` propagates `verified_count`, `total_count`, `notes`, and `complete: false` to `CalendarPlanCard`.

---

### 27.11 Security Boundaries

Phase 2 enforces defense-in-depth across prompt handling, role capabilities, identity scoping, confirmation binding, and AST write guards:

1. **Server-Side Identity & Schema Stripping**:
   - `calendar_mcp_client.py` strips `_STRIPPED_SCHEMA_FIELDS = {"erp_id", "confirm"}` from all LLM-visible tool schemas. `erp_id`, `role`, and `confirm` are injected strictly on the server from verified NextAuth / HMAC `Identity` tokens; LLM outputs cannot spoof another user's `erp_id` or set `confirm=True`.
   - `task_store.py` scopes all SQL reads, updates, cancellations, and receipt claims with `AND erp_id = ?`. Cross-user task IDs return `None` -> HTTP `404`.
2. **Role Boundaries**:
   - **Students (`role == "student"`)**: Full read planning + single-event CRUD/reminders + timetable mutations with explicit confirmation and `SCOPE_EVENTS`.
   - **Faculty (`role == "faculty"`)**: Strictly restricted to `READ_ONLY_INTENTS` (`GET_MY_SCHEDULE`, `GET_NEXT_CLASS`, `FIND_FREE_TIME`, `CHECK_CONFLICTS`, `CLARIFICATION_REQUIRED`) and read MCP tools (`calendar_status`, `calendar_list_events`). Any mutating faculty request fails across four independent layers: `intent_extractor` / `planner_orchestrator` role check, `plan_builder.validate_plan`, `calendar_mcp_client.execute_phase2_mcp_tool` (`403`), and `writer._ensure_write_scope` (`403`), plus HTTP `403` on `/calendar/tasks/{id}/confirm` and `/cancel`.
   - **Guests (`role == "guest"`)**: Blocked from all Phase 2 routing and HTTP task endpoints (`403`).
3. **Confirmation Binding & Bulk-Delete Blocking**:
   - `_BULK_DELETE_RE` rejects bulk calendar wipes ("delete all events", "wipe my calendar") unless the message unambiguously refers to unsyncing AURA timetable classes.
   - Ambiguous or fuzzy natural-language confirmation phrases cannot confirm a mutating plan unless matching `_EXPLICIT_CONFIRM_PHRASE_RE` or submitting exact `{taskId, planRevision}` card decisions, and `confirm_task_revision` rejects mismatched `(planRevision, planHash)`.
4. **Prompt Injection Sanitization & Untrusted Calendar Text**:
   - `intent_extractor.py` strips `<query>`, `<conversation_history>`, `<active_task>`, and control characters from user text before calling the LLM.
   - `context_retriever.sanitize_untrusted_calendar_text` removes control chars, `<system>/<assistant>/<user>/<tool>` XML tags, and instruction-override phrases from external Google Calendar titles/descriptions/locations before any planner or LLM sees them.
5. **AST Write Guard (`test_write_tool_removal.py`)**:
   - All Google Calendar `requests.post`/`patch`/`put`/`delete` calls remain isolated in `server/rag/pipeline/google_calendar/writer.py` (and revoke in `revoke.py` / token exchange in `client.py`); `reader.py` contains exclusively HTTP `GET` operations, passing `test_write_tool_removal.py` cleanly.
6. **PostgreSQL Least Privilege**:
   - Migration `023` grants CRUD on `gcal_agent_tasks` and `gcal_agent_action_receipts` only to `aura_app` while explicitly revoking all privileges from `PUBLIC`, `anon`, and `authenticated`.

---

### 27.12 API and SSE Contracts

#### 1. Chat Request & SSE Contract (`POST /api/chat` -> FastAPI `POST /chat/stream`)
- **Request Extension (`ChatRequest.calendarAction` / `CalendarActionInput`)**:
  ```json
  {
    "question": "Confirm calendar plan",
    "threadId": "thread-123",
    "calendarAction": {
      "taskId": "task-uuid",
      "planRevision": 2,
      "decision": "confirm",
      "note": "optional modify text",
      "slotIndex": 0
    }
  }
  ```
  `decision` is restricted to `"confirm" | "cancel" | "modify" | "alternatives"`. Sending `calendarAction` bypasses `shared_cache_scope` in `chat_routes.py` so stale shared answers are never returned.
- **SSE Progress Events (`type: "calendar-status"`)**:
  Emitted live via `on_status` -> `events.put_nowait(("calendar_status", ...))`:
  ```json
  {"type": "calendar-status", "phase": "retrieving_context", "label": "Retrieving calendar context", "task_id": null, "plan_revision": null}
  ```
  Supported phases (`CalendarStatusPhase`): `planning`, `retrieving_context`, `checking_conflicts`, `plan_ready`, `waiting_for_clarification`, `waiting_for_confirmation`, `executing`, `verifying`, `completed`, `partially_completed`, `failed`, `cancelled`.
- **SSE Card Payload (`type: "calendar-action"`)**:
  Carries either `connect_required` (`reason: "calendar_plan"`, `connect_path: "/settings/calendar"`) or `calendar_plan` (`task_id`, `plan_revision`, `plan_hash`, `phase`, `status`, `objective`, `affected_count`, `confirmation_required`, `clarification_needed`, `clarification`, `conflict_check_passed`, `conflicts`, `plan_items`, `alternatives`, `verification_summary`, `warnings`).

#### 2. Calendar Task HTTP Endpoints (`server/api/routes/calendar_routes.py`)
All routes require `require_identity` (`Identity` via signed internal JWT):

| Method & Path | Role Gate | Request Body | Success Response | Error Status Codes |
|---|---|---|---|---|
| `GET /calendar/tasks/{task_id}` | `student` or `faculty` (`erp_id` match) | — | `{task, status, confirmation_status, expires_at, created_at, updated_at}` | `403` non-student/faculty, `404` not found/wrong owner, `410` expired |
| `POST /calendar/tasks/{task_id}/confirm` | `student` only (`erp_id` match) | Optional `TaskConfirmRequest` (`planRevision`/`plan_revision`, `planHash`/`plan_hash`) | `{answer, task, timetable_changed}` | `403` non-student, `404` not found, `409` revision/hash mismatch / invalid state / `connect_required`, `410` expired |
| `POST /calendar/tasks/{task_id}/cancel` | `student` only (`erp_id` match) | — | `{answer, task}` | `403` non-student, `404` not found, `409` invalid terminal state, `410` expired |

*(Note: Direct Next.js proxy routes for `/api/calendar/tasks/...` were intentionally omitted because chat card interactions flow through `/api/chat` -> `/chat/stream` with `calendarAction`; the `/calendar/tasks/*` endpoints expose the direct FastAPI contract and integration tests.)*

#### 3. History Persistence Schema (`aura/app/api/auth/history/route.ts`)
- `historyMessageSchema.calendar_action` Zod validator accepts `type: "calendar_plan"`, `task_id`, `plan_revision`, `phase` (9 `CalendarPlanPhase` values), `objective`, `plan_items` (max `32`), `affected_count`, `alternatives` (max `20`), `clarification`, `verification_summary`, and `warnings` (max `20`), ensuring Phase 2 plan cards persist across thread switches and page reloads.

---

### 27.13 Database Changes and Migrations

Migration `server/db/migrations/023_calendar_agent_tasks.sql` adds two additive tables mirrored identically in PostgreSQL (`AUTH_DB_URL`) and SQLite (`token_vault._connect` DDL initialization inside `task_store.py`):

1. **`gcal_agent_tasks` (21 columns)**:
   - Keys & Identity: `task_id TEXT PRIMARY KEY`, `erp_id TEXT NOT NULL`, `thread_id TEXT`
   - Plan State: `intent TEXT NOT NULL`, `objective TEXT NOT NULL`, `status TEXT NOT NULL`, `current_revision INTEGER NOT NULL DEFAULT 1`, `plan_hash TEXT NOT NULL`, `current_plan JSONB NOT NULL`, `previous_plan JSONB`
   - Confirmation Binding: `confirmation_status TEXT NOT NULL DEFAULT 'NOT_REQUIRED'`, `confirmed_revision INTEGER`, `confirmed_plan_hash TEXT`, `confirmed_at TIMESTAMPTZ`
   - Context & Outcomes: `context_fingerprint TEXT`, `execution_results JSONB NOT NULL DEFAULT '[]'::jsonb`, `event_refs JSONB NOT NULL DEFAULT '[]'::jsonb`, `last_verified_at TIMESTAMPTZ`
   - Lifecycle: `expires_at TIMESTAMPTZ NOT NULL`, `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - Indexes: `idx_gcal_agent_tasks_erp_thread (erp_id, thread_id, updated_at DESC)` and `idx_gcal_agent_tasks_erp_status_exp (erp_id, status, expires_at)`.
2. **`gcal_agent_action_receipts` (13 columns)**:
   - Keys: `idempotency_key TEXT PRIMARY KEY` (`{erp_id}:{task_id}:{revision}:{action_id}`), `task_id TEXT NOT NULL REFERENCES gcal_agent_tasks(task_id) ON DELETE CASCADE`, `erp_id TEXT NOT NULL`
   - Outcome State: `action_id TEXT NOT NULL`, `action_type TEXT NOT NULL`, `status TEXT NOT NULL`, `calendar_id TEXT`, `google_event_id TEXT`, `etag TEXT`, `verification_status TEXT`, `result_payload JSONB NOT NULL DEFAULT '{}'::jsonb`, `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - Indexes: `idx_gcal_agent_receipts_task (task_id, action_id)` and `idx_gcal_agent_receipts_erp_event (erp_id, google_event_id)`.

Idempotency of `server/db/migrate.py` was verified on a clean PostgreSQL 18.0 database (`000`–`023` applied on Run 1, no-op on Run 2).

---

### 27.14 Sequence Diagrams

#### Diagram A — Multi-Step Study Plan Lifecycle (Preview, Modify, Confirm, Execute & Verify)

```mermaid
sequenceDiagram
    actor Student
    participant UI as "CalendarPlanCard & useAuraChat"
    participant API as "Next /api/chat -> FastAPI /chat/stream"
    participant Orch as "planner_orchestrator"
    participant Intent as "intent_extractor"
    participant Ctx as "context_retriever + reader"
    participant Builder as "slot_engine + plan_builder"
    participant Store as "task_store (PG / SQLite)"
    participant Exec as "plan_executor + plan_verifier"
    participant GCal as "MCP gcal_server -> writer -> Google API"

    Student->>UI: "Plan 3 DBMS study sessions this week"
    UI->>API: POST /api/chat
    API->>Orch: run_phase2_calendar_turn(status_callback)
    Orch-->>API: SSE calendar-status (planning)
    Orch->>Intent: extract_calendar_intent(query, history, role)
    Intent-->>Orch: ExtractedIntent(CREATE_STUDY_PLAN, 3 sessions)
    Orch-->>API: SSE calendar-status (retrieving_context)
    Orch->>Ctx: retrieve_planning_context(erp_id, bounds)
    Ctx->>GCal: list_events_in_range(erp_id, start, end)
    GCal-->>Ctx: sanitized events + calendar_status
    Ctx-->>Orch: ContextBundle + context_fingerprint
    Orch-->>API: SSE calendar-status (checking_conflicts)
    Orch->>Builder: find_free_slots -> pick_non_overlapping_slots -> build_plan -> validate_plan
    Builder-->>Orch: ActionPlan(rev=1, plan_hash, WAITING_FOR_CONFIRMATION)
    Orch->>Store: create_task(plan, thread_id)
    Orch-->>API: SSE calendar-action (type="calendar_plan", rev=1)
    API-->>UI: Render CalendarPlanCard (Rev 1)

    Student->>UI: Click Modify ("Move 2nd session to Friday")
    UI->>API: POST /api/chat (calendarAction={taskId, planRevision=1, decision="modify", note})
    API->>Orch: _handle_calendar_action -> _handle_modify_or_clarify
    Orch->>Store: update_plan_revision(task_id, erp_id, rev=2)
    Orch-->>UI: Render CalendarPlanCard (Rev 2)

    Student->>UI: Click Confirm
    UI->>API: POST /api/chat (calendarAction={taskId, planRevision=2, decision="confirm"})
    API->>Orch: _handle_confirm(expected_revision=2, expected_plan_hash)
    Orch->>Store: confirm_task_revision(task_id, rev=2, hash)
    Orch->>Exec: execute_plan(task, identity)
    Exec-->>API: SSE calendar-status (executing)
    Exec->>Ctx: Re-check context_fingerprint (strict_staleness=True)
    Exec->>Store: claim_action_receipt(erp_id:task:2:step)
    Exec->>GCal: execute_phase2_mcp_tool(calendar_create_event, confirm=True)
    GCal-->>Exec: created event_id + etag + html_link
    Exec-->>API: SSE calendar-status (verifying)
    Exec->>GCal: verify_single_event(event_id)
    GCal-->>Exec: observed start/end/summary (within 60s)
    Exec->>Store: save_execution_state(COMPLETED)
    Exec-->>Orch: PlanExecutionResult(verified_count=3)
    Orch-->>API: SSE calendar-status (completed) + calendar-action (Rev 2 verified)
    API-->>UI: CalendarPlanCard shows Completed + Verified links
```

#### Diagram B — Safe Degradation When Google Calendar Is Unlinked / Stale / Conflicted

```mermaid
sequenceDiagram
    actor User
    participant Graph as "AuraChatGraph"
    participant Orch as "planner_orchestrator"
    participant Ctx as "context_retriever + reader"
    participant Exec as "plan_executor"
    participant UI as "ConnectCalendarCard / CalendarPlanCard"

    alt Student unlinked & write requested ("Schedule deep work tomorrow 4pm")
        User->>Graph: Query routed to Phase 2
        Graph->>Orch: run_phase2_calendar_turn
        Orch->>Orch: _check_calendar_write_link(erp_id) -> False
        Orch-->>UI: calendar-action (type="connect_required", reason="calendar_plan")
        Note over UI: On OAuth return with reason="calendar_plan", auto-timetable sync is skipped
    else Google Calendar API returns 401/429 during read-only free-slot query
        User->>Graph: "When am I free on Thursday?"
        Graph->>Orch: run_phase2_calendar_turn
        Orch->>Ctx: retrieve_planning_context -> reader.list_events_in_range
        Ctx-->>Orch: calendar_status="rate_limited", calendar_complete=False
        Orch->>Exec: build_plan -> conflict_check_passed=False + warnings
        Exec-->>UI: Returns timetable-only options with incomplete-calendar warning (blocks "confirmed free" claim)
    else External edit or 412 ETag conflict before execution
        User->>Orch: Confirm (rev=1, hash_1)
        Orch->>Exec: execute_plan(strict_staleness=True)
        Exec->>Ctx: Fresh context_fingerprint != plan.context_fingerprint
        Exec-->>UI: FAILED / stale context prompt (zero partial writes attempted)
    end
```

---

### 27.15 Class and Component Diagrams

#### Component Architecture Diagram

```mermaid
flowchart TD
    UI["Next.js Chat UI (CalendarPlanCard, Message, useAuraChat)"] -->|"POST /api/chat + calendarAction"| Proxy["Next.js /api/chat Proxy"]
    Proxy -->|"Bearer Internal JWT"| ChatAPI["FastAPI chat_routes (/chat/stream SSE)"]
    UI -->|"/api/calendar/connect"| CalSyncAPI["FastAPI calendar_routes (/connect, /status, /sync)"]
    APIClient["Authenticated REST / Test Clients"] -->|"GET/POST /calendar/tasks/*"| CalTaskAPI["FastAPI calendar_routes (/calendar/tasks/*)"]
    ChatAPI --> Graph["AuraChatGraph (_n_personal_tools)"]
    Graph -->|"on_status, calendar_action, thread_id"| Agent["TimetableAgent"]
    Agent -->|"run_phase2_calendar_turn"| Orch["planner_orchestrator"]
    CalTaskAPI --> Orch

    Orch --> Intent["intent_extractor (InferenceRouter + Guards)"]
    Orch --> Ctx["context_retriever (Sanitizer + Fingerprint)"]
    Orch --> Builder["plan_builder (DAG + Validator + Hash)"]
    Orch --> Store["task_store (PG / SQLite + Advisory Locks)"]
    Orch --> Exec["plan_executor (Idempotency + Retries)"]

    Ctx --> Reader["google_calendar/reader (HTTP GET)"]
    Ctx --> TT["timetable/service (Effective Timetable)"]
    Builder --> Slots["slot_engine (Overlap + Weighted Scoring)"]
    Exec --> Verifier["plan_verifier (Post-Write Verification)"]
    Exec --> MCPClient["calendar_mcp_client (Strip erp_id/confirm)"]
    MCPClient --> MCPServer["gcal_server (8 MCP Tools)"]
    MCPServer --> Writer["google_calendar/writer (Single + Batch CRUD)"]
    Verifier --> Writer
    Verifier --> TT
    Store --> DB["PostgreSQL 023 Tables / SQLite Fallback"]
```

#### Core Schema & Persistence Class Diagram

```mermaid
classDiagram
    class ExtractedIntent {
        +CalendarIntentType intent
        +float confidence
        +str followup_action
        +str target_date
        +int duration_minutes
        +bool save_to_google_calendar
        +list~str~ missing_fields
    }
    class ContextBundle {
        +str erp_id
        +str role
        +list~dict~ timetable_slots
        +list~dict~ calendar_events
        +str calendar_status
        +bool calendar_complete
        +list~str~ holidays
        +str context_fingerprint
    }
    class ActionPlan {
        +str task_id
        +str erp_id
        +CalendarIntentType intent
        +int revision
        +str plan_hash
        +PlanStatus status
        +bool confirmation_required
        +bool conflict_check_passed
        +list~PlannedAction~ planned_actions
        +list~FreeSlotOption~ alternatives
        +to_preview_payload() dict
    }
    class PlannedAction {
        +str action_id
        +ActionType action_type
        +str tool_name
        +dict input_params
        +list~str~ dependencies
        +bool changes_external_state
        +bool requires_confirmation
        +str verification_method
    }
    class TaskRecord {
        +str task_id
        +str erp_id
        +int current_revision
        +str plan_hash
        +ActionPlan current_plan
        +ActionPlan previous_plan
        +str confirmation_status
        +int confirmed_revision
        +str confirmed_plan_hash
        +str expires_at
    }
    class PlanExecutionResult {
        +str task_id
        +int revision
        +PlanStatus overall_status
        +int completed_count
        +int failed_count
        +int skipped_count
        +int verified_count
        +list~ActionExecutionOutcome~ action_outcomes
    }
    TaskRecord "1" *-- "1" ActionPlan : holds current_plan
    ActionPlan "1" *-- "1..12" PlannedAction : contains
    ActionPlan ..> ContextBundle : bound by context_fingerprint
    TaskRecord "1" o-- "0..1" PlanExecutionResult : produces
```

---

### 27.16 Test Strategy

Phase 2 verification combines five complementary test layers so neither mocked LLM unit runs nor live integration gaps hide regressions:

1. **Static AST & Repo Safety Guards (`test_write_tool_removal.py`)**: Statically verifies `server/rag/pipeline/google_calendar` so HTTP write primitives (`post`/`patch`/`put`/`delete`) exist strictly inside allowed modules (`writer.py`, `client.py`, `revoke.py`) and never leak into `reader.py` or unguarded helpers.
2. **Unit & Contract Tests (`test_calendar_phase2_gcal_mcp.py`, `test_calendar_phase2_planner.py`)**: Uses SQLite fallback (`GOOGLE_CALENDAR_VAULT_DB`), deterministic fixtures, and monkeypatched Google HTTP/LLM stubs to assert every boundary condition: OAuth error classifications (`401`/`403`/`404`/`410`/`412`/`429`), pagination caps, `If-Match` `ETag` conflicts, `aura_action_id` deduplication, all-day/overnight/holiday/transparent interval arithmetic, incomplete-calendar fail-closed checks, DAG cycle rejection, prompt injection sanitization, advisory/idempotency receipt locking, dependency skip propagation, and post-execution verification mismatch downgrades.
3. **End-to-End Backend Integration Tests (`test_calendar_phase2_integration.py`)**: Exercises `chat_routes` SSE streaming, `AuraChatGraph` routing, `planner_orchestrator` card actions (`confirm`, `cancel`, `modify`, `alternatives`, `slotIndex`), faculty/guest blocks, Phase 1 non-regression (`sync_timetable_to_calendar`), and HTTP `/calendar/tasks/{task_id}[/confirm|/cancel]` endpoints.
4. **PostgreSQL 18.0 Migration & Live External Tests (`test_calendar_live_api.py`, `migrate.py`)**: Runs all migrations (`000`–`023`) from scratch and twice for idempotency on PostgreSQL 18.0, exercises live Groq `LLM_PROVIDER_ORDER=groq` multi-turn planning + Postgres persistence, and runs live Google Calendar API v3 CRUD + `412` ETag conflict + `verify_single_event` tests against a real authorized test Google account.
5. **Frontend Unit/Integration & Playwright E2E (`calendar-phase2-frontend.test.tsx`, `calendar-plan-chat.spec.ts`)**: Vitest + React Testing Library tests verify `CalendarPlanCard`, `/api/chat`, `/api/auth/history`, and `useGoogleCalendarSync` `reason` handling; ESLint, TypeScript `tsc`, and Next.js production build verify static integrity. *(Playwright Chromium spec was authored and type-checked, awaiting a CI environment with Chromium installed for live browser execution.)*

---

### 27.17 Test Cases and Results

#### Test Files Added / Extended
- **Backend Phase 2 Tests**:
  - `server/rag/pipeline/tests/test_calendar_phase2_gcal_mcp.py` (**12** top-level `def test_*` functions): migration `023` DDL/grants, `reader` unlinked/vault/HTTP/pagination/partial states, `writer` single-event dedup/reminders/patch/`412`/delete/verify & faculty scope block, MCP tool registration & schema stripping/dispatch.
  - `server/rag/pipeline/tests/test_calendar_phase2_planner.py` (**22** top-level `def test_*` functions): intent parsing & anti-hallucination, context sanitization & incomplete calendar detection, slot interval edge cases (all-day, overnight, transparent, holidays, dedup, buffers), completeness fail-closed gate, benchmark scenarios, follow-up replanning, reschedule & faculty read-only enforcement, DAG/cycle/spoofing validator, cross-user/expiration store tests, execution happy path, staleness/partial/mismatch downgrades, safe retries, and local timetable execution verification.
  - `server/rag/pipeline/tests/test_calendar_phase2_integration.py` (**11** top-level `def test_*` functions): SSE study plan -> confirm -> verify stream, `AuraChatGraph` dict-identity & planner routing, `modify`/`alternatives`/`clarify_answer` & NL follow-ups, conflict clarification slot pick promotion, unlinked student `connect_required` (`reason="calendar_plan"`) & `save_to_google_calendar=False`, guest/faculty/bulk-delete security blocks, `/calendar/tasks/*` HTTP security & lifecycle, Phase 1 isolation, LLM reschedule + HTTP cancel, partial execution reporting, and cohort timetable mutation.
  - `server/tests/test_calendar_live_api.py` (extended to **4** tests): added `test_live_groq_phase2_planning_and_execution_e2e` and `test_live_google_calendar_phase2_single_event_crud_and_conflict` alongside existing Phase 1 roundtrip & Groq E2E tests.
- **Frontend Phase 2 Tests**:
  - `aura/tests/calendar-phase2-frontend.test.tsx` (**3** tests): renders `CalendarPlanCard` preview fields, prevents duplicate `Confirm`, dispatches `Cancel`/`Modify`/`Alternatives`; verifies `calendarAction` in `/api/chat` and `calendar_plan` persistence in `/api/auth/history`; verifies `useGoogleCalendarSync` skips auto-sync after OAuth return when `reason === "calendar_plan"`.
  - `aura/tests/e2e/calendar-plan-chat.spec.ts` (**1** Playwright spec): streams planning phases, tests `Modify` -> `Confirm` -> `Completed`, and HTTP/card cancellation flow.

#### Executed Verification Results & Explicit Exclusions
| Check / Suite | Scope, Filters & Environment | Observed Result |
|---|---|---|
| AST Write Guard (`server/rag/pipeline/tests/test_write_tool_removal.py`) | Default run | **2 passed in 0.07s** |
| Pipeline Suite (`server/rag/pipeline/tests`) | `-m "not integration" -k "not test_transcribe_audio_synthetic_wav"`, ignoring `test_chunker_boundaries.py`, `test_dls_pipeline.py`, `test_ingestion_metadata.py`, `test_chunk_text_preservation.py` (`requirements-lite.txt` venv) | **1506 passed, 78 skipped, 3 deselected in 14.53s** (`test_chat_context_length_contract.py` passed with `0` HTTP 429s) |
| Server Suite (`server/tests`) | `-m "not integration"`, ignoring `test_chunk_text_preservation.py`, `test_ingested_corpus.py`, `test_retrieval_corpus_coverage.py` (corpus hash / `transformers` unavailable in lite venv) | **334 passed, 20 skipped, 4 deselected, 30 subtests passed in 17.39s** |
| PostgreSQL 18.0 Migrations (`server/db/migrate.py`) | Fresh temporary `aura_phase2_test` DB (dropped cleanly after checks) | Run 1 applied `000`–`023` cleanly; Run 2 verified zero-op idempotency |
| PostgreSQL Integration Suites (6 files) | `test_calendar_phase1_reliability.py`, `test_wave4_regressions.py`, `test_wave5_calendar_regressions.py`, `test_postgres_memory.py`, `test_launch_timetable_import.py`, `test_db_connection_pool.py` against Postgres 18.0 | **64 passed in 2.82s** |
| Live Groq E2E (`server/tests/test_calendar_live_api.py`) | `-k "groq"` with `LLM_PROVIDER_ORDER=groq` on Postgres 18.0 | **2 passed, 2 deselected in 113.97s** (`test_live_groq_agent_postgres_mcp_end_to_end` + `test_live_groq_phase2_planning_and_execution_e2e`) |
| Live Google Calendar API v3 (`server/tests/test_calendar_live_api.py`, `task-1553`) | `-k "not groq"` against live Google Calendar REST v3 after all code edits | **2 passed, 2 deselected in 16.66s** (`test_real_google_calendar_roundtrip` + `test_live_google_calendar_phase2_single_event_crud_and_conflict`) |
| Frontend Lint & Type-Check (`aura/`) | `npm run lint` and `npm run type-check` | Lint: **0 errors** (5 pre-existing warnings); Type-Check: **0 errors** |
| Frontend Unit/Integration (`aura/`) | `npm test` (Vitest) | **23 test files passed (23/23), 233 tests passed (233/233) in 4.75s** |
| Frontend Production Build (`aura/`) | `npm run build` with CI env vars | **Passed** (`38/38` routes built) |
| Frontend Playwright E2E (`aura/tests/e2e/calendar-plan-chat.spec.ts`) | Type-checked only | **Not executed locally** (Playwright Chromium binary absent in local environment; requires `npx playwright install chromium` in CI/local) |

---

### 27.18 Coverage Report

Measured during the final Phase 2 verification pass (`--cov-branch` across `server/rag/pipeline/tests` excluding the heavy-ML/corpus files noted in Section 27.17):

| Module | Statement Coverage | Branch Coverage | Combined Coverage |
|---|---|---|---|
| `server/rag/pipeline/timetable/planning_schemas.py` | **100.0%** (265/265) | **100.0%** (4/4) | **100.0%** |
| `server/rag/pipeline/timetable/context_retriever.py` | **96.1%** (171/178) | **97.7%** (43/44) | **96.4%** |
| `server/rag/pipeline/google_calendar/reader.py` | **92.4%** (146/158) | **95.5%** (63/66) | **93.3%** |
| `server/rag/pipeline/timetable/plan_builder.py` | **96.3%** (440/457) | **93.0%** (227/244) | **95.1%** |
| `server/rag/pipeline/timetable/plan_executor.py` | **93.0%** (253/272) | **92.2%** (107/116) | **92.8%** |
| `server/rag/pipeline/timetable/intent_extractor.py` | **93.8%** (226/241) | **90.8%** (129/142) | **92.7%** |
| `server/rag/pipeline/timetable/slot_engine.py` | **96.8%** (271/280) | **90.8%** (129/142) | **94.8%** |
| `server/rag/pipeline/timetable/planner_orchestrator.py` | **95.2%** (519/545) | **90.4%** (235/260) | **93.7%** |
| `server/rag/pipeline/timetable/plan_verifier.py` | **93.9%** (107/114) | **90.4%** (47/52) | **92.8%** |
| `server/rag/pipeline/timetable/task_store.py` | **97.6%** (205/210) | **90.0%** (63/70) | **95.7%** |
| `server/rag/mcp_servers/gcal_server.py` | **94.4%** (102/108) | **89.6%** (43/48) | **92.9%** |
| `server/rag/pipeline/timetable/calendar_mcp_client.py` | **92.7%** (152/164) | **80.4%** (37/46) | **90.0%** |
| `server/rag/pipeline/timetable/agent.py` | **86.6%** (278/321) | **78.6%** (110/140) | **84.2%** |
| `server/rag/pipeline/google_calendar/writer.py` | **83.4%** (448/537) | **79.5%** (159/200) | **82.4%** |
| `server/rag/pipeline/aura_chat_graph.py` | **80.7%** (775/960) | **68.9%** (237/344) | **77.6%** |
| `server/api/routes/chat_routes.py` | **89.2%** (445/499) | **69.9%** (109/156) | **84.6%** |
| `server/api/routes/calendar_routes.py` | **73.0%** (246/337) | **50.0%** (46/92) | **68.1%** |

*(All 10 dedicated Phase 2 modules hit 92.4%–100.0% statement coverage and 89.6%–100.0% branch coverage; lower percentages on `calendar_routes.py` and `aura_chat_graph.py` reflect pre-existing Phase 1 OAuth browser redirect handlers and non-calendar RAG/Pulse branches in the same files.)*

---

### 27.19 Known Limitations

1. **Non-Recurring Phase 2 Single Events & Recurring Series Edits**:
   - `writer.create_single_event` creates individual non-recurring events (`calendar_create_event`). Single-instance exception overrides on recurring non-timetable series (`recurringEventId` instance patching) are not automatically synthesized into new `RRULE` patterns beyond timetable sync.
2. **Faculty Calendar Scope (`SCOPE_READONLY`)**:
   - By design, faculty accounts use `calendar.readonly` only. Event creation, rescheduling, and cancellation via Google Calendar or AURA timetable overrides are disabled for faculty.
3. **Pagination & Range Bounds**:
   - `reader.list_events_in_range` caps listing at `_MAX_PAGES = 10` (`2500` events per calendar). Exceeding that cap sets `calendar_status = "partial"` and `calendar_complete = False`, intentionally blocking fail-closed `"confirm free"` assertions rather than fabricating completeness.
4. **No Dedicated Next.js BFF Proxy for `/api/calendar/tasks/*`**:
   - Interactive UI flows use `/api/chat` (`calendarAction` payload); standalone Next.js `/api/calendar/tasks/[taskId]` BFF wrappers were not added because `CalendarPlanCard` interacts over the chat SSE stream.
5. **Local Browser E2E Coverage**:
   - `aura/tests/e2e/calendar-plan-chat.spec.ts` has not been executed in a live Chromium browser locally because the Playwright Chromium browser binary is not installed in the workspace.
6. **External Context Staleness on Multi-Minute Idle**:
   - Because `execute_plan` defaults to `strict_staleness=True`, if an external meeting is added on Google Calendar between preview and confirmation (`fresh_context.context_fingerprint != plan.context_fingerprint`), confirmation halts safely and asks the user to review an updated plan rather than writing into the new conflict.

---

### 27.20 Future Improvements

1. **Automated Next.js Task Facade & Cross-Device Resumption**: Add thin Next.js `/api/calendar/tasks/[taskId]` proxy routes and a sidebar "Active Calendar Plans" drawer so pending plans created on mobile can be inspected, modified, and confirmed outside the originating chat thread.
2. **Event-Level Undo / Rollback Action Type**: Record exact pre-patch snapshots (`previous_summary`, `previous_start_iso`, `previous_end_iso`, `previous_etag`) inside `gcal_agent_action_receipts.result_payload` to support one-click "Undo completed plan" reversing created/patched Phase 2 events.
3. **Recurring Study Habit Series Support**: Extend `PlannedAction` and `writer.create_single_event` with optional validated `RRULE` support for semester-long weekly study blocks while reusing the academic holiday exclusion list (`AURA_ACADEMIC_HOLIDAYS`).
4. **Adaptive User Scheduling Preferences**: Persist opt-in user preferences (`preferred_study_window`, default `buffer_minutes`, preferred `reminder_minutes`) in PostgreSQL alongside `gcal_sync_preferences` so `slot_engine._score_candidate` automatically prioritizes each student's preferred study hours without repeating them in prompts.
5. **CI Chromium Matrix for `calendar-plan-chat.spec.ts`**: Wire Playwright browser installation (`npx playwright install chromium`) into CI so `aura/tests/e2e/calendar-plan-chat.spec.ts` executes on every pull request alongside backend Postgres & unit suites.

---

## 28. Phase 3 — Autonomous Calendar Intelligence, Proactive Scheduling & Adaptive Planning Architecture

> **Verification Basis**: Documented directly against the Phase 3 working tree verified on **2026-12-12** across `server/`, `aura/`, PostgreSQL 18.0 (`000`–`024`), live Google Calendar API v3, and live Groq LLM runs.

### 28.1 Phase 3 Overview

Phase 3 elevates AURA from **single-turn reactive planning** (Phase 2, Section 27) into an **Autonomous Calendar Intelligence** system with:
- **Persistent User Scheduling Preferences & Override Learning (Feature A)**: Stores preferred study days/windows, time-of-day bias, daily caps, lecture buffers, late-night cutoffs, and blocked windows per `erp_id` (`gcal_scheduling_preferences`), honors per-turn natural-language overrides (`ignore_saved_preferences`), and surfaces confirmation-gated preference update suggestions after `OVERRIDE_SUGGESTION_THRESHOLD = 3` consistent overrides.
- **Long-Running Scheduling Goals (Feature B)**: Supports multi-session deadline-bound goals (`SchedulingGoal`, `MAX_ACTIVE_GOALS_PER_USER = 5`) persisted in `gcal_scheduling_goals` with immutable plan revisions (`gcal_goal_revisions`).
- **Deterministic Bounded Background Monitoring (Feature C)**: A bounded worker thread (`goal_monitor.py`, default interval `300s`, Redis multi-worker tick lock + PostgreSQL `FOR UPDATE SKIP LOCKED` lease claiming) evaluates progress without running background LLMs.
- **Adaptive Replanning (Feature D)**: Detects Google Calendar drift (deleted/moved/conflicted goal events via `aura_kind="goal_session"`) and replans ONLY remaining uncompleted work while preserving completed sessions and unrelated calendar events (`REPLAN_COOLDOWN_MINUTES = 15`, `MAX_REPLANS_PER_DAY = 4`).
- **Proactive Schedule Optimization (Feature E)**: Analyzes workload spikes (`max_daily_study_minutes`, `max_sessions_per_day`), back-to-back fatigue (`min_break_minutes`, `lecture_buffer_minutes`), preference mismatches, schedule conflicts, and under-scheduled goals (`analyze_schedule_optimization`).
- **Deadline Awareness (Feature F)**: Modular `DeadlineSourceProvider` protocol aggregating user goal deadlines (`GoalDeadlineProvider`) and calendar exam/deadline events (`ExamCalendarDeadlineProvider`).
- **Configurable Automation Levels & Kill-Switch (Feature G)**: Levels `0` (Suggest Only, default), `1` (Confirm Every Change), `2` (Limited Approved Automation within bounds, max `20/day`), and `3` (Advanced Automation, strictly opt-in behind `AURA_ALLOW_ADVANCED_AUTOMATION=true`), plus an instant `disable` kill-switch.
- **Resilient Execution, Scoped Staleness & Recovery (Feature H)**: Scoped slot conflict checks (`scoped_staleness=True`), transient `429`/timeout exponential backoff (`(60, 240, 900)` seconds, `MAX_MONITOR_ATTEMPTS = 3`), OAuth `401`/`403` pause-and-push alerts, and crash-safe `event_refs` syncing.
- **Grounded Explanations & Auditability (Feature I)**: Every generated plan/replan carries structured `ExplanationMetadata` (`summary`, `reason_codes`, `matched_constraints`, `unmet_constraints`, `score_breakdown`, `affected_existing_events`) rendered across chat cards and the Goals Dashboard.

---

### 28.2 Existing versus New Architecture

| Layer | Phase 2 Baseline (Preserved) | Phase 3 Additions & Extensions |
|-------|------------------------------|--------------------------------|
| **Schemas** | `planning_schemas.py` (`ActionPlan`, `TaskRecord`, `PlanStatus`) | `goal_schemas.py` (`SchedulingPreferences`, `SchedulingGoal`, `AutomationPolicy`, `GoalRevisionRecord`, `ExplanationMetadata`, `OptimizationReport`); extended `CalendarIntentType` (+6 intents), `CalendarPhaseState` (+10 SSE phases), `ActionPlan` (`goal_id`, `goal_revision`, `automation_level`, `explanation`, `recommendations`) |
| **Persistence** | `task_store.py` (`023_calendar_agent_tasks.sql`) | `024_calendar_phase3_goals.sql` + `preference_service.py` + `goal_store.py` (5 PostgreSQL tables + SQLite test fallback) |
| **Context & Deadlines** | `context_retriever.py` (timetable + `reader.list_events_in_range` + holidays) | Loads `scheduling_preferences`, `automation_policy`, `active_goals`, and `DeadlineSourceProvider` deadlines **even when Google Calendar is unlinked** |
| **Slot Scoring & Plan Compilation** | `slot_engine.py`, `plan_builder.py` | Preference hard/soft constraints (`score_breakdown`), per-turn override flags, `build_goal_action_plan()`, `compute_plan_hash` extended |
| **Autonomous Core** | *(None — user-initiated chat only)* | `goal_engine.py` (`validate_and_create_goal`, `evaluate_goal_progress`, `analyze_schedule_optimization`, `replan_goal`) + `goal_monitor.py` |
| **Execution & Verification** | `plan_executor.py`, `plan_verifier.py` | Policy/scope gates (`validate_goal_auto_execution_allowed`), `scoped_staleness`, failure classifier, `verify_goal_events_state()` |
| **Orchestration & Routing** | `intent_extractor.py`, `agent.py`, `aura_chat_graph.py`, `planner_orchestrator.py` | Phase 3 intent routing, `_handle_phase3_intent`, `>= 3` override tips, UI/backend normalizers, goal approve/reject sync |
| **REST & SSE** | `calendar_routes.py` (`/tasks/*`), `chat_routes.py`, `schemas.py` | 15 Phase 3 REST/SSE endpoints (`/calendar/scheduling-preferences*`, `/calendar/automation-policy*`, `/calendar/goals*`, `/calendar/goals/events`); `approve`/`reject` in `CalendarActionInput` |
| **Frontend (`aura/`)** | `CalendarPlanCard`, `/settings/calendar` OAuth panel | `SchedulingPreferencesPanel`, `AutomationPolicySelector`, `CalendarGoalsDashboard`, `GoalCardItem`, `GoalRecommendationsPanel`, `PlanExplanationBlock`, 9 BFF routes + 2 hooks |

---

### 28.3 File-by-File Implementation Details

| Component | Path | Size (lines) | Responsibility |
|-----------|------|--------------|----------------|
| **DB Migration** | `server/db/migrations/024_calendar_phase3_goals.sql` | 152 | Creates `gcal_scheduling_preferences`, `gcal_scheduling_goals`, `gcal_goal_revisions`, `gcal_monitoring_jobs`, `gcal_goal_notifications` + indexes & `aura_app` grants |
| **Phase 3 Schemas** | `server/rag/pipeline/timetable/goal_schemas.py` | 517 | Pydantic v2 models, `AutomationLevel` (`0..3`), `GoalStatus` enum, HH:MM & window validators, ISO checks |
| **Preference & Policy Service** | `server/rag/pipeline/timetable/preference_service.py` | 418 | Per-user preference CRUD, `>= 3` override tracker (`record_override_observation`), clears accepted suggestions on `upsert_preferences`, `AutomationPolicyError` guard on Level 3 |
| **Goal Store** | `server/rag/pipeline/timetable/goal_store.py` | 1258 | Goal CRUD, `MAX_ACTIVE_GOALS_PER_USER=5` enforcement, revision versioning, `approve_goal_revision` / `reject_goal_revision` returning `GoalRevisionRecord`, `FOR UPDATE SKIP LOCKED` job queue, notification idempotency |
| **Goal Engine** | `server/rag/pipeline/timetable/goal_engine.py` | 1049 | Goal creation planning (never writes GCal on create), drift detection (`_classify_goal_event_refs`), progress evaluator, schedule optimizer, bounded adaptive replanner |
| **Background Monitor** | `server/rag/pipeline/timetable/goal_monitor.py` | 967 | Daemon worker loop (`start_goal_monitor` / `stop_goal_monitor`), Redis tick lock, DB crash `event_refs` sync, policy-gated execution/alerts, backoff retries |
| **Planning Extensions** | `context_retriever.py` (548), `slot_engine.py` (761), `plan_builder.py` (2000), `plan_executor.py` (764), `plan_verifier.py` (355) | 4428 | Preference loading, detailed score breakdowns, goal plan compilation, scoped staleness, Level 0–3 authorization, multi-event Google Calendar state verification |
| **Chat & API Wiring** | `intent_extractor.py` (930), `agent.py` (923), `planner_orchestrator.py` (2597), `calendar_routes.py` (1031), `chat_routes.py` (955), `deps.py`, `schemas.py` | 6436+ | Deterministic/LLM Phase 3 extraction, chat follow-ups (`status`, `update`, `approve`, `reject`), UI-aligned serializers, 15 REST + SSE endpoints, monitor lifecycle startup |
| **Frontend UI & BFFs** | `aura/lib/chat-types.ts`, `aura/app/api/calendar/*`, `aura/hooks/use-scheduling-{preferences,goals}.ts`, `aura/components/features/{settings,dashboard,chat-ui}/*` | <300/UI component | Typed Next.js BFF proxies + SSE relay, React hooks (`EventSource`), Settings preferences/automation UI, Goals Dashboard & Chat explanation blocks |

---

### 28.4 Goal Model

`SchedulingGoal` (`goal_schemas.py`) models an ongoing, revisioned objective scoped strictly to `(goal_id, erp_id)`:
- **Core Targets**: `goal_id`, `erp_id`, `title`, `description`, `goal_type` (`"study" | "exam_prep" | "assignment" | "habit" | "project"`), `subject`, `target_minutes` (`>= 15`), optional `target_sessions`, `priority` (`1..5`), `start_date`, `deadline_at`, and `expires_at`.
- **Progress Tracking**: `completed_minutes`, `scheduled_minutes`, computed `remaining_minutes`, `completion_percent`, and `event_refs` (each ref carrying `event_id`, `google_event_id`, `calendar_id`, `action_id`, `etag`, `summary`/`title`, `start_iso`, `end_iso`, `status`, `html_link`).
- **Constraints**: Stores `preferred_session_minutes` and `session_minutes` inside `constraints` (`constraints_json` DB column); both `plan_builder.build_goal_action_plan` and `goal_engine.evaluate_goal_progress` honor both keys uniformly.
- **Replanning & Concurrency Controls**: `status` (`ACTIVE`, `PAUSED`, `COMPLETED`, `EXPIRED`, `CANCELLED`, `BLOCKED`), `active_task_id`, `current_revision`, `context_fingerprint`, `decision_metadata` (`ExplanationMetadata`), `last_evaluated_at`, `next_evaluation_at`, `last_replan_at`, `cooldown_until`, and `replan_count`. Each revision persists an immutable `GoalRevisionRecord` with `approval_status` (`PENDING`, `APPROVED`, `REJECTED`, `AUTO_APPLIED`, `NOT_REQUIRED`) and `plan_snapshot`.

---

### 28.5 Preference Model

`SchedulingPreferences` (`goal_schemas.py`, persisted in `gcal_scheduling_preferences`) separates deterministic **hard** filters from **soft** scoring preferences:
- **Hard Restrictions (`slot_engine.build_busy_intervals`)**:
  - `avoid_late_night` (`bool`, default `True`) + `late_night_cutoff_hour` (`18..23`, default `22`) generate synthetic `preference_restriction` busy intervals `[cutoff:00, 23:59]` across search days.
  - `blocked_windows` (`list[BlockedWindow]` with `start`, `end`, optional `day` or `date`, optional `reason`) generate `preference_restriction` intervals preventing slot placement unless `ignore_saved_preferences=True`.
  - `lecture_buffer_minutes` (`0..90`, default `15`) pads `timetable` intervals; `min_break_minutes` (`0..120`, default `15`) pads `study_session`/`goal_session`/`planned_sibling` intervals.
- **Daily Caps (`plan_builder._pick_slots_with_prefs`)**:
  - `max_daily_study_minutes` (`30..720`, default `240`) and `max_sessions_per_day` (`1..8`, default `3`) accumulate existing Google Calendar `study_session`/`goal_session` durations on each date before accepting additional slots.
- **Soft Ranking (`slot_engine._score_candidate_detailed`)**:
  - Starts from `base = 50.0`.
  - `preferred_windows`: `+40.0` if inside `[start, end]`, `-10.0` outside.
  - `preferred_days`: `+15.0` if weekday matches, `-20.0` otherwise (`mon..sun`; UI `Monday..Sunday` normalized cleanly by `planner_orchestrator`).
  - `morning_evening_bias` (`morning` `06:00–12:00`, `afternoon` `12:00–17:00`, `evening` `17:00–22:00`, or `balanced`/`neutral`): `+16.0` on match, `-4.0` off-band.
- **Override Learning (`preference_service.record_override_observation`)**:
  - Stores observations in `learned_overrides_json["observations"][field] = {"last_value", "count", "updated_at"}`. Only when `count >= 3` (`OVERRIDE_SUGGESTION_THRESHOLD`) does AURA emit a `PreferenceOverrideSuggestion`. Accepting a suggestion via `PUT /calendar/scheduling-preferences` automatically removes the matching observation key.

---

### 28.6 Goal Lifecycle Diagram

```mermaid
stateDiagram-v2
    [*] --> ACTIVE : "validate_and_create_goal()"
    ACTIVE --> PAUSED : "user pause"
    PAUSED --> ACTIVE : "user resume"
    ACTIVE --> BLOCKED : "infeasible replan or OAuth 401/403"
    PAUSED --> BLOCKED : "OAuth 401/403 on tick"
    BLOCKED --> ACTIVE : "valid replan or OAuth restored"
    ACTIVE --> COMPLETED : "completed_minutes >= target_minutes"
    ACTIVE --> EXPIRED : "deadline_at or expires_at passed"
    PAUSED --> EXPIRED : "deadline_at or expires_at passed"
    BLOCKED --> EXPIRED : "deadline_at or expires_at passed"
    ACTIVE --> CANCELLED : "user cancel"
    PAUSED --> CANCELLED : "user cancel"
    BLOCKED --> CANCELLED : "user cancel"
    COMPLETED --> [*]
    EXPIRED --> [*]
    CANCELLED --> [*]
```

*(Implemented in `goal_store._ALLOWED_STATUS_TRANSITIONS`; `COMPLETED`, `EXPIRED`, and `CANCELLED` are `_TERMINAL_GOAL_STATUSES`.)*

---

### 28.7 Monitoring Workflow

`goal_monitor.py` executes periodic checks under strict pool and concurrency bounds:
1. **Scheduler Lifecycle**: `deps.py::start_background_services()` invokes `goal_monitor.start_goal_monitor()` when `AURA_SCHEDULER_ENABLED=true`, spawning one daemon thread (`_MonitorLoop`) polling every `AURA_PHASE3_MONITOR_INTERVAL_SECONDS` (default `300s`).
2. **Multi-Worker Tick Deduplication**: `run_monitoring_tick(batch_limit=25)` computes a time-bucket key `aura:p3_goal_monitor_tick:{bucket}` and calls `redis_client.set_if_not_exists(...)` (degrading gracefully when Redis is offline).
3. **Housekeeping & Enqueueing**: Expires overdue goals (`goal_store.expire_overdue_goals`), recovers stale jobs whose `locked_until` passed (`goal_store.recover_stale_monitoring_jobs`, `max_attempts=3`), finds `ACTIVE` goals due (`next_evaluation_at <= now` and not already `PENDING`/`RUNNING`), and enqueues idempotent jobs (`goal:{goal_id}:tick:{bucket}`).
4. **Lease-Locked Execution**: Claims due jobs via `goal_store.claim_due_monitoring_jobs` (PostgreSQL `FOR UPDATE SKIP LOCKED`, `DEFAULT_LEASE_SECONDS=300`), closes DB connections, repairs crash-orphaned `active_task.event_refs`, calls `goal_engine.evaluate_goal_progress(...)`, triggers `replan_goal` if drifted/under-covered, and updates job status + notifications.

---

### 28.8 Adaptive Replanning Sequence Diagram

```mermaid
sequenceDiagram
    participant Mon as "goal_monitor / User"
    participant Eng as "goal_engine"
    participant Ctx as "context_retriever"
    participant Slot as "slot_engine / plan_builder"
    participant Store as "goal_store & task_store"
    participant Exec as "plan_executor (GCal)"

    Mon->>Eng: "replan_goal(goal_id, identity, trigger_type)"
    Eng->>Store: "Check cooldown (15m) and daily cap (4/day)"
    Eng->>Ctx: "retrieve_planning_context(start_dt, end_dt)"
    Eng->>Eng: "_classify_goal_event_refs() -> completed, upcoming, missing, conflicted"
    Eng->>Slot: "build_goal_action_plan(remaining_minutes, cleanup_actions, preserved_busy)"
    alt "No free capacity"
        Eng->>Store: "Transition ACTIVE -> BLOCKED + save INFEASIBLE revision"
    else "Valid plan built"
        Eng->>Store: "Create TaskRecord + GoalRevisionRecord"
        alt "Effective policy Level 0 or 1"
            Store-->>Mon: "Save PENDING approval & notify user (0 GCal writes)"
        else "Effective policy Level 2 or 3 (bounded)"
            Mon->>Exec: "execute_plan(task, scoped_staleness=True)"
            Exec->>Store: "Sync verified event_refs & goal progress"
        end
    end
```

---

### 28.9 Scheduling Optimization Algorithm

`goal_engine.analyze_schedule_optimization(identity, context=..., goals=..., range_days=7)` deterministically scans `[range_start, range_end]` across timetable intervals, Google Calendar events (`aura_managed=True`, `aura_kind in ("study_session", "goal_session")`), `SchedulingPreferences`, and `ACTIVE` goals:
1. **Conflict Detection**: Runs `slot_engine.detect_conflicts(..., ignore_event_id=ev_id)` for every managed study/goal session; emits `"critical"` `"conflict"` finding listing `affected_dates`.
2. **Overload Detection**: Aggregates daily minutes & session counts; triggers `"warning"` `"overload"` if daily minutes exceed `prefs.max_daily_study_minutes` or sessions exceed `prefs.max_sessions_per_day`.
3. **Back-to-Back Fatigue**: Checks lecture proximity against `prefs.lecture_buffer_minutes` and inter-session gaps against `prefs.min_break_minutes`; emits `"warning"` `"back_to_back_fatigue"`.
4. **Preference Mismatch**: Checks `prefs.avoid_late_night` against `late_night_cutoff_hour` and `prefs.preferred_windows` bounds; emits `"info"` `"preference_mismatch"`.
5. **Under-Scheduled Goals & Deadline Risk**: Computes `rem_mins = max(0, target_minutes - completed_minutes - scheduled_minutes)` for active goals, probes remaining free pockets via `slot_engine.find_free_slots`, and classifies `"warning"` (`"under_scheduled_goal"`) or `"critical"` (`"deadline_at_risk"`) when available free capacity `< rem_mins`. Overall health resolves to `"at_risk"` (`critical`), `"attention_needed"` (`warning`), or `"healthy"`.

---

### 28.10 Automation Policy Design

Controlled per user in `gcal_scheduling_preferences` (`automation_level`, `automation_disabled`) via `preference_service`:

| Level | Name | Behavior on New Goal / Replan | Enforcement Guard |
|-------|------|-------------------------------|-------------------|
| `0` | `SUGGEST_ONLY` (Default) | Monitors and generates `recommendation_ready` notifications & cards; **0 automatic Google Calendar writes** | `confirm` required in chat/REST to write |
| `1` | `CONFIRM_EVERY_CHANGE` | Proposes bounded plan revisions (`approval_status="PENDING"`, `approval_required` SSE); writes **only** after explicit user approval | Stale revision rejected with `409 Conflict` |
| `2` | `LIMITED_APPROVED_AUTOMATION` | Auto-executes replans **only** when `goal.status == ACTIVE`, policy not disabled, actions stay within `goal_id` scope, and `< MAX_AUTO_EXECUTIONS_PER_DAY (20)` | Deleting external non-goal events raises `TaskStateError` |
| `3` | `ADVANCED_AUTOMATION` | Opt-in expanded automation (`effective_level = 3`) | Blocked (`403` / `AutomationPolicyError`) unless `AURA_ALLOW_ADVANCED_AUTOMATION=true` |
| **Kill-Switch** | `POST /calendar/automation-policy/disable` | Immediately sets `automation_disabled=True, automation_level=0`, forcing `effective_level = 0` mid-tick before any executor write | Checked right before `execute_plan()` in `goal_monitor` |

---

### 28.11 Execution and Recovery Flow

```mermaid
flowchart TD
    A["execute_plan(task, scoped_staleness=True)"] --> B{"Policy Level >= 2 or User Confirmed?"}
    B -- "No / Disabled / Blocked" --> X["Raise TaskStateError"]
    B -- "Yes" --> C{"Re-check live conflicts & scope"}
    C -- "Slot overlaps new external event" --> S["Abort safely with conflict summary"]
    C -- "External delete target outside goal" --> X
    C -- "Valid" --> D["Execute Google Calendar writes (writer.py)"]
    D --> E{"Outcome status"}
    E -- "auth_expired (401/403/token_expired)" --> F["Mark goal BLOCKED + oauth_reauth_required alert + push"]
    E -- "rate_limited (429) or transient (5xx/timeout)" --> G["Enqueue exponential retry (60s, 240s, 900s; max 3 attempts)"]
    E -- "PARTIAL (some created, some failed)" --> H["Preserve succeeded event_refs + replan_goal(partial_recovery)"]
    E -- "COMPLETED" --> I["plan_verifier.verify_action_outcome + update completed/scheduled minutes"]
```

---

### 28.12 Database Schema and Migrations

Migration `server/db/migrations/024_calendar_phase3_goals.sql` (152 lines; applied and idempotently verified across PostgreSQL 18.0 runs `000`–`024`, with automatic SQLite DDL parity inside `preference_service._ensure_table` and `goal_store._ensure_tables`) defines five tables and five partial/composite indexes:

| Table | Primary Key & Foreign Keys | Key Columns & Purpose | Indexes |
|-------|----------------------------|-----------------------|---------|
| `gcal_scheduling_preferences` | `erp_id` | `preferred_days`, `preferred_windows`, `morning_evening_bias`, `min_break_minutes`, `max_daily_study_minutes`, `preferred_session_minutes`, `max_sessions_per_day`, `avoid_late_night`, `late_night_cutoff_hour`, `lecture_buffer_minutes`, `exam_priority_weight`, `blocked_windows`, `learned_overrides_json`, `automation_level`, `automation_disabled` | `erp_id` PK |
| `gcal_scheduling_goals` | `goal_id`, FK `active_task_id -> gcal_agent_tasks(task_id)` | `erp_id`, `title`, `description`, `goal_type`, `subject`, `start_date`, `deadline_at`, `target_minutes`, `target_sessions`, `completed_minutes`, `scheduled_minutes`, `priority`, `constraints_json`, `automation_level`, `status`, `current_revision`, `context_fingerprint`, `event_refs`, `decision_metadata`, `last_evaluated_at`, `next_evaluation_at`, `last_replan_at`, `cooldown_until`, `replan_count`, `expires_at` | `idx_gcal_scheduling_goals_erp_status(erp_id, status)`, `idx_gcal_scheduling_goals_next_eval(next_evaluation_at)` (`WHERE status = 'ACTIVE'`) |
| `gcal_goal_revisions` | `id` (or synthetic SQLite key), FK `goal_id -> gcal_scheduling_goals` | `erp_id`, `revision`, `trigger_type`, `status`, `reason_summary`, `decision_metadata`, `plan_snapshot`, `approval_status`, `approved_at`, `created_at` | `idx_gcal_goal_revisions_erp_goal(erp_id, goal_id, revision DESC)` |
| `gcal_monitoring_jobs` | `job_id`, FK `goal_id -> gcal_scheduling_goals` | `erp_id`, `trigger_type`, `status`, `idempotency_key` (`UNIQUE`), `attempt`, `next_run_at`, `locked_until`, `heartbeat_at`, `last_error` | `idx_gcal_monitoring_jobs_due(status, next_run_at)` (`WHERE status IN ('PENDING','RUNNING')`) |
| `gcal_goal_notifications` | `notification_id`, FK `goal_id -> gcal_scheduling_goals` | `erp_id`, `kind`, `severity`, `title`, `body`, `payload`, `idempotency_key` (`UNIQUE`), `read_at`, `pushed_at`, `created_at` | `idx_gcal_goal_notifications_erp_created(erp_id, created_at DESC)` |

*All tables grant `SELECT, INSERT, UPDATE, DELETE` to `aura_app` when that role exists (`DO $$ ... END $$`), matching migrations `021`–`023`.*

---

### 28.13 API and SSE Contracts

All routes are authenticated via `require_identity` (`erp_id` sourced strictly from verified HS256 JWT; never dependent on client-supplied user IDs) and proxied through matching Next.js BFF handlers in `aura/app/api/calendar/*`:

| Method & Backend Path | Next.js BFF Route | Role & Guards | Response / Status Codes |
|-----------------------|-------------------|---------------|--------------------------|
| `GET /calendar/scheduling-preferences` | `GET /api/calendar/scheduling-preferences` | Student / Faculty | Normalized UI preferences (`Monday..Sunday`, `{start_time, end_time}`, `neutral` bias, `learned_overrides`) |
| `PUT /calendar/scheduling-preferences` | `PUT /api/calendar/scheduling-preferences` | Student / Faculty | Validates & persists update; clears accepted `learned_overrides` (`200` / `422`) |
| `DELETE /calendar/scheduling-preferences` | `DELETE /api/calendar/scheduling-preferences` | Student / Faculty | Resets preferences to defaults (`200`) |
| `POST /calendar/scheduling-preferences/reset-learned` | `POST /api/calendar/scheduling-preferences/reset-learned` | Student / Faculty | Clears learned override observations while retaining manual settings (`200`) |
| `GET /calendar/automation-policy` | `GET /api/calendar/automation-policy` | Student / Faculty | `AutomationPolicy` (`automation_level`, `automation_disabled`, `effective_level`, `advanced_automation_allowed`) |
| `PUT /calendar/automation-policy` | `PUT /api/calendar/automation-policy` | Student only (`403` Faculty) | Updates policy; returns `403` on Level 3 unless `AURA_ALLOW_ADVANCED_AUTOMATION=true` |
| `POST /calendar/automation-policy/disable` | `POST /api/calendar/automation-policy/disable` | Student / Faculty | Kill-switch setting `automation_disabled=True, automation_level=0` (`200`) |
| `GET /calendar/goals` (`?status=`) | `GET /api/calendar/goals` | Student / Faculty | `GoalDashboardData`: `{goals, pending_approvals, recommendations, notifications, action_history, automation_policy}` (`422` invalid status) |
| `POST /calendar/goals` | `POST /api/calendar/goals` | Student only | Creates goal + `PENDING` revision (`201`; `409` on `>5` active goals; `403` L3 disabled; `422` invalid/past deadline) |
| `GET /calendar/goals/{goal_id}` | `GET /api/calendar/goals/[goalId]` | Student / Faculty (`erp_id` scoped) | `{goal, revisions, pending_revision, notifications}` (`404` missing/other user) |
| `PATCH /calendar/goals/{goal_id}` | `PATCH /api/calendar/goals/[goalId]` | Student only (`erp_id` scoped) | Partial constraint/target/priority/automation update (`200`, `403`, `404`, `409`, `410`, `422`) |
| `POST /calendar/goals/{goal_id}/{action}` | `POST /api/calendar/goals/[goalId]/action` | Student only (`pause`, `resume`, `cancel`, `evaluate`, `replan`, `approve`, `reject`) | Executes/transitions goal action; enforces `409` on stale revision/unlinked calendar, `410` expired, `404` missing |
| `GET /calendar/goals/{goal_id}/progress` | *(Direct backend API)* | Student / Faculty | `GoalProgressSummary` (`200` / `404`) |
| `GET /calendar/goals/{goal_id}/recommendations` | *(Direct backend API)* | Student / Faculty | Goal-scoped `OptimizationFinding[]` with `affected_dates` (`200` / `404`) |
| `GET /calendar/goals/{goal_id}/pending-approval` | *(Direct backend API)* | Student / Faculty | Current `PENDING` `GoalRevision` or `null` (`200` / `404`) |
| `GET /calendar/goals/{goal_id}/history` | *(Direct backend API)* | Student / Faculty | `{goal_id, revisions, history}` (`200` / `404`) |
| `GET /calendar/goals/notifications` | *(Direct backend API)* | Student / Faculty | Per-user `notifications` list (`?unread_only=`, `?limit=`) |
| `POST /calendar/goals/notifications/{id}/read` | `POST /api/calendar/goals/notifications/[notificationId]/read` | Student / Faculty | Marks notification read idempotently (`200` / `404`) |
| `GET /calendar/goals/events` | `GET /api/calendar/goals/events` | Student / Faculty (`text/event-stream`) | Emits `goal_progress_updated`, `goal_created`, `replanning`, `approval_required`, `: keepalive` without holding DB connections across sleeps (`?once=true` for snapshot tests) |
| `POST /chat` & `POST /chat/stream` | `POST /api/chat` | `CalendarActionInput` | Supports `"approve"` / `"reject"`, `goalId`, `goalRevision`; SSE emits `goal_created`, `evaluating`, `recommendation_ready`, `replanning`, `partial_failure`, `goal_progress_updated`, `approval_required` |

---

### 28.14 Frontend Component Details

All Phase 3 frontend modules live strictly inside `aura/` (leaving `aura/components/ui/*` and project configs untouched, zero `any`, every component `< 300` lines):
- **Types (`aura/lib/chat-types.ts`)**: `SchedulingPreferences`, `PreferenceOverrideSuggestion`, `AutomationPolicy`, `SchedulingGoal`, `GoalRevision`, `GoalNotification`, `GoalActionHistoryItem`, `GoalRecommendation` (`affected_dates?`), `PlanExplanation`, `CalendarStatusPhase`, extended `CalendarPlanDecision` (`"approve" | "reject"`, `goalId?`, `goalRevision?`).
- **Hooks**:
  - `aura/hooks/use-scheduling-preferences.ts` (`253` lines): Loads & updates preferences/policy, resets defaults or learned overrides, disables automation, surfaces toast feedback.
  - `aura/hooks/use-scheduling-goals.ts` (`332` lines): Manages `GoalDashboardData`, single optional `EventSource("/api/calendar/goals/events")` listener (`subscribeEvents` guard preventing duplicate SSE connections), goal creation, updates, lifecycle actions (`pause`/`resume`/`cancel`/`evaluate`/`replan`/`approve`/`reject`), notification reads, and kill-switch.
- **Settings UI**:
  - `aura/components/features/settings/SchedulingPreferencesPanel.tsx` (`291` lines): Weekday toggles, preferred study window inputs, time-of-day selector, numeric caps/buffers, blocked-window builder, and one-click "Accept" / "Reset Learned" chips.
  - `aura/components/features/settings/AutomationPolicySelector.tsx` (`104` lines): Radiogroup for Levels `0–2` (showing `Level 3` only when `advanced_automation_allowed` is `true`) + `#disable-automation-btn` kill-switch.
- **Dashboard & Chat UI**:
  - `aura/components/features/dashboard/StudentAcademicDashboard.tsx` (`219` lines) + `CalendarGoalsDashboard.tsx` (`299` lines) + `GoalCardItem.tsx` (`197` lines) + `GoalRecommendationsPanel.tsx` (`267` lines): Single shared `goalsState` passed cleanly to avoid duplicate `EventSource` connections; renders severity-coded alerts (`"critical"` red, `"warning"` amber, `"success"` green, `"info"` neutral), pending approval cards with Approve/Reject actions and non-timed delete items, proactive recommendations, expandable action history, goal creation/edit forms, and status filters.
  - `aura/components/features/chat-ui/PlanExplanationBlock.tsx` (`149` lines) & `CalendarPlanCard.tsx` (`295` lines): Renders `goal_progress` bars, matched/unmet constraint pills, `affected_existing_events` summaries, `recommendations`, and `approval_required` interactive decisions (`hiding` empty `explanation` objects automatically).
  - `aura/app/api/auth/history/route.ts`: Persists chat `recommendations` (`affected_dates` `.nullish()`) and `citations` (`title` `.nullish()`) safely without Zod HTTP 400 drift.

---

### 28.15 Security Architecture

1. **Identity Isolation (`erp_id` Enforcement)**:
   - Every REST route depends on `require_identity` (HS256 JWT). Queries in `preference_service`, `goal_store`, `goal_engine`, and `task_store` filter strictly by `erp_id` (`WHERE goal_id = ? AND erp_id = ?`). Cross-user access returns `404` without leaking resource existence.
   - `intent_extractor._apply_deterministic_guards` strips injected `erp_id`, `student_id`, `role`, and `confirm` keys from both `timetable_edit` and `preference_patch`, clamps unrequested `automation_level == 3`, and classifies bulk-wipe prompt injections as `UNSUPPORTED_REQUEST`.
2. **Role Enforcement & Background Parity**:
   - Guests are rejected (`401`/`403` on REST; sign-in prompt in chat).
   - Faculty accounts are restricted to read-only operations (`403` on goal creation/mutation and automation policy updates; read-only denial in chat), while retaining personal preference management and read-only optimization diagnostics.
   - `goal_monitor._resolve_background_identity()` verifies active student role parity from `user_identity_map` before executing automated actions, and re-reads `preference_service.get_automation_policy(erp_id)` immediately before calling `plan_executor.execute_plan`.
3. **OAuth & Calendar Scope Safety**:
   - External Google Calendar deletes in `plan_executor.execute_plan` verify that target event IDs belong strictly to the approved goal's own `event_refs` (`scoped_staleness=True`); unrelated user events are never modified or deleted.
   - Approving a goal revision when Google Calendar is unlinked raises `GoalStateError` (`409 Conflict`), preserving `PENDING` revision state instead of falsely marking writes applied.

---

### 28.16 Test Strategy

Phase 3 verification spans Section 9 (`§9A–§9L`) across offline mocked units, real PostgreSQL 18.0 + live Groq integration, Google Calendar v3 roundtrips, and React Testing Library/Vitest:
- **Unit & Engine (`§9A–§9G`)**: Deterministic preference filtering, daily cap enforcement, time-of-day scoring, `>= 3` override thresholds, goal lifecycle transitions, deadline expiration, overload/fatigue/conflict detection, cooldown & `4/day` cap, Level `0–3` execution gating, scoped staleness, partial failure preservation, `401`/`429`/`5xx` classification, and crash-safe worker contention (`test_calendar_phase3_goals.py`, `test_calendar_phase3_preferences_optimizer.py`, `test_calendar_phase3_monitor_recovery.py`).
- **Integration, REST/SSE & Security (`§9H`, `§9I`, `§9L`)**: End-to-end chat + `/chat/stream` + `/calendar/goals/events` + all REST sub-routes + `approve`/`reject` + error codes (`401`/`403`/`404`/`409`/`410`/`422`) + cross-user & role boundary enforcement (`test_calendar_phase3_integration_api.py`).
- **Live External Tests**: Real PostgreSQL 18.0 (`000`–`024`), real Groq LLM (`LLM_PROVIDER_ORDER=groq`), and real Google Calendar API v3 roundtrips (`server/tests/test_calendar_live_api.py`).
- **Frontend (`aura/`)**: ESLint, TypeScript `tsc --noEmit`, Vitest (`calendar-phase3-frontend.test.tsx`), and Next.js production `next build` (`aura/tests/e2e/calendar-phase3-dashboard.spec.ts` type-checked; browser run awaits CI Chromium binary).

---

### 28.17 Test Case Inventory

| Suite File | Key Phase 3 Test Functions | Scope Covered |
|------------|----------------------------|---------------|
| `server/rag/pipeline/tests/test_calendar_phase3_goals.py` | Preference CRUD, `3x` override & reset, policy Level 0–3, `MAX_ACTIVE_GOALS=5`, status state machine, revision history, `FOR UPDATE SKIP LOCKED` concurrency, stale lease recovery, notification idempotency, mocked Postgres paths, helper edges | DB stores & concurrency |
| `server/rag/pipeline/tests/test_calendar_phase3_preferences_optimizer.py` | Unlinked context retrieval, `GoalDeadlineProvider` edge cases, `slot_engine` prefs & overrides, goal create/eval/complete/expiry/infeasible, `analyze_schedule_optimization` findings, adaptive replanning cooldown/cap, Level 0–3 execution & scoped staleness, `verify_goal_events_state`, partial recovery | Engine, optimizer, executor, verifier |
| `server/rag/pipeline/tests/test_calendar_phase3_monitor_recovery.py` | Daemon lifecycle, active vs paused/cancelled/expired/blocked filtering, Redis dedup + fallback, mid-tick policy downgrade/disable, `20/day` auto-exec cap, `429` exponential backoff, `401` OAuth pause + push notification, crash `event_refs` recovery, PG worker queries | Bounded background monitor |
| `server/rag/pipeline/tests/test_calendar_phase3_integration_api.py` | Workflows 1–6 (prefs + 3x override, goal REST approve/replan/reject, chat goal card + optimization, unlinked 409 & partial failure, Level 0–3 & kill-switch), `404`/`409`/`410`/`422`, `/calendar/goals/events` SSE, `/chat/stream` SSE, §7 sub-routes (`progress`/`recommendations`/`pending-approval`/`history`/`notifications`), security §9L, deterministic guards | Full API, chat graph, SSE & security |
| `server/tests/test_calendar_live_api.py` | `test_real_google_calendar_phase3_goal_roundtrip`, `test_real_groq_phase3_intent_extraction`, `test_live_groq_phase3_goal_lifecycle_and_replan_e2e` (+ 4 Phase 1/2 live tests) | Opt-in live GCal v3, Groq & PG 18.0 |
| `aura/tests/calendar-phase3-frontend.test.tsx` | Preferences/Automation UI (`SchedulingPreferencesPanel`, `AutomationPolicySelector`), `CalendarGoalsDashboard`, `GoalRecommendationsPanel` (`critical`/`success`/delete items/hidden empty explanation), `CalendarPlanCard`, single `EventSource`, SSE proxy `401` & verbatim relay, Zod `history` nullish toleration | React components, hooks & BFFs |

---

### 28.18 Test Execution Results

All verification commands below executed cleanly after the final `#60` and `#62` edits, with temporary `.cov` artifacts and disposable `aura_phase3_test` DB removed afterward (`#63` / `#64` / `task-1846`):

| Suite | Command / Filter | Result | Notes & Honest Exclusions |
|-------|------------------|--------|---------------------------|
| **Pipeline Unit & Integration (`server/rag/pipeline/tests`)** | `-m "not integration" -k "not test_transcribe_audio_synthetic_wav"` (ignoring `test_chunker_boundaries.py`, `test_dls_pipeline.py`, `test_ingestion_metadata.py`, `test_chunk_text_preservation.py`) | **1,556 passed, 78 skipped, 3 deselected in 17.72s** | Excluded suites require heavy ML/`transformers` or ingested corpus DB outside `requirements-lite.txt` |
| **Server Tests (`server/tests`)** | `-m "not integration"` (ignoring `test_chunk_text_preservation.py`, `test_ingested_corpus.py`, `test_retrieval_corpus_coverage.py`) | **334 passed, 20 skipped, 7 deselected, 30 subtests passed in 17.06s** | Excluded corpus/preservation suites |
| **AST Write-Tool Guard** | `server/rag/pipeline/tests/test_write_tool_removal.py` | **2 passed in 0.07s** | Confirms zero unguarded write HTTP calls in `google_calendar/` |
| **PostgreSQL 18.0 (`aura_phase3_test`) + PG Contract Checks** | `migrate.py` (`000`–`024`) x2 + 6 PG suites + direct `approve`/`reject`/subroute PG verification | **64 passed in 2.65s** + `PG_REVERIFY_ALL_OK` | Real PostgreSQL 18.0 (`127.0.0.1:5432`); disposable DB dropped cleanly afterward |
| **Live Integration (`server/tests/test_calendar_live_api.py`)** | Real Google Calendar API v3 (3 tests) + Real Groq + PG 18.0 (4 tests, including `test_live_groq_phase3_goal_lifecycle_and_replan_e2e`) | **7 passed in 140.25s** (`task-1846`) | Executed with live `.env` & test OAuth credentials; clean teardown in `finally` |
| **Frontend Lint / Type-Check / Unit (`aura/`)** | `npm run lint`, `npm run type-check`, `npm test` | **0 lint errors** (5 baseline warnings), **0 TS errors**, **24 files / 238 tests passed** | Zero warnings in Phase 3 files |
| **Frontend Production Build (`aura/`)** | `npm run build` (CI env vars) | **Passed (43/43 routes)** | `aura/next-env.d.ts` restored clean; `calendar-phase3-dashboard.spec.ts` type-checked but not browser-executed without local Chromium |

---

### 28.19 Coverage Report

Measured during the full `server/rag/pipeline/tests` run (`#64`, `--cov-branch --cov-report=term-missing`; TOTAL **84%** combined across all 11,287 statements and 4,112 branches):

| Module | Statements | Branch | Combined | Uncovered Areas / Notes |
|--------|------------|--------|----------|-------------------------|
| `pipeline/timetable/planning_schemas.py` | **100.0%** (316/316) | **100.0%** (4/4) | **100.0%** | — |
| `pipeline/timetable/goal_schemas.py` | **98.7%** (388/393) | **91.7%** (44/48) | **98.0%** | — |
| `pipeline/timetable/goal_store.py` | **98.2%** (428/436) | **92.3%** (131/142) | **96.7%** | Exceeds 90% branch target |
| `pipeline/timetable/goal_engine.py` | **97.9%** (374/382) | **92.0%** (149/162) | **96.1%** | Exceeds 90% branch target |
| `pipeline/timetable/task_store.py` | **97.6%** (205/210) | **90.0%** (63/70) | **95.7%** | Exceeds 90% branch target |
| `pipeline/timetable/preference_service.py` | **96.5%** (167/173) | **90.0%** (45/50) | **95.1%** | Exceeds 90% branch target |
| `pipeline/timetable/slot_engine.py` | **95.7%** (447/467) | **92.1%** (221/240) | **94.5%** | Exceeds 90% branch target |
| `pipeline/timetable/plan_builder.py` | **95.2%** (530/557) | **91.8%** (257/280) | **94.0%** | Exceeds 90% branch target |
| `pipeline/timetable/plan_verifier.py` | **94.4%** (135/143) | **90.6%** (58/64) | **93.2%** | Exceeds 90% branch target |
| `pipeline/timetable/plan_executor.py` | **94.1%** (365/388) | **91.1%** (173/190) | **93.1%** | Exceeds 90% branch target |
| `pipeline/timetable/context_retriever.py` | **93.3%** (237/254) | **91.9%** (68/74) | **93.0%** | Exceeds 90% branch target |
| `pipeline/timetable/goal_monitor.py` | **93.4%** (365/391) | **87.5%** (119/136) | **91.8%** | Uncovered: daemon loop sleep/thread shutdown helpers; single-tick & recovery core >90% |
| `pipeline/timetable/intent_extractor.py` | **92.5%** (356/385) | **87.1%** (223/256) | **90.3%** | Exceeds 85% target; missing live LLM malformed-JSON edge branches covered by live Groq suite |
| `pipeline/timetable/calendar_mcp_client.py` | **92.7%** (152/164) | **80.4%** (37/46) | **90.0%** | — |
| `pipeline/timetable/planner_orchestrator.py` | **90.4%** (1014/1122) | **83.7%** (442/528) | **88.2%** | Remaining misses: defensive fallback guards & optional Phase 2 follow-up phrasing branches (`85.2%` pure branch reached when filtered to Phase 1–3 tests) |
| `pipeline/timetable/agent.py` | **86.6%** (278/321) | **78.6%** (110/140) | **84.2%** | Native LLM tool-loop fallbacks |
| `pipeline/aura_chat_graph.py` | **80.7%** (775/960) | **68.9%** (237/344) | **77.6%** | Non-calendar RAG/Pulse/memory graph nodes |
| `api/routes/chat_routes.py` | **89.2%** (445/499) | **69.9%** (109/156) | **84.6%** | Timeout/queue/cache branches |
| `api/routes/calendar_routes.py` | **74.5%** (401/538) | **44.8%** (52/116) | **69.3%** | Phase 1 browser OAuth redirect/callback branches; all Phase 3 REST endpoints exercised |

---

### 28.20 Known Limitations

1. **Academic / LMS Deadline Ingestion Gap**: `DeadlineSourceProvider` is cleanly implemented for user goals (`GoalDeadlineProvider`) and calendar events (`ExamCalendarDeadlineProvider`), while live DAU ERP/LMS assignment and official exam feeds remain unintegrated because no institutional LMS API/table exists yet.
2. **Playwright Live Chromium Execution**: `aura/tests/e2e/calendar-phase3-dashboard.spec.ts` is type-checked (`npm run type-check`) and bundled, but was not executed against a live browser locally due to the absence of the Playwright Chromium binary.
3. **Pure Branch Targets on Orchestrator & Monitor Thread Loops**: In `#64`'s offline suite, `goal_monitor.py` achieved **93.4% statement / 87.5% branch (91.8% combined)** and `planner_orchestrator.py` achieved **90.4% statement / 83.7% branch (88.2% combined)**, with remaining misses concentrated in background thread `Event.wait` sleep loops and legacy defensive catch-alls.
4. **Polling-Based Goal SSE Stream**: `/calendar/goals/events` diffs PostgreSQL snapshots every `2.0s` (with clean connection release between sleeps) rather than subscribing to PostgreSQL `LISTEN/NOTIFY` or Redis Pub/Sub fan-out.

---

### 28.21 Deployment and Environment Changes

- **Database Migration**: Run `server/db/migrate.py` to apply `024_calendar_phase3_goals.sql` before starting API workers.
- **Environment Variables (names only)**:
  - `AURA_ALLOW_ADVANCED_AUTOMATION` (default `"false"`): gates `AutomationLevel.ADVANCED_AUTOMATION` (`Level 3`). Keep `"false"` unless opt-in high-trust automation is explicitly enabled.
  - `AURA_PHASE3_MONITOR_INTERVAL_SECONDS` (default `"300"`): interval between bounded `goal_monitor` ticks (requires `AURA_SCHEDULER_ENABLED="true"`).
  - `AURA_CALENDAR_SYNC_ENABLED` (default `"false"` in blueprint; set `"true"` where Google Calendar writes are enabled).
  - Existing variables (`AUTH_DB_URL`, `GOOGLE_CALENDAR_VAULT_KEY`, `GOOGLE_CALENDAR_VAULT_DB`, `GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`, `GOOGLE_CALENDAR_SEMESTER_END`, `INTERNAL_JWT_SECRET`, `GROQ_API_KEY`, `REDIS_URL`) remain required per deployment environment.

---

### 28.22 Future Improvements

1. **Academic LMS / ERP Deadline Provider**: Implement an `LMSDeadlineProvider` adhering to `DeadlineSourceProvider` once assignment/exam tables are exposed in AURA PostgreSQL.
2. **Redis Pub/Sub / `LISTEN/NOTIFY` Goal SSE**: Replace 2-second snapshot diffs in `/calendar/goals/events` with Redis Pub/Sub events published by `goal_store` / `goal_monitor` for sub-second multi-worker push updates.
3. **Natural-Language Exception Editing for Recurring Sessions**: Support `RRULE` exception patching on recurring goal habits and automatic post-exam goal archival.
4. **CI Playwright Matrix & Monitor Thread Coverage**: Add Playwright Chromium execution (`npx playwright install chromium`) and threaded shutdown unit assertions in CI to bring `goal_monitor.py` pure branch coverage above `90%`.

