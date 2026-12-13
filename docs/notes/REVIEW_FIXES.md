**Review fixes**

This change addresses the nine findings in the repository review. It also fixes the citation-deduplication regression and isolates the bug-report tests' authentication environment.

| Finding | Implementation |
| --- | --- |
| Unauthorized document downloads | Raw Markdown downloads enforce document authorization and student academic scope. Unknown or malformed authorization fails closed; `guest` metadata is treated as public. |
| Browser account leakage | Account/guest-scoped storage keys; identity must resolve before hydration; session changes clear live data, abort generation, and discard late history responses. |
| Stale admin privileges | Admin privileges require live, unrevoked, unexpired bindings associated with an active account. A broad `admin` JWT claim alone no longer grants access. |
| Disabled-account reactivation | Identity lookup includes inactive accounts and rejects them. New-user provisioning never overwrites existing identities and re-reads authoritative state before returning. |
| Concurrent history data loss | Backend SQLite transactions store one snapshot per account, with an atomic stale-version check. Concurrent users no longer rewrite one shared JSON object. |
| False write acknowledgements | Snapshot and watermark commit together; failures propagate as HTTP 503. Stale saves return 409. |
| Container history persistence | History now lives on the backend's existing `aura-vault` persistent volume rather than the frontend container filesystem. |
| Context-dependent shared cache | Requests with history, summaries, or profiles bypass shared cache reads and writes. Personal-data answers are excluded; a new namespace invalidates old entries. |
| Connection-pool replacement under load | Exhaustion retries retain the bounded pool. Broken connections are discarded individually rather than replacing a busy pool. |

**Deploy and preserve existing history**

Deploy the backend before the frontend. No new package or PostgreSQL schema migration is required. The history table is initialized automatically in SQLite.

In production (`ENV=production` or `AURA_ENV=production`), the default history path is `/var/lib/aura/chat_history.db`. Both existing backend Compose configurations already mount `aura-vault` at `/var/lib/aura`. Preserve that volume across container recreation and include the history database in vault backups. An optional `AURA_CHAT_HISTORY_DB` backend environment variable overrides the path. Local development defaults to ignored `server/.cache/chat_history.db`.

SQLite supports the current single-host backend with multiple workers. If moving backend replicas to separate hosts, use shared transactional database storage rather than separate local SQLite databases or a network filesystem.

If an older frontend `db/chats.json` exists, back it up along with `chats.sync-meta.json` before retiring the old container. Run the importer from the repository root, with the same backend environment and persistent volume as the application:

```bash
PYTHONPATH=server:server/rag python -m db.import_chat_history /backup/chats.json \
  --sync-meta /backup/chats.sync-meta.json
```

`--sync-meta` is optional. Import validates the export, redacts marked personal-data messages, and does not overwrite a newer snapshot. Source files remain unchanged. Run it inside the backend container if the production database is on its mounted volume.

Old unscoped browser `aura-*-v2` records are retained but never automatically assigned to the next signed-in user; their ownership cannot be proven. Account-owned server history is restored through the history endpoint. Legacy admin accounts need a current `admin_staff` or `superadmin` binding; a bare `role=admin` entry is intentionally insufficient.

Documents lacking valid `authorization`/`authorisation` metadata now return 403 from the raw-download endpoint. Content owners should supply explicit metadata before enabling downloads for those files.

**Validation**

The production build, TypeScript check, ESLint (zero errors; two pre-existing warnings), and `git diff --check` passed.

| Check | Result |
| --- | --- |
| Frontend Vitest | 73 passed across 9 files |
| CI-selected pipeline tests | 786 passed, 64 skipped, 1 deselected (synthetic Whisper inference) |
| Additional backend tests and identity suite | 121 passed, plus 30 subtests |
| Final history regression suite after adding rollback and multi-process cases | 9 passed (overlaps the additional suite above) |
| Chromium guest/account isolation | Passed; previous account and unowned legacy transcripts remain hidden |
| Actual BFF document requests | Faculty-only document denied with 403; public document returned 200 |
| Real HTTP history API | Save/read, identity separation, stale-write rejection and persistence across backend restart passed |

The pipeline command used the repository CI exclusions for `test_dls_pipeline.py`, `test_ingestion_metadata.py` and `test_write_tool_removal.py`. The additional suite excluded `test_chunk_text_preservation.py`, which requires model loading. These checks did not execute live model inference. External OAuth, hosted LLM/Pinecone, model inference, and production Docker execution require their own configured integration environment. No deployment, commit, environment configuration save, or publication was performed.


**Modified files (18)**

- [aura/app/api/auth/history/route.ts](../../aura/app/api/auth/history/route.ts)
- [aura/components/features/chat-ui/ChatShell.tsx](../../aura/components/features/chat-ui/ChatShell.tsx)
- [aura/hooks/use-aura-chat.ts](../../aura/hooks/use-aura-chat.ts)
- [aura/lib/db/chat-db.ts](../../aura/lib/db/chat-db.ts)
- [aura/tests/chat-feedback-regressions.test.tsx](../../aura/tests/chat-feedback-regressions.test.tsx)
- [server/api/api.py](../../server/api/api.py)
- [server/api/app.py](../../server/api/app.py)
- [server/api/routes/chat_routes.py](../../server/api/routes/chat_routes.py)
- [server/api/routes/identity_routes.py](../../server/api/routes/identity_routes.py)
- [server/db/connection.py](../../server/db/connection.py)
- [server/rag/.env.example](../../server/rag/.env.example)
- [server/rag/access_control.py](../../server/rag/access_control.py)
- [server/rag/pipeline/memory/response_cache.py](../../server/rag/pipeline/memory/response_cache.py)
- [server/rag/pipeline/retrieval/context_builder.py](../../server/rag/pipeline/retrieval/context_builder.py)
- [server/rag/pipeline/tests/test_citation_filtering.py](../../server/rag/pipeline/tests/test_citation_filtering.py)
- [server/rag/pipeline/tests/test_identity_routes.py](../../server/rag/pipeline/tests/test_identity_routes.py)
- [server/tests/test_bug_report_admin_routes.py](../../server/tests/test_bug_report_admin_routes.py)
- [server/tests/test_db_connection_pool.py](../../server/tests/test_db_connection_pool.py)

**New files (12)**

- [REVIEW_FIXES.md](REVIEW_FIXES.md)
- [aura/lib/auth/chat-storage.ts](../../aura/lib/auth/chat-storage.ts)
- [aura/tests/account-storage.test.tsx](../../aura/tests/account-storage.test.tsx)
- [aura/tests/history-route.test.ts](../../aura/tests/history-route.test.ts)
- [server/api/document_access.py](../../server/api/document_access.py)
- [server/api/routes/history_routes.py](../../server/api/routes/history_routes.py)
- [server/db/chat_history.py](../../server/db/chat_history.py)
- [server/db/import_chat_history.py](server/db/import_chat_history.py)
- [server/tests/test_authorization_revocation.py](../../server/tests/test_authorization_revocation.py)
- [server/tests/test_chat_history.py](../../server/tests/test_chat_history.py)
- [server/tests/test_document_access.py](../../server/tests/test_document_access.py)
- [server/tests/test_guest_cache_isolation.py](../../server/tests/test_guest_cache_isolation.py)
