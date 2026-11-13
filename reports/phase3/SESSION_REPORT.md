# Phase 3 implementation — 2026-11-14

Branch: `codex/Madhav-phase3-memory`, created from `c4df525` on `codex/Madhav-rag-integration`.

The owner requested Phase 3 in a new branch, then explicitly approved its Backend/Frontend changes, deployment memory/pool settings, and removal of the SQLite history importer and LangGraph memory store after testing their replacements. The current supplied AGENTS.md and CLAUDE.md govern this work.

## Changes

| Step | Implementation |
|---|---|
| P3-1 | ConversationMemory resolves positive AURA_MAX_MODEL_LEN, then MAX_MODEL_LEN, then 32768 without importing token_budget. Short chats stay on the fast path; normal compaction retains the final six messages verbatim. Existing small-window overflow behavior remains. |
| P3-2 | Shared history_window.py is used by answer generation, question understanding and rewriting. AURA_HISTORY_TURNS defaults to six messages, capped at the API's 20-message limit; AURA_HISTORY_ASSISTANT_CHARS defaults to 8000. Date annotations are removed from earlier answers; orphaned leading assistant replies are excluded. Tests retain references at the end of a 30-item list. Model input budgeting still applies. |
| P3-3 | db/chat_history.py uses PostgreSQL JSONB snapshots through the existing pool. load/save signatures and one-statement conditional upsert preserve the atomic watermark. Empty snapshots retain their watermark, preventing older clients from resurrecting deleted history. The SQLite importer is removed; no old history is imported. |
| P3-4 | postgres_memory.py provides bounded per-account memory with expiry and transaction-scoped account locks, including concurrent first writes. Postgres is the default; redis/memory remain explicit options. The LangGraph SQLite store is removed. Read/merge failures degrade gracefully; deletion failures propagate to the existing 503 route. |
| P3-5 | AURA_INJECT_USER_MEMORY=false by default and in render.yaml. Requests do not read or inject other chats' memory unless explicitly enabled. Current-thread summary and tail remain available. |
| P3-6 | Failed/private exchanges are excluded from history and compaction; unsuccessful/private results are not captured. The frontend persists is_error through history sync, handles partial/error/unfinished streams, clears the marker on successful regeneration and maps compacted counts back to original message positions. Summary progress survives a completed error stream with no answer. Personal response content, citations and calendar metadata are redacted from persisted snapshots. |
| P3-7 | Pool defaults and render.yaml set min=1, max=3. A bounded checkout semaphore waits up to ten seconds for a connection instead of immediately failing a burst; all exit paths release their slot. |

Migration `016_chat_memory.sql` creates chat_history and user_memories, grants the application role access, and revokes PUBLIC/anon/authenticated access. Deployment uses the existing migration runner. This migration has been applied only to isolated local test databases.

## Verification

- **194 focused backend tests passed** in the existing external Python 3.11 lite environment. The guard disables dotenv reads, external sockets and local ML imports. Coverage includes memory budgets, shared context, generation/understanding regressions, history routes, memory deletion routes, chat admission/errors/key binding and token budgeting.
- **Real PostgreSQL 18.2 tests** are included in those 194: atomic concurrent stale checks, HTTP 409, failed-write rollback, identity/role isolation, expiry, concurrent merge/delete, process restart, ten-exchange context restoration, and 20 simultaneous clients with a three-connection pool. Fixtures use unique schemas in a disposable loopback-only cluster. These are persistence transactions, not 20 simultaneous hosted inference calls.
- **One fresh-database test passed:** all migrations run twice; replay preserves migration records; neither anon nor authenticated has table access, including the new tables. Local PostgreSQL differs from the CI PostgreSQL 16 service; Linux CI has not been dispatched for this branch.
- **44 frontend tests passed** across chat-history, chat-memory-regressions, history-tail, history-route, chat-feedback-regressions and chat-overload. Hook tests exercise subsequent request payloads after private/failed exchanges, successful regeneration, premature stream EOF and compaction followed by an error.
- **TypeScript passed. ESLint passed with zero errors and two existing warnings** in BugReportsDashboard.tsx. That unrelated component was not changed.
- `git diff --check` passed. Package manifests/lockfiles, corpus, retrieval artifacts, aura_chat_graph.py, timetable code and CI workflows are unchanged. Existing untracked `temp` was left alone.

Frontend dependencies were initially absent. pnpm attempted automatic installation when invoking a script; it was stopped before tracked dependency changes. `npm ci --ignore-scripts --no-audit --no-fund` restored the existing locked dependencies. Checks use `pnpm --config.verify-deps-before-run=false` so pnpm does not attempt to replace npm's dependency layout. No packages were added to manifests or upgraded.

## Reproduction and remaining checks

Run `pnpm --config.verify-deps-before-run=false type-check`, `lint`, and `test -- tests/chat-history.test.ts tests/chat-memory-regressions.test.tsx tests/history-tail.test.ts tests/history-route.test.ts tests/chat-feedback-regressions.test.tsx tests/chat-overload.test.tsx` from aura/. Each name after the first command denotes the corresponding pnpm script.

Set AURA_TEST_POSTGRES_DSN only to a disposable test database. With server/ and server/rag/ on PYTHONPATH and PYTHON_DOTENV_DISABLED=1, run `pytest server/tests/test_chat_history.py server/tests/test_postgres_memory.py server/tests/test_db_connection_pool.py`. The first two suites skip explicitly when no disposable DSN is provided. Run test_fresh_migrations.py separately against an empty database, following its API-role setup contract.

Before production activation, apply the migration through the established deployment flow and verify a signed-in browser's history/restart/delete flow. Hosted follow-up correctness and production chat-load stability remain unmeasured; live provider checks need separate quota approval. The full 180-turn evaluation remains scheduled for P7-8. At the implementation checkpoint, no live provider calls, ingestion, deployment activation, commits, pushes, PR creation or merges had been performed.

## PR preparation — 2026-11-14

The owner subsequently requested publication of the Phase 3 PR with implementation details and engineering decisions. The PR targets main as required by the repository guidelines and depends on the still-open PR #5. Until #5 merges, GitHub's main-based diff also includes its inherited Phase 2/integration commits; the Phase 3-only review starts at c4df525. The PR is prepared as a draft for cross-domain review, without auto-merge or production activation. TypeScript and lint are rechecked before committing; the behavioral test results above remain the implementation checks, not a claim of a new hosted evaluation.
