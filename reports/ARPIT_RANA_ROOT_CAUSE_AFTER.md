# AURA: Arpit Rana diagnostic and repair

## Evidence and execution boundary

The diagnostic content was supplied in the conversation as the contents of `ARPIT_RANA_TESTING_1.txt`; the named file was not present in the workspace. The baseline numbers below are from that report. The after numbers are from the same `Who is Arpit Rana?` trace script against the live providers with `AURA_UNIFIED_PLANNER=true` on 2026-12-20. Provider latency and corpus content can vary between runs, so one run is evidence of the path and its cost, not a latency distribution.

The request path is HTTP admission and cache lookup, graph input/context/prechecks/compound analysis, the unified planner and its deterministic coverage validation, Node 17 handoff, retrieval, generation and response sealing, then HTTP cache write. `AuraChatGraph.chat()` starts at the graph boundary. It does not execute the HTTP response cache. Legacy Nodes 11–15 are not invoked for this simple unified request; the unified plan's existing deterministic validation, handoff authorization and Node 17 checks cover their relevant invariants. Nodes 1 and 20 are offline evaluation and test processes.

## Before and after

| Measure | Baseline report | After trace |
|---|---:|---:|
| End-to-end graph latency | 11,326.88 ms | 1,681.64 ms (−85.15%) |
| Outer Node 17 latency | 10,011.25 ms | 611.16 ms (`execute_public_read`: 609.83 ms) |
| Inner public retrieval | 9,154.32 ms | 95.13 ms |
| LLM calls | 2 | 2 |
| Provider prompt tokens | 4,279 | 3,659 (`2,024` + `1,635`) |
| Provider completion tokens | 371 | 214 (`102` + `112`) |
| Provider tokens total | 4,650 | 3,873 (−16.71%) |
| Candidates before/after rerank | 30 / 5 | 1 / 1; rerank unnecessary |
| Retrieved evidence | 5 sections of one faculty profile | 1 authorized biography section |
| Protected person-name span (Node 2) | `[]` | `[{"start": 7, "end": 17, "kind": "person_name", "text": "Arpit Rana", "source": "query"}]` |
| Compound structure / goal (Node 5) | `is_compound: null`, `goal_hint: "action"` | `is_compound: false`, `goal_hint: "information"` |
| Planner standalone query | `Who is Arpit Rana at DAU?` | `Who is Arpit Rana?` |
| Planner entity binding | `{}` | `{"faculty_name": "Arpit Rana"}` |
| Planner coverage | `coverage_score: 1.0` (lexical only) | `coverage_score: 1.0`, `entity_binding_coverage: 1.0`, `evaluated_dimensions: ["entities"]`, `expanded_deterministically: true` |
| Retrieval degradation | `reranker_unavailable` | none (`[]`) |
| Response | `passed` despite retrieval degradation | `passed`, no degradation |
| Source mapping | 4 sources all assigned `cl_Q1_0` | 1 claim (`cl_Q1_0`), 1 supporting source (`data/faculty/faculty_arpit_rana.md:35`) |

The after answer gives the faculty biography and career history supported by the cited line. It omits specialization, publications and contact details that the baseline's broader retrieval included; those details were not requested by the identity question. Subsequent questions about those facets continue through the appropriate retrieval paths.

The diagnostic reported zero cache operations in both graph traces. That is expected at the graph boundary and is not evidence that Redis initialization, lookup or write failed. A separate live `ResponseCache` check with the configured `REDIS_URL` observed `MISS → set → HIT` (`redis_initialized: true`, `Redis` client); the cold lookup was 1,089.42 ms, `set` was 220.75 ms, and the warm hit was 234.19 ms with exact `answer` and `sources` match (probe key deleted afterward). These are cache primitive observations, not a timed HTTP cache hit or a measurement of graph latency on a cache hit.

## Findings, root causes and decisions

