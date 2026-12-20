# AURA v2.2 Node 8 verification

Node 8 runs after intent-plan validation in the unified and legacy chat graphs. It checks current request scope, builds an ordered operation schedule, and binds downstream destinations. Node 8 spends zero LLM calls. It reads trusted authorization and pending-task metadata. Retrieval, proposal persistence, confirmation consumption, and external actions are downstream.

## Implementation

| Files under `server/rag` | Purpose |
| --- | --- |
| `pipeline/execution_handoff/{schemas,engine}.py` | Immutable handoff and operation records, route registry checks, topological scheduling, typed conditions, alternative selection, and final validation |
| `pipeline/execution_handoff/{authorization,graph}.py` | Authenticated request scope, role refresh for privileged API callers, task owner and thread binding, canonical argument hash, confirmation state, and graph projection |
| `pipeline/aura_chat_graph.py`, `rag.py` | Install the boundary after both Node 7 paths. Recheck scope at dispatch. Keep the internal Python identity adapter distinct from HTTP authentication. |
| `pipeline/campus_pulse/{course_feedback,professor_feedback,rankings}.py` | Separate query recognition from aggregate retrieval so the shortcut runs after handoff. Existing draft confirmation uses its own actor and thread check and locked publisher. |
| `pipeline/prechecks/{calendar_precheck,precheck_engine,result_validator}.py`, `pipeline/intent_planning/{classification,intent_engine,validation}.py` | Carry grounded study-plan and unsync intent, distinguish an inquiry about a condition from a conditional instruction, and allow role-filtered public Pulse aggregates |
| `pipeline/timetable/{agent,planner_orchestrator,task_store,plan_executor}.py` | Restrict handed-off reads and proposals, bind direct confirmation to a reviewed version, recheck exact state with transactional claims, and adapt persisted scalar reminders to the registered tool schema |
| `pipeline/tests/{test_execution_handoff,test_calendar_phase2_integration}.py`, `eval/execution_handoff` | Unit, security, compiled-graph, replay, concurrent execution, mutation and labeled benchmark results |

## Dispatch and authorization

- Fresh plans are bound to the current query, Node 4 result, request identity, effective role, thread, academic scope, policy version, and feature state. Redis can supply a planner draft only. The graph constructs and validates a fresh handoff before dispatch.
- `READY_FOR_HANDOFF` permits processing. It grants no resource access. `REQUIRES_CONFIRMATION` permits proposal and clarification handling only. Waiting, skipped, and denied operations have no executable route. Dependents require explicit trusted prerequisite results. Unknown conditions remain deferred. Unselected alternatives stay out of dispatch.
- Chat calendar mutations use the Phase 2 proposal and persisted task workflow. A first-revision text approval binds to the current server-side pending task. Revised plans require a card revision. REST task confirmation requires a revision or canonical plan hash. The downstream path rechecks ownership, revision, canonical parameters, expiry, and replay state. A revision note cannot cancel the pending task. Cancellation has a separate decision. The executor retains its atomic claim and idempotency receipts.
- Already-published Pulse aggregates use existing role-filtered retrieval. Campus Pulse publication stays on its Redis-bound draft workflow and checks the authenticated actor, current command, thread and upstream privacy status.

## Verification

| Check | Result |
| --- | --- |
| Node 8 white-box and security tests | 84 passed |
| Focused pipeline regression and integration | 1,034 passed, 14 skipped |
| Node 8 statement coverage | 481/483 (99.59%) |
| Node 8 branch coverage | 124/126 (98.41%) |
| MC/DC and confirmation decision cases | 28 passed. Covers independent flips for route eligibility, principal eligibility, dependency readiness, condition outcomes and final invariants, plus pending-task fault cases. |
| Source mutations | 14/14 detected. |
| Inference, retrieval, task consumption and external writes during handoff | Zero observed calls in instrumented tests |
| Concurrent card confirmation | One successful execution and one calendar write across two racing submissions against isolated SQLite and a fake calendar |
| Static checks | `py_compile`, Ruff on new Python files, and Git whitespace checks |

The mutation runner changes isolated source copies. It checks for actual failing assertions against owner, thread, expiry, revision, canonical parameters, replay, route registry, privacy, confirmation, conditions, failed prerequisites, dependency cycles, degraded writes, and unauthorized fallback. Import errors and collection failures do not count.

