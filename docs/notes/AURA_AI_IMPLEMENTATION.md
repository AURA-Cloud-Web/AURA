# AURA AI implementation

Implemented on the existing `work` branch, preserving the earlier review fixes.
CCR is interpreted as **Contextual Compression Retriever**.

| Requested capability | Implementation |
| --- | --- |
| LangChain throughout the AI pipeline | LangChain chat model for text chains, prompt/output parsers, document/retriever/compressor interfaces, and a shared runnable dispatch for existing generation, tool, and streaming calls. Existing Gemini/Groq key ownership, failover, and tool signatures remain in the transport adapter. LangGraph remains the chat orchestrator. |
| Heading and line chunking | Existing heading/entity extraction feeds a LangChain line splitter: at most 24 lines or 256 words, with up to two overlapping lines. The existing embedding-token limit remains enforced. Access metadata and source ranges are retained. |
| MMR | LangChain maximal marginal relevance over the relevant reranked candidates, using the same BGE embedding model as ingestion. Default lambda is 0.7. Complete-list requests retain their full evidence coverage. |
| Top-p | Confirmed existing 0.9; now configurable through `AURA_ANSWER_TOP_P` for blocking and streaming answers. Gemini still omits sampling parameters unless its existing compatibility override is enabled. |
| Multi-query retrieval | Original query plus up to two model-generated paraphrases, bounded to three alternatives maximum. Every search retains the same role and academic scope; reciprocal rank fusion deduplicates candidates before reranking. |
| Query rewriting | Existing history-aware rewriting now uses a LangChain prompt/model/parser chain, retaining the original-query fallback. |
| CCR / contextual compression | Actual LangChain `ContextualCompressionRetriever` with a batched extractive compressor. The model selects source-line ranges; Python extracts verbatim evidence. Invalid selections or service failures preserve evidence. Complete lists bypass compression. |
| Ragas | Offline sample collector and evaluator for faithfulness, context precision, context recall, and factual correctness. Uses AURA's provider router for judging. |
| LangSmith | Opt-in graph/runnable tracing, propagated through AURA's worker pools. Inputs and outputs are hidden by default. |
| Memory with LangGraph | Durable long-term conversation captures through a LangGraph state graph and SQLite-backed `BaseStore`. Includes account isolation, atomic updates across workers, thread replacement/deletion, and 90-day retention. |

The public response-cache namespace was advanced so pre-integration responses do
not mask the new retrieval behavior. Expanded neighbor evidence now carries the
full source-line range. A concurrent cold-start WAL lock discovered in the earlier
history storage was also fixed with a bounded retry.

## Install and configure

From the repository root, using your backend virtual environment:

```bash
python -m pip install -r server/requirements.txt
```

See `server/rag/.env.example` for all new settings. Multi-query, MMR, compression,
and LangGraph memory default to enabled. They are independently configurable:

```dotenv
AURA_MULTI_QUERY_ENABLED=true
AURA_MULTI_QUERY_COUNT=2
AURA_MMR_ENABLED=true
AURA_MMR_LAMBDA=0.7
AURA_COMPRESSION_ENABLED=true
AURA_ANSWER_TOP_P=0.9
AURA_MEMORY_BACKEND=langgraph
AURA_MEMORY_TTL_SECONDS=7776000
```

Multi-query and compression each add a model call per standalone question; each
paraphrase adds a search, and MMR adds candidate embeddings. Tune these settings
against latency, token costs, and evaluation results. Failures of query expansion,
MMR, or compression fall back to the existing retrieval evidence/order.

## Apply the new chunking

Existing vectors need reindexing to receive the new line windows. Build into a
**new Pinecone namespace** to avoid mixing old chunk IDs with new ones. Supply the
same embedding model and namespace when starting the backend. Keep the old
namespace available for rollback until the new index is validated.

```bash
cd server/rag
export PINECONE_NAMESPACE=aura-heading-lines-v1
python pipeline/ingestion/sync_db.py
```

Deploy the generated local `pipeline/vector_store` artifacts alongside that
namespace; BM25/entity retrieval uses those artifacts. Set `AURA_CORPUS_VERSION`
to a new value and restart backend workers. The incremental importer compares
file contents, so unchanged source files alone will not trigger this migration.

No remote index was rebuilt in this session because provider credentials were
not configured.

## Memory storage

With `ENV=production` or `AURA_ENV=production`, memory is written to
`/var/lib/aura/langgraph_memory.db` on the existing backend vault volume. Local
development uses `server/.cache/langgraph_memory.db`. Override with
`AURA_LANGGRAPH_MEMORY_DB`. This is separate from the earlier chat-history
snapshot database; the history migration in `REVIEW_FIXES.md` still applies.

The graph stores bounded conversation captures, not serialized ERP responses,
runtime callbacks, or entire chat-execution checkpoints. The existing client
rolling summary remains the active thread's short-term context. Guests do not
persist memory. Deletion errors return 503 rather than reporting success.

Existing Redis memory is not automatically copied. Set
`AURA_MEMORY_BACKEND=redis` with `REDIS_URL` to keep using it during a deliberate
migration. `AURA_MEMORY_BACKEND=memory` is the explicit ephemeral/test option.
SQLite supports multiple workers on one host sharing a local volume. A deployment
across separate hosts needs a shared transactional LangGraph store, such as
Postgres; mounting this database over NFS is not the supported scaling approach.

