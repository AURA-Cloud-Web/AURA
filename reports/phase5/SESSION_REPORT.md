# Phase 5 implementation checkpoint — 2026-11-14

Work is on `codex/Madhav-phase5-rag-quality`, created directly from Phase 4
commit `bc947e8e5af7b23cb0b64c91aff6260ee7b04a33`. The initial working tree contained
only the pre-existing untracked `temp`; it remains untouched. This report records
the implementation checkpoint. The owner subsequently authorized committing and
pushing Phase 5, checking GitHub CI, and preparing a focused live-test budget.
No PR creation, merge, deployment, rollout activation or live provider call is
included in that initial publishing instruction. Subsequent explicit approvals
created draft PR #9 in the existing stack, ran offline GitHub CI, authorized
the focused live budget, and authorized the scoped CI addition and remaining
hosted check. Current evidence is in `live-validation/RESULTS.md`.

The owner explicitly approved the Backend/Infra follow-on described in
[CROSS_DOMAIN_PROPOSAL.md](CROSS_DOMAIN_PROPOSAL.md) during this chat. That approval
covers code changes, not live quota, publishing or graph/timetable changes.
`aura_chat_graph.py`, `pipeline/timetable/`, `render.yaml`, the corpus and the
uploaded retrieval artifacts are unchanged. `AURA_UNIFIED_PLANNER` remains false
in the Render blueprint.

## Audit of P5-1 through P5-9

| Task | Existing implementation and actual gap | Result of this patch / remaining check |
|---|---|---|
| P5-1 | The unified route already called hosted Pinecone reranking and used its probability directly, with a cooldown that abstained on failure. The legacy route did not support hosted mode. The helper lacked its own 100-document cap and complete-response check. | Both routes now share hosted reranking, a maximum of 100 documents, `truncate=END`, finite clamped logit conversion, and a cooldown. New guards permit a conservative retrieval fallback. Offline tests cover endpoints, malformed/partial responses, failure, cooldown and recovery. Current account/free-plan availability still needs an explicitly budgeted live check. |
| P5-2 | Legacy unscored chunks bypassed the relevance floor. Unified retrieval instead discarded the entire pool during a reranker outage. Fusion ranks cannot be treated as relevance probabilities. | With the candidate guards enabled, an unscored chunk requires every substantive query term in its evidence and at least two substantive terms. Existing retrieval order/boosts remain; checks are also per sub-question. The five abstention questions had zero eligible chunks across the current public corpus. This is a conservative lexical eligibility gate, not semantic calibration or a benchmark score. |
| P5-3 | First-turn, context-free, sourced guest caching already existed, including free hits at zero allowance. Signed-in role/programme namespaces were missing. | Added verified role-set, department and complete academic-scope namespaces for eligible signed-in first turns, behind the candidate flag. History, summaries, display profiles, tracked facts, enabled long-term-memory injection and personal/action wording bypass sharing. Unverified or private answers are not added. Follow-up caching remains deferred because it requires Parth's graph coordination. |
| P5-4 | `seal()` already generated a content-derived bundle identity, but the ingestion action did not seal its output. Uploader/version outputs were hardcoded to `1`, while cache identity used only a process-start environment value. | Successful uploads now stamp the reviewed content version into chunks, proof and manifest, emit `corpus-version.env`, and publish that generated value in the workflow. Every cache key also includes the validated deployed bundle checksums, so a newly published bundle invalidates an existing cache object. The release adapter now consumes the verified ingestion version instead of requiring `1`; checkpoint identity is computed after that selection. Historical Phase 2 proof is preserved. No ingestion or activation ran. |
| P5-5 | Sampling opt-in already existed; budgeted public requests already forwarded sampling parameters. Provider usage logs existed, and unified retrieval returned a `degraded` list, but attempts/fallbacks did not reach persistent query traces. | Added bounded request-local provider/model/tier/outcome records and degradation codes, shared through the existing context-aware executor. Buffered, streamed, error, deadline and cache-hit traces persist diagnostics in JSONB and expose them through existing authorized admin endpoints. Known planner, understanding, rewrite, expansion, MMR, compression, guardrail, wellness, embedding and rerank fallbacks are instrumented without graph changes. Explicit Gemini sampling opt-in is tested with a fake wire client; live sampling behavior remains unverified. |
| P5-6 | Answers lacked today's date; retrieval and reranking used the host's calendar year. | The candidate prompt includes the current IST date and instructions to resolve upcoming events only from dated evidence. Retrieval/reranker recency uses IST, including a tested UTC/IST New Year boundary. The next-holiday regression verifies the prompt and a simulated sourced answer; it is not a live calendar-quality result. |
| P5-7 | Ingestion already saved line ranges, and adjacent-chunk expansion already combined ranges. ContextBuilder nevertheless rescanned source files, including valid single-line locations. | Removed the request-time source scan and metadata mutation. All 27,638 current chunks have valid ranges; 5,412 are valid single-line ranges. Missing metadata yields a document-level source without invented lines. Tests forbid source reads and preserve supplied ranges. |
| P5-8 | Unsupported large numbers were only logged. | Candidate answers show a non-blocking caution for unsupported figures, currency amounts or dates, comparing against cited document bodies rather than fetch metadata or uncited documents. Derived totals may warn; answers are retained. Missing valid citations produce a separate caution and diagnostic, with no guessed source or extra completion. Buffered and streamed output agree. |
| P5-9 | Existing suites covered portions of these behaviors; the full evaluation belongs at P7-8. | New focused regressions plus the existing retrieval, generation, privacy, memory, write-routing, quota and budget checks were run offline. Three repeated guarded retrievals return identical context/sources. Full model-answer correctness and repeat metrics remain for P7-8. |

