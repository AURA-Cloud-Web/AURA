# Phase 5 focused live validation — 2026-11-14

The source-year fix at `9fb2c26` passed its [hosted retest](https://github.com/ParthAgrawal-07/AURA/actions/runs/43620403896).
The answer cited the Resource Centre's 450 users and the handbook's approximately
300 users, and stated that neither figure had a specified year. Fetch dates
appeared only in the data-period note. The graph took 5.05 seconds with no
grounding caution or degraded stages. The retest used two Groq calls and one
Pinecone request each for embedding, public index query and reranking, all HTTP
200. See [answer and citations](source-year-retest.json) and [attempts](source-year-retest-ledger.json).
On the synced branch, 151 offline regression tests passed. The retest runner
also passed 29 offline checks. TypeScript and lint passed with two existing
dashboard warnings.

## Original run before the fix

Original application candidate: `f9097bd8d2e08363ba04f19cd1f9a06c2ad1c483`.
Quality guards and the unified planner are enabled only inside the test process.
No production flag, deployment, graph, timetable, corpus or index content changed.

**Outcome: two checks passed; the hosted answer-quality check failed. Live calls
are stopped. Phase 5 does not have a clean live-quality sign-off.**

| Check | Result | Completion attempts | Graph elapsed | Evidence |
|---|---|---:|---:|---|
| Groq, fixed public excerpt | Passed | 2 | 2.125 s | 450 users; valid Resource Centre citation at source line 13; no caution or degradation |
| Gemini, same excerpt, streamed | Passed | 2 | 27.375 s | 450 users; valid source citation; stream equals final answer; sampling parameters sent; no caution or degradation |
| Groq, real hosted retrieval/rerank | Failed answer-quality check | 2 | 5.837 s | All three hosted services returned HTTP 200; dense evidence and valid citations present; unsupported source-year wording triggered a caution |

Six actual completion requests were used, all HTTP 200: four Groq and two Gemini.
Exactly one embedding, one public-filtered index query and one hosted rerank
were used, each HTTP 200. There were no retries or additional chats. The ledger
is halted at `answer_or_citation_check_failed`; unused completion allowance does
not authorize reruns. No further live requests were made after the failure.

[Focused Actions run 43617994279](https://github.com/ParthAgrawal-07/AURA/actions/runs/43617994279)
tested harness commit `8a13eb0ff5593b044424e62e814499f6573c4047`. Its offline runner
tests passed, and all four fresh database scenarios passed. The focused job and
overall run correctly failed at the live answer-quality assertion. Sanitized
answers and the final ledger are saved unmodified from the Actions artifact;
`hosted-run.json` records the run/job conclusions and artifact file hashes.

The hosted answer cited the Resource Centre's 450-user figure and the faculty
handbook's approximately 300-user figure. Both are present in the retrieved
bodies. It also called the sources "2026" descriptions. Offline reconstruction
identified **2026 as the sole unsupported number**: metadata supplied
`document_year=2026`, ContextBuilder exposed it as `rule_year`, and the answer
prompt directs the model to label years. Fetch-year metadata is not proof of
a publication/effective year. The guard correctly added
`generation.unsupported_figures_or_dates`. See `OFFLINE_FINDINGS.md` for the
reproduction and next fix; the failed assertion has not been relaxed.

The fixed Groq answer reported 1,525 prompt and 47 completion tokens; the hosted
Groq answer reported 2,670 prompt and 161 completion tokens. Utility and Gemini
usage was not captured, so these figures are not total token usage or a cost
estimate. Elapsed time includes graph work, not provider-only
latency. These are single-question checks, not performance averages.

Both completed checks have configuration fingerprint
`6b2cd8e1d3c2efdbb15b86508a2c461cde48492a86cdc22c857a6aca78bf43e2`.
Each JSON records its actual runner and limits hashes. The hosted extension
was added afterward; the application pipeline tree and source/configuration
fingerprint remain pinned. The shared CI addition fetches history for this
verification and has only read permissions for contents and Actions metadata.
Source fingerprinting normalizes line endings to the original Windows format
so the Linux job can verify the same source without altering completed results.

The implementation's full offline GitHub integration run passed separately:
[run 43597220539](https://github.com/ParthAgrawal-07/AURA/actions/runs/43597220539).
This covers backend/evaluation regressions, frontend checks/build, four database
migration scenarios and the Render memory probe. The focused runner has
additional fake-wire tests and does not rerun those provider checks.

Local preflight passed: 90 runner/workflow/baseline regressions, followed by
28 current runner tests after adding full hosted fake-wire and cross-platform
fingerprint coverage. Type checking passed; lint passed with the same two
existing dashboard warnings and zero errors. The secret scan found no provider
key values or private-key headers in the proposed files. No provider requests
were made by these tests. Exact commands are in `offline-checks.json`.

Draft [PR #9](https://github.com/ParthAgrawal-07/AURA/pull/9) remains in the
existing native stack after #8. Vercel preview is separately blocked by the
existing project author-access issue. Owning-team review, the deployed own-key
journey and the full P7-8 release evaluation remain outside this focused check.
No merge or launch sign-off is claimed.
