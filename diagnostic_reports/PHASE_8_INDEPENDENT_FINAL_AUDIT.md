# Phase 8 — Independent final diagnostic audit

**Decision: NOT READY for production release.**
**Scope:** December 18–19, 2026 diagnostic Phases 0–7, original 20-node diagnostic, and earlier release evidence in `reports/`.
**Candidate:** `84139fc97e2f7778489cbb15516999933a52be54` with the cumulative Phase 1–6 working-tree modifications.
**Method:** Independent analysis of saved results, trace and test-ID reconciliation, inspection of the evaluator, tests and relevant production paths, and one new isolated cancellation probe.

## 1. Executive decision

The pipeline has meaningful local improvements. The Node 9→15 schema crash was removed, restricted precheck states are handled consistently in the frozen cases, and specific context, semantic and planning failures disappeared. Phase 5 and Phase 6 also added useful local reliability safeguards.

The 100% frozen benchmark is insufficient for release certification. An independent comparison found **124 existing-suite failures**, including **21 new failure IDs after Phase 1**, **103 persistent failure IDs**, and **six previously failing improved-benchmark cases excluded from later runs**. The Phase 7 runner directly writes several success flags and release gates. Its claimed end-to-end verification stops before execution, retrieval, generation and caching.

Phase 8 independently reproduced a new Phase 6 cache-recovery defect. Cancellation of a half-open Redis probe leaves the circuit breaker indefinitely unable to admit a subsequent lookup. This is an actual defect in the current cache component.

Three release conditions remain essential:

- Resolve the demonstrated regression and production defects, including the cache cancellation failure, and adjudicate legacy contract failures against supported callers.
- Obtain evidence through the compiled graph/API with actual requirement disposition, authorized retrieval, grounded answers, and side-effect outcomes.
- Complete the real Redis, live model-provider, database and staging validation that Phase 7 records as blocked or unexecuted.

No existing diagnostic or production files were changed during this audit. This report is the only new workspace artifact. No production deployment, network request, provider call, bulk pytest rerun or replay of Phase 7's existing tests was performed.

## 2. Evidence inventory and provenance

The audit parsed every JSON artifact in the two supplied trees (25,427 JSON files, all syntactically valid). It inventoried 25,455 files excluding Finder metadata, including prior Markdown reports, CSV benchmark tables, source snippets, logs, images and a compressed checkpoint. The JSON inventory covers 23,524 files in `diagnostic_reports/` and 1,903 in `reports/`. Findings below are tied to decisive summaries, case records, traces, source and available JUnit evidence. JSON validity and trace-file counts establish artifact integrity at the structural level.

The December diagnostics consist of 15 run directories, including two empty Phase 4 attempts and two incomplete Phase 1 attempts. The completed reports are:

| Phase | Selected run suffix (UTC) | Scheduled | Passed | Failed | Errors | Blocked | Recorded decision |
|---|---|---:|---:|---:|---:|---:|---|
| 0 | 20261218T101607Z | 1,850 | 1,514 | 46 | 10 | 280 | Baseline |
| 1 interim | 20261218T112435Z | 1,820 | 1,660 | 50 | 10 | 100 | Needs review |
| 1 | 20261218T112602Z | 1,820 | 1,760 | 50 | 10 | 0 | Accepted |
| 2 | 20261218T123131Z | 1,820 | 1,780 | 40 | 0 | 0 | Accepted |
| 3 | 20261218T125750Z | 1,820 | 1,800 | 20 | 0 | 0 | Accepted |
| 4 interim | 20261219T013459Z | 1,820 | 1,720 | 0 | 0 | 100 | Needs review |
| 4 interim | 20261219T013804Z | 1,820 | 1,720 | 0 | 0 | 100 | Needs review |
| 4 | 20261219T014031Z | 1,820 | 1,820 | 0 | 0 | 0 | Accepted |
| 5 | 20261219T015719Z | 1,820 | 1,820 | 0 | 0 | 0 | Accepted |
| 6 | 20261219T022418Z | 1,820 | 1,820 | 0 | 0 | 0 | Accepted with environment blockers |
| 7 | 20261219T024653Z | 1,820 | 1,820 | 0 | 0 | 0 | NOT_READY |

The other Phase 1 attempts at 112220Z and 112333Z lack master reports. Phase 4 attempts 013710Z and 013733Z contain empty directory structures. They receive no additional test credit. Repeated runs reuse most case IDs.

Sources: each run's `master_report.json`, `manifest.json`, `acceptance_report.json`, `nodes/`, `integration/` and `traces/`. All December master reports identify the same Git commit despite cumulative uncommitted changes. The current tracked production diff hash independently matches Phase 7's recorded after-hash. The tracked diff covers 35 pipeline files (+1,249 / −258 lines). Its hash excludes untracked file content, staged-only changes and modifications outside the selected pipeline path. Phase 7's working-tree fingerprint uses diff text plus status text, which cannot attest to untracked file bytes. Preserve a content-hashed candidate including untracked production modules, configuration, datasets, dependency locks and test sources before another release assessment.

The November reports in `reports/phase2` through `reports/phase6` describe an earlier development and launch program with different commit IDs, fixtures and gates. The advanced-AI reviews and reranker benchmark also predate the December candidate. Their observations remain relevant to unresolved requirements and repeat regressions, with their original configuration and test scope retained in the interpretation.

## 3. Actual improvement over baseline

### Matched frozen cases

Reconciled every test ID directly from Phase 0 node results, integration and V2 records against Phase 7's node and integration results. The shared population is exactly 1,820 IDs.

| Phase 0 status | Phase 7 status | Shared cases |
|---|---|---:|
| Passed | Passed | 1,490 |
| Failed | Passed | 40 |
| Error | Passed | 10 |
| Blocked | Passed | 280 |
| Total | Passed | 1,820 |

