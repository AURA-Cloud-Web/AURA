# Phase 2 corpus evidence

These reports cover the local university-document corpus, not user chats or credentials.

- `audit-before.json`: read-only authorization/YAML/duplicate audit before cleanup.
- `removals.json`: every removed path, retained canonical path, and content-hash evidence.
- `access-policy.json`: owner-approved source classification and recognized hosts.
- `authorization-changes.json`: per-file access decisions and the 254-source review queue.
- `audit-after-authorization.json`: 1,675 documents, no YAML or authorization problems.
- `document-coverage.json`: source-only academic scope and programme coverage; chunk/token counts require the CI dry run.
- `dry-run.json`: successful production-chunker CI report from run `42768780949`, code `243bbae`; 27,638 chunks / 3,217,271 estimated tokens / zero failures or provider calls.
- `evaluation-preview.json`: 180 planned chat turns, zero live calls; not a baseline score.

Identical text alone does not justify broadening access: an explicitly restricted copy takes precedence over an unlabelled duplicate. Shared URLs are review candidates, not automatic deletions. Historical academic versions remain distinct when they apply to different admission cohorts.

The owner approved retaining existing restrictions, granting public-source documents public access, limiting intranet/ecampus sources to students and faculty, and limiting unknown-source documents to superadmin pending review. No real embedding or LLM calls are authorized by these reports.

## CI dry run and real-ingestion gate

Use **Aura CI workflow** > Run workflow > the Phase 2 feature branch > `check=corpus`, keeping `corpus_dry_run=true`. This registered entry calls the new reusable `ingest-corpus.yml` without requiring a merge first. Preparation receives no service secrets. It runs the production chunker without the memory fixture's fallback and rejects dropped sources, duplicate IDs, access changes, programme gaps, missing required years, or an estimate of 4M tokens or more. Download `corpus-dry-run` for `dry-run.json` and the corresponding chunk snapshot. The token estimate is a character-based heuristic, not a provider billing guarantee.

Real ingestion remains unauthorized until the owner reviews that report and approves monthly embedding usage. It additionally requires confirmation that the Actions secrets refer to the newly created account, `corpus_dry_run=false`, and `corpus_approval=INGEST_CORPUS_ONCE`. The executor checks the report hash and requires an empty `aura` index with matching host, 768 dimensions, cosine, AWS us-east-1. It neither creates nor clears an index. A partially completed run must be reviewed before any retry; the nonempty-index gate intentionally stops automatic re-ingestion.

Only a successful count match produces `metadata.json`, `entity_index.json` and `ingestion-result.json` in the `ingested-corpus` artifact. The workflow never pushes commits and never uploads `embeddings.npy`. P2-6 must still commit the two metadata files and set `AURA_CORPUS_VERSION=1` after the authorized real run. P2-7 needs a separate live evaluation and quota approval; no baseline score is claimed by these offline checks.

The launch ingestion enables `AURA_HIERARCHICAL_CHUNK_IDS=true`: chunk IDs include the full heading hierarchy, preserving identical text that appears under different subsections. Keep this flag enabled for any subsequent ingestion of this index, including incremental sync. Other ingestion environments keep their previous IDs by default. Identical same-document repeats with identical metadata are consolidated and reported; conflicting content/access/scope remains a hard failure.

## Baseline after approved ingestion

`server/rag/eval/launch_cases.json` provides 30 source-traced single questions (including five abstentions) and ten three-turn conversations, repeated three times. Positive answer facts occur in retained public document bodies; these are snapshot expectations, not claims of current university facts. This public guest baseline does not replace student-scope, authorization, API-quota or durable-memory tests. Lexical scoring is an inexpensive diagnostic, not a model judge of semantic correctness.

After explicit approval of **180 chat turns** (each can make multiple LLM/embedding requests), select `check=baseline` in **Aura CI workflow**, set `baseline_ingestion_run_id` to the successful real-ingestion run, and `baseline_approval=RUN_BASELINE_180_TURNS`. Parth must first configure fresh-account `GROQ_API_KEY` as well as the two Pinecone Actions secrets. The workflow downloads the count-verified `ingested-corpus` artifact and runs the unchanged RAG graph in Actions, with synthetic guest identities, hosted embeddings, Groq, and no production database credentials. It pauses between questions, stops on a provider failure, and saves the complete or explicitly partial result as `corpus-baseline`. No live baseline has run yet.

The dry run verifies metadata presence and programme coverage. It does not independently establish university-approved cohort boundaries; the existing extractor sometimes infers an all-cohort range. The 254 unknown-source documents remain restricted pending provenance review.

Expanded verification: CI `42770054147` on `4a2022a` passed 96 tests and all four database scenarios, reproduced the same dry-run counts, and skipped both live jobs. The owner subsequently requested help creating fresh service accounts. No provider quota approval or real ingestion has happened.

The installed Pinecone SDK 10.3 uses `schema.fields['_values']` and `deployment` for vector-index settings, normalizes returned hosts with `https://`, and exposes API HTTP errors through `status_code`. The launch executor is tested against that SDK's real response model, including host normalization. Create the vector/bring-your-own-vectors index described in section 5 of the plan; Pinecone's newer document-index UI is a different data-plane API.