## LangSmith

Set these in backend environment/secret settings, then restart:

```dotenv
LANGSMITH_TRACING=true
LANGSMITH_PROJECT=aura
LANGSMITH_API_KEY=<your secret>
AURA_TRACE_CONTENT=false
```

Keep content tracing disabled for production conversations. Explicitly setting
`AURA_TRACE_CONTENT=true` allows content in newly created tracing clients for a
controlled evaluation session; review any independently configured LangSmith
hide-input/output settings as well. No traces were sent to a hosted project in
this session.

## Ragas workflow

Install evaluation extras in the evaluation environment:

```bash
python -m pip install -r server/rag/eval/requirements.txt
PYTHONPATH=server:server/rag python -m eval.run_ragas \
  server/rag/eval/example_samples.jsonl --validate-only
```

The included JSONL is synthetic schema/example data, not a quality benchmark.
Collect actual public-document RAG responses from the existing labeled CSV:

```bash
PYTHONPATH=server:server/rag python -m eval.collect_ragas \
  server/rag/eval/evaluation_dataset.csv --output samples.jsonl --limit 20
PYTHONPATH=server:server/rag python -m eval.run_ragas \
  samples.jsonl --output ragas-report.json
```

Collection requires the configured corpus/embedding service and an LLM key;
judging requires an LLM key. The collector records exactly the context passed to
generation and never passes the reference answer to the answer generator. It
evaluates the public-document retrieval/generation path, not ERP/calendar tools.
Reports contain per-sample and mean scores. Compare the same questions and judge
configuration with the feature flags enabled/disabled before claiming an
accuracy improvement. Ragas analytics are disabled by default. Ragas 0.4's
community dependency is pinned to a tested compatible release.

## Validation

- Backend pipeline regression run: **818 passed, 64 skipped, 1 deselected**.
  Existing regression cases ran with the three optional retrieval features
  disabled; new feature tests explicitly enable them, including a complete
  retrieval-to-context test with all three enabled together and mocked providers.
- Backend API/storage/identity regressions: **123 passed plus 30 subtests**.
- Real BGE tokenizer ingestion and text-preservation tests: **11 passed**.
- Frontend: **73 tests passed**, type checking passed, lint passed with two
  existing dashboard warnings and no errors.
- Dependency compatibility check, Ragas dataset validation, and `git diff --check`
  passed. Memory tests cover restarts, separate processes, concurrency, expiry,
  rollback, guest isolation, and physical removal of deleted text.
- All four Ragas metrics also ran through the real evaluation framework with a
  simulated judge; those synthetic scores are integration checks, not accuracy
  measurements. This integration uses the tested Ragas 0.4 compatibility APIs
  to preserve AURA's LangChain provider router; their deprecation warnings are
  expected with this pinned evaluation dependency range.

Live Gemini/Groq calls, hosted Pinecone reindexing, hosted LangSmith export, and
model-judged Ragas scores were not run without configured credentials. The
existing Whisper inference and other external-service test exclusions remain.
No deployment, publication, commit, or push was performed.

## Changed and new files

This AI update changes **16 existing files** and adds **16 new files** relative to the completed review fixes.

Use `AURA-ai-update.zip` if the review fixes are already applied. The complete bundle and patch include both the review fixes and this AI implementation. Archives preserve paths relative to the repository root.

### Changed existing files

- `server/api/routes/memory_routes.py`
- `server/db/chat_history.py`
- `server/rag/.env.example`
- `server/rag/pipeline/__init__.py`
- `server/rag/pipeline/aura_chat_graph.py`
- `server/rag/pipeline/generation/answer_generator.py`
- `server/rag/pipeline/inference_router.py`
- `server/rag/pipeline/ingestion/chunking/process_corpus.py`
- `server/rag/pipeline/llm_context.py`
- `server/rag/pipeline/memory/response_cache.py`
- `server/rag/pipeline/memory/user_memory.py`
- `server/rag/pipeline/retrieval/query_rewriter.py`
- `server/rag/pipeline/retrieval/retrieval_pipeline.py`
- `server/rag/pipeline/retrieval/retriever.py`
- `server/rag/pipeline/tests/test_ingestion_metadata.py`
- `server/requirements.txt`

### New files

- `AURA_AI_IMPLEMENTATION.md`
- `server/rag/eval/collect_ragas.py`
- `server/rag/eval/example_samples.jsonl`
- `server/rag/eval/requirements.txt`
- `server/rag/eval/run_ragas.py`
- `server/rag/pipeline/ingestion/chunking/line_splitter.py`
- `server/rag/pipeline/langchain_runtime.py`
- `server/rag/pipeline/memory/langgraph_memory.py`
- `server/rag/pipeline/observability.py`
- `server/rag/pipeline/prompts/retrieval.py`
- `server/rag/pipeline/retrieval/langchain_retrievers.py`
- `server/rag/pipeline/retrieval/multi_query.py`
- `server/rag/pipeline/sampling.py`
- `server/rag/pipeline/tests/test_ai_ingestion_evaluation.py`
- `server/rag/pipeline/tests/test_langchain_retrieval.py`
- `server/rag/pipeline/tests/test_langgraph_memory.py`