## Missing Groq citations: what this does and does not establish

The Phase 4 report retained the correct capacity answer and zero-citation result,
but no raw provider response. That is insufficient to distinguish omitted
citations from an unsupported citation format. This patch fixes comma-spacing
parity between buffered/streamed numeric citations, restricts candidate citations
to supplied document IDs, and adds an explicit citation reminder. An affirmative
answer with no valid citation receives a caution and a trace event; it does not
receive guessed source cards or a retry that spends another completion.

Uncited cautioned exchanges are excluded from subsequent model history and
durable conversation capture. Completed supported parts, private-data handling,
exact-user-word write gates, worker budgets, quota reservations/refunds and the
45-second deadline remain protected by the regression suites.

**The original Groq citation problem is not yet verified fixed with a live model.**
No provider calls were made and no real keys were read. Additional Groq, Gemini,
Pinecone embedding or rerank calls require a new explicit budget approval.

## Rollout and engineering limits

`AURA_RAG_QUALITY_GUARDS=false` is documented in the AI environment example.
Enabling it selects the new answer/date/caution behavior, lexical fallback,
stricter unscored relevance filtering and signed-in cache eligibility. Its prompt
fingerprint isolates old cached answers; candidate keys rotate at IST midnight.
Production activation was not requested. The existing unified-planner gate is
preserved independently.

Source location handling, artifact-based invalidation and trace diagnostics do
not need an answer-behavior flag. Normal startup migrations must apply
`017_query_trace_diagnostics.sql` before the updated trace queries run.

The lexical fallback deliberately sacrifices recall. Synonyms, spelling variants,
single-term questions and evidence spread across chunks can abstain. Matching
keywords is not proof of a claim; the answer model must still ground it. The
corpus audit found candidate evidence for three answerable controls, but did not
run their retrieval ranking or validate generated answers. Numeric/date cautions
are lexical checks with false positives and unrecognized forms, not complete
fact checking. Earlier corpus year-provenance/conflicting-credit findings are
not declared resolved by these cautions.

Bundles remain immutable deployment artifacts. Publishing a changed manifest
invalidates verification even if its filesystem timestamp collides; metadata
and entity changes are also observed through file stamps/size/identity. This is
not a mechanism for editing a live bundle in place while preserving every file
attribute. Ingestion still refuses nonempty indexes and requires its separate
owner approval; this patch does not clear or overwrite an index.

## Exact files in scope

AI runtime:

