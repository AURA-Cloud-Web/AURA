# Unified public RAG implementation

Implemented on `parth/unified-public-rag`, integrating `main` at `e588061`. This change includes source, regression tests and the reproducible retrieval-bundle builder; production deployment and vector upload are separate rollout steps.

## Verified findings

- ConversationMemory used a 4,096-token fallback while TokenBudget used 32,768. Both now share the same resolver, including `AURA_MAX_MODEL_LEN` precedence over `MAX_MODEL_LEN`.
- Curriculum sections were skipped based on their filename even when the custom curriculum extractor returned no chunks. Sections are now skipped only when custom chunks actually exist.
- The placement brochure YAML contained an unclosed quoted value; it is repaired.
- `metadata.json` and `entity_index.json` are ignored generated files. A versioned bundle builder and runtime checksum validation now make their delivery explicit. Force-committing generated corpus files is unnecessary.
- The Render deployment config sets `RERANKER_MODE=off` for the legacy reranker to avoid local model loading. The new public path always calls hosted Pinecone reranking independently of that setting and abstains on failure or insufficient relevance. Live deployed settings were not inspected.
- `multi_query_score` already influenced the legacy candidate cap. The new path uses folder-boosted RRF to order candidates before the hosted rerank.

## Request flow

1. `QueryPlanner.plan_turn` makes one utility-tier completion using descriptions of all 23 folders. It validates intent, safety, and up to three standalone sub-queries with one or two target folders each. Recent conversation turns and the rolling summary resolve references. Invalid output or unresolved context produces a clarification/failure response, without falling back to several planning calls.
2. Sub-query workers retrieve Pinecone dense, BM25 and entity candidates without chat-completion calls. Reciprocal ranks are fused, with a default 1.35 multiplier for matching folders. Other folders remain eligible. Authorization and verified academic scope remain filters. A student without verified academic scope can retrieve only public documents through this path.
3. A single hosted `bge-reranker-v2-m3` request scores the combined, deduplicated pool. Its probability scores are compared directly to the 0.02 floor, without applying the local reranker's logit sigmoid. Each question keeps at most four chunks, with a relative relevance cut. Round-robin context assembly preserves coverage across questions and identifies parts with no evidence.
4. Answer generation retains streaming and requests temperature 0.0. The new path enforces citation-based source filtering even if the legacy citation toggle is disabled. Citations establish source attribution, not proof that every generated statement is correct.

A request-local budget caps actual completion attempts at two, including provider retries. The OpenAI client already disables SDK retries. A successful public answer uses one planner completion and one answer completion; cache hits and abstentions can use fewer. Embedding and hosted reranker requests are separate non-generative model operations and are not counted as these two completions. Exhaustion fails safely instead of adding a third completion.

Public requests bypass the legacy safety/wellness/understanding/classification calls: the unified planner supplies the safety verdict. Unsafe, off-topic and crisis responses stop before retrieval. Personal and timetable workflows keep their existing authorization, confirmation and tool paths and are outside the two-completion limit. Mixed public/private requests are routed through the personal workflow. The planner never supplies authorization claims or permission to perform writes.

Utility models are configurable using `GEMINI_UTILITY_MODEL` and `GROQ_UTILITY_MODEL`; unset values retain the existing provider model. User-owned keys and provider selection remain in the existing inference router. Conversation compaction becomes bounded extractive memory in unified mode so it cannot add a hidden summary completion. Prior subject hints and recent user questions take precedence over verbose assistant prose. The legacy LLM summarizer remains available with the rollback mode.

The earlier LangChain multi-query generation and LLM contextual compression are bypassed on this path to preserve the call budget. Their legacy path remains available. Existing LangSmith tracing and persistent LangGraph memory storage remain in place. No new live Ragas evaluation was run; measured answer-quality improvement still needs a representative evaluation set.

## Corpus artifacts

The final local bundle contains:

| Item | Result |
| --- | ---: |
| Included Markdown documents | 1,683 |
| Canonicalized duplicate source files | 25 |
| Duplicate chunk rows removed | 39 |
| Unique chunks | 27,659 |
| Nonempty included documents producing zero chunks | 0 |
| Corpus version | `2d658cbcaca840e3` |

Coverage for the reported documents:

| Document | Chunks |
| --- | ---: |
| `academics/curriculum_guide_v2.md` | 4 |
| `academics/mtech_ec_2022_23_curriculum.md` | 14 |
| `academics/mtech_ict_2022_23_curriculum_changelog.md` | 8 |
| `placements/placement_statistics_2025_26.md` | 63 |

The curated `about_us.md` and `nirf.md` replace their noisy/older `_v2` variants in ingestion. Other source duplicates are collapsed only when source URL, body and audience agree. The `student&faculty` directory contains only a README; directory READMEs are excluded. Original Markdown files are retained.

Repeated chunk IDs with identical text, source and audience are collapsed before embedding, with contiguous chunk indexes restored. Conflicting records sharing an ID fail validation. At query time, dense results absent from the local bundle are rejected; local metadata supplies current authorization labels. This prevents retired vectors from reintroducing removed sources, although a matching freshly indexed namespace is still required for complete retrieval.

## Deployment procedure — not executed

The default `AURA_UNIFIED_PLANNER=true` path requires the artifact bundle and hosted reranking. Deploying source alone without these prerequisites will make public requests fail rather than silently omit retrieval channels. Keep `AURA_UNIFIED_PLANNER=false` during preparation if necessary.