Final post-correction CI `42771186772` on `d1d819b` passed **98 tests, all four database scenarios and the complete corpus dry run**; real ingestion and live baseline remained skipped. See `SESSION_REPORT.md` for the per-task file changes, executed checks, plan corrections and unverified items.

## Empty index provisioning

The owner's console opened the newer document-index form, so the reserved-vector schema is prepared through the SDK instead. `PINECONE_API_KEY` now exists in repository Actions secrets (name-only verification); its value was never retrieved. Use the registered CI entry with `check=index-setup`, leaving `index_setup_apply=false`, for offline tests and a configuration-only preview. This preview has no service credentials or provider calls.

Only after owner approval, dispatch with `index_setup_apply=true` and `index_setup_approval=CREATE_EMPTY_AURA_INDEX`. The setup creates or verifies the matching empty `aura` vector index, enables deletion protection, and checks zero vectors. It never deletes/reconfigures an existing index or embeds/uploads content. This action is separate from the monthly-quota ingestion approval. The result artifact contains settings/status but neither the key nor Host. After success, the owner copies Host from the `aura` console details directly into GitHub as `PINECONE_INDEX_HOST`.

The owner approved and setup verification `42805785277` on `17958e3` succeeded: `aura` is ready with 768-dimensional cosine vectors in AWS us-east-1, deletion protection enabled and **zero vectors**. `empty-index-result.json` records the result without credentials or Host. The initial approved run created the index but rejected the server response's additional reserved `_sparse_values` field; a read-only diagnostic verified this difference. Both setup and ingestion validation now permit that optional field only with sparse-vector type, retaining rejection of document/integrated schemas. The verification reused the just-created empty index without deleting/reconfiguring it. **No embedding or document upload has happened.** Combined local regression: **124 passed**. Host and Groq secret setup, followed by separate quota approval, remain the next steps.

## Completed one-time ingestion

After the owner saved Host/Groq secrets and explicitly approved ingestion, run `42809408814` succeeded with **27,638 Pinecone vectors matching 27,638 metadata records from 1,675 sources**. `ingestion-result.json` is the successful remote-count proof. The two generated metadata/entity files are committed under `server/rag/pipeline/vector_store/`; embeddings are not committed. The launch blueprint and records use corpus version `1`. The 3,217,271-token figure is a character-based estimate; actual provider billing tokens were not collected. No second ingestion or live baseline has run.

Local artifact/layout/contract/workflow verification passed **23 tests**, including exact pre-stamp chunk fingerprint, unchanged corpus fingerprint, counts, unique IDs, access labels, adjacency and entity references. The constrained memory workflow now uses the committed uploaded metadata and requires its integrity tests, instead of regenerating different source chunks. This image check runs only in CI, with disposable services and no provider credentials.