- `server/rag/.env.example`
- `server/rag/pipeline/india_time.py`, `query_diagnostics.py`, `inference_router.py`, `llm_context.py`, `query_logger.py`
- `server/rag/pipeline/prompts/answer_context.py`
- `server/rag/pipeline/generation/answer_generator.py`, `grounding_notices.py`
- `server/rag/pipeline/memory/cache_scope.py`, `response_cache.py`, `history_hygiene.py`
- `server/rag/pipeline/guardrails/query_guardrail.py`, `wellness_guardrail.py`
- `server/rag/pipeline/retrieval/artifacts.py`, `context_builder.py`, `planned_retrieval.py`, `relevance.py`, `reranker.py`, `retrieval_pipeline.py`, `retriever.py`, `query_planner.py`, `query_rewriter.py`, `query_understanding.py`, `multi_query.py`, `langchain_retrievers.py`
- `server/rag/pipeline/ingestion/build_retrieval_bundle.py`
- `server/rag/eval/launch_baseline.py`

Approved Backend/Infra:

- `server/api/routes/chat_routes.py`, `admin_routes.py`
- `server/db/migrations/017_query_trace_diagnostics.sql`
- `scripts/execute_ingestion.py`
- `.github/workflows/ingest-corpus.yml`

Tests and reports:

- `server/rag/pipeline/tests/test_phase5_generation.py`, `test_phase5_retrieval.py`, `test_folder_planner.py`
- `server/tests/test_phase5_cache.py`, `test_phase5_query_diagnostics.py`, `test_execute_ingestion.py`, `test_query_trace_routes.py`
- `server/tests/test_launch_baseline.py`
- `reports/phase5/`

## Verification

Final results are recorded in `offline-tests.log`, with the exact runner and
test arguments in `offline-test-command.json`. External networking, dotenv
loading and local ML imports were blocked by the supplied guarded runner.

- **788 combined backend/evaluation regression tests passed**, with 60 explicitly
  opt-in live guardrail cases skipped and four existing FastAPI deprecation
  warnings. A separate **17 evaluation evidence/pacing tests passed** (see
  `evaluation-tools-tests.log`): **805 distinct offline tests passed in total**.
- Evaluation checkpoint identity now includes `AURA_RAG_QUALITY_GUARDS` and
  `LLM_GEMINI_SAMPLING_PARAMS`, so changing these settings rejects a stale
  checkpoint. The baseline fixture and dispatch budgets are unchanged.
- Fresh migrations passed twice in each of four disposable local PostgreSQL 18
  scenarios: neither Data API role, `anon`, `authenticated`, and both. The new
  migration was replayed and its JSONB default checked. See `migration-checks.json`.
  The disposable server was stopped afterward. This is local evidence, not a new
  GitHub CI result.
- `pnpm --config.verify-deps-before-run=false type-check` passed from `aura/`.
- `pnpm --config.verify-deps-before-run=false lint` passed with the same two
  pre-existing `BugReportsDashboard.tsx` warnings and no ESLint errors.
- `offline-relevance-audit.json` records the corpus fingerprint, all five
  abstention cases, three evidence controls, and line-metadata counts.
- An attempted collection of the older `test_ingestion_metadata.py` was blocked
  by its eager `transformers` import. No model was installed or downloaded.
  Existing model-free corpus/chunking checks and the new ContextBuilder checks
  were used instead. A filesystem timestamp race in an existing checksum test
  was made deterministic; the streaming-hash regression was preserved.

## Remaining

1. Review the gated candidate code and the conservative fallback's recall limits.
2. Resolve the source-year provenance issue found by the focused hosted check.
   Groq citations and Gemini streaming/sampling passed; hosted embedding,
   retrieval and reranking succeeded, but the answer labeled undated sources
   as 2026 and correctly triggered a caution. The six-call live run is stopped
   at that failed assertion. Diagnose/fix offline before requesting a new
   narrowly scoped live budget; do not repeat the completed chats.
   The release evaluation configuration must explicitly select the candidate
   quality flag before P7-8. The approved CI addition runs only the remaining
   focused check and does not activate the full release evaluation.
3. Validate the deployed own-key journey and obtain the relevant owning-team
   reviews. Parth's graph/timetable routing has not been edited.
4. Keep follow-up caching coordinated with Parth, and run the frozen full
   release evaluation at P7-8 before any activation/launch claim.

Phase 5 is an implementation checkpoint, not a completed live/release-quality
sign-off. The separate publishing instruction does not change these live/release
limits. See `LIVE_TEST_BUDGET.md` for the approved focused validation budget.
