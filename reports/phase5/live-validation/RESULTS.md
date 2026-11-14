# Phase 5 focused live validation — 2026-11-14

Application candidate: `f9097bd8d2e08363ba04f19cd1f9a06c2ad1c483`.
Quality guards and the unified planner are enabled only inside the test process.
No production flag, deployment, graph, timetable, corpus or index content changed.

| Check | Result | Completion attempts | Graph elapsed | Evidence |
|---|---|---:|---:|---|
| Groq, fixed public excerpt | Passed | 2 | 2.125 s | 450 users; valid Resource Centre citation at source line 13; no caution or degradation |
| Gemini, same excerpt, streamed | Passed | 2 | 27.375 s | 450 users; valid source citation; stream equals final answer; sampling parameters sent; no caution or degradation |
| Groq, real hosted retrieval/rerank | Pending | 0 | — | Fresh credentials remain in Actions; single approved job still to run |

Four actual completion requests have been used, all HTTP 200. No hosted
embedding, index query or rerank has been attempted. The ledger allows at most
three further Groq attempts and one request for each hosted service. Completed
checks cannot be restarted; a failure halts the ledger. Unused budget does not
authorize additional chats or reruns.

The Groq answer response reported 1,525 prompt and 47 completion tokens. Utility
and Gemini usage was not captured, so these figures are not the total token
usage or a cost estimate. Elapsed time includes graph work, not provider-only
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