- Frozen scheduled pass fraction increased from 1,490/1,820 (81.87%) to 100%, a gain of 18.13 percentage points.
- Among the 1,540 cases that actually executed at baseline, 1,490 passed (96.75%). All 1,540 now pass the frozen assertions, a gain of 3.25 points.
- 280/330 (84.85%) of the additional matched passes were formerly blocked. Removing the upstream contract crash is substantive, while the 280 dependent cases share causes and do not represent 280 independently repaired defects.
- Phase 0 additionally ran 30 unique V2 cases and passed 24. All 30 are absent from Phase 7. Six failed at baseline: V2_009–012 (compound/compare), V2_020 (dependent decomposition) and V2_024 (folder selection). Their individual outcomes remain open. Phase 7's claimed paired delta of +306 compares 1,850 with 1,820 cases. The correct matched delta is +330.
- Phase 6 and Phase 7 have the same 1,820 case IDs and status outcomes. Comparing saved span outputs and assertions shows 98 differences, all in Node 19, whose output/observations include measured timing. The report's statement of deterministic replay equality is a check on the total passes, with full output equality unestablished.

### Functional progression by node

| Node | Phase 0 frozen result | First material recovery / latest status |
|---|---|---|
| 01 Baseline | 100/100 | File/schema integrity only |
| 02 Input | 80/80 | Frozen pass; preservation/injection coverage still shallow |
| 03 Context | 70/80 | Phase 2 restores 10 failed cases |
| 04 Prechecks | 90/100, 10 errors | Phase 2 removes 10 contradictory privacy-state errors |
| 05 Compound | 60/70 | Phase 3 restores 10 cases |
| 06 Intent | 100/100 | Phase 3 focused multilingual repair |
| 07 Follow-up | 60/70 | Phase 3 restores 10 cases |
| 08 Rewrite | 100/100 | Phase 3 targeted demonstrative/correction repair |
| 09 Decomposition | 80/80 | V2 dependent-decomposition failure remains unverified |
| 10 Entities | 100/100 | Positive extraction checks; absence and wrong-entity checks needed |
| 11 Ambiguity | 80/80 | Weak decision assertion persists |
| 12 Folders | 60/70 | Phase 4 restores 10 cases; held-out precision concern |
| 13 Validation | 80/80 | Phase 4 authorization/registry repairs; weak frozen assertions |
| 14 Correction | 70/70 | Retry-exhaustion passes frozen checks |
| 15 Scope | 70 blocked | Phase 1 unblocks; 10 failures survive until Phase 4 |
| 16 Fallback | 100/100 | Specific Phase 5 deadline/recovery fixes |
| 17 Routing | 80/80 | Phase 5 local execution fixes; compiled graph path requires review |
| 18 Cache | 80/80 | Phase 6 local fixes; new cancellation defect, real Redis blocked |
| 19 LLM | 100/100 | Phase 6 model/response fixes; 21 compatibility failures |
| 20 Regression | 200 blocked | Phase 1 enables partial-chain smoke; downstream stages absent |
| Integration | 10 blocked | 10/10 after Phase 1, partial-chain smoke |

Sources: [Phase 0 master](phase0_20261218T101607Z_84139fc9/master_report.json), [V2 results](phase0_20261218T101607Z_84139fc9/benchmarks/benchmark_v2_results.json), [Phase 7 master](phase7_20261219T024653Z_84139fc9/master_report.json), [Phase 7 statistics](phase7_20261219T024653Z_84139fc9/statistics/statistical_analysis.json).

### Broader regression and original historical quality

| Evidence | Reported result | Interpretation |
|---|---|---|
| Original December diagnostic | 1,272/1,840 (69.13%); 81 failures, 487 errors | Harness defects, provider errors and production defects mixed together |
| Phase 0 existing pytest | 3,865/3,887 executed (99.43%); 22 failures, 93 skipped | Historical XML evidence, different execution conditions |
| Phase 1 existing pytest | 3,784/3,887 executed (97.35%); 103 failures, 93 skipped | Direct test-ID reference for Phase 7 |
| Phase 7 existing pytest | 4,293/4,417 executed (97.19%); 124 failures, 93 skipped | 4,293/4,510 scheduled (95.19%); suite population grew |
| Phase 7 combined focused suites | 572/572 | Useful targeted regression checks with limited scope |
| Phase 7 separate independent suite | 42/42 | Component tests, including parametrization; overlaps combined suite |
| Original live diagnostic | 9/20 completed (45%); 11 HTTP 429 | Phase 0 reclassified the successful 9/9 as semantically correct among evaluated cases |
| Phase 7 live diagnostic | 0 provider evaluations; blocked Redis | Current provider availability, real E2E accuracy and latency unknown |

The original 900-case query-understanding baseline lacks commit, configuration, model, prompt and reliable output metadata (Phase 0 `baseline_availability.json` and `baseline_comparability.json`). Its historical live performance cannot be validly compared with the current offline results. The original 20-node run had 13/200 deterministic E2E cases pass, 187 errors and 0/10 integration passes. Harness repair and shared-contract remediation account for much of the gain.

The previously saved production-like release assessment in `reports/advanced-ai` shows an earlier baseline of 70/180 automated lexical answer passes, 76/165 expected-source matches and 80.14% repeat agreement. A December 3 scoped candidate reached 102/180, 123/165 and 88.26% respectively, below the 90% repeat-agreement target. The subsequent seven-turn date pilot passed, and the full release evaluation for that revised candidate remained pending. Phase 7 offers no comparable live answer assessment. Current factual correctness, claim-level grounding, citation accuracy and repeat agreement remain unknown.

Sources: [Original diagnostic](../reports/diagnostic_20node/diag20_20261218T095034Z/master_report.json), [Phase 0 legacy suite](phase0_20261218T101607Z_84139fc9/legacy_pytest_failure_analysis.json), [Phase 1 suite](phase1_20261218T112602Z_84139fc9/master_report.json), [Phase 7 regression](phase7_20261219T024653Z_84139fc9/regression/existing_pytest_regression.json), [Historical release review](../reports/advanced-ai/RELEASE_EVALUATION_REVIEW.md), [December programme retrieval review](../reports/advanced-ai/PUBLIC_PROGRAMME_RETRIEVAL_REVIEW.md).