| Reported area | Confirmed cause and action |
|---|---|
| 1. Node 17 latency | Broad embedding searches and a 30-document hosted rerank dominated Node 17 for an exact faculty identity question. The authorized lexical faculty profile matcher now supplies a single biography chunk directly for unambiguous identity questions. Other requests retain the existing retrieval lanes. |
| 2. Redis | The report inspected `graph.cache_engine`, an unused in-memory Node 18 object, while the HTTP route uses `ResponseCache` and Redis. No Redis failure was observed in the live cache check. A graph-only trace cannot demonstrate HTTP cache lookup/write; no unsupported Redis configuration change was made. |
| 3. Reranker | A provider 429 previously retried the same batch inside one request. The reranker now makes one attempt and lets the existing shared cooldown and guarded fallback handle rate limits. Exact profile lookup does not call the reranker. |
| 4. Entities and spans | Input processing lacked a protected span for a written person name; planner coverage could pass while `entities` stayed empty. Input processing now preserves the name span. Deterministic requirements use the user's exact name surface, and plan expansion backfills the structured faculty binding without another LLM call. |
| 5. Goal/compound fields | The single information question was labeled `action` and `is_compound=null` because route uncertainty was conflated with structural uncertainty. The deterministic detector now labels information questions and returns `false` for a structurally single query. |
| 6. Unified validation | The trace's skipped legacy Nodes 11–15 do not by themselves prove a safety bypass for this self-contained read. The unified path already normalizes/validates the plan, checks deterministic requirements and coverage, constructs an authorized handoff, and gates retrieval through Node 17. Verified entity binding was missing in that path and is now repaired. Complex ambiguous cases still need separate evidence; this run cannot establish their equivalence to the legacy path. |
| 7. Coverage score | The 1.0 score represented lexical requirement coverage, not the quality of the answer or presence of structured entity fields. Coverage now separately reports `entity_binding_coverage` and `evaluated_dimensions`; the plan is expanded before final coverage is reported, so the recorded plan also has the verified entity binding. Component scores of 1.0 for absent facets/folders/sides remain vacuous coverage, made explicit by `evaluated_dimensions`. |
| 8. Standalone rewrite | The planner appended `at DAU` to a self-contained user question without support from the query. A narrow deterministic check restores the original wording only when the sole change is this appended institution phrase; user-supplied institutional constraints are preserved. |
| 9. Candidate selection | Generic broad retrieval was used even though the exact public faculty profile was available. The direct profile path selects one authorized evidence chunk; the generic default candidate pool was reduced from 30 to 20 for other requests. |
| 10. Citation mapping | Node 17 treated the generator's consolidated Sources marker as evidence for one whole-answer claim, assigning all cited sections the same claim ID. Buffered generation now retains paragraph-level inline citations. Node 17 clears prior citation state before each generation, maps each paragraph to its cited evidence and marks the result degraded with empty claim IDs if that mapping is unavailable. |
| 11. Tokens and timing | The report compared a 2,733-token generation prompt estimate to the sum of actual tokens across two model calls; these are different quantities. The table above sums provider usage consistently. New spans isolate Node 17 public retrieval, generation, direct profile selection and reranking. Trace completion now records degraded or failed graph status instead of always logging `completed`. |
| 12. Degraded success | The baseline reported `passed` despite `reranker_unavailable`. A successful answer produced with a degraded retrieval path is now labeled `degraded`/`partial_success`, records the component and stage, and is ineligible for shared caching. The after run used a nondegraded path and correctly reports `passed`. |

## Limits and remaining work

The graph trace does not exercise HTTP Node 18 caching. The cache primitive check confirms Redis read/write on this environment but does not establish an HTTP-level cache latency improvement. Cold Redis connection time remains visible and should be evaluated over multiple HTTP requests if cache latency is a production target. The simple identity query does not exercise complex ambiguity resolution, side effects or the legacy Nodes 11–15. The coverage score is a requirement-coverage metric; it is not an answer-quality score. The after run is one live observation and does not establish a performance percentile.

## Verification

Regression tests cover protected names, single-query goal fields, canonical entity binding, the unsupported rewrite, exact biography selection, one-attempt reranking, inline citation attribution and degraded execution status.

Full backend verification on the final tree (with `PYTHON_DOTENV_DISABLED=1 AURA_CAMPUS_PULSE_ENABLED=false` and test JWT/resolve secrets):
- `server/rag/pipeline/tests`: **4,376 passed, 0 failed, 89 skipped, 4 xfailed** (`176.10s`)
  - Updated stale test `test_hosted_rerank_retries_once_on_transient_429` → `test_hosted_rerank_does_not_retry_same_request_on_429` in `test_retrieval_failover_and_relevance.py` to match the single-attempt 429 cooldown fix.
- `server/rag/pipeline/memory/context_selection/tests` + `server/tests`: **585 passed, 0 failed, 30 skipped** (`22.93s`)
- `ruff check server --select F821`: **0 errors**

Note: Running pytest with `AURA_RAG_QUALITY_GUARDS=true` or `AURA_BUG_REPORT_SCREENSHOTS=false` forced in the environment trips 37 tests that expect the repository's default offline test env (including `test_bug_report_unlinks_screenshot_on_db_failure` and legacy retrieval tests). Under the canonical default env above, all 4,961 tests pass with 0 failures and no test-order leakage.
