# AURA v2.2 Node 7 verification

**Release status — accuracy and the full regression gate remain open.** All 79 Node 7 tests passed. See the evaluation and local regression results below.

## What changed

Paths below are relative to `server/rag`.

| Files | Responsibility |
| --- | --- |
| `pipeline/intent_planning/{__init__,schemas,intent_engine}.py` | Public API, immutable plans and operations, proposal gates, ordered dependencies, conditional actions and explicit exclusions |
| `pipeline/intent_planning/{classification,validation,semantic}.py` | Reuse the personal classifier's rules, Node 4 policy patterns, response privacy filter, folder registry, RBAC, Node 5 validation, Node 6 preservation checks and InferenceRouter. Only application code assigns routes and authorization requirements. |
| `pipeline/intent_planning/graph.py`, `pipeline/aura_chat_graph.py` | Both planning modes attach the validated plan to state. Filter downstream questions, protect private routes against classification downgrade, and check current pending task revisions. |
| `pipeline/prechecks/{calendar_precheck,precheck_engine}.py` | Recognize explicit requests for public academic calendars, exam schedules, and campus event procedures. Node 7 validates these requests before sending them to public retrieval. |
| `pipeline/understanding/understanding_engine.py`, `pipeline/compound_detection/{compound_engine,result_validator}.py`, `pipeline/memory/context_selection/{demand_estimator,reference_anchors}.py` | Preserve exact actions, runtime dependencies, local constraints, trusted named antecedents and a consistent constraint ID across nodes. |
| `pipeline/retrieval/{comparisons,folder_planner,plan_cache}.py` | Separate calculation parsing from role-filtered evidence access. Reject combined intents and unexpected fields. Limit Redis reuse to standalone public questions and revalidate drafts. |
| `pipeline/model_call_budget.py` | Keep a non-refundable attempt count across provider retries, 429 refunds and tool workflows. |
| `pipeline/tests/test_intent_planning.py`, `pipeline/tests/test_folder_planner.py`, `pipeline/tests/node5_compound_detection/test_upstream_acceptance.py` | Policy, graph, replay, classification, malformed output, MC/DC, request accounting and upstream regressions |
| `eval/intent_planning/{benchmark,local_model,mutations}.py`, `eval/intent_planning/results_*.json`, `eval/compound_detection/mutations.py` | Reproducible model scoring, row-level predictions and isolated source mutations |

### Operational decisions

The planner retains the immutable Node 6 understanding, Node 4 policy and Node 5 relationships. These retain the raw request, action targets, polarity, restrictions, task reference and revision even when planning stops. A valid unified draft supplies routing hints. Deterministic rules refine individual clauses and override attempts to downgrade protected reads. Ambiguous questions share one structured model request. A second attempt is available for schema repair only if Node 6 has not already spent it and final response capacity remains. Terminal decisions skip classification.

Routes are proposals. Resource ownership, permissions, calendar previews and confirmations remain downstream. A missing argument can be represented as a dependency without supplying a date. A single incomplete calendar request can reach the existing clarification card handler using exact wording. Excluded clauses have no route. An unavailable prerequisite prevents dispatch of its dependent operation. An unsafe clause blocks the turn. Partial processing is limited to independent public clauses.

Set `AURA_NODE7_SEMANTIC=false` to disable the optional classifier. Unresolved questions then require clarification. Validation remains active in both `AURA_UNIFIED_PLANNER` modes. The existing Redis TTL flag still controls caching. Cache keys include the prompt, schema, policy, folder registry, corpus, date and normalized question. Identity, thread, history, scope and dynamic task state disqualify graph requests from caching.

## Verification