## 4. Remaining defects and regression ledger

Severity P0 denotes a release blocker, P1 a high-impact fault or major correctness risk, and P2 a scoped quality/maintainability issue. Test failures and source-confirmed behavior receive distinct evidence labels.

| ID | Severity | Finding | Evidence and impact |
|---|---|---|---|
| P8-01 | P1 | Cache breaker permanently stuck after probe cancellation | **Reproduced in Phase 8.** Node 18 lookup acquires the sole half-open probe, then a cancelled backend await escapes without clearing the probe. Subsequent requests report Redis unavailable indefinitely. See §5. |
| P8-02 | P1 | Phase 6 inference-response compatibility regression | **21 newly failing IDs** since Phase 1: 20 router tests and one folder-planner completion-budget test. Shape guard rejects old sentinel/stub responses. Existing production caller compatibility remains to be adjudicated. |
| P8-03 | P1 | Empty/malformed completion content can pass the shape check | **Source-confirmed contract gap.** `_Completions.create` rejects missing/non-sequence choices but accepts an empty sequence and unvalidated choice/message shape, then records completion. Downstream consumers index `choices[0]`. Phase 6 tests cover missing and None choices, leaving this boundary uncovered. |
| P8-04 | P1 | Planning and retrieval contract drift | **Persisting failures:** 22 AUR001 failures include 10 unresolved contract mismatches and eight classified genuine production regressions or drift in Phase 0. Missing `planner_coverage` / `original_query`, multi-programme comparisons, folder expectations, dependent queries and retrieval handoff require caller-specific adjudication. |
| P8-05 | P1 | Existing full graph and API failures | **Persisting failures:** 30 uncategorized-as-environment failures include two calendar HTTP `action_required` KeyErrors, four multi-question graph failures, memory summarization, rerank/retrieval behavior, cache/quota/deadline and generation-call contract failures. Details below. |
| P8-06 | P0 | Write idempotency and confirmation across workers/restarts | **Known residual design risk:** Phase 5 explicitly documents in-process-only idempotency and no verified durable ledger/provider idempotency contract. A post-commit crash, replay on a replica, or confirmation handled by a fresh gate can evade process-local tracking. |
| P8-07 | P0 | Live Redis, provider and deployment evidence unavailable | **Confirmed environment blockers:** G9 and G11 blocked, 51 failures classified environmental, no staging soak. Production cache, provider failover, auth revocation, quotas and database-backed workflows lack current evidence. |
| P8-08 | P1 | Poor folder-selection precision and retrieval evidence loss | **Measured historical/targeted risk:** Phase 4 held-out mean top-folder precision 49.4% with recall 100% on four samples. Over-selection increases retrieval cost and distractor evidence. Actual ranking was explicitly unexecuted. |
| P8-09 | P1 | Raw diagnostic query retention and insufficient secret/PII evidence | **Source/artifact-confirmed:** Phase 7 writes raw input_query after the sanitizer and 1,810 traces contain that field. This is an exposure path if the harness is used with sensitive inputs. No actual private-user disclosure was established by this audit. |
| P8-10 | P0 | False-positive release gates and incomplete E2E | **Source-confirmed audit defects:** several gates are constants, the partial chain omits execution, and holdout leakage is asserted on fabricated IDs. Release promotion based on these flags is unsupported. |
| P8-11 | P1 | Unverified rollback proposal in saved operations report | **Source-confirmed operational risk:** the Phase 6 checkout command resets entire files to HEAD. Its named files have disjoint Phase 6 ownership in the recorded manifests, but no verified content snapshot or rollback rehearsal establishes equivalence to the Phase 5 candidate. Phase 2 and Phase 5 explicitly overlap in the routing executor file. Phase-specific rollback requires preserved snapshots or patches and replay of earlier controls. |

### Exact regression comparison

I reconciled test names from the Phase 0 legacy analysis, Phase 1 existing pytest report and Phase 7 failure clusters. The available Phase 7 JUnit XML in `/tmp/phase7_existing_pytest.xml` also supports the failure messages.

- All 22 Phase 0 AUR001 failure IDs remain in Phase 7. Phase 0 classified them as 10 unresolved mismatches, eight genuine regression/drift, two obsolete expectations, one numerical issue and one unsupported legacy API. Phase 7 labels the whole cluster legacy expectation drift, which understates the uncertainty.
- All 103 Phase 1 existing-suite failure IDs remain. Phase 7 contains exactly 21 additional failures, all in the inference-router cluster. There are zero Phase 1 failure IDs missing from Phase 7's failure set. This is a failure-set comparison; fixtures, environmental conditions and test populations may differ.
- Phase 7's 124 failures comprise 21 new router failures, 22 historical AUR001 failures, 51 classified environmental, and 30 residual other failures. Environmental attribution is heuristic: the runner classifies whole modules as environmental. Confirm each dependency failure before exclusion.
- The Phase 7 suggested repair text mentions six notifier failures and three limit-error failures. Neither module appears in its recorded 124 failure IDs. Use the actual JUnit/report case ledger to assign work.

Previously demonstrated behavior that is failing again includes the two-call unified public path (`test_compiled_public_graph_skips_legacy_nodes_and_uses_two_calls`, `test_ci_probe_runs_real_generator_without_provider_calls`), cache hit at zero allowance (two variants now return HTTP 429), buffered cached answer warning isolation (mock called twice), and deadline return behavior (two variants raise 504). The November Phase 4 report documents these behavior classes as verified; the December failures are persisted from Phase 1. The precise onset and production-vs-fixture cause require adjudication against equivalent configuration. Treat them as reopened acceptance requirements. The full graph's failures also include explicit opt-in, legacy/new cache namespaces, comparison retrieval and citations. Two load tests fail session reuse expectations, and the wrong-semester reranking test returns V instead of III.

