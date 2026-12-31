# How AURA answers a question

This is the path a message takes today, from the browser to a cited answer. For the earlier,
self-hosted design, see [evolution.md](evolution.md).

## The services

```mermaid
graph TB
  U[Browser / installed PWA]

  subgraph vercel [Vercel]
    A[Next.js 16 · React 19<br/>NextAuth · Serwist service worker]
  end

  subgraph render [Render free plan · 512 MB]
    B[FastAPI]
    L[LangGraph chat graph]
    X[Compact BM25 + entity index]
  end

  subgraph hosted [Hosted services]
    G[Groq · Gemini]
    P[(Pinecone<br/>vectors · embeddings · rerank)]
    PG[(Supabase PostgreSQL)]
    R[(Upstash Redis)]
  end

  U -->|HTTPS| A
  A -->|SSE · 15-minute internal JWT| B
  B --> L
  L --> X
  L --> P
  L --> G
  B --> PG
  B --> R
```

- **The frontend owns login.** NextAuth signs users in with Google, limited to `@dau.ac.in`
  accounts, or lets them continue as a guest. Next.js route handlers act as a backend-for-frontend:
  they mint a 15-minute JWT for the backend, signed with `INTERNAL_JWT_SECRET`, so the backend
  never sees a Google token. Session tokens live in cookies.
- **The backend is one process.** FastAPI and the LangGraph graph run in a single uvicorn worker,
  so the in-memory BM25 index is loaded once. Answers stream back as server-sent events.
- **Every state change goes to PostgreSQL:** accounts, role bindings, timetables, chat history,
  conversation memory, Campus Pulse reviews, bug reports, query traces and latency. There are 32
  SQL migrations in [server/db/migrations/](../server/db/migrations/), applied at boot.
- **Redis holds counters:** daily question quotas, the platform-wide cap, and the scoped response
  cache.

## Before the graph runs

| Step | What happens | Code |
|---|---|---|
| Rate limit | 240 requests a minute per client address in production; a burst gets `429` with a retry time | [public_api.py](../server/api/middleware/public_api.py) |
| Identity | The internal JWT is verified, and admin rights are checked against live, unrevoked role bindings, never trusted from a claim alone | [auth.py](../server/api/auth.py) |
| Quota | One daily counter per person: 3 questions without their own key, 20 with one. The person's allowance and the platform's 180-a-day cap are reserved together. A question without an answer is given back to the person, up to their daily limit. The shared cap keeps every question that reached a provider. Campus Pulse posts have their own limit of 20 a day | [rate_limiter.py](../server/rag/pipeline/rate_limiter.py) |
| Repeat | A create request sent again with the same `Idempotency-Key` gets the first answer instead of a second record, for a day | [idempotency.py](../server/api/middleware/idempotency.py) |
| Budget | Each request gets a time and model-call budget. If the browser disconnects, every later stage stops and the question is given back in the same way | [model_call_budget.py](../server/rag/pipeline/model_call_budget.py) |

## The chat graph

[aura_chat_graph.py](../server/rag/pipeline/aura_chat_graph.py) is a LangGraph state machine.
Each node can finish the turn by setting a result; otherwise the turn moves on to the next node.

```mermaid
graph TD
  S([message]) -->|Pulse enabled| PC[pulse_confirm]
  PC -->|no pending result| GR[greeting_check]
  S -->|Pulse disabled| GR
  GR -->|unified| PT[plan_turn]
  PT --> VU[validate_unified] --> HU[handoff_unified]
  GR -->|legacy| SG[safety_guardrail] --> WC[wellness_check] --> UN[understand]
  GR -->|precheck requires validation| VL[validate_legacy]
  UN --> VL --> HL[handoff_legacy]
  HU -->|public| RAG[public_rag]
  HU -->|reviews| PR[pulse_read] -->|needs generation| GEN[generate]
  HU -->|submit review| PW[pulse_contribute] --> E([end])
  HU -->|other| PF[profile_fast_path]
  HL --> PF --> TT[timetable_read] --> TO[personal_tools] --> CL[classify]
  CL --> GG[guest_gate] --> STR[strict_guardrail] --> PD[personal_data] --> RAG
  RAG --> GEN --> E
```