That constrained image check passed in [run 42812395141](https://github.com/ParthAgrawal-07/AURA/actions/runs/42812395141) on `23883f8`: **62 regression tests, four database scenarios, 412.02 MiB peak memory, 40.1-second startup and HTTP 200 for a packaged source document**. The image used the uploaded 27,638 records, a 512 MiB memory limit and 0.1 CPU. `runtime-memory.json` and `runtime-corpus.json` record the results; actual Render deployment is a later task.

## Selected evaluation model and smoke check

The owner selected **`openai/gpt-oss-120b` on Groq**, after [Groq retired the planned Llama models on free accounts](https://console.groq.com/docs/deprecations). The launch blueprint and evaluation workflow set `GROQ_MODEL` explicitly. Local mocked request/fixture/approval/workflow/image tests: **106 passed**, without provider calls.

Select `check=baseline` with no approval to run only credential-free regression validation. After separate owner quota approval, use `baseline_ingestion_run_id=42809408814`, `baseline_smoke_only=true` and `baseline_approval=RUN_BASELINE_SMOKE_3_TURNS` for just the first three single questions once. This is a compatibility smoke check, not the completed 180-turn baseline. It stops on the first pipeline failure and saves partial results; a successful three-turn smoke still reports `complete=false`, with `budget_complete=true`. The full baseline uses the existing separate `RUN_BASELINE_180_TURNS` approval with smoke disabled, and may require batching for actual account limits. Neither live mode has run or been quota-approved yet.

The credential-free validation passed in [42814696466](https://github.com/ParthAgrawal-07/AURA/actions/runs/42814696466) on `c11dfab`: **106 tests and four fresh-database scenarios**, with the live evaluation skipped.

## Approved smoke outcome

The owner subsequently approved the three-question smoke only. [Run 42815248702](https://github.com/ParthAgrawal-07/AURA/actions/runs/42815248702) completed **three live turns, 106 regression tests and four database scenarios**. `smoke-result.json` is the unchanged result; `smoke-review.json` records manual review and limitations. The university-vision answer is wrong (it uses the sports vision). The campus-size and airport-time expected facts are correct, although the lexical scorer counts only 1/3 because the longer campus answer falls below its F1 threshold. Expected-source URL hits are 0/3; repeated-answer consistency was not tested.

Offline source inspection reproduced an unsupported citation form: these answers use `【1】`, while the generation regex recognizes `[1]`. Source lists were not saved, limiting exact provenance diagnosis. HTTP logs contain 20 successful Groq responses and eight rate-limit responses; actual token billing was not collected. Review compatibility/evidence capture and quota-aware baseline execution before another live approval. **The full baseline remains unrun and unapproved.** No second ingestion or later phase was started.

## Prepared correction and safe evaluation batches

The owner authorized offline preparation. `AURA_UNICODE_CITATIONS=true` is enabled in the free blueprint/evaluation for paired numeric Unicode citations; other environments default off. The evaluation now saves returned source records, built contexts/source maps/chunk IDs, actual generation input contexts and provider/model/status/available token counts. Capture exists only around evaluation turns, including workers, and restores its hooks; it excludes provider request messages, credentials, headers, reasoning and raw exceptions. Retrieval ranking and scoring thresholds remain unchanged.

The full-baseline runner attempts at most **six turns per dispatch**; smoke attempts at most the original three singles. It checkpoints every turn and pauses after an observed 429 or conservative token-reservation refusal. Provider-boundary admissions reserve at most 6,000 estimated tokens per rolling minute and 40,000 per batch, with at least three seconds between starts. Estimates are not billed tokens, and cannot guarantee the organization's shared quota is available.

After a future smoke approval, use the same smoke inputs above. After separate full-baseline quota approval, start with `baseline_smoke_only=false`, `baseline_ingestion_run_id=42809408814`, and `baseline_approval=RUN_BASELINE_180_TURNS`. For each subsequently approved batch, also set `baseline_resume_run_id` to the most recent batch run containing `corpus-baseline`. Download/preserve that artifact before its seven-day retention expires. Do not resume from the old smoke or across model/code/corpus changes: matching fingerprints are required. Successful answers and multi-turn summaries are retained; interrupted unanswered turns are explicitly marked and can be retried in the next approved batch. A paused or successful six-turn batch does not complete the full baseline; require `complete=true` with all 180 scored turns.

Combined local verification: **180 tests passed**, with external sockets and local-model imports blocked. Linux verification and the next smoke approval remain pending. No new real provider call, second ingestion, PR, merge, deployment or later-phase task was performed.

Final corrected preparation [CI 42819650832](https://github.com/ParthAgrawal-07/AURA/actions/runs/42819650832) on `7a77a9f` passed **182 focused tests, four fresh-database scenarios and the zero-call evaluation preview**. The runtime chunk-ID capture was checked against retrieval's actual `id` field. The live evaluation job was skipped. All offline preparation is pushed; another up-to-three-turn smoke needs new quota approval before any real call. The wrong vision answer remains unresolved pending that evidence, and full-baseline approval remains separate.

The owner then approved [updated smoke 42820505453](https://github.com/ParthAgrawal-07/AURA/actions/runs/42820505453). It passed 182 regression tests/four database scenarios but paused during its first question: five successful Groq responses (4,506 reported tokens), two local token-reservation refusals, **zero completed answers**. There is no valid new accuracy/citation score. `smoke-v2-result.json` and `smoke-v2-review.json` preserve the evidence. Context capture confirms Sports Complex's vision was supplied first and the correct About Us evidence was omitted, despite its presence in public committed metadata. No re-ingestion or retrieval change was made.

Offline actual-context replay reproduced an over-6,000 reservation that fits below 7,500. The limiter correction allows that larger request only in an empty minute, with a 7,500 ceiling; normal calls retain the 6,000 target, three-second spacing and 40,000 batch cap. Refusals now retain numeric estimates/reasons. Ten focused pacing/evidence tests passed without provider calls. Live validation still needs another explicit smoke approval; the full baseline remains unapproved.

The limiter correction `54e9690` passed **185 local tests** and [CI 42822087286](https://github.com/ParthAgrawal-07/AURA/actions/runs/42822087286): **185 tests, four database scenarios and zero-call preview**, with the live job skipped. The offline replay uses a synthetic guest profile with the captured context and a fake provider. No additional live test ran. Another fresh up-to-three-question smoke requires new approval.

[Corrected smoke 43404642618](https://github.com/ParthAgrawal-07/AURA/actions/runs/43404642618) was subsequently owner-approved: **185 tests/four database scenarios passed; two answers completed and the third paused at the 40,000 reservation cap**. Source records now return for both answers and their document paths exist. Vision is still wrong (Sports Complex); campus size is correct (50 acres) and includes About Us. Raw lexical score 0/2, manual expected-fact hits 1/2, expected-source URL hits 1/2; the third turn and repeat consistency are unmeasured. No deployed frontend citation click was tested. See `smoke-v3-result.json` / `smoke-v3-review.json`.

The provider evidence contains 16 successful Groq responses, zero 429s, five local batch-budget refusals and 23,685 reported tokens. Each completed turn used seven successful calls. The new unmerged Parth branch proposes a unified planner/two-call public budget; only a static inspection was done, with no merge or verification claim. Decide whether to review that path before approving the full 180-turn baseline on the frozen current code. No further quota, merge, re-ingestion or deployment was authorized by this smoke.