| Check | Measured result |
| --- | --- |
| Node 7 tests alone | 79 passed |
| Focused regression run including Node 7 | 944 passed, 14 skipped |
| Statement coverage of `pipeline.intent_planning` | 550/556 = 98.92% (target 95%) |
| Branch coverage of the same package | 196/202 = 97.03% (target 90%) |
| MC/DC for explicit write proposals | 6/6, independently flipping explicit request, prohibition, condition, missing argument and alternative |
| MC/DC for policy verification | 4/4, independently varying target scope type, route hint type and privacy clearance |
| Targeted source mutations | Node 7 detected 11/11. The separate Node 5 run detected 18/18 and its MC/DC tests passed 12/12. |
| Static checks | Python compilation, Ruff on new modules and tests, and diff whitespace checks passed |

MC/DC applies to the two named Node 7 decisions. Source mutations disable prohibition and condition gates, privacy, authorization, private target and intent checks, dependency construction and blocking, the final-call reserve, the shared repair limit and the six-attempt cap. Each mutant runs in a temporary package after a clean baseline. A collection failure cannot count as a detection. The follow-up checks exercise public calendar documents in both graph modes and reject repeated or indiscriminate domain predictions.

Provider instrumentation used the real completion wrapper with a mocked transport. Reuse and deterministic routing made **0** additional calls. Normal inference made **1**, invalid output followed by a valid repair made **2**, two malformed responses made **2**, and timeout made **1**. Two ambiguous questions shared one call. With one call left the classifier made **0**. With a prior repair, it stopped after **1**. With a simulated refunded failure, six transport attempts were observed and the seventh was blocked before transport. No live API, record access or calendar write was needed in these tests.

### Local model benchmark

The pre-existing labels come from 17 mapped public questions in `eval/representative_dataset.csv` and 19 standalone intent cases in `eval/calendar_normalization_eval.py`. The latter map schedule lookups to timetable and calendar changes to personal/calendar. The fixtures have 36 unique IDs, three gold intents and eight gold domains. The label mapping is explicit in `examples()`. No model generated the reference labels. This is a small proxy evaluation, with several single-example classes and no independent adjudication of the mapping.

| Qwen2.5-0.5B-Instruct on local CPU | Inference attempts | Empty predictions | Intent macro-F1 | Domain macro-F1 |
| --- | ---: | ---: | ---: | ---: |
| Rules with model fallback, initial integration | 14 | 2 | 56.23% | 45.60% |
| Rules with model fallback, follow-up | 15 | 5 | 51.76% | 79.65% |
| Semantic model alone, one question, follow-up | 40 | 3 | 28.26% | 1.92% |
| Semantic model alone, batches up to eight, initial integration | 9 | 28 | 3.70% | 2.50% |

Scores average per-label F1 over labels present in the references. Each predicted domain is scored by membership. The follow-up records explicit unknowns as abstentions, which count as misses, and rejects unselective predictions containing every possible domain. Both scores remain below 95%. Restoring public document routing and tightening the model schema changed the predictions, so this comparison measures the combined change. The rules-first run used a student fixture, explicit safe verdict, real input processing, context selection, prechecks and decomposition, and the exact-wording Node 6 adapter. It scores classification even if an operation needs more arguments. The hosted benchmark was blocked by automatic approval review because it would send evaluation queries to an external provider. The local run used public model weights at revision `7ae557604adf67be50417f59c2c2f167def9a775` and kept queries on the machine.

### Full pipeline regression comparison

| Run | Passed | Failed | Skipped | Expected failures | Collection errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| Clean archive of `d488c40` | 2,596 | 15 | 88 | 4 | 1 |
| Initial integration, local environment | 2,674 | 7 | 88 | 4 | 2 |
| Follow-up with Transformers and the cached tokenizer | 2,708 | 3 | 88 | 4 | 1 |

The follow-up installation and tokenizer cache resolved the chunker collection error and four ingestion failures. All 34 chunking and ingestion tests passed in a separate offline run. The synthetic audio test passed independently with the cached local Whisper model. PyTorch aborted when loaded in the local sandbox, so the full sandboxed run used Transformers without Whisper.