The request ledger test exhausts six inference attempts before running Node 8. The handoff records zero additional calls, preserves the exhausted counter, and still constructs a descriptor for the deterministic route. Other tests instrument provider inference, document retrieval, task creation, confirmation, execution claims, and the calendar executor.

### Independent route labels

The deterministic evaluation uses 36 existing labeled queries from `eval/representative_dataset.csv` and `eval/calendar_normalization_eval.py`, using the same label projection as the Node 7 benchmark. It compares both destination and phase. Published queries require a ready public route. Schedule queries require a ready timetable route. Calendar changes require a proposal with confirmation. Node 7 semantic inference was disabled and the benchmark ran with zero Node 8 model calls.

**17/36 matched (47.22%)**, below the proposed 99% target. The 17 turns whose upstream validated plans supplied the expected route all matched. Fifteen cases had no approved destination and four reached a different route. This small evaluation uses a student fixture and an explicit safe verdict. The published-source and calendar labels describe the original query intent. They do not independently attest to every policy decision, downstream execution or production accuracy. See `server/rag/eval/execution_handoff/results.json` for the case IDs and outcomes.

### Full pipeline suite

The full local run with the cached tokenizer reported **2,792 passed, 3 failed, 88 skipped, 4 expected failures, and 1 collection error**. The final revision-only cancellation guard passed the focused rerun.

The remaining failures also appear in earlier runs. The FreeBusy test leaves a network-dependent call unmocked, and the BM25 test expects the original wording where retrieval uses a rewritten query. Whisper was unavailable in the sandboxed full run. The remaining collection error is a pre-existing untracked test importing `MAX_FOLDERS_PER_QUERY`. Temporary Transformers dependencies and the cached tokenizer restored collection and execution for the ingestion and chunking tests.

### Limits

- The graph dispatches ready operations and describes dependencies. It does not persist a continuation or automatically resolve prerequisites, conditions or alternative choices after downstream processing. The next turn or an authorized orchestration caller must supply that evidence. There is no registered email execution route. When upstream policy terminates a request, Node 8 keeps that decision and the original wording.
- Bare first-revision text approval refers to the active task selected by the authenticated thread. The revised-card requirement prevents implicit approval of a changed revision. For strict user-interface binding across devices, use a revisioned card. The chat booking-reschedule card without a persisted task binding must use the dedicated booking workflow.
- Node 8 cannot prove the semantic accuracy of a calendar preview or the eventual ownership of every downstream resource. The downstream services still check ownership, OAuth scope, access controls and conflicts. SQLite race coverage does not establish equivalent fault behavior across production replicas or external providers.

## Reproduction

Run from `server/rag` using the project virtual environment. No paid API or live calendar is required for these focused checks.

```bash
export PYTHON_DOTENV_DISABLED=1 AURA_UNIFIED_PLANNER=false
export AURA_CAMPUS_PULSE_ENABLED=false AURA_RAG_QUALITY_GUARDS=false
../.venv/bin/python -m pytest -q pipeline/tests/test_execution_handoff.py
../.venv/bin/python -m pytest -q --cov=pipeline.execution_handoff --cov-branch \
  --cov-report=term-missing --cov-report=json:/tmp/node8-coverage.json \
  pipeline/tests/test_execution_handoff.py \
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
  pipeline/tests/test_comparisons.py \
  pipeline/tests/test_calendar_phase4_api_security.py
../.venv/bin/python -m eval.execution_handoff.mutations
PYTHONPATH=.:.. ../.venv/bin/python -m eval.execution_handoff.benchmark
../.venv/bin/python -m pytest -q pipeline/tests --continue-on-collection-errors --tb=short
../.venv/bin/python -m py_compile pipeline/execution_handoff/*.py pipeline/aura_chat_graph.py \
  pipeline/timetable/{agent,planner_orchestrator,task_store,plan_executor}.py \
  pipeline/prechecks/{calendar_precheck,precheck_engine,result_validator}.py \
  pipeline/intent_planning/{classification,intent_engine,validation}.py \
  pipeline/campus_pulse/{course_feedback,professor_feedback,rankings}.py \
  pipeline/tests/{test_execution_handoff,test_calendar_phase2_integration}.py \
  eval/execution_handoff/*.py rag.py
ruff check pipeline/execution_handoff eval/execution_handoff pipeline/tests/test_execution_handoff.py
git diff --check
```