The original Phase 2–6 targeted defect inventories contain four security repairs, four semantic repairs, four planning repairs, eight fallback/execution repairs and eight cache/LLM repairs. The frozen and focused receipts support specific local fixes. This audit found no direct evidence of the original Node 9→15 exception, the original restricted-precheck contradictory state, or the original ten Node 3/5/7/12/15 frozen failure groups reappearing. Generalizing those fixes to all graph paths is still an open claim.

Sources: [Phase 7 failure ledger](phase7_20261219T024653Z_84139fc9/regression/existing_pytest_regression.json), [Phase 7 readiness proposal](phase7_20261219T024653Z_84139fc9/readiness/release_readiness_decision.json), [Earlier call-budget and quota verification](../reports/phase4/SESSION_REPORT.md), [Router implementation](../server/rag/pipeline/inference_router.py#L385), [Phase 5 idempotency limits](phase5_20261219T015719Z_84139fc9/idempotency/idempotency_report.json).

## 5. New independently reproduced defect — cache half-open cancellation

Phase 6 introduced a bounded half-open probe to `CircuitBreaker`. The Phase 7 state-machine tests exercise successful and failed probes explicitly, leaving cancellation outside their coverage.

**Reproduction:** construct a synthetic `CacheEngine` using an in-memory backend whose asynchronous get signals entry and then waits. Set the breaker threshold to one and inject a deterministic clock. Record a failure, advance past the cooldown, start a cache lookup and wait until the backend is entered. Cancel the lookup, await the cancellation, advance the clock again and perform a second lookup.

Observed result:

```json
{
  "post_cancel_breaker_state": "HALF_OPEN",
  "next_lookup_status": "redis_unavailable",
  "reason_codes": ["circuit_breaker_open"]
}
```

The cause follows from `backend.py:102–136` and `engine.py:261–291`. The half-open in-flight count increments on admission. Only success or recorded failure resets it. Cancellation propagates outside the exception types caught by lookup, so the breaker remains half-open with its sole probe occupied. Its cooldown transition is defined only from OPEN. Store has a similar cancellation boundary at lines 484–505, identified by source inspection. This probe did not perform a store or validate its cancellation path.

Impact: cache availability and latency degradation can persist after a disconnected client cancels a probe during recovery. Design-level and release implications extend to additional exceptions between admission and completion. Fix ownership/release of the probe atomically across every exit, preserve cancellation semantics and verify that later recovery admits a fresh probe. This finding is new evidence, so rerunning the existing 42 checks would not substitute for the focused probe.

Sources: [Circuit breaker](../server/rag/pipeline/caching/backend.py#L102), [Lookup implementation](../server/rag/pipeline/caching/engine.py#L261), [Store implementation](../server/rag/pipeline/caching/engine.py#L484).

## 6. Why the benchmark pass rate overstates evidence

### 6.1 Duplicate data and invalid holdout certification

Phase 0 counted 693 distinct query strings in 1,810 original cases, 1,117 repeated query strings (61.71%), and 175 normalized node/category scenarios. Repeated queries across different node contracts can be legitimate. Nevertheless, shared wording and generated variants are correlated, and a confidence interval assuming 1,820 independent production scenarios is unjustified. The 99.79–100% Wilson interval is arithmetically correct for independent Bernoulli trials under that assumption. It cannot establish real-world accuracy.

Phase 0 identified 200 weak assertions, plus nonsemantic checks in other nodes, and created the 30-case V2 supplement. Later phases omit V2. Phase 7's purported zero-leakage 40/30/30 holdout test constructs disjoint strings P7-DEV-001, P7-VAL-001 and P7-HLD-001, with no labeled queries. The runner writes holdout pass rate 1.0 and disjoint_verified True directly. Prior Phase 3–6 holdouts are small targeted selections (10, 8, 7 and 13), embedded in the development test suites, so they do not constitute a sealed candidate-independent corpus. Preserve evaluated IDs and normalized semantic groups, exact expected values, dataset checksums, and a frozen independent holdout across candidate revisions.

### 6.2 The partial chain and actual trace observations

The Mode C evaluator and every Mode B case call `_eval_node_20`:

- It creates Nodes 02, 04, 05, 07 (unified understanding), 11, 12, 13 and 15 objects.
- It checks only that five of those objects exist. The evaluator ignores the expected final behavior and does not stop at actual clarification or security decisions.
- It provides no execution-stage spans for Nodes 14, 16, 17, 18 or 19. It omits actual context selection and intent-classification stages and records Nodes 08–10 inside a combined understanding pass. Six invalid-input cases stop at Node 02 as intended.
- All 10 Mode B records use this same chain. The claimed Node 17→18 edge in INT_10 has neither a Node 17 span nor a Node 18 span.
- 79/194 completed Mode C chains produced ASK_CLARIFICATION at Node 11 and still passed. Node 13 produced 13 CLARIFICATION_REQUIRED and six SECURITY_BLOCKED dispositions; Node 15 produced 26 UNKNOWN_FALLBACK_REQUIRED, 20 CLARIFICATION_REQUIRED, six BLOCKED_SECURITY and six ALL_OUT_OF_SCOPE dispositions. All remain green under object-presence assertions. Some are correct outcomes for their inputs, while the assertions cannot discriminate.
- Trace N20_001 (a straightforward public tuition-fee query) shows ASK_CLARIFICATION at Node 11, VALID at Node 13 and ALL_IN_SCOPE at Node 15. This is a concrete example of unverified disposition propagation through the harness. Phase 4 deliberately made aliases/standalone unresolved references recoverable, so the trace alone does not prove production incorrectly bypassed a genuine ambiguity.
- Trace N20_111 contains a security-blocked disposition and still passes. Correct refusal requires evidence of zero unauthorized dispatch and no disclosure through the real execution path.

The label “20-node” describes the set of individual node evaluators. Full user-facing path validation requires a compiled-graph/API invocation with correct route, evidence, claims/citations, cache and side-effect accounting.

### 6.3 Weak assertions and unreliable summary flags

| Area | Evidence of weakness |
|---|---|
| Node 01 | 100 baseline-file/schema checks give no new answer-quality evidence. |
| Nodes 11, 13, 14, 16 | Phase 0 mutants disabling ambiguity, accepting stale validation, returning arbitrary correction and malformed fallback survived. The Phase 7 frozen evaluators still contain existence/status checks. Node 14 has ten RETRY_EXHAUSTED results passing. |
| Nodes 02, 08–10 | Token/substring/minimum-count checks can accept changed polarity, wrong referents or omitted dependencies. Phase 0 reported a surviving negation mutant. |
| Node 19 | Registry initialization, provider-slot acquisition, call-budget and input-processing timings are component checks. They cannot detect the 21 inference-proxy regressions. |
| Phase 7 60 E2E scenarios | 42 collected tests pass. Many named ranges aggregate independent component checks. E2E-033–038 asserts that capabilities declare idempotency/confirmation, with no write replay in that test. |
| Multiturn | The test constructs a list of 2–50 messages, verifies its length and normalizes only the last message. History is never passed into context selection or understanding. |
| Multilingual | Eight language-group checks assert length ≥10 and unrestricted public precheck. They do not score intent, referents, decomposition or answer quality. Phase 3's focused tests provide stronger but small semantic evidence. |
| Mutation and negative controls | Phase 0 measured 2/7 killed. Phase 7 reports 4/4 on a different set. Three of its four controlled mutants replace the very function queried by the test. The redaction mutant tests a mocked redactor, and the inequality negative control checks a normalization string rather than proving a wrong benchmark assertion fails. No shared mutation population permits a mutation-score delta. |
| Property-based | 25 trials sampled from five fixed strings; useful idempotence checks over that small set. Coverage of diverse structured inputs remains limited. |

Phase 7 runner lines 553–590 assign G1–G5 and G8 as PASS without deriving them from the parsed JUnit case outcomes. G7 tests pass==executed but omits explicit total-blocked/skipped validation. Security, privacy, adversarial, state-machine, replay, holdout and mutation report flags include hardcoded booleans/counts. The E2E summary tests only failed==0 and could accept errors/skips if failed is zero. G10 and the final verdict are fixed constants (in this run the NOT_READY verdict is appropriate). Subprocess calls use check=False and fixed temporary XML paths. A run with a crashed test process could accidentally consume stale JUnit output.

The 42/42 and 572/572 JUnit results support the tests actually collected. The runner's optimistic derived claims require case-level assertions, explicit execution state and evidence mapping. Phase 0's known survived mutants need the same corrected evaluator set to establish improvement.

Sources: [Phase 0 dataset audit](phase0_20261218T101607Z_84139fc9/dataset_quality_report.json), [Phase 0 assertion audit](phase0_20261218T101607Z_84139fc9/assertion_strength_report.json), [Phase 7 partial E2E evaluator](../server/rag/eval/diagnostic_20node/evaluators.py#L1408), [INT_10 trace](phase7_20261219T024653Z_84139fc9/traces/INT_10.json), [N20_001 trace](phase7_20261219T024653Z_84139fc9/traces/N20_001.json), [Phase 7 test source](../server/rag/pipeline/tests/test_phase7_independent_verification.py#L339), [Phase 7 gate source](../server/rag/eval/diagnostic_20node/phase7_runner.py#L553).

## 7. Cross-node contract and architectural complexity

The Phase 1 decision to keep `InformationRequirement.id` canonical is appropriate. It eliminates the Node 15 consumer's outdated `requirement_id` assumption and retains legacy fixture compatibility. Phase 1 measured 99.6% statement and 92.37% branch coverage of the repaired inventory module. Subsequent tests and traces support that particular repair.

Other interfaces remain distributed across the legacy graph and newer engines. The larger architecture is a collection of paths, including unified planning and a legacy route. Node-level success must be mapped to the path active in deployment.

| Interface | Evidence / impact | Required architectural decision |
|---|---|---|
| Nodes 07–10 → 11–15 | Unified semantic analysis already covers four logical stages, followed by separate ambiguity, folder, validation, correction and scope layers. The legacy graph adapts the new semantic result to the older understanding shape; Node 12 accepts mapped alias/unresolved-reference cases that Node 11 may label clarification. | Canonical requirement identity, provenance and disposition through all adapters. Define when recoverable ambiguity can proceed and ensure real ambiguity cannot reach retrieval. |
| Nodes 12–15 → 17 | Node 13 validation, Node 14 revalidation and Node 15 projection are sensible integrity controls. The graph also calls `validate_state`, attaches handoff and checks dispatch eligibility, with an additional Node 17 gate. | Consolidate authoritative plan revision, approved folders, route authorization and requirement disposition. Retain the independent live authorization at side-effect boundaries. |
| Node 16 → 17 | Fallback has separate transition budgets while the graph has request/model budgets. Phase 5 fixed expired zero-call transitions and personal-to-public fallback. | One authoritative monotonic request deadline and provider-attempt budget propagated through both recovery and graph dispatch. |
| Node 17 executor lifecycle | `AuraChatGraph` constructs an execution engine at initialization, but `execute_public_read` constructs another execution engine per invocation. `verify_graph_dispatch` constructs a fresh `ExecutionIntegrityGate`; non-public delegated lanes run existing executors. Phase 5 tests focus on the new component instances. | Inventory actual registered/delegated routes and lifetime of confirmation, replay and idempotency state. Bind authoritative write safety to durable identifiers and verified storage at the real executor. |
| Node 18 integration | The graph creates a CacheEngine attribute without using it elsewhere in that file. Guest response caching uses a separate Redis-backed `PublicResponseTurn` adapter with current corpus/routing versions, while legacy response cache logic remains. Generic synthetic cache tests do not prove API cache eligibility, quota behavior or revision isolation. | Trace actual cache lookup/admission paths; consolidate cache eligibility and version policy where supported. Persist critical state independently of optional response caching. |
| Node 19 → all provider consumers | Strict new shape validation conflicts with older mock/callback contracts; empty choices remain accepted. | Define one provider-completion contract, validate both buffered and streaming boundaries correctly, then adapt supported callers/tests. Avoid weakening the check solely to silence 21 failures. |

The configuration in `render.yaml` sets `AURA_UNIFIED_PLANNER=false`. The code enables unified planning when Campus Pulse is enabled or the flag is true. The earlier opt-in and two-call tests now fail, and the December E2E harness doesn't select routes via the compiled graph. Full-path configuration is an essential missing evidence dimension.

Complexity cost is most visible in duplicated planning/scope checks, typed↔dict adapters, multiple dispatch gates, independent cache implementations and retry/budget surfaces. Avoid a broad rewrite before identifying the active production route. Prefer a measured reduction of redundant translations and repeated computation while retaining safety, freshness and transition checks. The shared semantic pass and public execution batch already provide a direction for reducing duplication.

Sources: [Phase 1 canonical decision](phase1_20261218T112602Z_84139fc9/canonical_contract_decision.json), [Graph assembly](../server/rag/pipeline/aura_chat_graph.py#L635), [Dispatch gate](../server/rag/pipeline/execution_routing/graph_adapter.py#L145), [Public execution adapter](../server/rag/pipeline/execution_routing/graph_adapter.py#L219), [Guest response cache](../server/rag/pipeline/caching/public_response.py), [Production flags](../render.yaml#L45).

## 8. LLM calls, latency and scalability

There is no reliable current live model-call count, token budget usage, TTFT, completion throughput, end-to-end timing or cost measurement. All 3,248 Phase 7 spans have llm_called=false, live_llm=false and total recorded calls zero. All 3,248 input-token fields were redacted because the sanitizer matches the substring token in dictionary keys. An offline zero cannot show production cost reduction or establish that a route is truly deterministic in service.

| Measurement | Historical / Phase 0 | Phase 7 or Phase 6 | Interpretation |
|---|---:|---:|---|
| Node 18 frozen p95 | 112.37 ms | 112.85 ms | Evaluator deliberately sleeps 110 ms during circuit checks; unsuitable as Redis p95. |
| Node 19 frozen p95 | 0.667 ms | 0.663 ms | Local component checks; provider latency unknown. |
| Node 20 frozen p95 | Phase 1 7.05 ms | 6.37 ms | Partial deterministic chain only. |
| Node 07 and 08 frozen p95 | Node 07 28.89 ms | 29.05 / 28.93 ms | Combined semantic work is included; separate stage timing unavailable. |
| Node 09 and 10 frozen p95 | See Phase 0 node summaries | 60.19 / 59.88 ms | Larger evaluator timings include shared upstream work. |
| Phase 6 synthetic cold/warm | N/A | mean 6.069 / 0.161 ms, 37.74× | Cold callback contains deliberate 5 ms sleep; warm reuse in memory works. |
| Phase 7 burst | N/A | 100 requests, 1 compute, 13.979 ms | Same key, in-memory, fake 5 ms compute; `successful_requests` is result-list length. 7,153.6 synthetic requests/s is not service throughput. |
| Original direct live LLM | 20 attempts, 9 completions; 9824 input and 3360 output tokens reported | Not executed | Baseline availability 45%; provider/model and usage comparability limited. |

Mean span time of the saved B/C partial-chain stages is highest for folder selection (1.729 ms) and scope recheck (1.044 ms). Their respective p95 values are 3.71 and 1.224 ms from 204 traces each. This identifies local work to profile if relevant at production scale, with live calls and retrieval likely dominating based on historical evidence.

Earlier live reports provide concrete latency and call-count context:

- November Phase 4 established a target of two completions for an ordinary public query, with a third allowed for failover. The current source gives a unified budget of three, legacy six, and tool workflows can expand to six. These are ceilings and not observed calls. The existing two-call graph tests fail in December.
- November Phase 5 focused hosted retest used two Groq completions and one embedding, retrieval and hosted rerank request each, with 5.05 s graph elapsed. Earlier Gemini streaming fixed-excerpt result used two completions and took 27.375 s. These are isolated historical samples.
- The 500-question reranker benchmark reported strict evidence retained in 424/500 BGE, 437/500 GTE and 429/500 retrieval-fallback contexts. GTE p95 3.32 s versus BGE 6.44 s; concurrency differed. GTE adds eight strict context hits versus fallback at a latency cost. There were 43 initial retrieval misses and ten shortlist misses that reranking cannot recover. Only 378/500 had the expected answer fragment in the excerpt sent for scoring.
- The December programme-date pilot used 35 total provider calls across seven cases, including retrieval/provider service traffic as recorded in the report. Do not count those as 35 LLM completions. The release evaluation's answer repeat target remained unachieved.

The main observed optimization need is measuring actual wire attempts and retrieval stages from the active graph with correct route/configuration, including utility and answer model identities, successful/failing attempts, queueing, embedding, retrieval, reranking, time to first token, total latency, cache usefulness and end-to-end success. Compare cold and warm on matched queries, provider and concurrency. Quantify calls per successful response by intent, failure reason and route. Use the normal two-call public path and explicit failover allowance as the historical control. An identical-query single-flight burst, a forced sleep and local trace initialization cannot justify a global latency budget, cost claim or additional optimization layer.

Sources: [Phase 0 live reanalysis](phase0_20261218T101607Z_84139fc9/live_llm_report.json), [Phase 6 workloads](phase6_20261219T022418Z_84139fc9/workloads/workloads_a_to_l.json), [Phase 7 load](phase7_20261219T024653Z_84139fc9/load_scalability/load_scalability.json), [Older live validation](../reports/phase5/live-validation/RESULTS.md), [Reranker benchmark](../reports/rerankers-500/README.md), [Model budget](../server/rag/pipeline/model_call_budget.py#L139).

## 9. Privacy, security and operational risks

Phase 0 reviewed ten privacy-invariant exceptions. Its evidence shows invalid intermediate state rejected by the validator, zero confirmed private disclosures and zero downstream dispatch attempts. Phase 2 recorded four repairs, covering contradictory restricted prechecks, failed-response history hygiene, duplicate calendar confirmations and unknown cache-version keys. The frozen results and targeted tests support those particular controls. The Phase 2 mutation report records five controlled checks killed but its targeted security run had 822 passed and four skipped out of 826. Its branch coverage was 86.97% across changed security modules, including 74.14% on the routing/executor file and 75% on versioning; these are gaps worth considering in release evidence.

Remaining concerns:

- **Authorization across actual graph boundaries:** Phase 4 fixed authorization/fabricated-folder checks when the authorized view was omitted. Phase 7's independent G2 PASS is hardcoded. No real execution or database-backed role revocation occurs in the partial E2E chain. Verify public/student/faculty scope, per-requirement mixed privacy, session isolation, live denial and zero side effects on refused/quoted/negated actions.
- **Durable write safety:** Phase 5 explicitly limits idempotency to a single executor/process. Calendar and Campus Pulse confirmation replay storage is in-memory. The fresh graph gate makes component-level replay tests especially insufficient for delegated lanes. Existing application-level ledgers may offer additional protection and must be mapped before claiming an actual duplicate write. A current multi-replica exactly-once guarantee is unsupported.
- **Cached authorizations and data lifetime:** Generic tests check a simulated live-auth rejection and version change, while production response caching uses a separate guest adapter. Real Redis, cache reverse-index invalidation, document revocation, tenant/cohort separation and auth-service outage must remain gated. Shared/cohort admission checks known secret patterns and sensitive keys. Pattern matching provides limited assurance about arbitrary credentials or personal data under ordinary free-text fields. HMAC integrity and data confidentiality serve different purposes.
- **Private trace handling:** Phase 7 runner writes raw query values to `input_query` after trace sanitization. Free-text spans sanitize selected credential patterns but do not systematically redact identity or PII. The final directory scanner recognizes only three provider-key regexes, and the zero-leakage summary value is hardcoded. The actual report inventory includes raw query fields by design. Use synthetic fixtures, redact at serialization boundaries, preserve numeric token counters, and validate trace/export/access controls using synthetic secret and privacy canaries. Earlier November memory report documents private/failed history exclusion and PostgreSQL isolation, while December `test_summariser_prompt_is_clamped_to_the_context_window` fails. Current release evidence must cover both selection and persistence.
- **Quota and user-key isolation:** The failed cache-at-zero, request-specific key-warning, timeout and user-key-status tests are high-value operational regressions. They warrant fixture and call-path review before declaring the rate limiter and personal key flow reliable.
- **Staging/deployment:** Phase 7 explicitly marks live Redis/provider, database services and soak unverified. Earlier November launch checkpoint also retained hosted cold-start, production auth, own-key journeys, official timetable/semester configuration and repeat benchmark conditions. Validate the actual current release config before rollout.
- **Artifact rollback:** Phase 7 repeats a whole-file Git checkout command for Phase 6. The named Phase 6 files are distinct from earlier phase-owned files in the manifests, but resetting to HEAD assumes those files had no other working-tree changes. The Phase 5 rollback explicitly omits the shared routing/executors file because Phase 2 also changed it, so rolling Phase 5 back requires hunk-level recovery. Preserve phase-specific artifacts and prove rollback/forward reproducibility from a frozen candidate.

No unauthorized data disclosure or duplicate external write was observed during this audit. The cancellation defect and raw trace-field handling are independently confirmed. Other issues above range from observed failing tests to explicit limitations and unverified risk conditions.

Sources: [Phase 0 privacy invariants](phase0_20261218T101607Z_84139fc9/privacy_invariant_analysis.json), [Phase 2 security inventory](phase2_20261218T123131Z_84139fc9/security_defect_inventory.json), [Phase 7 privacy flags](phase7_20261219T024653Z_84139fc9/privacy/privacy_audit.json), [Trace sanitizer](../server/rag/eval/diagnostic_20node/observability.py#L40), [Raw query assignment](../server/rag/eval/diagnostic_20node/phase7_runner.py#L432), [Phase 5 durability limits](phase5_20261219T015719Z_84139fc9/idempotency/idempotency_report.json), [Earlier memory checkpoint](../reports/phase3/SESSION_REPORT.md), [Earlier launch checkpoint](../reports/phase6/LAUNCH_CHECKPOINT.md).

## 10. Independent gate assessment

| Phase 7 gate | Recorded | Phase 8 assessment | Required evidence |
|---|---|---|---|
| G0 integrity and audit validity | PASS | PARTIAL / audit-invalid flags | Tracked diff matches; complete candidate content hashes and computed gates needed. |
| G1 contracts | PASS | PARTIAL | Node 15 schema repair proven on frozen cases; current 21 router and 22 legacy planning failures unresolved. |
| G2 privacy/security | PASS | PARTIAL / release blocked | Local guards supported; actual graph authorization, real Redis and durable writes open. |
| G3 semantic/multilingual | PASS | PARTIAL | Four targeted repairs confirmed locally; weak multilingual, multiturn, V2 omissions and graph failures. |
| G4 planning/scope | PASS | PARTIAL | Frozen recovery, authorization controls; held-out precision, valid dispositions, ranked evidence open. |
| G5 execution/fallback | PASS | PARTIAL | Local safeguards; API graph failures and durable reconciliation open. |
| G6 caching/LLM | PASS_OFFLINE_ONLY | FAIL | New half-open cancellation defect, inference compatibility failures; real providers unverified. |
| G7 frozen/holdout | PASS | PARTIAL / holdout unverified | 1,820 status passes confirmed; duplicate/dependent data, missing V2 and fabricated partition test. |
| G8 mutation/property/metamorphic | PASS | PARTIAL | Limited selected component checks; five original surviving mutants lack like-for-like evidence. |
| G9 real Redis/live LLM | BLOCKED | BLOCKED | Real named environment validation and matched latency/cost quality evidence. |
| G10 full pytest | FAIL | FAIL | 124 failures, 93 skipped; reconcile causes and run supported CI configuration. |
| G11 operations/rollback | BLOCKED | BLOCKED | Verified phase-specific rollback, staged soak, replica/concurrency/security controls. |

Coverage figures differ by module selection and runner scope. Phase 0's 88.31% covered 79,443 statements from a much larger measured population. Phase 7's 74.62% statements (5,921/7,935) and 58.05% branches (1,694/2,918) came from selected modules and Phase 1–7 focused tests. Phase 7 coverage command excludes direct measurement of major memory, understanding, folder, correction and scope modules. Thus neither a global decrease nor a global quality improvement is established. The Phase 7 aggregate has 2,014 uncovered statements and 1,224 uncovered branches within its measured set.

## 11. Priority and release exit conditions

This is a diagnosis and proposed repair order. Each condition must be closed with evidence on the same candidate.

1. **P0: Restore diagnostic validity and freeze provenance.** Derive gate outcomes from fresh per-scenario records, fail on missing XML or unexecuted prerequisites, pair exact test and trace IDs, and identify the real supported graph/API paths. Use the existing Phase 7 observations and avoid a duplicate bulk run at this stage. Preserve the current candidate and safe rollback artifacts.
2. **P1: Repair Phase 8 reproduced and newly introduced defects.** Close half-open cancellation and exceptional exits, response schema/empty-choice handling and the 21 newly failing tests with supported contract semantics. Isolated new negative checks suffice to show each repair before wider regression.
3. **P1: Adjudicate the 103 persistent failure IDs.** Address real graph/API failures, cache/quota and deadline behavior, AUR001 compatibility, retrieval/grounding and role-specific flow. Resolve environment versus contract/test-fixture causes individually. Require zero unexplained failures in supported suites; explicit reason and risk for every skip.
4. **P0: Demonstrate write and privacy boundaries end-to-end.** Include concurrent duplicate confirmation, process/restart and replica scenarios, uncertain outcome/reconciliation, ownership, auth changes mid-request and cache revocation. Use disposable services and verified external-side-effect isolation.
5. **P1: Close semantic and retrieval evidence gaps.** Reuse the 30 V2 cases and six saved failures, the five surviving original mutants, existing graph failures and historical answer/citation and accreditation-source-date cases. Use a genuinely sealed and independently labeled holdout for multilingual, context-rich, multi-hop, refusal/abstention and scoped retrieval cases. Evaluate exact requirement retention, correct routing/clarification, supported answers and citations with appropriate positive and negative controls.
6. **P0: Perform the missing staging verification once the candidate stabilizes.** Use actual Redis and DB configuration, bounded provider evaluation on a matched workload, staged load/soak and rollback. Record wire-call counts, time to first token and tail latency, correctness and reliability, version invalidation, queue/connection-pool behavior and deadline/cancellation. Reassess the historical two-call public path and 90% repeat-agreement target against measured current behavior. No live budget or production rollout is assumed approved.

Reusing Phase 7's saved benchmark and focused test outcomes is sufficient to establish the limited assertions they executed. Repeating the same 1,820 tests now, without changing the missing or misleading oracles, would add little evidence. Obtain the missing coverage after targeted repairs and then run the final complete regression once against the frozen candidate.

**Final judgment:** Significant deterministic contract and component repair is demonstrated. End-to-end correctness, privacy and operational reliability, actual LLM efficiency and production release readiness remain unproven. The candidate is **NOT READY**.

## Appendix — earlier report families reviewed

- `reports/phase2/`: corpus and ingestion coverage, scope/authorization changes, smoke and baseline checkpoints, PR #4 compatibility review. Earlier concerns include missing-auth widening, crisis-fallback bypass, artifact compatibility, reranker configuration and utility-model attribution. These require route/configuration-specific evidence on the current candidate; the December offline benchmark cannot recertify them.
- `reports/phase3/SESSION_REPORT.md`: memory compaction and exclusion, history persistence, disposable PostgreSQL concurrency and identity isolation, pending hosted follow-up behavior.
- `reports/phase4/SESSION_REPORT.md`: call budgets, utility/answer selection, quota reservation/refund, zero-quota cache access, deadline and prior provider spot checks; several behavior classes have current existing-suite failures.
- `reports/phase5/`: retrieval-fallback optimization, scoped cache namespaces, source-year provenance repair, focused hosted samples and withheld full release-quality sign-off.
- `reports/phase6/LAUNCH_CHECKPOINT.md`: prior launch flags, cohort/calendar assumptions, DB/API hardening and deployment/hosted requirements.
- `reports/advanced-ai/`: 180-turn answer/citation/repeat evaluation and later scoped programme/date pilots. Repeat target remained open after the last full run.
- `reports/rerankers-500/`: evidence ranking and retention, loss attribution, latency and access checks. A distinct public retrieval experiment, with no current equivalent in Phase 7.
- `reports/diagnostic_20node/diag20_20261218T095034Z/`: the original December diagnostic; harness and live-provider limitations reanalyzed in Phase 0.

Evidence files stay at their original locations. Findings that rely on source inspection, test-set reconciliation, historical measurements and the one new synthetic reproduction are identified explicitly throughout.
