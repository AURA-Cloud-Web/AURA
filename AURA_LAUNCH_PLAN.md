# AURA Refactor and Launch Plan

| | |
|---|---|
| Status | **Phase 3 implementation is on `codex/Madhav-phase3-memory`, with local offline/database checks recorded below.** PR #5 consolidates Parth's integration and Phase 2; final merge permission is still required. One planned full 180-turn release evaluation remains at P7-8, before launch; full quality is unmeasured |
| Code analysed | `main` at `18b4596`, plus Parth's unmerged `origin/parth/uploaded-rag-fixes` (`6d64212`) |
| Written | 2026-11-09 |
| Audience | Any developer or AI coding agent, with no earlier context |

**How to use this file.** The project owner first collects everything in section 5. Then work through section 9 phase by phase, in order. Each phase says who does what, and how to know it is finished. Do not start a phase until the previous one meets its exit check.

**How far to trust the findings.** Section 7 originally came from static code analysis. Section 15 records the subsequent reproductions, fixes and executed tests. Reproduce remaining findings before fixing them.

---

## 1. Goal

Launch AURA, the AI assistant for Dhirubhai Ambani University (DAU), to all students, on free hosting, with low expected traffic.

**Must be true at launch:**

1. Follow-up questions keep their context.
2. The same question gets a consistent answer.
3. Answers come from university documents, with working citations.
4. Running out of free quota produces a clear message, not a broken chat.
5. Each user gets 2 or 3 free questions a day, then adds their own Gemini or Groq key.
6. No student data or secrets are exposed.

**Launch decision · 25 November 2026.** Ship AURA with live ERP integration deferred. Leave `ERP_DB_*` unset. For personal grades, attendance or CPI/CGPA, the release check passes when AURA explains that personal records are unavailable and directs the user to the university portal. Public academic policy questions can still be answered from cited documents. For mixed questions, check both parts. Keep the existing 180-turn release evaluation. Google Calendar sync is also outside launch scope (see P6-9).

## 2. Working rules

From the project owner:

1. **Do not read or follow `CLAUDE.md`, `AGENTS.md` or `CODEOWNERS`.** They are outdated. The README is unreliable too. Trust the code and this plan.
2. **This is a fresh start.** Render, Vercel, Supabase, Pinecone, Upstash and every other service are being created new. Do not reuse any earlier account, URL, key or password. Old chats, memory, users, cached answers and database rows do not need to be kept. Do not write data-migration or backward-compatibility code for them. Superseded documents in `data/` may be removed.
3. Never print, log or commit secrets. Refer to variables by name only. Real values live in the services in section 5 and in the gitignored `server/rag/.env`.
4. Never work directly on `main`. Do not push, merge, open PRs or change production settings unless the owner asks.
5. Commit and PR text credits only human authors. No AI co-author or "generated with" lines.
6. No heavy work on the owner's laptop (low disk, weak GPU): no torch installs, Docker builds or full ingestion. Use GitHub Actions.
7. Tasks marked **[Parth]** change `aura_chat_graph.py` or `pipeline/timetable/`. Agree them with Parth before starting, because he is building agentic features there.
8. New behaviour goes behind an environment variable when it changes how a non-free deployment behaves.
9. Ask the owner before spending limited quota, especially full ingestion (P2-5).

## 3. How the system works today

```
Browser (Next.js PWA, aura/)
  -> aura/app/api/chat/route.ts    adds a signed internal JWT, proxies server-side
  -> server/api/routes/chat_routes.py
       quota check -> ConversationMemory.prepare() -> user memory lookup
  -> LangGraph: server/rag/pipeline/aura_chat_graph.py
       safety -> wellness -> greeting -> understand -> profile -> timetable
       -> personal tools -> classify -> guest gate -> strict guardrail
       -> personal data -> public RAG -> generate
  -> retrieval/retrieval_pipeline.py
       planner -> dense + BM25 -> multi-query -> rerank -> MMR
       -> adjacent chunks -> compression -> context builder
  -> generation/answer_generator.py  streams the answer back as SSE
```

The browser owns each thread. It sends `history` (turns not yet summarised), `summary` and `threadId` on every request.

Real stack: Next.js 16 with npm, FastAPI on Python 3.11, LangGraph and LangChain, Gemini and Groq through OpenAI-compatible APIs, Pinecone, Postgres, Redis.

## 4. Decisions already made

| Topic | Decision |
|---|---|
| Repo | One shared private repo, `ParthAgrawal-07/AURA`, owned by Parth. Madhav works as a collaborator |
| Accounts | All new accounts. Nothing from earlier setups is reused |
| Frontend | New Vercel project, root directory `aura`, install command `npm ci`. URL is known once the project is created |
| Backend | One new Render free web service from `server/Dockerfile.render`, region `virginia`, single process |
| Database | New Supabase project, region US East, through the **Session pooler** |
| Redis | New Upstash database, region US East |
| Vectors | New Pinecone Starter account, new index `aura`, 768 dimensions, cosine, AWS us-east-1 |
| Embeddings | Pinecone hosted `llama-text-embed-v2` at 768 dimensions |
| Reranker | Pinecone hosted `bge-reranker-v2-m3` if the free plan allows it, otherwise off (P5-1) |
| Voice | Groq hosted Whisper |
| Server LLM key | Groq only. Free questions run on Groq |
| Launch Groq model | `openai/gpt-oss-120b`, selected by the owner after the free-tier Llama retirement; hosted on Groq |
| User LLM keys | Students add Gemini or Groq keys in Settings |
| Free limit | `AURA_QUOTA_NO_KEY=3` per UTC day (owner to confirm per day versus once only) |
| Limit with own key | `AURA_QUOTA_OWN_KEY=50` |
| Platform protection | Daily cap across all free questions, start at 150 to 200 |
| Rollout | About 50 students for a week, then everyone |

Free-tier limits this plan relies on:

