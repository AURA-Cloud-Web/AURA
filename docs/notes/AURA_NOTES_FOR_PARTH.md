# Notes for Parth: AURA launch work and possible conflicts

Parth, we're preparing AURA for a campus launch on free hosting. This note shows where that work touches yours, so we don't overwrite each other. The full plan, with bugs and task IDs, is in `AURA_LAUNCH_PLAN.md`.

Nothing in the plan has been implemented yet, apart from the uncommitted free-tier work on `deploy/render-free` listed below.

## Short version

- A dry-run merge of the `deploy/render-free` work with your `origin/parth/uploaded-rag-fixes` (`6d64212`) showed **no conflicts**.
- That branch doesn't touch memory, retrieval, the answer generator, the LLM router or the graph, so most of the plan is clear of it.
- **The real conflict risk is your agentic work**, which I can't see yet. Please tell us which branch it's on.
- Suggested merge order: your `uploaded-rag-fixes` into `main`, then our deploy branch, then the graph tasks together.

## Please answer

1. Which branch and files hold your agentic work? Is it pushed?
2. Can `uploaded-rag-fixes` go into `main` now?
3. Do you want to do the graph tasks below yourself, or should we do them after your work lands?
4. Are you OK with moving memory and chat history off SQLite (see "Changes to your earlier work")?
5. Is `personal_data/tracking_store.py` file-based? If so, its data is lost on every Render restart. Should it move to Postgres or Redis?

## Conflict map

| File or area | Your work | What we plan | Risk | Proposal |
|---|---|---|---|---|
| `pipeline/aura_chat_graph.py` | Likely agentic changes | P4-3 one routing LLM call instead of five; P4-4 per-request LLM budget and deadline; P4-5 apply `_with_prefix` on all early exits; P5-3 cache resolved follow-ups | **High** | We do not touch it until you agree. One PR for all of these |
| `pipeline/timetable/agent.py`, `tool_registry.py` | Changed in `uploaded-rag-fixes` | P4-2 routes the agent's LLM call to a cheaper tier; P4-4 agent steps count against the budget | Medium | You make the call-site change, or tell us where |
| `pipeline/inference_router.py` | Not in your pushed branch | P4-2 adds a `utility` model tier; P4-8 tracks exhausted user keys | Medium if your agent work changes it | Tell us if you're editing it |
| `memory/langgraph_memory.py`, `memory/user_memory.py`, `tests/test_langgraph_memory.py` | You built these | P3-4 adds a Postgres backend and removes the SQLite store | **High** (design) | Discuss, see below |
| `db/chat_history.py`, `routes/history_routes.py`, `tests/test_chat_history.py` | You built these | P3-3 moves storage to Postgres, keeping `load`/`save` and the stale-write check | Medium | Same signatures, so callers don't change |
| `retrieval/multi_query.py`, `langchain_retrievers.py`, `retrieval_pipeline.py` | You built these | Multi-query, MMR and compression turned off **by env var** on free tier. P5-1 Pinecone rerank, P5-2 relevance floor, P5-7 line numbers saved at ingestion | Medium | Code stays. Tell us before large edits here |
| `api/routes/identity_routes.py` | `refresh=true` in your branch | P6-1 rewrites `_infer_role_and_cohort` (semester and entry-year logic) | Low | Different functions in the same file |
| `aura/lib/auth/options.ts` | Large identity-refresh change | P6-1 aligns allowed email domains | Low | We apply this after your branch lands |
| `timetable/service.py`, `notifier.py` | IST fixes | P5-6 uses IST in retrieval and answer date too | Low | We reuse your `_IST` approach |
| `server/db/migrations/` | Add any new ones? | P1-2 adds a role bootstrap migration and removes 4 duplicates; P3-3 and P3-4 add tables | Medium | Tell us if you add migrations, so numbers don't clash |
| `server/rag/.env.example`, `aura/.env.example` | New settings | New settings too | Low | Simple merge |

## Changes to your earlier work

**SQLite memory and chat history.** Both live under `/var/lib/aura`, and Render's free disk is wiped on every restart, so users would lose them. The plan moves them to Supabase Postgres. If you'd rather keep the LangGraph store API, we can back it with Postgres instead. The graph is also compiled again on every memory operation, which is costly on 0.1 CPU.

**Multi-query, MMR and compression.** These are good features, and nothing is deleted. A normal question currently makes 7 to 9 LLM calls, and a student's free key may only allow a couple of questions at that rate. We need 3 or fewer for the free launch, so these are off by env var there.

**Memory window bug, in case you touch this code.** `ConversationMemory` reads `MAX_MODEL_LEN` (default 4096), while `TokenBudget` falls back to 32768. That leaves only about 656 tokens for history and is a main cause of "no previous context". Fix is P3-1.

**Identity refresh every 60 seconds.** On free hosting each refresh wakes a 0.1 CPU backend, per online user. We plan to set `IDENTITY_REFRESH_SECONDS=300` on Vercel.

## Requests for the agentic work

Please design with these limits in mind:

1. **Budget:** a normal question gets at most 3 LLM calls. Agent loops need a maximum step count, and their steps count against the budget.
2. **Time:** the Vercel chat route is limited to 60 seconds, so the whole request must finish in under 50.
3. **Models:** tool selection and other short steps should use the utility tier, not the answer model.
4. **Student keys:** a student may have only a Gemini key or only a Groq key. Tool calling must work on either.
5. **No local disk:** anything that must persist goes in Postgres or Redis.
6. **No local models:** the free image has no torch, transformers or whisper, and has 512 MB in total.
7. **Writes stay deterministic:** calendar and timetable writes remain authorised by checks on the user's own words.

## Good to know

- **Fresh start:** no old chats, memory, users or database rows are being kept, so no migration code is needed. Superseded files in `data/` will be removed.
- **Old rule files:** `CLAUDE.md`, `AGENTS.md` and `CODEOWNERS` are outdated, and we are not following them.
- **New accounts:** Render, Vercel, Supabase, Pinecone and Upstash are all being created new, so old URLs, keys and passwords will stop being used. Ask for new values outside of chat if you need them.
- **Launch blockers you may hit on a fresh database:** migration 001 grants to an `aura_app` role that Supabase doesn't have (P1-2), and Supabase's Data API should be off (P0-1).
- **Credit:** commits and PRs credit only human authors.