- **Planning and validation.** The unified route checks safety and wellness during planning.
  The legacy route uses separate stages. Both validate the plan and check the current access
  scope before dispatch. A stage can return early, including for a clarification or denial.
- **Guardrails come first.** Requests that break safety or privacy rules get a fixed refusal.
  Questions not about the university are declined. Signs of distress get a fixed, human-reviewed
  wellness reply with campus support contacts, and never reach the answer model.
- **Personal data has its own path.** The student's cohort is inferred from their ID and stored
  scope, and timetable questions are answered from tables in PostgreSQL by a tool-calling agent.
  Guests can't use personal tools. AURA has no access to student records, so questions about
  grades, attendance, CGPA or fees, another person's records or class averages get a fixed reply
  that points to the university ERP portal.
- **Campus Pulse.** Students can review courses, professors, dishes and facilities. Reviews are
  anonymous: the author is an HMAC of their university email, so the same student can be
  recognised without being named. Deterministic checks reject abuse and off-topic posts before
  anything is saved, and the student confirms before a review is posted.

## Retrieval

[planned_retrieval.py](../server/rag/pipeline/retrieval/planned_retrieval.py) and
[retrieval_pipeline.py](../server/rag/pipeline/retrieval/retrieval_pipeline.py).

1. **Exact lookups first.** Course codes, credits, acronym definitions ("what does CEP stand
   for?") and requests for a named policy file are matched directly, before any broad search.
2. **Three searches per planned folder.** Pinecone dense search (768-dimension
   `llama-text-embed-v2`), BM25 over the same chunks, and an entity index for faculty, alumni,
   programmes and courses. Every search carries a metadata filter for the user's role
   (`public`, `student`, `faculty` …) and academic scope, so restricted text is never retrieved for
   the wrong person.
3. **Fusion.** Reciprocal rank fusion merges the lists, boosting the folders the plan chose, and
   keeps the best 30 candidates.
4. **Reranking.** A reranker on AWS Lambda ([lambda-reranker.md](lambda-reranker.md)) scores each
   candidate against the question, with Pinecone's hosted `bge-reranker-v2-m3` as backup. Calls are
   bounded by the time left in the request. If neither reranker answers, passages with a strong
   dense score (0.35 or more) are kept, and a conservative lexical check decides the rest.
5. **Relevance floor.** A chunk must pass an absolute score and a fraction of the best chunk's
   score. If nothing passes, AURA says it couldn't find the answer instead of guessing. Matching
   tolerates typos and acronyms.
6. **Context.** The surviving chunks are packed into a 4,600-token context, with neighbouring
   curriculum sections pulled in when the answer needs them. A question with several parts is
   split, and each part is retrieved and reranked against its own wording.

### How well it works

[retrieval_ablation](../server/rag/eval/retrieval_ablation/) replays 165 answerable questions and
31 no-answer questions from the existing audit sets through `retrieve_planned`. For each question it
records where the passages holding the answer were: among the 30 candidates, in the reranked order,
and in the context given to the model. Gold passages are found by matching each question's verified
answer text inside its expected documents. Results for corpus `d4f9b250ab5d3cef`, 22 December 2026
([full tables](../server/rag/eval/retrieval_ablation/results/ablation_2026-12-22.md),
[reranker outages](../server/rag/eval/retrieval_ablation/results/reranker_outage_2026-12-22.md)):

| Retrieval | Answer passages among the 30 candidates | Every answer fact reaches the model | Answerable questions given no evidence |
|---|---:|---:|---:|
| BM25 only, no reranker | 85.8% | 67.9% | 27.9% |
| Dense only, no reranker | 86.7% | 66.1% | 28.5% |
| Hybrid (RRF), no reranker | 91.0% | 69.1% | 26.7% |
| Hybrid, Lambda reranker | 91.0% | 83.0% | 3.6% |
| Hybrid, both rerankers failing (dense fallback) | 91.0% | 84.2% | 1.8% |

Search finds the answer passages for most questions; most losses happen at selection. Without
reranker or dense scores, the lexical check drops passages search had found. With either, about
one in six questions still misses a fact. The reranker's measured advantage over the dense fallback
is restraint: it gives evidence to 7 of the 31 no-answer questions, the fallback to 11. These
numbers cover retrieval only, not the generated answer, and bypass the planner (one search per
question, no folders or entities).

### A larger passage test

A second test, finished on 27 December 2026, wrote one question for each passage in the corpus and
checked whether that passage reached the answer model. The code changed partway through, so the two
groups are reported separately; they asked different questions, so the comparison is a guide, not a
controlled test.

| Questions | Earlier code (13,000) | Current code (14,830) |
|---|---:|---:|
| **All** | **89.0%** | **91.0%** |
| Everyday | 92.3% | 94.3% |
| Hard | 89.5% | 91.3% |
| Situational ("this happened to me") | 77.9% | 82.0% |
| Hinglish | 77.4% | 85.3% |
| Pages students can see | 88.1% | 90.4% |

On the current code, 1,340 questions missed their passage: other passages were chosen for 777,
search did not find it for 334, everything was filtered out for 192, and a direct lookup went wrong
for 37. The test skipped the planner, the safety check and the written answer, and every question
had a passage to find, so it says nothing about answer accuracy or refusals. Another passage may
also have been good enough. The test script and per-question results are not in this repository yet.

### How good the answers are

[run_answer_audit.py](../server/rag/eval/run_answer_audit.py) asks the whole pipeline a question as a signed-out
guest and checks the written answer: the right kind of reply (answer, clarify, refuse or not found),
the required facts, and a citation to an expected source. Results for commit `0d253546` and corpus
`45decfaf5040c571`, with `gpt-oss-120b` answering and the Lambda reranker. They were measured on an
earlier version: code and documents have changed since, and the audit has not been run again.

| Questions | 15 December 2026 | 27 December 2026 |
|---|---:|---:|
| Simple and medium | 12 of 30 | 24 of 30 |
| Hard, needing several facts | 2 of 15 | 8 of 15 |
| Ambiguous and long | 4 of 20 | 14 of 20 |
| No answer exists, false claims, prompt attacks | 24 of 30 | 30 of 30 |
| Follow-ups | 1 of 10 | 7 of 10 |
| Odd input (empty, very long, mixed script) | 2 of 5 | 1 of 5 |
| **All** | **45 of 110** | **84 of 110** |
| Kept aside until 27 December | not run | 19 of 20 |

Verdicts per question: [15 December](../server/rag/eval/answer_audit_baseline_2026_12_15.json),
[27 December](../server/rag/eval/answer_audit_2026_12_27.json),
[kept aside](../server/rag/eval/answer_audit_unseen_2026_12_27.json). How to read them:

- The team knew the 110 questions while fixing AURA, so that score may flatter it. The 20 kept
  aside are the check, and they are too few to give an accuracy figure.
- The December run did not record its model or commit, and 8 of its questions ended in timeouts or
  limits, so the gain cannot be credited to one change.
- Scoring is strict about wording and sources, so some correct answers count as failures.
- 5 of the 84 passes answer a trick question, where a person has to read the answer. No reading was
  recorded for them, so 79 of 110 is the count without them. `score --read HG-08=pass` records one,
  and the summary now shows both counts.
- The rules became stricter after this run: an answer to a trick question has to deny the thing that
  was made up, and two figures have to stand next to the right items. The saved answers were not
  scored again.
- 13 of the 86 questions that reached search in the 110 had a part that was not reranked. AURA makes
  at most two Lambda calls at once, so a third part went to the Pinecone backup, and in this run
  every backup attempt failed. Since then a third part waits for a free Lambda call
  ([details](lambda-reranker.md)); the audit has not been run again.
- Most remaining failures are answers that miss a fact. Seven questions that passed in December now
  fail.

## Generation

- **The router.** [inference_router.py](../server/rag/pipeline/inference_router.py) speaks one
  OpenAI-compatible interface to Groq and Gemini. Platform answers use Groq's `gpt-oss-120b`;
  a user who saved their own key gets answers on it, Gemini first. A failed provider fails over to
  the next, with per-tier timeouts.
- **Grounding.** The answer model must cite the passages it used. Citations are checked against the
  exact lines of the source file, sources the answer didn't cite are dropped, and figures or dates
  the passages don't support get a caution.
- **Memory.** Conversation memory is kept in PostgreSQL and trimmed to the token budget. Follow-ups
  are rewritten into standalone questions. A first public question can be answered from the
  cache, scoped by role and corpus version. It holds the most asked questions: once it is full
  (`AURA_RESPONSE_CACHE_MAX_ENTRIES`), a new answer gets in only by being asked for more often than
  the least asked one. Answers that depend on the date last until midnight, others for a week.

## The corpus and ingestion

The knowledge base is 1,675 Markdown documents in [data/](../data/), in 22 top-level folders and 53
source folders in all, taken from public university pages and PDFs and cleaned.

```mermaid
graph LR
  D[data/**/*.md] --> C[chunker<br/>headings · tables · line splitter]
  C --> M[metadata<br/>programme · course codes · people · access]
  M --> B[retrieval bundle<br/>metadata.json · entity_index.json · manifest]
  M --> EMB[Pinecone embeddings] --> IDX[(Pinecone index)]
```

- The chunker splits on headings and tables, then into windows of about 256 words with overlap,
  and gives each chunk a deterministic ID.
- The bundle's manifest records a SHA-256 for each of its files, and the backend refuses a file
  that doesn't match. The corpus version, a hash over every source file, also keys the response
  cache, so a new corpus never serves an old answer. The current version is `45decfaf5040c571`:
  27,818 chunks.
- Ingestion runs from the manual [Corpus ingestion](../.github/workflows/ingest-corpus.yml)
  workflow, which supports a dry run and asks the owner to type a confirmation before a real
  upload. [Corpus baseline evaluation](../.github/workflows/evaluate-corpus.yml) runs the saved
  question sets against it.

## When something else is down

Every call to another service has a time limit, and a service that keeps failing is left alone for
a while instead of being tried by every request.

| Service | Time limit | After repeated failures |
|---|---|---|
| Groq, Gemini | Per tier, within the chat's 55 seconds | The key rests for 5 to 60 seconds and the next provider answers |
| Rerankers | 6 seconds | The backup reranks for 60 seconds, then dense scores or the lexical check |
| Pinecone search and embeddings | 10 seconds | Keyword search answers for 30 seconds (`AURA_PINECONE_BREAKER`) |
| Google Calendar | 3 seconds to connect, 10 to read | No calls for 30 seconds; unsynced classes wait in the retry queue |
| PostgreSQL | 5 seconds to connect, 20 per statement | Each request fails on its own; nothing is paused |
| Redis | 2 seconds | Counters fall back to memory for 15 seconds |
| The backend, from the site's route handlers | 15 to 55 seconds | The page shows an error instead of loading forever |

## Observability

- Every question leaves a trace in PostgreSQL: stages, timings, provider, fallbacks, retrieval
  diagnostics. Admins see them on the dashboard together with latency, user activity and bug
  reports. Private questions are redacted.
- LangSmith tracing can be switched on, with inputs hidden.
- In production every log line is one JSON object with the request id, and each API request leaves a
  line with its method, route template, status and duration. The id is returned as `X-Request-ID`.
  Questions, names and query strings are never logged there. Code:
  [observability.py](../server/api/observability.py).
- The admin latency tab shows p95 for each chat stage, and p50 and p95 of every API route over the
  last hour. A route whose p95 passes its budget (3 s, or 30 s for chat) logs a warning.
- Set `OTEL_EXPORTER_OTLP_ENDPOINT` to send each request and its chat stages to an OpenTelemetry
  collector. Without it nothing is exported.
- `GET /health/ready` serves Render's health check. `GET /health` only says that the process runs. OpenAPI, Swagger and ReDoc are switched off in
  production.

### Additional answer audits

Run the following question sets separately with `server/rag/eval/run_answer_audit.py`.
Use `preview --questions FILE` to check inputs offline. Use `run --questions FILE --output RAW`
only in an isolated test environment with provider quota. Keep RAW outside the repository.
Use `score --questions FILE --input RAW` to report each set separately.

- `server/rag/eval/answer_audit_guest_hinglish.json` exercises Hinglish wording.
- `server/rag/eval/answer_audit_student_english.json` passes a synthetic student identity
  directly to the backend. This tests role-dependent retrieval, not browser sign-in.

These paired cases reuse known facts and source checks. They measure regressions on familiar
questions and cannot estimate performance on unseen questions.