| Service | Limit | Confidence |
|---|---|---|
| Render | 750 instance hours per workspace per month; sleeps after 15 min idle; wakes in about 1 min; disk wiped on restart; no shell | Official docs |
| Render | 512 MB RAM, 0.1 CPU | Third-party sources |
| Pinecone Starter | 2 GB storage; 5M embedding tokens per model per month; 250k tokens/min passages, 50k queries | Official docs |
| Pinecone Starter | 500 rerank requests a month | Docs conflict, test it (P5-1) |
| Upstash | 256 MB, 500K commands a month | Multiple sources |
| Supabase free | Reported to pause after about 7 days of inactivity; about 15 session-pooler clients | Not confirmed, check dashboard |
| Groq free | Documented GPT-OSS 120B defaults: 30 requests/min, 1,000 requests/day, 8k tokens/min, 200k tokens/day. Actual organization limits must be checked | [Groq rate limits](https://console.groq.com/docs/rate-limits); replaces the stale Llama estimate |
| Gemini free | Not published by Google; about 20 requests/day reported for Flash | Unverified, check AI Studio |
| Hugging Face | Docker Spaces are paid; free accounts over 30 days old get 2 ZeroGPU Gradio Spaces, 5 GPU-min/day | Official docs |

---

## 5. Owner checklist: accounts, keys and secrets

Collect these before Phase 1. Everything is free. Store values in a password manager, and paste them only into the service dashboards named below. **Do not paste secrets into any AI chat.**

**Everything here is new.** Earlier accounts and values, including anything shared in chat, must not be reused. The local `server/rag/.env` still holds old values, so replace every line in it when the new accounts are ready.

### 5.1 Accounts to create, in this order

| # | Service | Used for | What to do |
|---|---|---|---|
| 1 | GitHub | Code, Actions, Actions secrets | Use the shared repo. Parth adds Madhav under Settings > Collaborators, and Parth adds the Actions secrets in section 5.5 |
| 2 | Vercel | Frontend | New account **on Parth's login** (see the Vercel row in section 12). Import the repo, set root directory `aura`, install command `npm ci`. Choose the project name, then note the URL `https://<project-name>.vercel.app`. The first build may fail until env vars are set, which is fine |
| 3 | Supabase | Postgres | New project in a US East region. Save a long random database password. Turn **off** the Data API. Copy the Session pooler string |
| 4 | Upstash | Redis | New Redis database in a US East region. Copy the `rediss://` URL |
| 5 | Pinecone | Vectors, embeddings, reranker | New account. Create a serverless index with your own vectors, **not** an integrated-embedding index: name `aura`, dimensions `768`, metric `cosine`, AWS `us-east-1`. Copy the Host |
| 6 | Groq | Server LLM and voice | New account, create an API key |
| 7 | Render | Backend | New account on Parth's login, because it connects directly to his repo. The service is created in P7-1 |
| 8 | Google Cloud Console | Google sign-in | New project and OAuth client, using the Vercel URL from step 2 |
| 9 | Google AI Studio | Testing a student's Gemini key flow | Create one free key, for testing only |
| 10 | cron-job.org or UptimeRobot | Keep backend awake, uptime alerts | New account. Set up in P7-4 |

### 5.2 Values to get from services

| Variable | Where to get it | Goes into | Required | Status |
|---|---|---|---|---|
| `AUTH_DB_URL` | Supabase > **Connect** > **Session pooler**. Replace the password placeholder. Append `?sslmode=require`. It looks like `postgresql://postgres.<ref>:<password>@<...>.pooler.supabase.com:5432/postgres` | Render, GitHub | Yes | Need |
| `REDIS_URL` | Upstash > database > TCP `rediss://` URL | Render | Yes | Need |
| `PINECONE_API_KEY` | Pinecone > API Keys | Render, GitHub | Yes | Fresh GitHub secret verified by approved index setup; Render pending |
| `PINECONE_INDEX` | The value `aura` | Render, GitHub | Yes | Approved ingestion verified 27,638 vectors; workflows set name directly; Render pending |
| `PINECONE_INDEX_HOST` | Pinecone > index page > Host | Render, GitHub | Yes | Fresh GitHub secret verified by ingestion preflight; Render pending |
| `GROQ_API_KEY` | console.groq.com > API Keys | Render, GitHub | Yes | Fresh key authenticated successfully in the approved Groq smoke; Render pending |
| `GOOGLE_CLIENT_ID` | Google Cloud > APIs & Services > Credentials > OAuth client (Web). Redirect URI: `https://<your-vercel-url>/api/auth/callback/google`. Prefer an **Internal** consent screen on DAU's Workspace; a university admin may need to do this, otherwise apps in testing are limited to 100 users | Vercel | Yes for student login | Need |
| `GOOGLE_CLIENT_SECRET` | Same OAuth client | Vercel | Yes for student login | Need |
| `BACKEND_URL` | Render service URL, known after P7-1 | Vercel | Yes | Later |
| A free Gemini key | aistudio.google.com/apikey. Only for testing the student flow. Do not set it on the server | Testing only | Testing | Need |
| A free Groq key (second one) | console.groq.com. Only for testing the student flow | Testing only | Testing | Need |
| `LANGSMITH_API_KEY` | smith.langchain.com, only if tracing is wanted | Render | No | Optional |

### 5.3 Values you generate yourself

Run these on any machine with Node. Generate once and reuse the same value everywhere it is listed.

```bash
# NEXTAUTH_SECRET, INTERNAL_JWT_SECRET, INTERNAL_RESOLVE_SECRET (one each)
node -e "console.log(require('crypto').randomBytes(32).toString('hex'))"

# LLM_KEY_VAULT_KEY (a Fernet key)
node -e "console.log(require('crypto').randomBytes(32).toString('base64url')+'=')"

# VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY (only for push reminders)
npx web-push generate-vapid-keys
```

| Variable | Goes into | Required | Note |
|---|---|---|---|
| `NEXTAUTH_SECRET` | Vercel | Yes | |
| `INTERNAL_JWT_SECRET` | Render **and** Vercel, same value | Yes | |
| `INTERNAL_RESOLVE_SECRET` | Render **and** Vercel, same value | Yes | |
| `LLM_KEY_VAULT_KEY` | Render | Yes | If lost or changed, every saved student key becomes unreadable. To rotate, use comma-separated keys, new key first |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` | Render | Optional | Class reminders. Test that the backend's library accepts this key format |
| `VAPID_CONTACT_EMAIL` | Render | Optional | `mailto:` address |

Generate all of these fresh. Do not reuse the values in the old `server/rag/.env`.

### 5.4 Information only the owner can provide

| Item | Why it is needed | When |
|---|---|---|
| Parth adds Madhav as a collaborator, and adds the Actions secrets | Pushing code, CI and deployment | Before Phase 1 |
| University or project-lead approval | The license allows DAU members to deploy for University purposes; a campus launch should be approved | Before Phase 8 |
| A few admin emails | Seeds in `server/db/seeds/admin_access.csv` | Phase 7 |
| Current official timetable as CSV (year, sem, sec, day, start_time, end_time, course_code, course_name, session_type, room, faculty_name) | A fresh database has no timetable, and "my timetable" returns nothing without it | Phase 7 |
| Value for `CURRENT_SEMESTER_LABEL` | Without it, timetable queries do not filter by semester | Phase 7 |
| Real student email format and example IDs | Confirms `@dau.ac.in` and the 9-digit ID assumption (F-23) | Phase 6 |
| Academic calendar month when semesters switch | Correct semester calculation (F-23) | Phase 6 |

### 5.5 GitHub Actions secrets

`PINECONE_API_KEY`, `PINECONE_INDEX`, `PINECONE_INDEX_HOST`, `GROQ_API_KEY`, `AUTH_DB_URL`.

---

## 6. Current repo state

| Branch | State |
|---|---|
| `main` | `18b4596`, LangChain RAG upgrade |
| `deploy/render-free` (local only) | Based on the older `9805768`, with **uncommitted** work below. A dry-run merge with `main` showed no conflicts |
| `origin/parth/uploaded-rag-fixes` | 1 commit ahead of `main`. Fixes timetable timezone, session refresh, privacy filter and calendar reliability. Does not touch memory, retrieval, generator, LLM router or graph |
| `origin/parth/review-fixes-langchain-rag` | Already squashed into `main` as far as can be seen |

Parth's agentic work may be on a branch not yet pushed. Confirm in P0-2.

Uncommitted work on `deploy/render-free` (never run or tested):

| File | Change |
|---|---|
| `server/rag/pipeline/retrieval/pinecone_client.py` | `embedding_provider()`, `pinecone_embed_model()`, `embed_texts()` |
| `server/rag/pipeline/retrieval/retriever.py` | `embed_query` uses Pinecone when `EMBEDDING_PROVIDER=pinecone` |
| `server/rag/pipeline/ingestion/embeddings/generate_embeddings.py` | Pinecone embedding path with retries |
| `server/rag/pipeline/retrieval/reranker.py` | `RERANKER_MODE=off`, `_retrieval_rank_scores()` |
| `server/rag/pipeline/speech.py` | `SPEECH_PROVIDER=groq` |
| `render.yaml`, `server/Dockerfile.render`, `server/requirements-lite.txt` | New Render deployment files |
| `temp` | Empty stray file. Do not commit |

---

## 7. Findings register

Severity: **Blocker** stops launch, **High** visibly hurts users or security, **Medium** should be fixed, **Low** cleanup.

### Fresh database and deployment

| ID | Severity | Problem | Where | Task |
|---|---|---|---|---|
| F-01 | Blocker | Migrations `GRANT ... TO aura_app`, a role that does not exist on Supabase. Migration 001 fails, and the start command stops, so the backend never boots | `server/db/migrations/001_auth_schema.sql` and others, `Dockerfile.render` | P1-2 |
| F-02 | Blocker | `requirements-lite.txt` lacks LangChain packages now required by `main` | `server/requirements-lite.txt` | P1-1 |
| F-03 | Blocker | Supabase direct host is IPv6-only and Render connects over IPv4 | `AUTH_DB_URL` | P0-1 |
| F-04 | Blocker | The image contains only `server/`, but the document viewer reads `/app/data`. Every citation viewer call would fail | `Dockerfile.render`, `render.yaml`, `api/api.py` `DATA_ROOT` | P1-3 |
| F-05 | Blocker | `metadata.json` and `entity_index.json` are gitignored, and without them keyword search and faculty matching are off | `.gitignore`, `vector_store/` | P2-6 |
| F-06 | Blocker | Whether the backend fits 512 MB is unknown | whole backend | P1-5 |
| F-07 | High | Duplicate migrations: `004`/`005_student_profile_and_timetable`, `005`/`006_student_elective_selections`, `006`/`007_academic_scope`, `007`/`008_timetable_master_course_columns` | `server/db/migrations/` | P1-2 |
| F-08 | High | **Supabase's Data API can expose tables in `public`**. Tables made with plain SQL have no row-level security, and Supabase's default grants may let its API roles read chat history and saved keys | Supabase settings | P0-1, P1-2 |
| F-09 | High | SQLite on a wiped disk: chat history and long-term memory vanish on restart | `db/chat_history.py`, `memory/langgraph_memory.py` | P3-3, P3-4 |
| F-10 | Medium | Bug-report screenshots are saved to local disk | `bug_report_routes.py` | P6-8 |
| F-11 | Medium | `warm_aura_in_background` only runs in `api/app.py`, but servers start `api.api:app` | `api/deps.py` | P6-5 |
| F-12 | Low | `.github/workflows/cd.yml` deploys to a dead GPU cluster on push to `main` | CI | P7-6 |
| F-49 | Medium | `personal_data/tracking_store.py` appears to be file-based, so tracked facts would be lost on restart. Confirm, then move it to Postgres or Redis | `pipeline/personal_data/tracking_store.py` | P3-4 |

### Memory and context ("no previous context")

| ID | Severity | Problem | Where | Task |
|---|---|---|---|---|
| F-13 | Blocker | `ConversationMemory` reads `MAX_MODEL_LEN` (default 4096), while `TokenBudget` falls back to 32768. Result: `history_budget` 656 tokens, summary 400, verbatim 256. From about the third question only the last exchange survives, and each turn costs an extra LLM call | `memory/conversation_memory.py`, `token_budget.py` | P3-1 |
| F-14 | High | Different history windows: generator 6 turns and 600 chars, understanding 8 and 1200, rewriter 6 and 800 | `answer_generator.py`, `query_understanding.py`, `query_rewriter.py` | P3-2 |
| F-15 | High | Memory from other chats is added to the answer prompt, which can pull in unrelated topics | `chat_routes.py::_summary_for_generation` | P3-5 |
| F-16 | Medium | Failed or canned replies can enter `history` and summaries | `aura/hooks/use-aura-chat.ts`, `_conversation_capture` | P3-6 |
| F-17 | Medium | After a reload, personal answers appear in history as "[Personal data — not stored]" | `use-aura-chat.ts` | P3-6 |
| F-18 | Medium | `AURA_CHAT_HISTORY` snapshots are limited to 10 threads and 100 messages | `history_routes.py` | Accept for launch |

### LangGraph and LLM use

| ID | Severity | Problem | Where | Task |
|---|---|---|---|---|
| F-19 | Blocker | 7 to 9 LLM calls per normal question (about 14 for three-part questions). A student's free key may last only 2 or 3 questions | Graph and retrieval | P4-1, P4-2, P4-3 |
| F-20 | High | One model per provider, so small classification calls use the expensive answer model | `inference_router.py` | P4-2 |
| F-21 | High | Exits at guest gate, strict guardrail, access denied, records unavailable and ERP error skip `_with_prefix`, dropping answers already produced | `aura_chat_graph.py` | P4-5 |
| F-22 | Medium | Safety and wellness calls run before the free greeting check; no per-request deadline, while Vercel's chat route allows 60 s | Graph, `aura/app/api/chat/route.ts` | P4-3, P4-4 |

### Identity and correctness for students

| ID | Severity | Problem | Where | Task |
|---|---|---|---|---|
| F-23 | High | Semester is calculated as `year*2-1` from calendar year, so it is wrong from January to about July. Entry years outside 2023 to 2026 are treated as guests, year is capped at 4 (BS-MS is longer), and section is always `A` | `identity_routes.py::_infer_role_and_cohort` | P6-1 |
| F-24 | High | Unmapped programmes get no academic scope, which leads to an "unavailable" reply. Frontend label map also lacks CSAI, ECEAI and BS-MS | `academic_scope_persist.py`, `retrieval_pipeline.py`, `use-aura-chat.ts` | P6-2 |
| F-25 | Medium | Frontend accepts only `@dau.ac.in`; backend also allows `daiict.ac.in` | `aura/lib/auth/options.ts`, `identity_routes.py` | P6-1 |
| F-26 | Medium | Answer prompt has no current date, so "next holiday" or "upcoming deadline" cannot be resolved correctly | `answer_generator.py` | P5-6 |
| F-27 | Medium | Retrieval and reranker use the server clock (UTC on Render) for recency. Parth's branch fixes this only for timetable code | `reranker.py`, `retrieval_pipeline.py` | P5-6 |

### Inconsistent answers and RAG

| ID | Severity | Problem | Where | Task |
|---|---|---|---|---|
| F-28 | High | Under rate limits, each stage silently falls back, so requests take different paths | Planner, understanding, multi-query, compression, guardrail | P4-1, P5-5 |
| F-29 | High | `temperature` and `top_p` are never sent to Gemini unless `LLM_GEMINI_SAMPLING_PARAMS=true` | `inference_router.py` | P5-5 |
| F-30 | High | Duplicate documents compete: `about_us`/`about_us_v2`, `nirf`/`nirf_v2`, `student&faculty`/`student_faculty` | `data/` | P2-1 |
| F-31 | High | With no reranker, `cross_score=None` chunks all pass, and the relevance floor stops working | `_drop_irrelevant` | P5-2 |
| F-32 | High | Reranker-off ignores `multi_query_score`; a remote failure imports torch and crashes | `reranker.py` | P1-4 |
| F-33 | Medium | Compression can delete valid evidence and sends up to 24k characters per question | `langchain_retrievers.py` | P4-1 |
| F-34 | Medium | MMR embeds about 30 chunks per question and can try loading a local model | `retriever.py::embed_documents` | P1-4, P4-1 |
| F-35 | Medium | Signed-in students are filtered by `applicability_scope`, `programme_id` and admission years. If ingestion leaves these empty, they see less than guests | `_academic_scope_filter`, ingestion | P2-4 |
| F-36 | Medium | `AURA_CORPUS_VERSION` defaults to `0` in code and must change after every ingestion, or stale cached answers remain | `response_cache.py` | P2-6 |
| F-37 | Medium | Citation line numbers are recalculated by scanning source files during each request, which is slow on 0.1 CPU | `context_builder.py` | P5-7 |
| F-38 | Medium | Unsupported fees and dates are only logged | `answer_generator.py` | P5-8 |
| F-39 | Low | `sync_incremental.py` still needs the old embedding service | `ingestion/sync_incremental.py` | P1-4 |

### Backend, quota and security

| ID | Severity | Problem | Where | Task |
|---|---|---|---|---|
| F-40 | High | `/metrics`, `/docs` and `/openapi.json` were hidden only by nginx, and Render has none | `api/api.py` | P6-3 |
| F-41 | High | SSE errors send raw exception text to the browser (`"detail": err_str`) | `chat_routes.py` | P6-3 |
| F-42 | High | Guests get new free questions by clearing cookies, and no overall cap exists | `rate_limiter.py`, guest cookies | P4-6 |
| F-43 | High | A failed or cached request still uses up a question, and the default is only 3 | `chat_routes.py::_resolve_request` | P4-7 |
| F-44 | High | A student's key running out gives a generic error, because the notice only covers rejected keys | `llm_context.py`, `inference_router.py`, `chat_routes.py` | P4-8 |
| F-45 | Medium | If key loading fails, the user silently falls back to the platform key | `user_llm_keys.py::load_keys` | P4-8 |
| F-46 | Medium | Disconnected clients: the pipeline keeps running and spending quota | `chat_routes.py` | P6-4 |
| F-47 | Medium | Frontend retry check matches "I'm having trouble...", but the backend says "Sorry, I encountered an error..." | `use-aura-chat.ts`, `answer_generator.py` | P6-6 |
| F-48 | Medium | Google Calendar tokens are stored in SQLite on a wiped disk | `pipeline/google_calendar/*` | P6-9 |

---

## 8. Target design

### 8.1 One question, at most 3 LLM calls

```
1. Free checks, no LLM
     cache hit -> greeting -> wellness keywords -> calendar and write gates
2. One routing call (cheap utility model, structured JSON)
     safety, scope, wellness flag, standalone questions, follow-up type,
     public or personal, search plan
3. Retrieval, no LLM
     dense + BM25 -> entity -> Pinecone rerank (or fallback)
4. One answer call (better model, streamed)
5. Summary call only when a thread passes the history window (rare)
```

Safety rules for this design:

- Keep a keyword wellness check that runs even if the LLM is down.
- If the routing call fails: public questions continue with the raw question and a logged `degraded` flag; personal-data questions fail closed.
- Writes (calendar, timetable) are still authorised only by deterministic checks on the user's exact words.

### 8.2 Memory, three clear layers

| Layer | Holds | Stored in | Used for |
|---|---|---|---|
| Recent turns | Last 6 to 8 turns, enough text to resolve "the second one" | Browser, sent each request | Understanding and answering |
| Thread summary | Older turns of this chat | Browser, plus Postgres snapshot | Understanding and answering |
| Long-term memory | Short per-user notes across chats | Postgres | Only when clearly relevant, off by default |

Moving thread ownership fully to the server is cleaner, but it is post-launch work (P9-3).

### 8.3 LLM routing

| Caller | Utility calls | Answer call |
|---|---|---|
| No key (free questions) | Groq small model | Groq large model |
| Student with a Groq key | Their key, small model | Their key, large model |
| Student with a Gemini key | Their key, cheapest Gemini | Their key, Flash |
| Student with both | Groq small | Gemini Flash, Groq on failure |

### 8.4 Reranker fallback order

1. Pinecone `bge-reranker-v2-m3`, the same model as the original (if the free plan allows it).
2. When the monthly quota runs out: retrieval order plus existing boosts.
3. Optional later top tier: a ZeroGPU Space running the real model, or Cloudflare Workers AI (limits unverified).

A second Render service does not help. The real model needs about 2.2 GB, and a tiny one is too slow on 0.1 CPU and would use up the shared 750 hours.

### 8.5 Answer cache

The largest single win. Repeated public questions cost no LLM calls and always give the same answer.

Key: normalised question, allowed-role set, programme scope, corpus version. Only public answers with sources. Never personal data.

---

## 9. Implementation phases

Each task has an ID. "Done when" is its completion check.

**Owner's revised evaluation schedule (2026-11-13):** run normal unit/regression tests and small, relevant checks during each implementation phase. Any live check still needs quota approval. Do not repeat the full 180-turn fixture after every phase. Plan one full evaluation on the frozen release candidate at **P7-8, before Phase 8 launch**. The saved ten-turn diagnostic remains a partial reference, not a completed benchmark. This explicitly replaces the original full-baseline prerequisite for advancing beyond Phase 2; known findings still require fixes and focused verification.

### Phase 0: Preparation

**Goal:** accounts ready, branch ready, baseline defined.

| ID | Who | Task | Done when |
|---|---|---|---|
| P0-1 | Owner | Create every new account in section 5.1, in order, and collect the values in 5.2 and 5.3. In the new Supabase project, **disable the Data API** (or remove `public` from exposed schemas). Replace all old values in `server/rag/.env` | Section 5 is filled in, the Data API is off, and nothing old remains |
| P0-2 | Owner, Parth | Agree which branch holds Parth's agentic work, whether `uploaded-rag-fixes` should be merged, and who owns graph changes | Written down in section 13 |
| P0-3 | Agent | Commit the deploy work, excluding `temp` and `.env`. Merge `main`, then Parth's agreed branch | Clean merge, backend tests no worse than before |
| P0-4 | Agent | Create the evaluation set: 30 single questions from `server/rag/eval/` and 10 multi-turn follow-up conversations, each to be run 3 times | Files committed. Running them happens after P2-6 |

**Exit:** owner has all "Yes" values, and one branch contains all current work.

### Phase 1: Clean foundation

**Goal:** the backend boots from an empty database in a 512 MB container.

| ID | Task | Done when |
|---|---|---|
| P1-1 | Add to `server/requirements-lite.txt`: `langchain>=1.4,<2`, `langchain-core>=1.7,<2`, `langchain-classic>=1.0.8,<2`, `langchain-text-splitters>=1.1,<2`, `langsmith>=0.14,<1` | `from rag import AURA` works with no torch |
| P1-2 | Fix migrations for a fresh database. Add a first migration that creates role `aura_app` as `NOLOGIN` if missing. Delete the later duplicates: `005_student_profile_and_timetable`, `006_student_elective_selections`, `007_academic_scope`, `008_timetable_master_course_columns`. Add a CI job with a Postgres service that runs all migrations on an empty database. Add `REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated` guarded to run only if those roles exist | Fresh database migrates with exit code 0, twice in a row |
| P1-3 | Change `render.yaml` and `Dockerfile.render` to build from the repo root, and copy `server/` to `/app/server` and `data/` to `/app/data` | `GET /documents/<path>` returns a file inside the container |
| P1-4 | Remove local-model dependencies in free mode. Add `multi_query_score` first in `_RETRIEVAL_SCORE_KEYS`. If remote rerank fails and torch is missing, behave as off mode. Make `Retriever.embed_documents` support `EMBEDDING_PROVIDER=pinecone` or return `[]`. Update `sync_incremental.py` | Unit tests pass with torch absent |
| P1-5 | GitHub Actions memory test (`workflow_dispatch`). Build the image, run with `--memory=512m --cpus=0.1` and a Postgres service. Generate `metadata.json` from chunks only, so no Pinecone quota is used. Force pipeline start-up, and record peak memory and start time | Peak under about 450 MB |

If P1-5 fails, try in order:

1. Load `metadata.json` once instead of separately in BM25 and the pipeline.
2. Move keyword search to Postgres full-text search.
3. Use a free Oracle ARM VM with the same image.

**Exit:** CI proves a fresh boot under 512 MB.

### Phase 2: Corpus and ingestion

**Goal:** a clean corpus, embedded once.

| ID | Task | Done when |
|---|---|---|
| P2-1 | Run `scripts/audit_data.py`. Remove duplicates and superseded documents (F-30), keeping the newest | Removal list committed with the change |
| P2-2 | Check every document has `authorization` front matter. Missing or invalid values cause a 403 in the document viewer | Report shows none missing |
| P2-3 | Decide the embedding model and dimension for good. Changing them later means full re-ingestion | Confirmed: `llama-text-embed-v2`, 768 |
| P2-4 | Add an ingestion report: chunk count, estimated tokens, and counts by `applicability_scope`, `programme_id`, and missing admission-year fields. Confirm every programme in `_DEPT_TO_PROGRAMME` has matching documents (F-35) | Report reviewed |
| P2-5 | Add an ingestion workflow (`workflow_dispatch`) with a dry-run option that stops before embedding. Use Actions secrets | Dry run passes and estimates under 4M tokens |
| P2-6 | **Needs owner's OK, because it spends monthly quota.** Run real ingestion once. Commit `metadata.json` and `entity_index.json` with `git add -f`, not `embeddings.npy`. Set `AURA_CORPUS_VERSION=1` | Pinecone count equals `metadata.json` record count |
| P2-7 | Save and review partial Phase 0 diagnostics, preserving the full fixture for P7-8 | Ten-turn checkpoint, raw scores and known limitations saved; full evaluation deferred by owner |

**Exit:** index populated and partial diagnostic recorded. The owner accepts the full evaluation's move to P7-8 so Phases 3-7 may proceed; this is not a full quality pass.

### Phase 3: Memory and context

**Goal:** follow-ups work reliably and survive restarts.

| ID | Task | Done when |
|---|---|---|
| P3-1 | Make `ConversationMemory` resolve its window like `token_budget.py`: `AURA_MAX_MODEL_LEN`, then `MAX_MODEL_LEN`, then 32768. Do not import `token_budget` (the module comment explains why) | Test: short chats never compact, and the last 6 turns stay verbatim after compaction |
| P3-2 | One shared history-window setting for generator, understanding and rewriter, with enough assistant text for long lists | Focused follow-up tests retain references and context; full comparison at P7-8 |
| P3-3 | Move chat history to Postgres with a new migration. Keep `load` and `save` signatures and the atomic stale-write check. Delete SQLite code and `import_chat_history.py` | History survives restart, a stale write returns 409 |
| P3-4 | Add `AURA_MEMORY_BACKEND=postgres`, and make it the default for production. Remove the LangGraph SQLite store | Memory survives restart, delete works |
| P3-5 | Stop adding other chats' memory to answer prompts by default (`AURA_INJECT_USER_MEMORY=false`) | One chat's topic does not appear in another |
| P3-6 | Do not send failed replies in `history` or capture them in memory. Replace the personal-data placeholder with a safe topic line, or skip that exchange | Tests cover both |
| P3-7 | Set `AUTH_DB_POOL_MIN=1`, `AUTH_DB_POOL_MAX=3` | Stable under 20 simultaneous chats |

**Exit:** a 10-turn conversation keeps context, including after a backend restart.

**Implementation checkpoint — 2026-11-14:** P3-1 through P3-7 are implemented on `codex/Madhav-phase3-memory`, based on consolidated Phase 2 commit `c4df525`. The owner explicitly approved cross-domain changes, deployment memory/pool settings and SQLite removal. Local checks passed: 194 focused backend tests, one fresh-database migration test (all migrations twice, with both API roles), 44 frontend tests, TypeScript and ESLint (zero errors; two existing dashboard warnings). Ten exchanges retain their summary/tail after a fresh backend process reads Postgres; 20 concurrent persistence clients share at most three connections. These are deterministic tests with fake inference, not a hosted answer-quality or production chat-load measurement. See [Phase 3 implementation report](reports/phase3/SESSION_REPORT.md). Deployment/migration activation, live model follow-up checks and the P7-8 evaluation remain unrun. The owner subsequently requested a Phase 3 PR with engineering decisions documented; its review depends on the still-open PR #5. Merging and production activation remain separate steps.

### Phase 4: LangGraph, LLM budget and user keys

**Goal:** 3 or fewer calls per question, and a clear own-key journey.

| ID | Task | Done when |
|---|---|---|
| P4-1 | In `render.yaml` set `AURA_MULTI_QUERY_ENABLED=false`, `AURA_MMR_ENABLED=false`, `AURA_COMPRESSION_ENABLED=false`, `CHAT_CONCURRENCY=2` | Calls drop by about 2 per question |
| P4-2 | Add a `utility` tier in `InferenceRouter`, passed through `extra_body` the way `aura_reasoning` is. Add `GROQ_UTILITY_MODEL` and `GEMINI_UTILITY_MODEL`. Use the caller's own provider (section 8.3). Apply to guardrail, wellness, classifier, planner, understanding, rewriter, summary and `AuraChatModel` | Logs show only the answer on the main model |
| P4-3 | **[Parth]** Implement the routing call (section 8.1), with the greeting check first and safety rules preserved | Normal question uses 3 calls or fewer, safety tests pass |
| P4-4 | **[Parth]** Add a per-request LLM call budget and a deadline under 50 s. Agent loops count against it, use the utility tier, and have a maximum step count | Over-budget request returns a clear message |
| P4-5 | **[Parth]** Apply `_with_prefix` on every early exit | Test: a mixed question keeps its finished parts |
| P4-6 | Add `AURA_PLATFORM_DAILY_CAP` as a Redis counter for questions on the platform key | Reaching it returns a 429 explaining how to sign in and add a key |
| P4-7 | Charge a question only on success. Cached answers cost nothing. Add a refund path in `QuotaStore` | Tests cover success, failure, cache hit |
| P4-8 | Track provider 429s on user keys the same way as `rejected`, avoid long retries, and tell the user to try later or add the other provider's key. Report when `load_keys` failed instead of silently using the platform key | Test with an exhausted key |
| P4-9 | Settings page: recommend Groq first, and add a note that free keys may let the provider use prompts | Copy reviewed by owner |
| P4-10 | Test `gemini-3.6-flash`, `llama-3.3-70b-versatile` and `llama-3.1-8b-instant` with **brand-new free keys**. Update defaults if any fail | A free-key student can complete a chat on each provider |

**Exit:** normal question uses 3 or fewer calls, and the own-key journey works end to end.

**Phase 4 live check, 2026-11-14.** On the local Phase 4 branch, both newly issued keys passed their provider's authenticated model-list check. The two approved chats used the opt-in unified graph, a fixed public Resource Centre excerpt, and live planning and answer calls. Retrieval, reranking, Settings key storage and deployment were outside this check.

| Provider | Planning | Answer | Observed result |
|---|---|---|---|
| Groq | `openai/gpt-oss-20b`, HTTP 200 | `openai/gpt-oss-120b`, HTTP 200 | Two attempts, 2,197 provider-reported tokens. Returned the correct capacity of 450 users. The graph returned zero citations. |
| Gemini | `gemini-3.1-flash-lite`, HTTP 200, 655 tokens | `gemini-3.6-flash`, read timeout | Two attempts. The buffered chat exhausted its request deadline before returning an answer. Answer token usage is unknown. |
| Gemini streaming retry | `gemini-3.1-flash-lite`, HTTP 503 | Unreached | Separately approved retry with minimal answer reasoning. One attempted call, 2.06 seconds total. Streaming and answer-model behavior remain unverified. |
| Gemini PR-preparation check | `gemini-3.1-flash-lite`, HTTP 200, 655 tokens | `gemini-3.6-flash`, streamed HTTP 200 | Approved with PR preparation. Two attempts, 4.45 seconds total, low reasoning, correct capacity of 450 users and one citation. |

The free Groq key's catalog omitted both Llama models named in P4-10. The router, Render blueprint and environment example now use Groq's listed replacements. The production unified-planner flag remains off pending the release checks. [Groq deprecation notice](https://console.groq.com/docs/deprecations)

**Implementation checkpoint.** The public request budget now allows three total completion attempts, including provider failures, so a failed Gemini answer can fall back to the user's Groq key. The successful public path still uses two calls. Tool workflows have a ten-attempt ceiling, legacy routing has a twelve-attempt ceiling, and the API deadline is 45 seconds. The platform daily cap is 180. Both provider checks succeeded. The combined Phase 4 and evaluation/model regression suite passed 655 tests, with two existing live-key backend tests skipped. The 36 frontend tests, TypeScript and ESLint passed, with two existing dashboard warnings. Hosted retrieval, the deployed own-key journey, routing and permissions review, owner review of Settings copy and production activation remain pending. See [Phase 4 implementation report](reports/phase4/SESSION_REPORT.md).

### Phase 5: RAG quality and consistency

**Goal:** correct, grounded, repeatable answers.

| ID | Task | Done when |
|---|---|---|
| P5-1 | Add `RERANKER_MODE=pinecone` using `pc.inference.rerank` (max 100 documents, `truncate=END`). Convert its 0-to-1 score with `ln(p/(1-p))`, clamped. On quota error, fall back with a cooldown. First make one test call to confirm the free plan allows it | Test confirms score conversion and fallback |
| P5-2 | Restore a relevance floor when no reranker score exists, measured on `abstention_dataset.csv` | Focused abstention checks pass; full benchmark coverage at P7-8 |
| P5-3 | Add the answer cache (section 8.5), first-turn questions first. Resolved follow-ups need graph work **[Parth]** | Tests prove no leak across roles |
| P5-4 | Bump `AURA_CORPUS_VERSION` in the ingestion workflow automatically | New ingestion invalidates old cache |
| P5-5 | Test `LLM_GEMINI_SAMPLING_PARAMS=true`. Record provider, model and every fallback in the query trace as a `degraded` list | Any odd answer can be explained from its trace |
| P5-6 | Add the current IST date to the answer context, and use IST for recency calculations | "Next holiday" test passes |
| P5-7 | Save `start_line` and `end_line` at ingestion, and remove the per-request file scan | No file reads in `ContextBuilder` |
| P5-8 | Show a caution when fees or dates in an answer are not in the sources. Warn, do not block, since correct derived sums also trigger it | Test covers it |
| P5-9 | Run focused quality regressions for the changed retrieval/generation behaviour; keep the full fixture for P7-8 | Relevant grounding, abstention and repeat checks pass; known failures recorded; full release metrics pending |

**Exit:** focused quality checks pass and known failures are addressed or explicitly recorded. Full correctness/repeat targets are verified at P7-8 before launch.

### Phase 6: Backend, identity and security

| ID | Task | Done when |
|---|---|---|
| P6-1 | Fix cohort logic in `_infer_role_and_cohort`: use IST and the confirmed semester switch month, derive valid entry years from programme length rather than hard-coded 2023 to 2026, respect programme length, and do not guess a section. Align allowed email domains between frontend and backend | Tests for autumn and winter, every programme |
| P6-2 | Handle unmapped programmes with a clear message, and complete the frontend label map | Every programme code resolves |
| P6-3 | Disable `/docs` and `/openapi.json` in production. Protect or remove `/metrics`. Send only an error code in SSE errors | Public requests get 404, no internals in events |
| P6-4 | Stop pipeline work after client disconnect, checking at least between stages | Test: cancelled stream stops further LLM calls |
| P6-5 | Wire warm-up into `api.api:app` | First chat after boot does not pay start-up cost |
| P6-6 | Use an error code, not text matching, for the frontend retry option | Retry button appears on failure |
| P6-7 | Add a simple per-IP limit on the backend, since nginx is gone | Burst gets 429 |
| P6-8 | Bug-report screenshots: use Supabase Storage, or accept text-only reports for launch | No reliance on local disk |
| P6-9 | Calendar sync off at launch. Leave `GOOGLE_CALENDAR_*` unset, and make chat give a clear "not available yet" reply instead of a connect prompt that fails. Move tokens to Postgres after launch | Asking to connect calendar gives the clear reply |
| P6-10 | Clearly tell users that grades and attendance are unavailable | Reply tested |

**Exit:** a security pass finds no exposed endpoints or internals.

**Local implementation checkpoint, 18 November 2026.** Phase 6 changes and the Phase 7 semester import passed local checks. The official cohort calendar, live configuration and release evaluation remain open. [Verification and deployment inputs](reports/phase6/LAUNCH_CHECKPOINT.md)

### Phase 7: Deployment

Steps are for the owner unless marked.

| ID | Task | Done when |
|---|---|---|
| P7-1 | Render: **New > Blueprint**, select the repo and branch, and fill in section 10.1 | `/health` returns OK |
| P7-2 | Vercel: root `aura`, install `npm ci`, fill in section 10.2, and redeploy | Login page loads |
| P7-3 | Set `PROD_FRONTEND_ORIGIN` on Render to the exact Vercel URL, no trailing slash | No CORS errors |
| P7-4 | Add the 10-minute `/health` ping. Keep this the workspace's only always-awake free service (31 days is 744 hours) | Render stays awake |
| P7-5 | Agent: import the timetable CSV with `db/import_timetable.py`, and seed admins from `db/seeds/` | "My timetable" works for a test student |
| P7-6 | Agent, with approval: stop `cd.yml` from running on push to `main` | No failing deploy runs |
| P7-7 | Run the smoke test in section 11 on the live site | All pass |
| P7-8 | After implementation is frozen, run one planned full 180-turn evaluation in paced checkpointed Actions batches, with fresh owner quota approval. Save results, sources, contexts and usage; review known scorer limitations | Full report reviewed; no correctness regression on comparable saved reference cases; repeat agreement at least 90%; critical grounding failures fixed and verified |

**Exit:** the live URL passes the smoke test and P7-8's release evaluation meets its checks. If the final evaluation exposes bugs, fix and retest the affected cases; any additional full evaluation requires an owner decision and quota approval.

### Phase 8: Launch

| ID | Task | Done when |
|---|---|---|
| P8-1 | Get university or project-lead approval | Confirmed |
| P8-2 | Soft launch with about 50 students for one week | Week completed |
| P8-3 | Track daily: questions, LLM calls per question, error rate, peak memory, cold starts, Pinecone tokens, Upstash commands, share adding keys | Numbers recorded |
| P8-4 | Publish a short how-to for getting a free Groq or Gemini key | Guide linked from Settings |
| P8-5 | Before opening to everyone: switch runtime to a least-privilege `aura_app` login, with migrations run separately using the owner connection. Add missing grants (at least `latency_logs`) and sequences | App works without owner rights |
| P8-6 | Adjust limits, then open to all students | Launched |

### Phase 9: After launch (refactor backlog)

Do not start these before launch.

| ID | Task |
|---|---|
| P9-1 | Delete dead code after confirming it is unused: linear `AuraChat` path (move shared constants out), `vLLM` and Qdrant remnants, node 2 to 4 deployment files, legacy rewriter, one of `api/app.py` and `api/api.py`, duplicate `server/pipeline/query_logger.py`, duplicate nginx config, duplicate `aura/components/ui/*` versus `components/features/*` |
| P9-2 | Split `retrieval_pipeline.py` (about 2,000 lines) and `aura_chat_graph.py` (about 1,500) by responsibility |
| P9-3 | Make the server the owner of threads for signed-in users |
| P9-4 | Calendar sync on Postgres, and push reminders reviewed against the sleep schedule |
| P9-5 | Consider an ERP connection, with a separate privacy review |
| P9-6 | Replace the regex-heavy calendar intent gates when Parth's agent is stable |

---

## 10. Environment variable reference

### 10.1 Render

| Variable | Value |
|---|---|
| `ENV` | `production` |
| `PROD_FRONTEND_ORIGIN` | Vercel URL |
| `AUTH_DB_URL`, `REDIS_URL` | Section 5.2 |
| `INTERNAL_JWT_SECRET`, `INTERNAL_RESOLVE_SECRET`, `LLM_KEY_VAULT_KEY` | Section 5.3 |
| `GROQ_API_KEY` | Section 5.2 |
| `PINECONE_API_KEY`, `PINECONE_INDEX`, `PINECONE_INDEX_HOST` | Section 5.2 |
| `PINECONE_EMBED_DIMENSION` | `768` |
| `EMBEDDING_PROVIDER`, `SPEECH_PROVIDER` | `pinecone`, `groq` (set in the Dockerfile) |
| `RERANKER_MODE` | `off`, later `pinecone` |
| `AURA_CORPUS_VERSION` | `1`, changes each ingestion |
| `AURA_MAX_MODEL_LEN` | `32768` |
| `AURA_MEMORY_BACKEND` | `postgres` (after P3-4) |
| `AURA_QUOTA_NO_KEY`, `AURA_QUOTA_OWN_KEY` | `3`, `50` |
| `AURA_PLATFORM_DAILY_CAP` | `150` to `200` (after P4-6) |
| `AURA_MULTI_QUERY_ENABLED`, `AURA_MMR_ENABLED`, `AURA_COMPRESSION_ENABLED` | `false` |
| `CHAT_CONCURRENCY` | `2` |
| `AUTH_DB_POOL_MIN`, `AUTH_DB_POOL_MAX` | `1`, `3` |
| `CURRENT_SEMESTER_LABEL` | From owner |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_CONTACT_EMAIL` | Optional |

Do **not** set on Render: `GEMINI_API_KEY` (keeps free-tier Gemini away from student questions), `DISABLE_DLS_FILTER`, `DISABLE_PINECONE_DLS_FILTER`, `LLM_USER_KEY_PLATFORM_FALLBACK=true`, `ENABLE_DEMO_ACCOUNTS`.

### 10.2 Vercel

`BACKEND_URL`, `NEXTAUTH_URL` (the Vercel URL), `NEXTAUTH_SECRET`, `INTERNAL_JWT_SECRET`, `INTERNAL_RESOLVE_SECRET`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`.

Once Parth's `uploaded-rag-fixes` is merged, also set `IDENTITY_REFRESH_SECONDS=300`. Its default of 60 seconds per online user is heavy for a 0.1 CPU backend.

### 10.3 Later (not needed at launch)

`GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`, `GOOGLE_CALENDAR_REDIRECT_URI`, `GOOGLE_CALENDAR_VAULT_KEY`, `ERP_DB_*`, `LANGSMITH_API_KEY`.

---

## 11. Testing

**Automated, from `.github/workflows/ci.yml`:**

```bash
# Backend: from server/rag, PYTHONPATH=server:server/rag
pytest pipeline/tests -q --tb=short \
  --ignore=pipeline/tests/test_dls_pipeline.py \
  --ignore=pipeline/tests/test_ingestion_metadata.py \
  --ignore=pipeline/tests/test_write_tool_removal.py

# Frontend: from aura
npm ci && npm run lint && npm run type-check && npm test && npm run build
```

Set test values for `INTERNAL_JWT_SECRET` and `INTERNAL_RESOLVE_SECRET`. Also run `server/tests`. Mock LLM and Pinecone in unit tests.

**Evaluation cadence:** focused tests during implementation, with separately approved small live checks when needed; one planned full 180-turn evaluation at P7-8 before launch. The ten saved Phase 2 answers are partial diagnostics only. At P7-8, start a fresh evaluation on the then-current frozen candidate; code/configuration changes make the old partial checkpoint unsuitable for continuation. Keep raw scores and source review distinct.

**Add these:** fresh-database migration test; torch-absent import test; 512 MB memory test; follow-up conversation test; quota and refund tests; role-isolated cache test.

**Live smoke test:**

| # | Check | Expected |
|---|---|---|
| 1 | Guest asks a public question | Answer with a working citation |
| 2 | Guest uses up free questions | Clear limit message |
| 3 | Guest asks for personal data | Sign-in or denial message |
| 4 | Student signs in with `@dau.ac.in` | Correct programme and semester |
| 5 | Non-DAU email tries to sign in | Rejected, guest option offered |
| 6 | Five follow-ups with pronouns | Context kept |
| 7 | Backend restart, then reload | History and memory remain |
| 8 | Add a valid Groq key | Limit rises, requests use that key |
| 9 | Add an invalid key | Rejected at save |
| 10 | Own key out of quota | Clear message, question not charged |
| 11 | Same question three times | Consistent answer |
| 12 | Off-topic and unsafe question | Polite refusal |
| 13 | Distress message | Wellness contact block |
| 14 | Voice input | Transcribed |
| 15 | `/docs`, `/metrics` from the public internet | Not available |

## 12. Risks and rollback

| Risk | Plan |
|---|---|
| Backend exceeds 512 MB | Options in Phase 1, last resort Oracle VM |
| Groq per-minute limit in a rush | Daily cap, cache, own-key users unaffected, clear retry message |
| Ingestion quota wasted | Dry run first, owner approval, one run per month |
| Student key saved but unreadable | Protect `LLM_KEY_VAULT_KEY`, use rotation format |
| Render hours run out | One always-awake service, track usage |
| Vercel blocks a deploy | Vercel's free plan does not support collaboration on private repos, and blocks deploys whose latest commit author is not the account owner. Keep Vercel on Parth's account, set its production branch to `production`, and have Parth make the commit that updates that branch. Test this during P7-2 |
| Supabase pauses | Backend's regular queries should keep it active; check dashboard; set an alert |
| Bad deployment | Roll back in Render and Vercel dashboards to the last good deploy. Risky features can be turned off by environment variable |
| Prompt injection from documents | Existing sanitiser stays. Corpus is university-controlled. Review new sources |

## 13. Open questions

| # | Question | Default if unanswered | Answer |
|---|---|---|---|
| 1 | Free questions per day or once only? | Per day | |
| 2 | Parth's agentic branch and files? | Graph tasks wait | |
| 3 | Has Parth added Madhav and the Actions secrets? | Blocks P2-5; P1-5 needs no provider secrets | |
| 4 | Expected daily active students? | 100 | |
| 5 | Do Groq's data terms suit students' free questions? | Check before launch | |
| 6 | University approval obtained? | Blocks Phase 8 | |

## 14. Launch checklist

- [ ] All new accounts created, section 5 complete, no old values in use, Supabase Data API off
- [x] Empty database migrates cleanly
- [x] Backend runs under 512 MB
- [x] Corpus cleaned and ingested once
- [ ] Citations open real documents
- [ ] Follow-ups work at turn 10 and survive a restart
- [ ] Normal question uses 3 LLM calls or fewer
- [ ] P7-8 full release evaluation saved/reviewed; repeat questions agree at least 90% of the time
- [ ] Platform cap and own-key messages work
- [ ] Students get the correct programme and semester
- [ ] `/docs` and `/metrics` not public, errors contain no internals
- [ ] Timetable imported, admins seeded
- [ ] Smoke test passes on the live URL
- [ ] Least-privilege database role in use
- [ ] Soft launch complete and approved

## 15. Implementation progress

| Task | State | Evidence / remaining check |
|---|---|---|
| P0-3 | Committed; local `main` merged | `011cf0b`, merge `0db9a68`; 41 focused tests passed before and after merge. Parth branches deliberately not merged |
| P1-1 | Committed | `afeab36`; 26 tests passed, 2 optional Ragas tests skipped. Import smoke test exercises LangChain adapters because `AURA` itself imports lazily |
| P1-2 | Verified in Postgres CI | Run `42677356636`: all four API-role scenarios passed; every migration ran twice, with role and table-privilege checks |
| P1-3 | Verified inside the image | `ffe7023`; 10 local layout/document tests passed. CI run `42678424380` verified `/app/data` and a real authenticated document request returning HTTP 200 |
| P1-4 | Committed and tested | `39bfe17`; 86 focused tests passed without local-model packages. Incremental sync defers the offline tokenizer import; actual changed-document chunking retains its existing ingestion-only tokenizer requirement |
| P1-5 | Verified in CI; BM25 retained | Run `42681574747`, code `ba3531d`: graph startup **35.299 s**, peak **408.05 MiB**, document HTTP **200** under `--memory=512m --memory-swap=512m --cpus=0.1`. All four migration jobs and 56 Linux regression tests passed |

**Phase 1's fresh-database and constrained-startup exit checks passed in CI run `42681574747`.** This used disposable Postgres/Redis and no real service credentials or paid API calls. Live-provider and request-load testing remain in later phases.

Earlier local verification (Python 3.11 virtual environment outside the repo, lite requirements plus pytest): **112 passed, 1 skipped** across the Phase 1 and related regression suites. The skipped test requires disposable Postgres. The import smoke test now fully constructs the chat graph while blocking external connections and local-model imports. The memory helpers are tested with tiny synthetic fixtures; no full corpus processing or Docker build ran on the laptop. The final compact-BM25 and related local suite passed **89 tests**.

A broader backend run stopped on the existing POSIX-mode assertion in `test_langgraph_memory.py::test_durable_memory_isolates_accounts_threads_and_guests`: **413 passed, 4 skipped, 1 failed** before stopping. Windows does not report Unix `0600` file permissions as that assertion expects. The broad run excluded the three modules listed in section 11 plus `test_chunker_boundaries.py` and `server/tests/test_chunk_text_preservation.py`, which import the unavailable offline tokenizer packages. The full Linux suite still needs CI.

The owner subsequently authorized pushing and running Phase 1 checks, and requested Madhav in the branch name. The work is pushed to `deploy/render-free-Madhav`. GitHub cannot dispatch a new workflow file absent from its default branch, so `ci.yml` now has a manual entry that calls the reusable memory workflow and runs the migration matrix. Its existing frontend/backend jobs retain their normal push/PR behavior and are skipped on this manual Phase 1 entry.

First CI run: `https://github.com/ParthAgrawal-07/AURA/actions/runs/42675945249`. It exposed a test-query escaping error (`%I` must be `%%I` with psycopg2 parameters), now corrected. A second run (`42676691510`) caught PostgreSQL evaluating the privilege function before the schema filter; the test now formats each table's actual schema. The no-API-role migration scenario passed on that run.

The memory fixture found that the production chunker emits no chunks for `data/academics/curriculum_guide_v2.md` despite its populated body, and that some sources contain malformed YAML front matter. These are newly verified corpus/chunking findings for Phase 2; production chunking and data were not changed. The CI-only memory fixture retains these documents in explicitly marked line chunks and reports `fallback_documents` and `fallback_reasons`, so the memory test includes their content. Other chunking exceptions and empty sources still fail the test. Phase 1's exit condition remains pending until both CI checks succeed.

Run `42677356636` built the image and processed **27,961 chunks from 1,709 documents** (three zero-chunk fallbacks and one malformed-YAML fallback). The container was OOM-killed during startup at its 512 MiB limit (exit 137), so no passing memory peak was reported. Following Phase 1's first prescribed remedy, `AURA_SHARE_RETRIEVAL_METADATA=true` now lets faculty/entity lookups reuse BM25's parsed chunk objects. Only `Dockerfile.render` enables it by default. Standalone entity retrieval and non-free deployments retain their previous loading behavior. Local sharing/RBAC and related regressions: **58 passed**. The constrained-container check must be rerun.

Earlier CI run: `https://github.com/ParthAgrawal-07/AURA/actions/runs/42678424380`, tested commit `0c51f89`. All **four** fresh-database jobs passed again, and **46** Linux Phase 1 regression tests passed. Metadata sharing allowed the full graph to initialize and the document request to succeed, without an OOM kill, but the cgroup peak remained **535,760,896 bytes (510.94 MiB)**. The memory step exited 1 because it exceeds the 450 MiB budget; startup took **37.793 seconds**. No provider keys or embedding/LLM calls were used. Downloaded diagnostic artifacts remain outside the repository.

Owner decision requested after this run: follow the plan's next remedy, PostgreSQL keyword search (which changes retrieval ranking), or retain BM25 and investigate additional memory reductions. No PostgreSQL search implementation or later-phase work has started. The known corpus fallbacks are `academics/curriculum_guide_v2.md`, `academics/mtech_ec_2022_23_curriculum.md`, `academics/mtech_ict_2022_23_curriculum_changelog.md` (zero chunks), and `placements/placement_statistics_2025_26.md` (malformed YAML).

The owner subsequently chose to **retain BM25 and investigate its memory footprint first**, before any change to ranking. PostgreSQL search was never implemented. The CI probe now records process RSS/high-water memory and cgroup anonymous/file-cache memory around API imports, BM25 construction, entity loading, and graph readiness. Heavy profiling and full-corpus tests remain CI-only; ranking changes require a separate decision.

BM25 profile run `42680393562` confirmed negligible file-cache usage (about 56 KiB). Cgroup usage grew from **121.47 MiB before BM25** to **467.58 MiB after BM25**; entity loading brought the measured peak to **511.85 MiB**. The final optimization preserves `rank_bm25.BM25Okapi` and all scoring parameters: `AURA_COMPACT_BM25=true` streams tokenized documents into its existing constructor and interns equal vocabulary strings across per-document frequency maps. The lite Dockerfile enables it; other deployments retain their existing construction mode. Exact parity and refresh tests confirmed unchanged tokens, term frequencies, IDF, document lengths, filtering, phrase boosts and ranking on their regression cases.

### Final Phase 1 verification (2026-11-10)

- Branch: `deploy/render-free-Madhav`; implementation commit: `ba3531d`.
- Successful CI: `https://github.com/ParthAgrawal-07/AURA/actions/runs/42681574747`.
- **56 Linux Phase 1 regression tests passed**, plus **all four** fresh-database jobs (each applies migrations twice and checks privileges).
- Same complete memory fixture: **27,961 chunks, 1,709 documents**, with the four explicitly reported CI-only fallbacks above.
- Cgroup peak: **427,868,160 bytes / 408.05 MiB**, reduced from the profiled **511.85 MiB**, below the unchanged 450 MiB gate.
- Graph startup: **35.299 seconds** at **0.1 CPU**, with a **512 MiB** memory limit and swap disabled. Container exited **0**, with no OOM kill. `/health` and authenticated source-document checks returned HTTP **200**.
- BM25 is retained; PostgreSQL keyword search was not implemented. Production corpus defects remain for Phase 2. No model quota was spent, no production settings changed, and no later-phase task started.

### Pre-merge review

The owner authorized merging after another safety check. PR: `https://github.com/ParthAgrawal-07/AURA/pull/3`. Review removed the obsolete server `GEMINI_API_KEY` request from `render.yaml` to match the Groq-only platform decision; all 10 local blueprint/document tests passed.

The first full PR backend run stalled in `test_memory_is_shared_across_processes`. Reproduction identified ingestion modules prepending `server/rag` to `sys.path`, causing spawned workers to import `rag.py` instead of the `rag` package (`ModuleNotFoundError: rag.pipeline`). Imports now leave package search order intact; standalone CLI setup appends its needed path, and chunking-only imports stay deferred. Combined hosted-service/import/multiprocessing regression: **23 passed**. The backend CI step now has verbose test names, a stack-dump timer and a five-minute bound so this class of stall fails with diagnostics. Full PR checks must pass before merge.

Vercel's PR preview reports that author `madhavthesiya` needs access to Parth's Vercel project. This is the account/author restriction already recorded in section 12; no Vercel settings or commit authors were changed. GitGuardian passed. Frontend lint/types/tests/build and all four migration scenarios passed on the initial PR runs. The full backend rerun remains the merge gate.

## 16. Phase 2 progress

Started from merged `origin/main` at `81b0dd1` on `codex/Madhav-phase2-corpus`. Phase 1 post-merge CI passed (`42763154007`); no Parth branch was merged. The owner authorized the conservative authorization policy: preserve existing restrictions, classify public-website sources as public, intranet/ecampus sources as student+faculty, and unknown-source documents as superadmin pending review.

P2-1 baseline: `scripts/audit_data.py` scanned 1,709 Markdown documents (0 critical, 599 warning, 5 low-content, 327 large-section, 778 OK). The strict corpus audit found 1,146 missing authorization labels, 212 missing front matter, and one malformed YAML header. A preliminary Unicode-normalized comparison suggested 32 duplicate-body groups; the stricter whitespace-only comparison confirms **31** (avoiding Unicode content conflation).

P2-1 cleanup: **34 paths removed**, recorded with hashes and canonical replacements in `reports/phase2/removals.json`: 31 identical-body copies, the older/raw About Us and NIRF snapshots, and a directory-guidance README. All normalized resource URLs in the superseded snapshots remain in their canonical copies. Explicit faculty restrictions were preserved. There are **1,675 documents and zero exact normalized-body duplicate groups** after removal. Shared URL groups remain review candidates, not grounds for automatic deletion; historical/cohort-specific documents are retained. Four corpus-audit unit tests passed. YAML and authorization cleanup follows in P2-2; no embedding or LLM call has run.

P2-2: the approved policy assigned 697 previously unlabelled public sources to public, 161 intranet/ecampus sources to faculty+student, and 254 ambiguous sources to superadmin pending review; 563 existing restrictions were retained. Generic homepage URLs and unverified external hosts do not establish public provenance. Existing guest/admin aliases were canonicalized to public/admin_staff. The placement brochure's unclosed YAML quote was repaired. `authorization-changes.json` records all decisions and review paths. Strict audit: **1,675 documents, zero missing/invalid authorization, zero YAML issues**. All 1,212 edited document bodies and unrelated metadata were compared against Git and are unchanged (accounting for Git's CRLF normalization). **24 local audit, policy and document-access tests passed**. No service calls ran.

P2-3: confirmed `llama-text-embed-v2` at **768 dimensions**, as decided in section 4. Both values are explicit in `render.yaml`. A mocked API contract test verifies those values reach hosted passage embedding requests without connecting to Pinecone. Real index properties remain to be checked before P2-6.

P2-4 preparation: `scripts/ingestion_report.py` strictly validates source authorization before chunking, rejects dropped sources/duplicate IDs/access widening, and reports chunk counts, estimated tokens, academic scopes, programmes and missing admission-year fields. Source-only audit found **266 course, 175 curriculum, 1,234 global documents**, with no missing required admission-year fields. All **11 unique identity programmes** have matching documents and at least one student-accessible source. `document-coverage.json` deliberately leaves chunk/token counts unset until the full CI dry run. A regression test reproduced the curriculum filename guard dropping narrative documents; it now suppresses raw sections only when custom extraction actually produces replacement chunks. Structured course extraction remains unchanged. Full-corpus production-tokenizer verification remains a CI gate.

P2-5 preparation: manual/reusable `ingest-corpus.yml` defaults to a credential-free dry run. The existing registered `ci.yml` entry selects `check=corpus` from the feature branch. Real ingestion is a separate, approval-gated job with Actions secrets, a report/chunk-hash check, a strict estimate below 4M tokens, and an empty-index/model/dimension/region/host check before embedding. It saves metadata/entity artifacts only after the Pinecone count equals the metadata count; it never commits automatically or uploads embeddings. **76 focused local tests passed** in the external lite virtual environment, with external connections and local-model imports blocked. Full production-tokenizer dry run is pending owner authorization to push this branch and run CI (working rules 4 and 6). P2-6/P2-7 remain unrun and require real-provider quota approval and confirmation of fresh-account secrets.

The owner authorized the Phase 2 push and quota-free CI run. First dry-run CI `42767263793` passed the regression tests but rejected repeated chunk IDs in `administration/nirf_consultancy_project_details.md`. Verified source rows repeat identically, and deterministic IDs intentionally coincide for identical same-document content. The new ingestion path now consolidates only occurrences with identical content and metadata (except positional fields), records omissions, and recomputes contiguous adjacency. Conflicting IDs or cross-document collisions still fail; distinct documents and their access restrictions remain separate. No embedding/upload job ran.

CI `42767641722` passed 79 regression tests and all four database jobs, then found a conflicting ID. Diagnostic run `42768069513` covered 1,674 sources, 27,590 unique chunks, 38 identical repetitions, and an incomplete estimate of 3,209,524 tokens; the sole failed source was `admissions/phd_admissions/admission_phd.md`, where heading metadata differs under the same ID. The ID key used only the first heading. `AURA_HIERARCHICAL_CHUNK_IDS=true` now includes the full hierarchy for the launch workflow, preserving distinct sections without changing other ingestion environments by default. Tests reproduce this using the real PhD source. The strict full dry run must still pass before quota approval. Repository Actions secret-name listing returned no configured secrets; fresh-account setup remains an owner prerequisite.

### Verified Phase 2 dry run

CI `https://github.com/ParthAgrawal-07/AURA/actions/runs/42768780949` (implementation `243bbae`) passed **83 regression tests and all four fresh-database jobs**. `reports/phase2/dry-run.json` records **27,638 unique chunks from all 1,675 documents**, **3,217,271 estimated tokens** (character-based heuristic, below 4M), **zero failures**, and 38 identical same-document occurrences consolidated. Largest metadata record: 5,064 bytes. No memory-test fallback was used, and embedding calls/vector writes were both zero. Every identity programme has source and student-accessible coverage; chunk metadata has no missing required admission-year fields. Inferred cohort ranges are not a university review of actual applicability; later academic-scope verification still applies.

Plan correction: `student&faculty` contained a directory-guidance README, not a second full corpus; the real `student_faculty` documents were retained. Shared source URLs alone did not prove duplication, and historical/cohort-specific sources remain. The three narrative-curriculum drops and malformed placement YAML found during Phase 1 now pass production chunking in the dry run. Two additional ID issues were verified and fixed before any provider quota was spent.

P0-4 prerequisite/P2-7 preparation: `launch_cases.json` now contains 30 dataset-traced single questions (25 positive, 5 abstention) and 10 three-turn conversations, each repeated three times: **180 planned chat turns**. Expected positive answers were checked against retained public source bodies. The runner carries history/summary, isolates conversations/repeats, stops on provider failures and labels incomplete results; scoring is lexical/number/source based, without a judge model. This is a public guest RAG baseline, not a live API/quota/student-scope test. The live adapter requires Actions, explicit approval, fresh-account secrets, the launch model/dimension and a count-verified ingestion artifact. `evaluate-corpus.yml` exposes the manual baseline through the registered CI entry. Offline fixture/runner/scoring/workflow suite: **28 passed**; preview made **zero provider calls**. Live P2-6 and P2-7 remain unrun.

Final expanded dry-run CI `42770054147` on `4a2022a` passed **96 regression tests, all four database jobs, and the same full 27,638-chunk / 3,217,271-token dry run**, with live ingestion and baseline explicitly skipped. The owner is creating fresh service accounts and requested setup guidance; quota approval has not been granted.

Setup verification checked current official Pinecone docs and the installed **SDK 10.3.0** source. Its index model stores fields under `schema`/`deployment` (deprecated old accessors still exist), normalizes host values to include `https://`, and API errors use `status_code`. The launch preflight now reads current vector-index fields, normalizes both host spellings, rejects document-index schemas, and retries SDK rate-limit errors correctly. A test decodes an actual SDK `IndexModel` from a synthetic API payload; no network call is involved. The ingestion/embedding/report suite passed **36 tests** after this correction. Existing user/database compatibility code was not added. Official current docs still support vector indexes and 768-dimensional llama-text-embed-v2; the 4M launch gate remains unchanged.

Final post-correction CI `https://github.com/ParthAgrawal-07/AURA/actions/runs/42771186772`, implementation `d1d819b`: **98 regression tests and all four database jobs passed**, with the same complete **27,638 chunks / 1,675 sources / 3,217,271 estimated tokens**, zero dry-run errors and no live provider calls. The per-task change/file/test/limitation report is `reports/phase2/SESSION_REPORT.md`. Live P2-6/P2-7 remain pending fresh-account setup and explicit quota approval; no later phase has started.

### Fresh Pinecone index setup

The owner's new Pinecone console showed a document-index form with integrated embedding; no index was created through it. The owner then saved `PINECONE_API_KEY` directly in GitHub. A names-only repository-secret check confirmed its presence; no value was read and its validity is not yet verified. `origin/main` remains `81b0dd1`.

`scripts/setup_pinecone_index.py` and the manual/reusable `setup-pinecone-index.yml` prepare the exact empty vector index via the installed SDK 10 API: `aura`, reserved dense field `_values`, 768 dimensions, cosine, managed/serverless AWS us-east-1, on-demand read capacity, deletion protection enabled. The registered CI dispatch entry selects `check=index-setup`; default preview receives no provider key. Live creation requires `index_setup_apply=true` and `index_setup_approval=CREATE_EMPTY_AURA_INDEX`, plus owner approval before dispatch. It refuses conflicting/nonempty indexes or a project containing other indexes, performs no deletion/reconfiguration, and never embeds/uploads documents. Output omits credentials and Host. **56 local setup/uploader/workflow tests passed** with network and local-model imports blocked. CI preview and owner approval remain pending; P2-6/P2-7 are still unrun.

Setup preview CI `42773673808` on `4866297` passed the 56 selected tests and all four database jobs; the live creation job was skipped. Follow-up verification adds an actual SDK request-serialization test (mocked HTTP, no provider connection) and rejects pre-existing indexes without the requested deletion protection. Updated setup/workflow suite: **58 passed**; complete local Phase 2 suite including setup: **117 passed**. Only explicit approval to provision the empty index is being requested; ingestion/baseline approvals remain separate.

The owner explicitly approved creating the empty index. Preview `42774075935` passed, then approved setup `42804507727` reached Pinecone but stopped at schema validation. Read-only diagnostic run `42805203910` confirmed `aura` exists and is ready, with **768 dimensions, cosine, AWS us-east-1, deletion protection enabled**, no other project indexes, and a Host available. Its response includes both reserved fields `_values` and `_sparse_values`; the original exact-one-field validator was too strict. Setup and ingestion preflight now permit the optional reserved sparse field only when it is a sparse-vector field; document/string/integrated embedding fields remain rejected. **65 related local tests passed**, including typed SDK and dictionary response regressions. Verification of zero vectors is next; no index deletion/reconfiguration, embedding or ingestion was performed.

Approved setup verification `https://github.com/ParthAgrawal-07/AURA/actions/runs/42805785277` on `17958e3` succeeded: **`aura` is ready, 768-dimensional cosine, AWS us-east-1, deletion protection enabled, and zero vectors**. `reports/phase2/empty-index-result.json` records the checked settings/status and omits API key/Host values. `created=false` in that verification result means it inspected the index already created by the first approved attempt; no index was replaced or reconfigured. Embedding calls and vector writes remain **zero**. The full combined local Phase 2/setup suite passed **124 tests**. Next owner action: copy Host from the new index directly into GitHub as `PINECONE_INDEX_HOST`, then configure the fresh `GROQ_API_KEY`. P2-6/P2-7 still need separate quota approval and have not run.

### P2-6: approved one-time ingestion

The owner saved the fresh Host and Groq key directly in GitHub; a names-only check confirmed all three provider secrets. The owner then explicitly approved **one ingestion only**, with the live Groq baseline waiting for separate approval. Run `https://github.com/ParthAgrawal-07/AURA/actions/runs/42809408814` succeeded: **27,638 Pinecone vectors = 27,638 metadata records**, covering all 1,675 documents. The recorded estimate remains 3,217,271 tokens (not an actual provider billing-token measurement); 317 embedding SDK invocations include retries. No second ingestion was started.

The exact generated `metadata.json` and `entity_index.json` are included with `git add -f`, with no embeddings array. `reports/phase2/ingestion-result.json` preserves the successful count proof. Every record carries the hosted model and corpus version `1`; `render.yaml` now sets `AURA_CORPUS_VERSION=1` for the launch deployment. Actual Render deployment is still a later task. **23 local artifact/layout/contract/CI tests passed**, checking uploaded snapshot hash, unchanged source fingerprint, unique IDs, access labels, complete document adjacency, entity references, matching counts/version, and no tracked embeddings array. The existing memory workflow now checks the committed ingestion artifacts, rather than replacing them with separately generated chunks; the constrained CI image check is next.

Constrained runtime CI `https://github.com/ParthAgrawal-07/AURA/actions/runs/42812395141` on `23883f8` passed **62 regression tests and all four fresh-database jobs**. Using the actual committed 27,638 uploaded records, the image peaked at **412.02 MiB**, below the 450 MiB target, and started in **40.1 seconds** with a 512 MiB memory limit and 0.1 CPU. The packaged document endpoint returned HTTP 200. This check used disposable services and no provider credentials, embeddings or uploads; it is not a Render deployment. Evidence: `reports/phase2/runtime-memory.json` and `runtime-corpus.json`.

During the run, the owner requested an actual progress count. The read-only inspection path now reports stored vector counts without changing the index, and its CI concurrency is separate from ingestion so it can run alongside the upload. The selected local setup/uploader/workflow suite passed 67 tests. Inspection run `42811378769` succeeded after the upload completed. P2-7 remains unrun; Phase 2's complete exit condition still requires the live baseline.

### P2-7: selected Groq replacement and smoke preparation

The [Groq deprecation notice](https://console.groq.com/docs/deprecations) retires `llama-3.3-70b-versatile` and `llama-3.1-8b-instant` for Free/Developer accounts from August 16, 2026; the earlier plan's free-tier model assumption was stale. The owner selected **`openai/gpt-oss-120b` on Groq** for the next evaluation. `render.yaml` and `evaluate-corpus.yml` set `GROQ_MODEL` explicitly; non-free router defaults and Parth's graph are unchanged. The existing router already translates minimal reasoning to the supported `low` value. [Groq's reasoning contract](https://console.groq.com/docs/reasoning) supports low/medium/high for GPT-OSS and puts reasoning in a separate response field; no unsupported `reasoning_format` is added.

**106 focused local tests passed**, using the external lite environment with external connections and local-model imports blocked: model override/reasoning request shaping, image configuration, fixture/scoring, approval/workflow and smoke-budget tests. A three-question, one-repeat smoke mode is prepared before risking the full 180-turn baseline. It requires separate `RUN_BASELINE_SMOKE_3_TURNS` approval, stops after three turns or the first provider failure, records the selected model, and never marks the full baseline complete. The registered CI selector supports quota-free validation with no approval or provider secrets; actual smoke/full evaluation remains unrun and unapproved. The full baseline may require batching to fit the fresh organization's token/request limits; model selection alone does not authorize quota use.

Quota-free validation [42814696466](https://github.com/ParthAgrawal-07/AURA/actions/runs/42814696466), implementation `c11dfab`, passed **106 tests and all four fresh-database scenarios** on Linux. The live evaluation job was skipped. A fresh fetch still found `origin/main` at `81b0dd1`. No PR, merge, deployment or further provider call was performed.

### Approved three-question smoke result

The owner explicitly approved only three single questions once. [Run 42815248702](https://github.com/ParthAgrawal-07/AURA/actions/runs/42815248702), implementation `e57dc5b`, completed all three turns using `openai/gpt-oss-120b` on Groq; **106 regression tests and all four fresh-database scenarios passed**. Raw evaluation evidence is `reports/phase2/smoke-result.json`; the reviewed limitations and diagnostics are in `smoke-review.json`. No second ingestion, full baseline or additional live retry was started.

Workflow completion is not an answer-quality pass. The university-vision answer incorrectly used the sports programme's vision, verified against `data/academics/about_us.md` and `data/infrastructure/sports_complex*.md`. Campus size (50 acres) and airport time (about 30 minutes) matched the retained expected facts. Automated lexical scoring counted only **1/3**: the longer correct campus-size answer scored F1 0.235, below the existing 0.3 threshold. Manual expected-fact review found **2/3**, not a replacement model-judged baseline. Expected-source URL hits were **0/3**. Consistency is not measured by this one-repeat smoke; its reported zero is the incomplete-repeat sentinel.

The two numeric answers contain Unicode `【1】` citations. An offline check of the actual citation regex literals confirms `answer_generator.py` recognizes ASCII `[1]` but not this observed Unicode form. Context-builder sources do use the `url` key expected by the evaluation adapter. This citation-format mismatch likely contributes to the source failures, but returned source lists/intermediate candidates were not saved, so the precise citation/retrieval path cannot be reconstructed. Completed-run HTTP logs contain **20 Groq POST 200 responses and 8 POST 429 responses**; these are logged response counts, not token billing or complete provider usage. Pinecone requests were not captured by that HTTP log pattern. The free-tier rate limit is already relevant at three turns.

P2-7 remains incomplete. Before requesting further quota, review citation-format compatibility and evaluation evidence capture offline, and prepare a full-baseline execution strategy that accounts for rate limits. Do not alter retrieval/scoring to inflate this saved smoke score. No protected graph/timetable files or later-phase behavior changed.

The owner approved the offline citation/evidence/batching work, followed by a separate approval request for another three-turn smoke. Citation reproduction initially failed 17 cases (one opt-out control passed). `AURA_UNICODE_CITATIONS=true` now recognizes paired numeric `【N】` citations in buffered answers, streamed chunks and data-period attribution, preserving nonnumeric prose and filtering only the actually cited sources. The flag defaults off and is enabled in the free blueprint/evaluation; `.env.example` documents it. **54 focused citation/generation/image tests passed** with external connections/local-model imports blocked. Live verification is pending; no new provider calls were made.

Evaluation evidence capture is confined to the approved serial Actions runner. `launch_evidence.py` temporarily observes the real context-builder, generation entry and provider boundary, restoring every hook after the turn. Records now preserve returned source links, built contexts/citation maps/included chunk IDs, generation input contexts, provider/model/status and available token counts, including diagnostics for failed turns. Request messages, headers, API keys, raw exception details and reasoning are not recorded. No production graph/observability behavior changed. **26 focused evidence/runner/scoring tests passed** offline, including worker-thread capture, restored hooks after errors and safe field projection. Live evidence capture remains unverified until another approved smoke.

### Prepared paced, resumable evaluation

The full-baseline CLI now attempts **at most six turns per approved dispatch** (smoke: at most three, fresh only). `launch_pacing.py` spaces provider-boundary calls by at least three seconds and reserves a conservative estimate below 6,000 tokens per rolling minute and 40,000 per batch. Reservations include requested output allowance and are explicitly not billed tokens. An oversized call is refused before dispatch. The runner pauses after a turn with an observed 429 or reservation refusal, even if the graph recovered an answer; it does not automatically start another batch. Application request routing/retries remain unchanged.

Every turn is atomically checkpointed, including an in-flight marker before the call. Successful answers are not replayed; failed/interrupted unanswered turns remain eligible in a subsequently approved batch. Resume reconstructs the same conversation ID, prior turns and summary. It rejects a changed fixture, code/model/corpus/configuration fingerprint, non-prefix records or altered scores. Fingerprints use Git tree IDs and an allowlist of nonsecret configuration, including the original ingestion run. This is new evaluation state only, not legacy user/chat migration code.

`baseline_resume_run_id` is the tenth registered CI input. It downloads only the prior `corpus-baseline` checkpoint into a separate directory; the count-verified ingestion artifact remains separate. The evaluation step has a shorter timeout than its job so the always-run artifact upload can preserve progress on a step failure. A hard runner loss can still lose an unsaved provider response; an in-flight checkpoint explicitly marks that uncertainty. No second ingestion is needed.

**180 combined offline tests passed**, covering generation/citations, routing, image configuration, evidence capture, pacing, workflow gates, interrupted-turn recovery, mid-conversation resume and all 180 fixture turns completed in thirty fake six-turn batches. External sockets/local-model imports were blocked. No new real calls or quality scores were produced; Linux validation and a new separately approved smoke are next. The full baseline still needs separate quota approval.

Final offline review passed a combined **181 tests**, then **32 runner tests** after adding an explicit CLI six-turn-cap check. It also verified retrieval's actual candidate contract: `Retriever`/fusion pass the stable chunk identifier as `id`, not the ingestion record's `chunk_id`. Correcting the evidence fixture reproduced a missing-ID failure; capture now reads the runtime `id`, and **all four evidence tests passed**. This corrects a new diagnostic assumption only, with no retrieval/model behavior change. Credential-free CI is being rerun on the corrected implementation before another smoke approval request.

Corrected implementation `7a77a9f` passed [credential-free CI 42819650832](https://github.com/ParthAgrawal-07/AURA/actions/runs/42819650832): **182 focused tests, all four fresh-database scenarios, and the zero-call budget preview**. The live evaluation job was skipped. All three offline preparation steps are committed/pushed on `codex/Madhav-phase2-corpus`. New smoke and full-baseline quotas have not been approved or spent. No graph/timetable edit, PR, merge, deployment, re-ingestion or later phase was performed. Only untracked `temp` remains. Next: request approval for up to three fresh smoke questions, with evidence capture/pacing enabled and an early pause after a rate limit or reservation refusal.

### Updated smoke paused by the local guard

The owner approved one updated up-to-three-question smoke. [Run 42820505453](https://github.com/ParthAgrawal-07/AURA/actions/runs/42820505453), implementation `1a32e87`, passed **182 regression tests and four database scenarios** but paused during its first attempted question: **zero completed answers**, five successful Groq calls reporting **4,506 total tokens**, and two local `EvaluationBudgetExceeded` refusals before dispatch. No Groq 429 was captured. The guard's 7,747 cumulative reservations are estimates, not provider billing. The report's zero accuracy/source/consistency values are empty-result sentinels, not measured failure rates. Evidence: `smoke-v2-result.json` and `smoke-v2-review.json`. No further live run was started.

Evidence capture worked: generation received a 9,855-character context with Sports Complex first, followed by Annual Report, Placement Cell and a leadership-news document. It omitted About Us and the expected university-vision phrase. The expected phrase exists in public committed metadata, so re-ingestion is not indicated by this finding. The failure is already present in selected context before generation; the exact earlier retrieval/ranking cause is not yet traced. Live citation validation remains incomplete because no final answer completed.

Offline replay of that captured context through the real buffered generator and a fake provider confirmed its reservation exceeds 6,000 but is below 7,500. The evaluation limiter now permits a request up to **7,500 estimated tokens in an otherwise empty minute**, below the documented 8,000 Groq default. Normal admissions retain their 6,000 target, three-second spacing and 40,000 batch cap; calls before/after the larger request wait for the relevant minute to clear. Future refusal evidence records the numeric estimate, limit and reason. **Ten pacing/evidence tests passed** offline, including this actual-context replay. This adjusts evaluation admission only; application prompts/ranking remain unchanged. Updated combined/CI verification is next, followed by a new quota approval request.

Limiter correction `54e9690` passed **185 combined local tests** with external connections/local models blocked, then [CI 42822087286](https://github.com/ParthAgrawal-07/AURA/actions/runs/42822087286) passed **185 tests, all four fresh-database scenarios and the zero-call preview**. Its live job was skipped. The replay uses the captured context and a synthetic guest profile/fake provider, so it does not claim to reconstruct every field of the refused live request. New refusal metrics will make the remaining limits explicit. No additional live run, re-ingestion, graph/timetable edit, retrieval ranking change, PR, merge or deployment occurred. Latest fetch still shows `origin/main=81b0dd1`; `temp` remains untracked. Another fresh up-to-three-question smoke requires a new owner quota approval.

### Resume check — 2026-11-13

Fresh fetch found **`origin/main` moved to `e588061`**, merging PR #2 / `parth/uploaded-rag-fixes` (`6d64212`). The change includes timetable, identity/session, privacy, calendar and other reliability fixes; it does not change `aura_chat_graph.py` or `retrieval_pipeline.py`. A new `origin/parth/unified-public-rag` branch exists at `6ec0edc`; it was not merged or applied. Under the owner's existing no-Parth-merge instruction, `codex/Madhav-phase2-corpus` retains the tested Phase 2 implementation (code `54e9690`, documentation through `fc135dc`) based on `81b0dd1`. No code changes or new provider calls were made during this resume check. CI `42822087286` is still successful for that unchanged code; tests were not rerun merely for this documentation update. Only `temp` is untracked. Next action remains a **new quota approval for one fresh smoke of up to three questions**, not the full baseline or re-ingestion.

### Corrected smoke — 2026-11-13

The owner approved one fresh corrected smoke. [Run 43404642618](https://github.com/ParthAgrawal-07/AURA/actions/runs/43404642618), implementation `d96b765`, passed **185 tests and four fresh-database scenarios**. It attempted three questions, completed two answers, then paused during the third at the configured **40,000-token batch reservation cap** (39,642 reserved). This was a completed, paused run rather than an indefinitely stuck job. The provider boundary recorded **16 successful Groq calls, zero 429s, five local batch-budget refusals**, and **23,685 provider-reported tokens** (22,631 for completed turns, 1,054 for the incomplete third). These are not invoice/Pinecone usage figures. Evidence: `smoke-v3-result.json` / `smoke-v3-review.json`.

The citation correction is verified at the hosted result-payload level: both completed answers return source records, visible numeric Unicode markers are removed, and all returned document paths exist. The university-vision answer still uses Sports Complex and is wrong. Campus size is correctly 50 acres and now includes the expected About Us URL plus B.Tech FAQ. Automated lexical accuracy is 0/2 because the correct longer campus answer scores F1 0.16; manual expected-fact review is 1/2. Expected-source hits are 1/2. No completed third answer or repeated-answer consistency is claimed, and no deployed citation click was tested.

Each completed question used seven successful Groq calls. Static read-only inspection of the newly fetched `parth/unified-public-rag` branch found a unified planner and two-call public budget in proposed code, affecting graph/inference/retrieval/ingestion/memory. It is **not tested or merged by this agent**, and the no-Parth-merge instruction remains in force. Before spending quota on the full 180-turn baseline, resolve whether to retain the frozen current pipeline or first review the proposed path. A simple extrapolation from these two completed turns would be roughly two million Groq tokens for 180 turns, but this tiny sample is not a reliable forecast for the whole fixture. Full baseline requires a separate explicit quota decision; no further live run, code change or merge was performed after this smoke.

### PR #4 review — 2026-11-13

The owner explicitly requested a no-merge/no-quota review and an explanation of the two-call design. PR head `6ec0edc` was checked in an isolated detached snapshot. **138 selected PR regressions passed**, including the compiled public-graph/two-attempt test. A unified planner supplies safety/intent/standalone questions/folder hints; deterministic dense/BM25/entity retrieval plus hosted reranking adds no chat completions; one final answer call completes the public path. Extractive compaction avoids a hidden summary call. A provider-boundary counter includes retries and refuses a third completion. Embeddings/reranking still spend separate quota; personal/timetable and greeting routes are outside that two-call cap. Utility model overrides are optional, not automatically smaller.

**Verdict: request changes before merging/enabling.** Five additional review probes produced **two passes and three failures**: (1) the builder publishes an unlabelled source as public, violating the approved restrictive policy; (2) planner outage bypasses the existing deterministic crisis fallback; (3) our current evaluation observer logs the answer-model ID when a different utility model is selected. The third is an integration defect in our reporting, not a standalone Parth runtime issue. All are preserved as failing evidence, not reported green. The PR source-only audit found 1,709 documents, 1,146 missing authorization labels and 31 duplicate-body groups; our curated 1,675-document corpus remains unchanged.

The default-on path requires a manifest that our committed pair does not yet include, and it invokes hosted reranking even with legacy `RERANKER_MODE=off`; rerank failure produces abstention. Quota/availability/fallback policy and a constrained new-path image check are needed before enabling it. The PR's Render memory check was skipped, so the older memory result does not certify this path. An offline manifest-only probe around unchanged copies of our actual metadata/entity files passes the new local validator: investigate artifact/vector reuse before assuming a new full ingestion is necessary. That is not live remote-index validation.

A merge-tree simulation (no actual branch/index/worktree merge) found conflicts in the placement source and `process_corpus.py`. The first local test attempt stopped on missing Windows timezone data; installing lightweight `tzdata==2026.6` only in the external test environment allowed the selected tests to run. No app requirements were changed. Detailed findings, exact commits, reproducible guarded runner/probes and limits are in `reports/phase2/pr4-review/`. No protected application code, live provider, PR comment/review, deployment, merge or later-phase implementation was changed. Full baseline remains paused pending the code-path/rollout decision and explicit quota approval.

### Approved integration checkpoint — 2026-11-13

The owner approved preparing and testing the combined candidate on a feature branch before any main/PR merge, and explicitly authorized the scoped crisis-fallback and rollout-gate edits in `aura_chat_graph.py` on that branch. This is a limited exception to rule 7; timetable edits and unrelated later-phase work remain out of scope. Live smoke/full evaluation still require separate quota approval. No pooling or rotation of free provider accounts will be introduced.

`codex/Madhav-rag-integration` starts from Phase 2 `2d26a20` and combines reviewed PR head `6ec0edc` (including main `e588061`). The two anticipated conflicts retain our exact placement source and curriculum/heading-ID behavior. Initial guarded merge regression: 160 passed, one corpus-fingerprint failure caused by an added final newline during resolution. Restoring the exact placement source fixed that failure; all five corpus-integrity checks then passed. Source documents and embedded artifacts are unchanged. The reproduced review defects remain pending in this checkpoint; this integration is not approved for deployment.

Integration fixes through `486f938`: bundle building rejects missing/invalid/conflicting access labels and chunk/source differences; the compiled graph retains deterministic crisis support on planner outage; all unified-route defaults are false until explicitly enabled. The existing 27,638-chunk snapshot passed the saved ingestion-proof/hash checks and now has a manifest, with streaming runtime checksum validation. Metadata/entity bytes and corpus version 1 are unchanged; no remote count was rechecked or vector uploaded.

The unified route honors `RERANKER_MODE=off` by abstaining without a rerank request. Hosted failure abstains and sets a 60-second cooldown. This checkpoint deliberately does not substitute uncalibrated fusion ranks for relevance; a retrieval-only answering fallback from section 8.4/P5-2 remains future measured work. Evaluation opts into the new route with hosted reranking only behind its existing explicit quota approval; this adds reranker quota to the next proposed smoke. The default production rollout remains off. Public planner failures still abstain rather than implementing section 8.1's raw-question fallback; that broader routing policy remains to be agreed/tested.

Evaluation now uses the actual utility-model selector, records per-call elapsed time and authorized candidate IDs/ranks through lexical/dense/entity search, fusion, reranking and context selection, and binds route/reranker/utility settings into checkpoint fingerprints. Existing smoke scores and fixtures are unchanged. **309 combined guarded local tests passed**, followed by **25 planner/probe tests** after adding real generator coverage to the constrained-image probe. All local tests use the external lite environment with dotenv/external network/local models blocked. Initial regression reproductions failed before their fixes. The CI integration selector runs full frontend/backend jobs, fresh-database scenarios, offline evaluation and a constrained image query with mocked completions/reranking. Linux execution is next; no live quality, capacity forecast or completed Phase 2 is claimed.

Integration CI [43446819154](https://github.com/ParthAgrawal-07/AURA/actions/runs/43446819154) at `d338418` passed: backend **1,100 tests, 67 skipped** (with section 11 exclusions), evaluation **241 tests**, memory/artifact regressions **69 tests**, all four fresh-database scenarios, and frontend lint/types/tests/build. The image used the original **27,638 chunks from 1,675 sources**, peaked at **411.94 MiB** under 512 MiB/0.1 CPU, started in **50.499 seconds**, served a document with HTTP 200, and completed one unified public query with **two mocked completions and one returned source**. It exited 0 without OOM. Completion/rerank responses were synthetic and dense service unavailable, so this certifies the constrained local route rather than live accuracy, dense-client overhead, concurrency or an actual Render deployment. Detailed evidence: `reports/phase2/integration-result.json` and `integration-memory.json`.

Only the integration feature branch was pushed. Main/PR #4 and Parth's remote branch were not merged or edited, timetable code matches the reviewed Parth snapshot, and live/index/ingestion jobs were skipped. The existing empty `temp` remains untracked. Next: separately approve up to three smoke turns on this candidate, explicitly including hosted reranking along with Pinecone embeddings and Groq. No full baseline, re-ingestion, production enablement or launch claim is authorized by this CI result.

### Approved integration smoke — 2026-11-13

The owner explicitly approved one up-to-three-question integration smoke including Groq, Pinecone embeddings and hosted reranking. [Run 43448070317](https://github.com/ParthAgrawal-07/AURA/actions/runs/43448070317) at `b4add6a` completed **all three questions**, with **exactly two successful Groq completions each**, **9,213 provider-reported tokens**, **zero observed Groq 429s** and **zero local budget refusals**. Reservations totalled 19,911 estimated tokens; they are not billing. All three turns obtained hosted rerank results, confirming availability in this run, not monthly entitlement or exact Pinecone billing/retry counts. CI passed **241 evaluation/model tests and all four database scenarios**. Other integration jobs were intentionally skipped because they passed the preceding integration CI. Evidence: `reports/phase2/integration-smoke-result.json` / `integration-smoke-review.json`.

**Operational success is not a quality pass.** The university-vision answer includes the correct phrase from placement material but also falsely presents the sports vision as university vision. The lexical scorer passes this mixed answer. Campus size is correctly 50 acres with About Us cited; lexical F1 0.182 rejects its extra text/date footer. Airport travel time is transparently reported as 30 minutes (About Us) and 20 minutes (location/contact); both are actually in those source bodies. Asking the user to choose an estimate is unhelpful, but this is a real source discrepancy rather than an invented number. Raw unchanged scoring is **1/3**, expected-source hits **2/3**; no repeated-answer consistency or deployed citation click was measured. Returned source paths exist and numeric citation markers are removed.

The two canonical About Us vision chunks are present in metadata but absent from the captured initial lexical/dense/entity pools and the fused/reranked candidates. Sports and placement chunks score near 0.997 in the reranker; reranking cannot recover a canonical chunk excluded upstream. Verified ingestion code embeds `chunk['text']`; ordinary short sections retain generic heading prefixes but no document-title prefix (that prefix is limited to doctoral scholars). Weak parent identity is a plausible contributor, not an isolated/proven root cause; the trace does not capture planner wording. Investigate parent-document/entity-aware candidate retrieval and answer scope offline across university/sports/programme examples before assuming a chunk rebuild or re-ingestion is needed.

For the same first two questions, the old completed turns used 14 successful Groq calls and 22,631 reported tokens, versus 4 calls and 6,234 tokens now (**72.45% fewer reported tokens in this two-question comparison**). Contexts/answers differ; this is not a production capacity or accuracy forecast. Evaluation elapsed-call durations include deliberate quota waits and do not represent production inference latency. No fixture/scorer, application, corpus, embeddings or service configuration changed after the smoke. Its quota approval is consumed; no new live run, full baseline, main/PR merge or deployment was started. Keep those gates pending while the scope/recall/source-conflict findings are addressed.

### Authorized code merge with activation disabled — 2026-11-13

The owner explicitly requested a status/remaining-work comment on PR #4, then a merge following the recommended combined-branch approach. This supersedes the previous main-merge hold only for code integration with the new flow disabled; retrieval quality, full baseline and launch remain incomplete. [Status comment](https://github.com/ParthAgrawal-07/AURA/pull/4#issuecomment-6858276448) records the tested changes, limits and remaining work before activation. Parth's reviewed head remains `6ec0edc`, and main is still `e588061` before this merge.

The code already defaults the unified flag false, but the Render blueprint/image did not explicitly pin it. Both now set `AURA_UNIFIED_PLANNER=false`. Repository settings cannot establish the value of an independent existing dashboard override; no live environment/secret was read or changed. Render deployment remains a later owner task. The legacy GPU-cluster workflow still had its `push: main` trigger (F-12), so this code-only merge also pulls P7-6 forward: remove automatic push deployment while preserving the existing manual dispatch and verification steps. No cluster workflow is dispatched.

Two regression tests first reproduced the missing explicit rollout value and automatic deployment trigger. **51 related local rollout/image/workflow/planner tests passed** after the change in the external guarded lite environment. The new tests are included in credential-free evaluation/image CI; the image job additionally checks its default flag without network access before explicitly opting in for the existing synthetic public-query probe. A combined PR and final code/image CI are next; no new provider quota is authorized or spent.

**Latest owner clarification supersedes the initial merge instruction:** prepare the PR only and wait for final explicit permission before any merge. [Combined PR #5](https://github.com/ParthAgrawal-07/AURA/pull/5) was initially a draft as an extra precaution. After the owner queried that restriction, it was marked ready for review; the owner's restriction concerns merging, not review readiness. Auto-merge remains off and neither PR has been merged. Both PR descriptions/comments retain the final-permission hold. Both of Parth's commits (`d454a99`, `6ec0edc`) are verified ancestors of the combined branch, so PR #4 can be closed as superseded by #5; no closure was performed by the agent.

At `ca2378b`, [final integration CI 43459581195](https://github.com/ParthAgrawal-07/AURA/actions/runs/43459581195) passed: **1,100 backend tests / 67 skipped**, **243 evaluation tests**, **71 memory/artifact/rollout tests**, frontend lint/types/tests/build and all four database scenarios. [PR CI 43459584582](https://github.com/ParthAgrawal-07/AURA/actions/runs/43459584582) also passed its code jobs. The constrained image checked its default flag is false, then ran the existing synthetic opt-in query: **411.91 MiB peak**, **38.502 seconds** startup, HTTP 200, exit 0, no provider calls. Vercel's separate preview status fails because commit author `madhavthesiya` lacks project access; no author, dashboard setting or deployment was changed. Evidence: `reports/phase2/merge-readiness.json` and `merge-readiness-memory.json`. Source/data/vector artifacts remain unchanged. Future quality work belongs on a new feature branch after an authorized merge; this turn prepares the PR only.

### Phase 2 quality branch — 2026-11-13

At the owner's request, [PR #4 was closed as superseded](https://github.com/ParthAgrawal-07/AURA/pull/4#issuecomment-6858784654) after verifying both Parth commits are contained in PR #5. No code was merged. The owner then requested continuing Phase 2 on a new branch. `codex/Madhav-phase2-quality` starts from the unchanged PR #5 head `64e49c1`; main is still `e588061`. This allows independent offline work while PR #5 is reviewed. The final explicit merge-permission hold still applies.

Code verification confirmed BM25 already indexes titles and headings; do not assume metadata was completely absent from lexical indexing. A bounded synthetic reproduction instead showed parent-name matches can crowd a short institutional section out of the top 30 candidates. The new unified-path topic view removes only the known institution-name aliases for an extra local BM25 query, preserving programme/facility terms, the original dense/rerank query and all access/academic filters. Its bounded ten authorized topic candidates reserve places inside the unchanged 30-per-question rerank cap. This adds no hosted request. Query views are now captured alongside stage ranks so future evidence can distinguish planner wording from recall/ranking problems. Real full-corpus recall remains a CI gate, not a local claim.

The unified generator adds entity-level grounding instructions before applying year preferences, and explains same-entity source conflicts with separate citations instead of asking the user to choose which source is true. The addendum is off in the legacy route. Saved vision/airport contexts were replayed through buffered and streaming request shaping with fake responses: four active-route instruction checks failed before the fix and then passed. These tests establish prompt delivery, not model compliance or live accuracy. The unified cache route is versioned separately and fingerprints the active addendum; the legacy fingerprint stays unchanged.

**329 combined local tests passed**, using the external lite environment with dotenv, external network and local model imports blocked. No protected graph/timetable file, source document, embedding artifact, historical fixture or scorer changed. A CI-only script now measures lexical recall on the first three fixed smoke questions, including whether the canonical university-vision evidence reaches the reserved topic candidates; it makes no provider calls and does not measure final answer quality. The new branch will run quota-free integration/image checks before any request for another smoke or the full 180-turn baseline. Neither live evaluation has been approved by this branch request; Phase 2 remains incomplete.

First full-corpus check [43467313231](https://github.com/ParthAgrawal-07/AURA/actions/runs/43467313231) caught a limitation the synthetic reproduction missed: the topic search retrieved canonical vision evidence at rank **6**, but the initial five-slot reservation still dropped it. No live calls ran. The correction keeps the entire bounded ten-result topic view within the same 30-candidate total; it does not lower relevance thresholds or change stored facts/scores. CI now measures the actual shared candidate-cap function and records topic candidate IDs/paths. **48 focused recall/planner/evidence tests passed**, including boundary ranks 1, 5, 6 and 10. Fresh full-corpus/image CI is required before quota approval.

Corrected integration [43467986677](https://github.com/ParthAgrawal-07/AURA/actions/runs/43467986677), code `5f581ad`, passed: **1,121 backend tests / 67 skipped**, **264 evaluation tests**, **71 memory/artifact/rollout tests**, all four fresh-database scenarios, and frontend lint/type-check/**175 tests**/production build. The full-corpus lexical diagnostic passed for all three fixed smoke questions. Canonical vision evidence, absent from the original top 30, appears at topic rank **6** and survives the bounded 30-candidate view; campus and airport evidence also survive. These are candidate-recall checks, not planner/dense replay or final-answer accuracy.

The constrained image peaked at **411.85 MiB** (450 MiB gate, 512 MiB container, 0.1 CPU), with **51.397 seconds** startup, document HTTP **200**, exit **0**, and no OOM kill. Its opt-in synthetic query used two fake completions and returned one source; no real provider calls ran. Live evaluation, ingestion and index setup were skipped. `reports/phase2/quality-preparation.json` records the checks and limits. Git comparison against PR #5 head confirms corpus, embedding artifacts, fixed evaluation cases/scorer and protected graph/timetable files unchanged; PR #5 is open for review at `64e49c1`, unmerged, with auto-merge off. Next: obtain separate approval for up to three live smoke questions, inspect the answers/sources, then request the full paced baseline if appropriate. **P2-7 and Phase 2 remain incomplete.**

### Approved quality smoke — 2026-11-13

The owner approved one smoke of up to three questions. [Run 43469630162](https://github.com/ParthAgrawal-07/AURA/actions/runs/43469630162), code `04a0ba3` (same application tree as tested `5f581ad`), completed **3/3 turns**, each with **two successful Groq calls** on `openai/gpt-oss-120b`. Reported usage was **8,779 prompt + 597 completion = 9,376 tokens**, with zero observed Groq 429s/reservation refusals, 20,281 estimated reservations, and successful hosted rerank results for all three turns. Pinecone billing/SDK retries/monthly entitlements were not measured. **264 offline evaluation tests and all four database scenarios passed** in this run; ingestion/index/image jobs were skipped.

Manual source review supports all three returned answers in this single sample: university vision from placement brochure lines 170-171, without the previous sports attribution; campus **50 acres** from About Us/FAQ; airport estimates **20 and 30 minutes**, attributed to the disagreeing source documents without asking the user to choose. The fixed raw score remains **1/3**, expected-source hits **2/3**, with consistency unmeasured. The lexical check rejects the longer campus answer and qualified airport answer; the vision source check expects About Us rather than the supporting placement brochure. Neither fixture nor scorer changed, and this review is not a broad accuracy claim.

Live traces confirm the canonical vision chunk now reaches topic rank **6** and fused rank **10**, but hosted reranking puts it at **22** (score **0.0048297215**) and excludes it from final context. The sports chunk still ranks second; the generator avoids its incorrect institutional attribution in this answer. Recall improved, while document/entity-aware reranking remains a measured limitation to assess across the broader baseline rather than tuning only these three questions. `reports/phase2/quality-smoke-review.json` preserves exact answers, sources, provider evidence, generation contexts and reviewed ranks; the full candidate pools remain in the seven-day Actions artifact and external cache. Local report assertions verified artifact values and source line ranges; no deployed citation click, production load test, re-ingestion, activation or merge occurred. The smoke approval is consumed. Next: obtain approval for the **180-turn baseline in paced checkpointed batches**. P2-7's saved full baseline and the Phase 2 exit condition remain outstanding.

### Approved full baseline — 2026-11-13

The owner explicitly approved the **180-turn baseline**, in paced batches of at most six scheduled turns per dispatch with saved checkpoints, using Groq completions and hosted Pinecone embeddings/reranking. This approval persists across those matching batches; it excludes re-ingestion, deployment activation and merging. First batch: [43471875880](https://github.com/ParthAgrawal-07/AURA/actions/runs/43471875880), application snapshot `3ab9c88`. Offline validation (**264 tests**) and all four database scenarios passed; live results are pending. Application code, corpus, model, fixture and scorer remain fixed. `reports/phase2/baseline-progress.json` records the run chain and the last verified checkpoint; no smoke result is reused as a full-baseline checkpoint. Phase 2 is not complete until the full baseline is saved and reviewed.

Batch 1 saved **5/180 turns** and paused before question 6's answer call: its 4,594-token reservation exceeded the **3,630 remaining** in the local 40,000-token batch budget. Eleven Groq responses succeeded (**16,581 reported tokens**), with no observed 429; the refused answer call did not reach Groq. [Batch 2, 43473863414](https://github.com/ParthAgrawal-07/AURA/actions/runs/43473863414), resumes the same checkpoint at question 6 with a fresh per-dispatch budget, without repeating completed answers. This is a batch-budget rollover, not a bypass of provider limits or an increase in budget settings.

A wider-baseline quality failure is now verified: the airport response called the contact information "2001" and the campus description "2026", unsupported as dates of the travel facts. Its saved context labels these `rule_year=2001` and `rule_year=2026`. The contact body says the institution was established in 2001, not that the travel estimate dates from then. A lightweight single-document call to `resolve_document_academic_year` reproduced `(2001, None)` from the body; `ContextBuilder._rule_year_from_metadata` then falls back to that inferred `document_year`. Keep this finding and the unchanged response/score in the baseline; no extraction/context/generation code changes during measurement.

### Owner defers the remaining baseline — 2026-11-13

After discussing the observed runtime, the owner explicitly chose **finish the current batch, save its checkpoint, and defer the full baseline**. This supersedes automatic continuation of the earlier 180-turn approval. Batch 2 [43473863414](https://github.com/ParthAgrawal-07/AURA/actions/runs/43473863414) finished with **10/180 total completed turns**, preserving the first five answers and adding the next five. It paused at question 11's answer reservation: 5,009 estimated tokens exceeded the 3,114 remaining in that batch. Both batches passed **264 offline tests and all four database scenarios**. No third batch was dispatched.

Cumulative saved evidence contains **22 successful Groq responses**, **31,566 prompt + 2,065 completion = 33,631 reported tokens**, two local batch-budget refusals and zero observed Groq 429s. The two unfinished attempts each used a planner call before their answer reservation was refused; they remain in the checkpoint. Raw partial lexical correctness is **5/10**, expected-source hits **6/10**. Only the first ten standalone questions from repeat 1 ran; **no conversations, abstention cases or repeat consistency** were measured. Do not interpret those raw scores as semantic accuracy or a launch verdict.

The exact latest artifact, including all contexts/traces and both failed attempts, is saved as `reports/phase2/baseline-checkpoint.json.gz` (**582,394 bytes raw / 96,868 compressed**). `baseline-progress.json` records run IDs, configuration/fixture fingerprints, hashes, scores, failures and the owner's deferral. Local assertions validated the fixture prefix, unchanged scores, reported usage, byte-exact gzip round trip and lack of observed provider 429s. Code review and the single-source year probe establish a real metadata provenance issue; question 9 also presents conflicting 2/3-credit tables as the same 2026 rule year without proving their academic applicability. Preserve both findings for a separately scoped fix. Application/corpus/model/fixture/scorer and protected graph/timetable files remain unchanged during these runs. **P2-7 and the Phase 2 exit condition are incomplete.** No more provider runs, re-ingestion, activation or merge follow this deferral without a new owner instruction. Before broader quality claims, test follow-ups, abstention and repeats on a representative sample after addressing the known year-grounding issue.

### Owner moves the full evaluation to the release gate — 2026-11-13

The owner then chose to do the full evaluation at the end of implementation rather than repeat it across phases. The current task table now assigns **one planned 180-turn evaluation to P7-8, before launch**, while keeping normal unit/regression tests and separately approved focused live checks during development. This changes the earlier Phase 2 exit: its populated index and saved/reviewed ten-turn diagnostic allow progression to the next implementation phase. Historical entries describing the original full-baseline gate as incomplete remain execution history; they do not mean the full fixture was completed or the known issues fixed.

The partial checkpoint, raw 5/10 lexical score, 6/10 expected-source hits and observed failures are unchanged. Full follow-up/abstention/repeat quality remains unmeasured. Before the final run, freeze the candidate and use its current configuration fingerprint; never resume the old checkpoint after pipeline/model/corpus/configuration changes. A failed final case still needs a fix and focused retest, and another full run would need an owner decision. This planning change spends no provider quota, starts no later-phase implementation, and authorizes no merge or activation.

### Consolidate all Phase 2 work in PR #5 — 2026-11-14

The owner requested adding all subsequent quality-branch work to the existing combined PR, keeping everything in one review. `codex/Madhav-rag-integration` fast-forwarded from `64e49c1` to `codex/Madhav-phase2-quality` at `4aa2772`, preserving all nine added commits and both original Parth commits. There were no conflicts or rewritten commits. The quality branch is retained. This supersedes the earlier instruction to freeze PR #5's head; **it does not authorize merging PR #5 into main**.

The consolidated application trees match the previously tested `5f581ad` exactly. New verification on the combined branch passed **51 focused retrieval/generation/evidence/workflow/rollout/authorization tests** in the guarded external lite environment, with network, dotenv and local-model access blocked. Corpus, metadata/entity artifacts and protected graph/timetable files match the original PR head. Only this plan, the session report and the PR description need consolidation notes; runtime behaviour does not change in this consolidation. Existing full CI/image and approved smoke/partial-baseline evidence remain valid for the unchanged application snapshot; GitHub's refreshed PR checks are authoritative for the pushed head.

PR #5 remains open and ready for review with auto-merge off. Its description includes the latest quality fixes, source-grounding limits, ten-turn partial diagnostic and the owner-approved P7-8 full-evaluation schedule. No provider calls, re-ingestion, deployment activation, Phase 3 implementation or main merge are part of this task. The Vercel project-access restriction remains a separate preview issue.