Two behavioral failures remain in both the baseline and follow-up runs. The BM25 test expected the original question but received the rewritten search text. The group availability fixture left a Google Calendar FreeBusy request unmocked and returned a list where the fallback expected a mapping. The remaining collection error comes from a pre-existing untracked test importing the absent constant `MAX_FOLDERS_PER_QUERY`. The GitHub backend check passed for the initial integration commit using its committed test set and declared dependencies. Eight entity-scope tests failed only in the archive, which omits untracked workspace files.

### Limits

Rule matches and grounded spans cannot prove semantic equivalence. Unknown or conflicting references may lead to conservative clarification. Mixed queries and paraphrases outside the supported patterns need wider evaluation. The independent human-labeled 300-query Node 5 corpus remains outstanding. The Node 7 benchmark does not measure Node 5 decomposition accuracy.

## Reproduction

Run from `server/rag` with the project virtual environment. The model worker needs Python with PyTorch and Transformers. Pass the interpreter explicitly if the environment's default Python lacks those dependencies. The follow-up used Python 3.14, PyTorch 2.13.0 and Transformers 4.57.6 on CPU.

```bash
export PYTHON_DOTENV_DISABLED=1 AURA_UNIFIED_PLANNER=false
export AURA_CAMPUS_PULSE_ENABLED=false AURA_RAG_QUALITY_GUARDS=false
../.venv/bin/python -m pytest -q pipeline/tests/test_intent_planning.py
../.venv/bin/python -m pytest -q --cov=pipeline.intent_planning --cov-branch \
  --cov-report=term-missing --cov-report=json:/tmp/node7.json \
  pipeline/tests/test_intent_planning.py \
  pipeline/tests/test_folder_planner.py \
  pipeline/tests/test_contextual_understanding_node6.py \
  pipeline/tests/test_multi_question_graph.py \
  pipeline/tests/test_query_understanding.py \
  pipeline/tests/test_inference_router.py \
  pipeline/tests/test_precheck_engine.py \
  pipeline/tests/test_personal_tools_routing.py \
  pipeline/tests/test_calendar_phase2_integration.py \
  pipeline/tests/test_phase3_context.py \
  pipeline/tests/node4_prechecks \
  pipeline/tests/node5_compound_detection \
  pipeline/tests/test_campus_pulse_chat.py \
  pipeline/tests/test_calendar_phase2_planner.py \
  pipeline/memory/context_selection/tests \
  pipeline/tests/test_academic_scope.py \
  pipeline/tests/test_comparisons.py
../.venv/bin/python -m eval.intent_planning.mutations
../.venv/bin/python -m eval.compound_detection.mutations
../.venv/bin/python -m pytest -q pipeline/tests --continue-on-collection-errors --tb=short
../.venv/bin/python -m py_compile pipeline/aura_chat_graph.py \
  pipeline/compound_detection/compound_engine.py \
  pipeline/compound_detection/result_validator.py \
  pipeline/memory/context_selection/demand_estimator.py \
  pipeline/memory/context_selection/reference_anchors.py \
  pipeline/model_call_budget.py \
  pipeline/prechecks/calendar_precheck.py \
  pipeline/prechecks/precheck_engine.py \
  pipeline/retrieval/comparisons.py \
  pipeline/retrieval/folder_planner.py \
  pipeline/retrieval/plan_cache.py \
  pipeline/tests/node5_compound_detection/test_upstream_acceptance.py \
  pipeline/tests/test_folder_planner.py \
  pipeline/understanding/understanding_engine.py \
  pipeline/intent_planning/*.py \
  pipeline/tests/test_intent_planning.py \
  eval/compound_detection/mutations.py \
  eval/intent_planning/*.py
git diff --check

export PYTHONPATH=.:..
export HF_HUB_OFFLINE=1
weights=/private/tmp/aura7-qwen
aura_model_python=/opt/homebrew/bin/python3
../.venv/bin/python -m eval.intent_planning.benchmark "$weights" --hybrid --worker-python "$aura_model_python"
../.venv/bin/python -m eval.intent_planning.benchmark "$weights" --worker-python "$aura_model_python"
../.venv/bin/python -m eval.intent_planning.benchmark "$weights" --batch-size 8 --worker-python "$aura_model_python"
```