1. Use the supplied bundle or build an immutable new directory from the repository root:

   ```bash
   PYTHONPATH=server:server/rag python -m pipeline.ingestion.build_retrieval_bundle \
     --output /path/to/new/retrieval-bundle
   ```

2. Generate vectors using this bundle's `metadata.json` as the chunk input. Keep row ordering aligned with `embeddings.npy`. The existing `generate_embeddings` module supports this through its path constants:

   ```python
   from pathlib import Path
   from pipeline.ingestion.embeddings import generate_embeddings as job
   bundle = Path('/path/to/new/retrieval-bundle')
   job.CHUNKS_FILE = bundle / 'metadata.json'
   job.VECTOR_STORE_DIR = bundle
   job.EMBEDDINGS_FILE = bundle / 'embeddings.npy'
   job.METADATA_FILE = bundle / 'metadata.json'
   job.main()
   ```

   This requires the configured embedding provider: the embedding service or hosted Pinecone. Use the same model and vector dimension at runtime. Do not regenerate the bundle using the legacy corpus scan after canonicalization. After the embedding job stamps metadata, rebuild the entity index and checksums:

   ```bash
   PYTHONPATH=server:server/rag python -m pipeline.ingestion.build_retrieval_bundle \
     --seal --output /path/to/new/retrieval-bundle
   ```

3. Upload those matching vectors and metadata into a **new** `PINECONE_NAMESPACE`, with `PINECONE_API_KEY` and `PINECONE_INDEX` configured. Use the existing `upload_to_pinecone` module with `EMBEDDINGS_FILE` and `METADATA_FILE` pointed at the bundle. Keep the previous namespace for rollback.
4. Deliver `metadata.json`, `entity_index.json` and `manifest.json` together via an image artifact or read-only volume. Set `AURA_RETRIEVAL_ARTIFACT_DIR` to that directory, and restart workers when switching bundles. Do not replace files underneath running workers: BM25/entity state is process-local.
5. Set `AURA_CORPUS_VERSION` to the version in the **final** manifest (it can change after embedding metadata is added), point runtime Pinecone at the new namespace, and enable `AURA_UNIFIED_PLANNER=true`. The response cache also uses a new namespace distinguishing unified and legacy routes.
6. Verify hosted reranking, real retrieval and representative follow-ups before production rollout. The runtime verifies the local bundle checksums; it cannot independently prove that a remote namespace contains the matching vectors.

`AURA_MULTI_RETRIEVAL_WORKERS=4`, `AURA_MULTI_PER_QUESTION_TOP_K=4`, `AURA_FOLDER_RRF_BOOST=1.35`, and `AURA_STRICT_CITATIONS=true` match the requested configuration. Missing/invalid local artifacts and hosted-reranker failures prevent unscored answers. This stricter behavior trades availability for grounded evidence.

## Validation

- Pipeline regression suite after integration with current main: **1,075 passed, 64 skipped, 1 deselected**. Existing regression cases run on the legacy path; new tests explicitly enable and execute the compiled unified graph, assert two completion attempts, and cover schema/safety failures, authorization, folder ranking, score handling, stale IDs and artifact checksums.
- Server suite after integration with current main: **128 passed, 1 skipped, plus 30 subtests**, including all five real-tokenizer corpus/deduplication checks and the lite-import regression.
- Frontend type checking passed. Lint passed with two existing dashboard warnings and zero errors. This change does not modify frontend source.
- Full corpus build and artifact checksum/unique-ID verification passed.
- `git diff --check` passed.

The pipeline run retains the repository CI exclusions for `test_dls_pipeline.py`, `test_ingestion_metadata.py` and `test_write_tool_removal.py`, and deselects synthetic Whisper inference. The previously skipped curriculum cases were checked separately with the real cached tokenizer. Hosted LLM/Pinecone calls, vector generation/upload, production deployment and live answer-quality evaluation were not performed because service credentials are not configured.

## Changed and new files

- New: `UNIFIED_RAG_IMPLEMENTATION.md`
- Modified: `data/placements/placement_statistics_2025_26.md`
- Modified: `server/rag/.env.example`
- Modified: `server/rag/pipeline/aura_chat_graph.py`
- Modified: `server/rag/pipeline/generation/answer_generator.py`
- Modified: `server/rag/pipeline/inference_router.py`
- New: `server/rag/pipeline/ingestion/build_retrieval_bundle.py`
- Modified: `server/rag/pipeline/ingestion/chunking/process_corpus.py`
- Modified: `server/rag/pipeline/memory/conversation_memory.py`
- Modified: `server/rag/pipeline/memory/response_cache.py`
- New: `server/rag/pipeline/model_call_budget.py`
- New: `server/rag/pipeline/retrieval/artifacts.py`
- New: `server/rag/pipeline/retrieval/folder_planner.py`
- New: `server/rag/pipeline/retrieval/planned_retrieval.py`
- Modified: `server/rag/pipeline/retrieval/query_planner.py`
- Modified: `server/rag/pipeline/retrieval/reranker.py`
- Modified: `server/rag/pipeline/retrieval/retrieval_pipeline.py`
- Modified: `server/rag/pipeline/retrieval/retriever.py`
- Modified: `server/rag/pipeline/tests/conftest.py`
- Modified: `server/rag/pipeline/tests/test_conversation_memory.py`
- New: `server/rag/pipeline/tests/test_folder_planner.py`
- Modified: `server/rag/pipeline/tests/test_inference_router.py`
- Modified: `server/rag/pipeline/tests/test_shared_retrieval_metadata.py`
- Modified: `server/rag/pipeline/token_budget.py`
- New: `server/tests/test_retrieval_corpus_coverage.py`
