# Phase 8 remediation and verification

**Release state: NOT READY.** This checkpoint implements the confirmed local defects and preserves the remaining evidence gaps identified in the [independent audit](PHASE_8_INDEPENDENT_FINAL_AUDIT.md). The candidate incorporates the tracked Phase 1–6 pipeline changes and the Phase 8 repairs.

## Repairs

- Node 18 releases the half-open recovery path on cancelled or exceptional cache reads and writes. Key building precedes breaker admission. Two regression tests exercise cancellation of the sole probe and verify recovery after the cooldown.
- Redis reverse-index membership and capacity now use a single Lua operation, including renewal of an existing member without shortening its TTL.
- The inference router rejects empty and malformed buffered completion choices and missing message content/tool-call shape. Tests that inspect request shaping now supply structurally valid SDK-compatible completions. Twenty-one Phase 6 failure IDs disappeared in the clean full-suite run.
- Compound requests retain introductory academic-year constraints, distinct grading/timetable goals and multi-attribute comparisons. Dependent instructor lookup retains the subsequent attributes in a DAG. The compiled planner splits natural-language and three-way comparisons, retains shared attributes, preserves the original query, and carries explicitly named programme entities to retrieval.
- The diagnostic runner uses fresh JUnit output, derives local gate statuses from collected outcomes, reports the original 30 V2 cases, distinguishes partial component smoke checks from end-to-end tests, reconciles case IDs, and leaves independent holdout and staging claims unverified. It hashes production source content, including untracked Python files, before and after assessment.
- Diagnostic traces omit the unsanitized duplicate query, redact free-form query/history and identity fields, and preserve numeric token counters. Multiturn checks now call context selection and assert a relevant anchor survives. Multilingual checks assert appropriate domain tags. The partition test checks actual fixture query groups, which still do not establish an independent sealed holdout.
- Phase 5/6 async regression tests run without an additional pytest plugin. The optional Whisper integration case explicitly skips when the lightweight runtime lacks the dependency.

## Measured verification

| Check | Result |
|---|---|
| Clean full suite before final targeted corrections | 4,447 passed, 22 failed, 88 skipped, 4 xfailed (146.70 seconds). Of these failures, 20 belonged to the pre-existing untracked AUR001 experimental planner suite, one to a Redis mock requiring adaptation to the new atomic script, and one to unavailable Whisper. |
| Final supported commit-candidate suite (pytest-asyncio disabled) | 4,422 passed, zero failures/errors, 89 skipped, 4 expected failures; 4,515 collected, 155.77 seconds. The 47-case pre-existing untracked experimental AUR001 module was explicitly excluded from this run; its separate results are below. |
| Legacy planner follow-up | 28/47 passed, 19 failed. Three formerly failing cases now pass. The older experimental contract still expects planner coverage metadata, a repair-plan API and semantic behaviors outside the supported current contract. |
| Targeted router, Redis, independent suite and retrieval follow-up | 263 passed. |
| Async execution and cache suites plus speech module, pytest-asyncio disabled | 163 passed, one explicitly skipped. |
| Semantic, understanding, cache, comparison and folder-planning focused run | 264 passed. |
| Frozen V1 node cases | 1,810/1,810 passed, including strengthened selected assertions. |
| Original V2 supplemental cases | 30/30 passed (Phase 0 24/30, pre-remediation 27/30). |
| Mode B partial-chain integration | 10/10 passed. Execution, final grounded answers, and production side effects remain beyond this smoke path. |
| Trace privacy canary | Synthetic query, user ID, credential and email redacted; input/output/total token counters preserved. |
| Actual Groq API | One minimal bounded completion on the answer model returned successfully but missed the exact-answer assertion. A second bounded JSON completion on the utility model `openai/gpt-oss-20b` returned the exact expected result, stop finish, 109 prompt tokens and 29 completion tokens, elapsed 0.845 s. No provider credentials were stored in source, reports, or commits. |
| Disposable real Redis | Two cache instances, 20 concurrent callers, one backend compute, all payloads correct, cross-instance hit and document invalidation verified. |
| Disposable real Redis capacity | 50 concurrent index admissions, exactly five members admitted, existing-member refresh at capacity succeeded. |

Full-suite comparisons use an explicitly clean offline environment (`PYTHON_DOTENV_DISABLED=1`, `AURA_CAMPUS_PULSE_ENABLED=false`) with no live keys in the pytest processes. The test population and configuration differ from Phase 7, so the lower failure count also reflects environment isolation. The live provider checks were separately bounded, using a supplied credential in process memory only.

## Remaining release gates

- The 19 unresolved AUR001 tests remain available in the owner's original untracked experimental module and are retained as diagnostic evidence. They require contract adjudication and remaining real graph behavior fixes. The commit contains the supported production code, phase regression tests, evaluation harness and this audit; it excludes unrelated untracked experiments and generated reports.
- Multi-replica durable write idempotency, actual provider failover and sustained staging throughput, hosted authentication and database-backed operational smoke, and a sealed independent answer/citation holdout remain open. The two Redis probes establish actual local service behavior under the stated conditions, with no production connection.
- Folder-selection precision, production-wide LLM attempt counts, end-to-end answer grounding and repair/rollback across actual deployed services need matched staging evidence. Real provider spot checks establish compatibility only for the calls executed.
