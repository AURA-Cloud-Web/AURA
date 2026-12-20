# Live release verification — December 19, 2026

Candidate: `0a59692` with the calendar replay response repair and subsequent Gemini authentication failure rotation repair in the working tree. Both holdout runs preceded completion of the provider repair and used Groq only. The Downloads environment was used for live services. Tests used synthetic records and isolated keys where applicable. The release gates are evidence checks, and failed checks remain failed.

## Evidence

| Gate | Measured result | Evidence |
|---|---|---|
| Full server regression suite | 408 passed, 30 environment-gated skips, 30 subtests passed after both repairs (dotenv disabled). | Pytest run, 24.74 s |
| Disposable PostgreSQL migrations and database tests | 21 passed (fresh migrations and 20 schema-isolated server cases). Database dropped afterward. | Pytest run, 2.27 s |
| Live Groq and disposable PostgreSQL | Phase 2 confirmation/replay, Phase 3 lifecycle, Phase 4 multiuser booking passed. Phase 1 failed with HTTP 429 / provider cooldown. Google Calendar writes in these tests use simulated external services. | Pytest runs |
| Calendar replay repair regression | 149 passed, including planner, execution handoff, idempotency gate and merge rollout tests. The narrowed repair returns a durable completed result only for a matching legacy confirmation revision; the authenticated bound-handoff guard still rejects replay. | Pytest run, 3.20 s |
| Pinecone `f529d26b` publish | Superseded by the published descendant `14e8ae4` (corpus `8d0a375d5c491121`). All 27,952 live IDs match; both changed source hashes match and 10/10 sampled passages match live text/hash and dimensions. No older publication is needed. | [pinecone.json](pinecone.json) |
| Hosted PostgreSQL multi-process durability | Eight independent processes wrote a synthetic subject; fresh process read highest watermark, stale write rejected, other subject isolated, cleanup count zero. | [hosted_workers.json](hosted_workers.json) |
| Hosted Redis and uncertain result reconciliation | Two processes shared the confirmation and write claim store: one accept and one reject, one acquired and one in-progress. Synthetic committed PostgreSQL write reconciled once; injected unavailable verifier produced reconciliation pending, uncertainty disclosure and no cache. Redis keys cleaned. | [redis_reconciliation.json](redis_reconciliation.json) |
| Hosted database authorization | 4/4 checks against real hosted PostgreSQL through local FastAPI and a signed test JWT: unbound admin 403, bound admin 200, same JWT after revocation 403, inactive identity 403. Test record removed. | [authorization.json](authorization.json) |
| Deploy smoke | Public Vercel chat returned HTTP 200 SSE with text deltas, citations and quota in 13.595 s; deployed unauthenticated admin statistics request returned 401; direct assumed Render health endpoint timed out. This does not establish deployed admin authentication or the backend version. | [deployed_frontend.json](deployed_frontend.json) |
| Controlled Groq credential rotation | Deliberately invalid primary returned 401; configured good key returned 200 and correct answer in 0.949 s. Initial Gemini 400 INVALID_ARGUMENT caused both cross-provider scenarios to fail. The router now recognizes the provider’s explicit API-key rejection in the SDK response body. Live Gemini 400 → Groq 200 passed, followed by Groq-only success during cooldown. Gemini itself still rejects its configured key. 190 router, limit-classification and Phase 6 tests passed. | [key_rotation.json](key_rotation.json), [provider_failover_repaired.json](provider_failover_repaired.json), [provider.json](provider.json) |
| Matched provider performance and cost | Groq 3/3, Gemini 0/3. Groq p50 0.602 s / p95 0.909 s. 246 input and 177 output tokens; estimated uncached price $0.00020685 using [Groq's model card](https://console.groq.com/docs/model/openai/gpt-oss-120b). Gemini failed before completion usage was reported. | [provider_summary.json](provider_summary.json) |
| Sustained provider workload | Two workers, 20 requests over 97.88 s. 17 correct, 3 failed with rate limits; seven wire attempts received 429. p50 0.784 s / p95 7.869 s. 1,394 prompt and 954 completion tokens, estimated uncached price $0.00113736. Short bounded provider soak, not production-capacity evidence. | [provider_summary.json](provider_summary.json) |
| Rollback | Isolated reversal of all four changed files exactly reproduced HEAD source hashes, and forward patch restored candidate hashes. Hosted memory migration was tested in a transaction and rolled back cleanly, preserving original state. Actual deployed version rollback requires deployment-control access; none was available. | [rollback_full_candidate.json](rollback_full_candidate.json), [hosted_migration_rollback.json](hosted_migration_rollback.json) |
| Hosted schema drift | All 30 migration filenames recorded as applied, but `public.user_memories` absent. Existing migration 016 creates the table with expected app access and denies anon/authenticated access, verified in a rolled-back transaction. Permanent repair requires authorization. | [hosted_migration_rollback.json](hosted_migration_rollback.json) |

## Holdout

Six turns in three languages (English, Hindi, Gujarati), paired into two-turn conversations and repeated twice. The dataset and expected numeric/grade facts and source paths were frozen before execution, SHA-256 `1f05183bbc0d2858e93138dde6cd620d5be401ebe78345db4609a64828f19408`. It was authored separately from the existing evaluation fixtures, but was not reviewed by an independent evaluator. The first attempt used separate synthetic guest identities on each turn while passing explicit history. The second uses a stable identity and thread for each conversation and 25-second pacing to reduce provider quota interference. Scores require expected facts in the answer and the expected path and facts in the cited source line span. This is a narrow factual test and does not exhaustively judge unsupported claims. Full raw answers were kept in temporary files outside the repository.

- Frozen [cases](holdout_cases.json) and [first-run results](holdout.json).
- [Paced rerun](holdout_paced.json) and [computed scores](holdout_summary.json).

| Evaluation | Answer correctness | Citation-span grounding | Exact repeat agreement | Both repeats correct and grounded |
|---|---:|---:|---:|---:|
| Initial | 1/12 (8.3%) | 1/12 (8.3%) | 3/6 (50%) | 0/6 |
| Paced, stable conversation | 0/12 (0%) | 0/12 (0%) | 6/6 (100%) | 0/6 |

The 100% paced repeat agreement reflects identical erroneous refusals and clarification responses. Correctness and citation grounding fail the release gate.

## Release decision

**NOT READY.** Failed live checks require follow-up. In particular, the invalid Gemini credential prevents successful failover to Gemini, the bounded load test observes rate limiting, and the multilingual holdout uncovered incorrect refusals, unresolved context and incorrect routing. The deployed backend URL/version and deployment rollback are still unverified.
