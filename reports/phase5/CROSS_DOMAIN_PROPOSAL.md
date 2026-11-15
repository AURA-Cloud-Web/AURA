# Phase 5 follow-on requiring separate authorization

The owner approved this Backend/Infra code scope in this chat on 2026-11-14.
It is implemented alongside the AI patch; see `SESSION_REPORT.md` for exact
files, verification and remaining checks. Graph/timetable routing, shared
deployment configuration and service settings remain unchanged.

## P5-3: role/programme cache namespaces

Files: `server/api/routes/chat_routes.py`,
`server/rag/pipeline/memory/response_cache.py`,
`server/tests/test_guest_cache_isolation.py`, and cache regression tests.

Retain the context-free first-turn restriction and existing guest behavior.
For any added signed-in cache eligibility, derive the allowed-role set and
academic scope from the verified server request context, never client fields.
Include the complete role set, programme/scope and corpus/prompt identity in
the key. Continue to bypass reads and writes for personal answers, summaries,
history, tracked facts and profile-dependent requests. Do not cache resolved
follow-ups in this patch: that requires coordination with Parth on the graph.

Acceptance: guests, students with different verified programmes, faculty and
administrators cannot read one another's entries; hits remain free at zero
quota; failures and source-free answers never enter the cache.

## P5-4: ingestion-to-cache version contract

Files: `.github/workflows/ingest-corpus.yml`, `scripts/execute_ingestion.py`,
`server/rag/pipeline/ingestion/build_retrieval_bundle.py`,
`server/rag/pipeline/retrieval/artifacts.py`,
`server/rag/pipeline/memory/response_cache.py`, and their focused tests.

Reuse the existing `seal()` function, which already computes a content-derived
bundle version. After a successful, count-verified upload, seal the exact
uploaded lexical/entity artifacts and publish their manifest with the proof.
Make the effective cache corpus identity include the validated deployed
manifest fingerprint in addition to `AURA_CORPUS_VERSION`; changing only an
Actions environment variable cannot invalidate the running backend's cache.
Expose the generated version in the Actions output/artifact for review.

Keep the current immutable Phase 2 proof intact. Do not re-ingest, clear an
index, change Render settings, deploy or activate a new bundle automatically.
Actual ingestion still requires its separate existing owner quota approval.

Acceptance: changing a test bundle changes the effective cache key, unchanged
content produces the same fingerprint, corrupt bundles cannot yield cached
answers, and a dry run performs zero service calls.

## P5-5: persisted provider/fallback diagnostics

Files: new `server/db/migrations/017_query_trace_diagnostics.sql`,
`server/rag/pipeline/query_logger.py`,
`server/rag/pipeline/latency_tracker.py`,
`server/rag/pipeline/inference_router.py`,
`server/rag/pipeline/generation/answer_generator.py`,
the AI retrieval/transform fallback sites,
`server/api/routes/chat_routes.py`, `server/api/routes/admin_routes.py`,
and trace/router regression tests.

Add a JSONB diagnostics object to query traces containing a bounded list of
completion attempts (`provider`, actual `model`, utility/answer tier and
safe outcome) and a bounded `degraded` list. Propagate one request-scoped
collector through the existing context-copying executor. Snapshot it before
the asynchronous DB insert so worker completion cannot rewrite a saved trace.
Capture guarded retrieval fallback, dense-only/lexical-only degradation,
provider failures, token-limit retry, missing valid citations and known
soft-failure fallbacks. The admin detail/list APIs expose this object using
their existing authorization. Do not include keys, headers, provider exception
strings, prompts or additional personal content.

The existing graph soft-failure logger can report known fallback events without
editing graph routing. Any newly discovered graph/timetable instrumentation
need must be agreed with Parth before extending this scope.

Acceptance: concurrent requests cannot exchange diagnostics; failed attempts
and the successful fallback model are both recorded; streamed/buffered and
cached responses have honest traces; diagnostics consume no completion budget
and survive a nonfatal logging failure. The SQL must pass the existing fresh
database migration checks in the appropriate environment.

## Separate live budget, not included above

No live run is authorized by approving these code changes. A later proposal
must specify maximum Groq/Gemini completion attempts, Pinecone embedding/rerank
requests, fixture/questions and output location. The Phase 4 keys remain private
and unread. The full 180-turn evaluation stays at P7-8.
