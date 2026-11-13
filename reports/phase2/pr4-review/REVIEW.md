# PR #4 review — unified public RAG

Reviewed 2026-11-13: [PR #4](https://github.com/ParthAgrawal-07/AURA/pull/4), head `6ec0edca5a912f7729efda3b9c92e278d2a632d3`, based on `e588061`. Compared with our Phase 2 snapshot `0c6f5f8`. Review code ran from an isolated detached checkout; application source, branch refs, services and the PR were not changed. No provider quota was spent.

**Verdict: request changes before merging or enabling the new default path.** The two-completion design is implemented and passes its mocked public-graph test. Two reproduced policy/safety defects and unprovisioned runtime prerequisites prevent approval for our launch setup.

## How the two completions work

| Stage | Work | Chat-completion attempts |
|---|---|---:|
| Unified planner | Resolve the question from history/summary; classify public/personal/timetable/greeting; decide safety/wellness; split into up to three standalone sub-queries; choose soft folder hints/entities | 1 |
| Deterministic retrieval | Per sub-query: dense vector search, BM25 and entity retrieval; fuse ranks with a soft folder boost; enforce roles/academic scope; one hosted Pinecone rerank of the combined pool; select context and build source maps | 0 |
| Grounded generator | Produce the final streamed answer with citation filtering | 1 |

The compiled graph sends public questions directly from `plan_turn` to `public_rag`, bypassing the old separate safety/wellness/understanding/classification route. It also bypasses legacy LLM multi-query generation and contextual compression. Unified-mode history compaction is extractive Python text selection instead of an extra summarization completion. The planner can use `GROQ_UTILITY_MODEL` / `GEMINI_UTILITY_MODEL`; when unset, it still uses the provider's configured main model, so it is not automatically a smaller model.

A request-local counter runs at the provider boundary before dispatch, including retries; SDK retries remain disabled. A third attempted completion is refused. This is an **at-most-two-attempt public path**, not a guarantee of two successful calls or two total external API requests. Embeddings and hosted reranking still consume separate provider quota. Personal/timetable/tool workflows explicitly relax the cap and keep the legacy path. Greetings also fall through to that legacy route after the planner. Cache hits or abstentions may use fewer calls.

Evidence: [`plan_turn`](https://github.com/ParthAgrawal-07/AURA/blob/6ec0edca5a912f7729efda3b9c92e278d2a632d3/server/rag/pipeline/retrieval/query_planner.py#L256), [graph entry](https://github.com/ParthAgrawal-07/AURA/blob/6ec0edca5a912f7729efda3b9c92e278d2a632d3/server/rag/pipeline/aura_chat_graph.py#L315), [model-call counter](https://github.com/ParthAgrawal-07/AURA/blob/6ec0edca5a912f7729efda3b9c92e278d2a632d3/server/rag/pipeline/model_call_budget.py#L23), and the executed compiled-graph/two-wire-attempt tests in `test_folder_planner.py`.

## Findings

### P1 — Missing authorization is widened to public during bundle building

[`build_retrieval_bundle.py:54`](https://github.com/ParthAgrawal-07/AURA/blob/6ec0edca5a912f7729efda3b9c92e278d2a632d3/server/rag/pipeline/ingestion/build_retrieval_bundle.py#L54) defaults absent/empty authorization to `['public']`, then overwrites every chunk's authorization at line 65. The new runtime treats these local labels as authoritative. An unknown-source document can therefore become public even though our owner-approved policy requires restriction or review.

A tiny mocked-chunker probe builds a synthetic unlabelled document with a restricted chunk label: the output is `['public']`, not restricted/rejected. The source-only audit of the PR snapshot found 1,146 missing labels across 1,709 documents. That is the unmerged PR corpus, not our cleaned 1,675-document corpus. Correctly integrating our labels reduces immediate exposure but does not fix the builder's unsafe default for future inputs.

**Required:** reject missing/invalid authorization before chunking or apply the explicit conservative policy; preserve the reviewed Phase 2 corpus/labels. Rebuild/review manifests only from that approved corpus. Checksums establish integrity, not appropriate access labels.

### P1 — Planner failure skips the deterministic crisis fallback

[`aura_chat_graph.py:353`](https://github.com/ParthAgrawal-07/AURA/blob/6ec0edca5a912f7729efda3b9c92e278d2a632d3/server/rag/pipeline/aura_chat_graph.py#L353) catches a planner failure and immediately returns a generic planning error. Because the new default entry is `plan_turn`, the existing wellness fallback is never reached in that case. The launch plan explicitly requires keyword support even when the LLM is down.

The probe verifies that the existing keyword checker recognizes a clear synthetic crisis message, makes the planner raise, and observes the generic restatement message rather than the fixed support handler. No real user message, model request or contact lookup was used.

**Required:** retain a deterministic crisis fallback on planner failure without adding another completion. Add a compiled-graph outage regression, not only tests where the planner successfully returns `safety=wellness`.

### Deployment gate — Default-on path is not compatible with the delivered artifact setup yet

[`aura_chat_graph.py:315`](https://github.com/ParthAgrawal-07/AURA/blob/6ec0edca5a912f7729efda3b9c92e278d2a632d3/server/rag/pipeline/aura_chat_graph.py#L315) enables the new path by default. [`planned_retrieval.py:67`](https://github.com/ParthAgrawal-07/AURA/blob/6ec0edca5a912f7729efda3b9c92e278d2a632d3/server/rag/pipeline/retrieval/planned_retrieval.py#L67) requires a manifest plus metadata/entity files. Our committed ingestion pair has no `manifest.json`; a direct offline probe confirms it fails that contract. The PR does not deliver its generated bundle, and our free blueprint does not set the planner flag false.

**Required:** gate the rollout off until matching, verified artifacts are supplied, retain our current embedding/model settings, and test a real unified-path startup/query in the constrained image. PR checks are green but its Render memory job is skipped; the earlier 412.02 MiB result exercised our older pipeline. The new checksum path also reads full artifact byte buffers, so its memory cost has not been certified under 512 MiB.

**Re-ingestion is not proven necessary.** A second probe creates only a checksum manifest around hard-linked, unchanged copies of our actual committed metadata/entity pair. The PR's local validator accepts it. This suggests a reuse path with the existing matching vectors, provided model/dimension, IDs/content, namespace and all runtime contracts are verified. It does not prove the remote index or live retrieval works with the new route. Running the PR's different corpus builder and blindly reusing the old namespace would not establish that match. Its reported 1,683-document/27,659-chunk bundle is not our reviewed 1,675-document/27,638-chunk snapshot.

### Deployment decision — Hosted reranking is mandatory despite the free-mode `off` setting

[`planned_retrieval.py:37`](https://github.com/ParthAgrawal-07/AURA/blob/6ec0edca5a912f7729efda3b9c92e278d2a632d3/server/rag/pipeline/retrieval/planned_retrieval.py#L37) directly calls Pinecone reranking. `RERANKER_MODE=off` applies only to the old path and does not disable this call. On failure/quota exhaustion the new path discards unscored evidence and abstains. This behavior is explicit in the PR and its tests, but differs from the launch plan's off/fallback option.

**Required before enabling:** separately verify fresh-account reranker availability/quota with approval, and agree the outage/exhaustion behavior. Reducing chat completions does not eliminate hosted embedding/rerank quota. No reranker call was made in this review.

### P2 integration — Our evaluation observer misattributes utility-model calls

Our current `server/rag/eval/launch_evidence.py:57` records `client._cand.model`. The PR chooses a potentially different utility model inside `_Completions.create`. When utility and answer models differ, a compatibility probe observes the real mocked wire model `utility-test` but records `answer-test` in the existing Phase 2 report.

This is an integration fix needed in our evaluation tooling, not a standalone PR runtime defect. Preserve the new actual utility-model selection in evidence before using those reports to assess cost/fallbacks. With the utility override unset, both model IDs coincide.

## Integration and verification

- A `git merge-tree --write-tree --name-only` simulation found conflicts in `data/placements/placement_statistics_2025_26.md` and `server/rag/pipeline/ingestion/chunking/process_corpus.py`. No branch/index/worktree merge was performed. Preserve our authorization cleanup, heading-aware IDs, curriculum fix and placement header while resolving these later, under explicit merge authorization.
- Five files overlap between the branches: the two conflicts above, `.env.example`, answer generation and inference-router tests. Keep our opt-in Unicode citation fix, actual ingestion artifacts and chosen Groq model settings. This PR alone does not contain those Phase 2 additions.
- The new memory resolver uses `TokenBudget._resolve_max_model_len(discover=False)` rather than the plan's originally proposed independent resolver. The guarded tests passed without network discovery. This is an implementation difference, not a demonstrated defect. PostgreSQL durable history/memory work remains pending.
- First local attempt failed during collection because Windows had no `tzdata`. Installing only `tzdata==2026.6` in the external lite test environment allowed the review to run. No repository dependency was modified; clean Windows and actual image timezone availability remain deployment checks.
- **138 selected PR regressions passed** with provider network/dotenv/local-model imports blocked. They include mocked compiled unified graph execution, budget, safety/schema decisions, role/scope filtering, source filtering, memory and free-mode imports.
- **Five additional review probes: two passed, three failed.** The failures reproduce the two P1 issues and the conditional observer-integration issue above. They are deliberately retained as failing evidence; this is not an all-green review.
- The PR's GitHub checks were green at `6ec0edc`; `render-memory` was skipped. No full tokenizer build, ingestion, Docker build, live LLM/Pinecone/reranker request, production deployment, full answer-quality run or frontend suite was executed in this review. The author reports broader suites separately; those counts were not independently rerun here.

## Reproduce without provider quota

Use a separate checkout pinned to `6ec0edca5a912f7729efda3b9c92e278d2a632d3` and an external Python 3.11 environment with lite requirements, pytest, and `tzdata` on Windows. `run_review.py` blocks dotenv access, external sockets and local-model imports. It does not install packages. Run it from any directory, replacing the interpreter/checkouts below:

```text
<python> <phase2-checkout>/reports/phase2/pr4-review/run_review.py <pr-checkout> server/rag/pipeline/tests/test_folder_planner.py server/rag/pipeline/tests/test_inference_router.py server/rag/pipeline/tests/test_conversation_memory.py server/rag/pipeline/tests/test_citation_filtering.py server/rag/pipeline/tests/test_shared_retrieval_metadata.py server/rag/pipeline/tests/test_free_models.py server/rag/pipeline/tests/test_free_deploy.py -q --tb=short
<python> <phase2-checkout>/reports/phase2/pr4-review/run_review.py <pr-checkout> <phase2-checkout>/reports/phase2/pr4-review/probes.py -q --tb=short
```

The second command is expected to report the three review failures on this exact head. `probes.py` uses the actual Phase 2 metadata/entity files without modifying them; temporary hard links and a tiny manifest are created in pytest's temporary directory. Set `AURA_PHASE2_CHECKOUT` if using a different Phase 2 checkout. `verification.json` records the scoped results.

## Recommended next step

Have the two P1 issues fixed in Parth's branch, agree the reranker/rollout requirements, and preserve/reuse our verified corpus where possible. Then resolve the two integration conflicts, adapt evaluation attribution, and rerun offline plus constrained-image checks before a small explicitly approved live test. Keep the expensive full 180-turn baseline paused until the evaluated code path and dependencies are settled. No merge or external review/comment was submitted by this agent.
