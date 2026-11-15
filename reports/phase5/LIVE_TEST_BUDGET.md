# Approved Phase 5 focused live validation

Status: executed and stopped. Both fixed-excerpt checks passed; the hosted
answer-quality check failed on unsupported source-year wording despite all
hosted services succeeding. Six completion attempts and one request per hosted
service were used. The ledger is halted; no rerun is authorized.
See `live-validation/APPROVAL.md` and `live-validation/RESULTS.md`.

The owner approved this explicit live budget with "ok do that", then separately
approved the shared CI addition and remaining hosted check. This is a focused
validation budget; the full release evaluation is still reserved for P7-8.

## Approved checks and maximum expenditure

Use one public question throughout: **How many users can DAU's Resource Centre
accommodate at a time?** The existing source says **450 users**. No student data
or conversation history is needed.

| Check | Route | Completion-attempt ceiling | Hosted embeddings | Hosted reranks |
|---|---|---:|---:|---:|
| Groq citation regression | Real unified planner and generator, fixed public Resource Centre excerpt, buffered answer | 3 Groq | 0 | 0 |
| Gemini sampling/citation regression | Real unified planner and generator, same fixed excerpt, streamed answer with sampling opt-in | 3 Gemini | 0 | 0 |
| Hosted retrieval integration | Real unified Groq path using the active verified corpus and Pinecone retrieval/reranking | 3 Groq | 1 | 1 |
| **Hard maximum** | **Three first-turn public chats** | **9 attempts: 6 Groq + 3 Gemini** | **1 request** | **1 request** |

The normal path would use six completions total. The extra attempt per chat
permits an existing bounded provider retry/failure path; it is not permission
for a second chat, an additional diagnostic prompt, or a rerun after failure.
Use only the designated provider key for each provider-specific check.

Use the Phase 4 model configuration: Groq `openai/gpt-oss-20b` for utility calls
and `openai/gpt-oss-120b` for answers; Gemini `gemini-3.1-flash-lite` for utility
calls and `gemini-3.6-flash` for answers. Catalog/model-list probes would require
additional approval and are not part of this budget.

## Execution constraints to implement before any approved run

- Pin the tested Phase 5 commit and record the corpus/prompt/configuration
  fingerprints. Enable `AURA_UNIFIED_PLANNER=true` and
  `AURA_RAG_QUALITY_GUARDS=true` only in the isolated test process.
- Select `LLM_GEMINI_SAMPLING_PARAMS=true` for the Gemini check. Retain Phase 4
  reasoning settings, the 45-second deadline and shared three-attempt public
  completion ceiling. Disable multi-query expansion, MMR and compression.
- Install counters at completion and Pinecone request boundaries. Reject a
  request before dispatch if it would exceed any per-check or total ceiling.
  Disable SDK transport retries where necessary so the limits cover actual
  provider attempts. A second planned sub-query must not spend a second hosted
  embedding request under this budget.
- Stop on rate limits, exhausted budgets, invalid artifact/access metadata,
  missing fresh credentials, or a failing check. Save the result and diagnose
  offline. Do not automatically retry a failed check with a new budget.
- For the hosted rerank use at most 30 authorized candidates with `truncate=END`.
  Fallback behavior under synthetic outages is already covered offline; do not
  deliberately burn another live request to simulate an outage.
- The existing three-question baseline workflow is not this test: it has a
  different fixture and request budget. Do not repurpose its approval token or
  start the full release evaluation.

## Credentials and execution route

The fixed-excerpt provider checks can use the existing private, Git-ignored
Phase 4 test-key file without printing or copying its values into outputs. The
hosted retrieval check needs the fresh Pinecone account/index credentials;
the old local RAG environment must not be reused.

Fresh Pinecone credentials are already available as GitHub Actions secrets.
Before execution, prepare and offline-test a narrowly scoped Actions runner
for the single hosted check, or use an already approved secure environment
holding those same fresh credentials. Any new shared workflow must receive its
applicable code-scope approval before it is changed. Do not transfer Gemini
keys into GitHub or another service as part of this proposal.

## Required evidence

Record actual attempt counters, provider/model/tier, safe outcomes, elapsed time,
retrieved/cited document IDs and paths, and the `degraded` list. Save the raw
public answer and visible caution/citation output so an omitted citation can be
distinguished from an unrecognized citation format. Never save keys, headers or
raw provider exception strings. The Gemini stream must complete with citation
metadata; the hosted check must show which active source supplied the fact.

A correct number with zero valid citations does not pass. An unrelated source
containing the same number does not pass. A fallback answer cannot be presented
as proof that hosted reranking succeeded.

Output: `reports/phase5/live-validation/`, containing sanitized results and a
short findings report from the separately authorized execution.

These checks would not validate deployed key storage, the Settings own-key
journey, full paraphrase/abstention coverage, or the P7-8 correctness/repeat
targets. They authorize no ingestion, index reset, merge, deployment or
production flag change. The full 180-turn evaluation remains at P7-8.
