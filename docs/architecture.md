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
  conversation memory, Campus Pulse reviews, bug reports, query traces and latency. There are 24
  SQL migrations in [server/db/migrations/](../server/db/migrations/), applied at boot.
- **Redis holds counters:** daily question quotas, the platform-wide cap, and the scoped response
  cache.

## Before the graph runs

| Step | What happens | Code |
|---|---|---|
| Rate limit | 240 requests a minute per client address in production; a burst gets `429` with a retry time | [public_api.py](../server/api/middleware/public_api.py) |
| Identity | The internal JWT is verified, and admin rights are checked against live, unrevoked role bindings, never trusted from a claim alone | [auth.py](../server/api/auth.py) |
| Quota | One daily counter per person: 3 questions without their own key, 20 with one. The person's allowance and the platform's 180-a-day cap are reserved together, and refunded if the request fails | [rate_limiter.py](../server/rag/pipeline/rate_limiter.py) |
| Budget | Each request gets a time and model-call budget. If the browser disconnects, every later stage stops and the quota is refunded | [model_call_budget.py](../server/rag/pipeline/model_call_budget.py) |

## The chat graph

[aura_chat_graph.py](../server/rag/pipeline/aura_chat_graph.py) is a LangGraph state machine.
Each node can finish the turn by setting a result; otherwise the turn moves on to the next node.

```mermaid
graph TD
  S([message]) --> PC[pulse_confirm<br/>finish a pending review?]
  PC --> GR[greeting_check]
  GR --> PT[plan_turn<br/>one planning call]
  PT -->|public question| RAG[public_rag]
  PT -->|reviews| PR[pulse_read]
  PT -->|new review| PW[pulse_contribute]
  PT -->|timetable / personal| TT[profile · timetable · personal tools]
  PT -->|anything else| SG[safety + wellness guardrails]
  SG --> UN[understand] --> TT
  TT --> CL[classify] --> GG[guest_gate] --> STR[strict_guardrail] --> PD[personal_data] --> RAG
  PR --> GEN[generate]
  RAG --> GEN
  GEN --> E([answer + citations])
  PW --> E2([review saved])
```

- **One planning call.** A small utility model (`gpt-oss-20b` on Groq, or a Gemini Flash-Lite
  model) returns a validated JSON plan: the intent, which corpus folders to search, the entities,
  and whether the message is safe. It replaces several separate classifier calls.
- **Guardrails come first.** Requests that break safety or privacy rules get a fixed refusal.
  Questions not about the university are declined. Signs of distress get a fixed, human-reviewed
  wellness reply with campus support contacts, and never reach the answer model.
- **Personal data has its own path.** The student's cohort is inferred from their ID and stored
  scope, and timetable questions are answered from tables in PostgreSQL by a tool-calling agent.
  Guests can't use personal tools. Every access decision is written to an audit log.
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
4. **Reranking.** Voyage's hosted `rerank-3-lite` scores each candidate against the question. If
   Voyage fails, Pinecone's `bge-reranker-v2-m3` takes over; Voyage comes first because Pinecone's
   free plan allows only 500 rerank requests a month. Each call is bounded by the time left in the
   request. If both fail or are busy, a conservative lexical check takes their place.
5. **Relevance floor.** A chunk must pass an absolute score and a fraction of the best chunk's
   score. If nothing passes, AURA says it couldn't find the answer instead of guessing. Matching
   tolerates typos and acronyms.
6. **Context.** The surviving chunks are packed into a 4,600-token context, with neighbouring
   curriculum sections pulled in when the answer needs them. A question with several parts is
   split, and each part is retrieved and reranked against its own wording.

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
  cache, scoped by role and corpus version.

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
  cache, so a new corpus never serves an old answer. The current version is `17fc8b2cefc022f8`:
  26,658 chunks.
- Ingestion runs from the manual [Corpus ingestion](../.github/workflows/ingest-corpus.yml)
  workflow, which supports a dry run and asks the owner to type a confirmation before a real
  upload. [Corpus baseline evaluation](../.github/workflows/evaluate-corpus.yml) runs the saved
  question sets against it.

## Observability

- Every question leaves a trace in PostgreSQL: stages, timings, provider, fallbacks, retrieval
  diagnostics. Admins see them on the dashboard together with latency, user activity and bug
  reports. Private questions are redacted.
- LangSmith tracing can be switched on, with inputs hidden.
- `GET /health` serves Render's health check. OpenAPI, Swagger and ReDoc are switched off in
  production.
