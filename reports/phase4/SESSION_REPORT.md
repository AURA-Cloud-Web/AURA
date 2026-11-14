# Phase 4 implementation checkpoint

Implementation is on `codex/Madhav-phase4-call-budget`, based on Phase 3 commit `fff7b5b`. It is prepared as the next layer of GitHub stack #7, following Phase 2 PR #5 and Phase 3 PR #6. The [handoff on stacked PR #6](https://github.com/ParthAgrawal-07/AURA/pull/6#issuecomment-6872546703) identifies the overlapping graph, router and timetable files.

## Changes

| Scope | Result |
|---|---|
| P4-1 | Render disables multi-query expansion, MMR and compression, with chat concurrency set to two. |
| P4-2 | Utility calls select the utility model and prefer the caller's Groq key. Answer calls prefer the caller's Gemini key when both are saved. User keys remain isolated from platform keys in budgeted chats. |
| P4-3 | Greetings precede classification. A deterministic wellness check runs before unified planning. An unavailable planner permits raw-question retrieval for four explicitly recognized standalone public topics. Other questions ask for clarification, including ambiguous personal requests. |
| P4-4 | Completion attempts share a thread-safe request budget across worker pools. Public requests allow three attempts, tool workflows ten and legacy routing twelve. The 45-second API deadline covers preparation, planning and generation. Provider timeouts use the remaining time. A stalled worker retains its concurrency slot until it exits. Timetable batches allow at most four tool calls. |
| P4-5 | Guest, strict-safety, access, records-unavailable and ERP-error replies preserve completed answer fragments and associated tool flags. |
| P4-6 and P4-7 | Identity and platform allowances are reserved atomically, with request-specific, idempotent refunds. Failed requests refund both. Cache hits bypass reservations, including at zero allowance. The shared platform cap defaults to 180 questions per UTC day. |
| P4-8 | Rejected and rate-limited user keys are recorded for the request and skipped after failure. Replies explain how to fix a key or use another provider. A failed key lookup returns a retryable error instead of spending platform quota. |
| P4-9 | Settings recommends Groq first, explains using both providers, and links provider data policies. Guest input remains available at zero allowance so cached public answers are reachable. The client adopts the server's quota count after completion. |
| P4-10 | Both new keys passed their authenticated model-list checks. Groq completed its public test. After a timeout and HTTP 503 in earlier attempts, Gemini completed its streaming public test in 4.45 seconds with the correct fact and one citation. |

## Engineering decisions

- Two completions are the normal public path. A third attempt allows provider failover within the launch goal of at most three calls.
- Tool and legacy routes retain separate finite ceilings because they still use additional classifiers and tool selection. The unified-planner deployment flag remains gated by the release evaluation.
- The planner outage fallback recognizes admission requirements, hostel fees, library hours and placement statistics. Broader outage routing remains conservative to preserve personal-data authorization.
- Timetable writes remain tied to the original user message. Model-generated clauses cannot substitute a new action. Calendar writes use deterministic dispatch.
- Groq's free-key catalog excluded the planned Llama models. The default answer model is `openai/gpt-oss-120b` and its utility model is `openai/gpt-oss-20b`. Both returned HTTP 200 with the new key. [Groq deprecation notice](https://console.groq.com/docs/deprecations)
- Gemini retains `gemini-3.6-flash` for answers and the Render configuration selects `gemini-3.1-flash-lite` for utility calls. The successful streaming check used the existing low-reasoning setting.

## Verification

- 655 backend tests passed in the combined Phase 4 and existing evaluation/model regression suite. Two pre-existing live-key classifier tests were skipped by the isolated test harness. Four existing FastAPI lifespan deprecation warnings were reported.
- 36 frontend tests passed across API-key Settings, authentication/quota behavior and overload handling.
- `pnpm type-check` and `pnpm lint` passed. ESLint reported two existing warnings in `BugReportsDashboard.tsx`.
- An isolated local Redis process admitted exactly three of twenty concurrent reservations at a cap of three. Refunding one reservation twice restored one slot, and a replacement request consumed it.
- The backend suite covers the three-attempt answer fallback, exhausted keys, worker-budget propagation, mixed-answer preservation, quotas, refunds, cached answers at zero quota, admission handling and deadlines.
- Pre-PR verification exposed a completion-order race between the terminal stream event and the worker's concurrency-slot release. Terminal worker events now wait for the worker to finish within the remaining deadline. The combined suite passed after that fix.
- [Desktop Settings preview](api-keys-desktop.png) and [mobile Settings preview](api-keys-mobile.png) were captured from the local app with simulated session, key-status and quota responses. Both were visually inspected.

## Approved live checks

The live checks used the compiled unified graph, the real planner and generator, and a fixed public excerpt from `data/infrastructure/resource_centre.md`. Retrieval was supplied locally. They did not exercise Pinecone retrieval or reranking, deployed services, or saving keys through Settings.

| Chat | Observed result |
|---|---|
| Groq buffered | Two successful completions, using `openai/gpt-oss-20b` and `openai/gpt-oss-120b`. Provider-reported token usage was 753 plus 1,444. The answer correctly stated capacity for 450 users, and the graph returned zero citations. |
| Gemini buffered | `gemini-3.1-flash-lite` returned HTTP 200 and reported 655 tokens. The `gemini-3.6-flash` answer request timed out. Its token usage is unknown. |
| Gemini streaming retry | Planning returned HTTP 503 before the answer request. One attempted completion, 2.06 seconds overall. Minimal answer reasoning and streaming were selected for this retry, and the answer stage was unreached. |
| Gemini PR-preparation check | The owner approved finishing the Gemini check when authorizing the draft PR. `gemini-3.1-flash-lite` returned HTTP 200 and reported 655 tokens. `gemini-3.6-flash` streamed successfully with low reasoning. Two attempts, 4.45 seconds total, correct capacity of 450 users and one citation. |

The initial pair used four completion attempts. The separately approved Gemini retry used one. The PR-preparation check used two. The recorded 3,507 tokens cover four successful buffered completions. Usage from the timed-out answer and the successful streamed answer remains unknown.

## Pending

Both provider checks have succeeded. The zero-citation Groq answer needs grounding and citation review during Phase 5. Hosted retrieval, the deployed own-key journey, Parth's routing and permissions review, owner review of Settings wording and the release evaluation remain outstanding. The draft PR records these boundaries, and the production unified-planner rollout remains gated.
