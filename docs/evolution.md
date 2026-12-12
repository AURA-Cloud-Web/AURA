# From a GPU cluster to the web

AURA began as a campus project at Dhirubhai Ambani University, built by a team of ten in
[Aura-DAU/aura](https://github.com/Aura-DAU/aura) and designed to run on university hardware: two
GPU servers running their own language model, a vector database and a monitoring stack. This
repository continues that project with a team of three. Its goal was to put AURA in front of
students on the open web, with no GPUs and no servers of our own, on free plans.

Most of the pipeline was rebuilt along the way. This page records what the first version was, what
changed and why, and what the move cost.

## Version 1: self-hosted, on four machines

```mermaid
graph LR
  U[Browser] --> N[NGINX]
  N --> A[Next.js PWA] --> B[FastAPI + LangGraph]
  B --> V[vLLM ×2<br/>Qwen3-32B-AWQ on GPUs]
  B --> Q[(Qdrant)]
  B --> E[bge-m3 embeddings<br/>bge-reranker-v2-m3 on GPU]
  B --> PG[(PostgreSQL)]
  B --> R[(Redis)]
  P[Prometheus + Grafana] -.-> B
```

- **Two GPU nodes served the model.** vLLM ran Qwen3-32B, quantised to 4-bit AWQ so it fit a 24 GB
  RTX 4090, with prefix caching and a 16k context. The KV cache was the real limit, so the number
  of concurrent sequences was capped at 24 and GPU memory at 92%: without the cap, bursty traffic
  could exhaust the cache.
- **An inference router spread the load.** Requests went to the least-loaded vLLM node, taking its
  queue into account, and a circuit breaker took a failing node out of rotation. A load-test
  harness swept concurrency to find the knee of the curve, soaked the pool, checked routing balance
  and injected a dead endpoint to prove the breaker worked.
- **Retrieval ran on its own node:** Qdrant for vectors, and one GPU service for both embeddings
  (bge-m3) and the cross-encoder reranker (bge-reranker-v2-m3).
- **Operations were ours too.** NGINX handled TLS and per-client rate limits. Prometheus and Grafana
  scraped every node. A self-hosted GitHub Actions runner on the gateway rebuilt the apps and
  synced the other nodes over SSH.

All of it is archived in [legacy/gpu-cluster/](../legacy/gpu-cluster/).

**Why it had to change.** The cluster needed university machines, GPUs and someone to keep them
running. To open AURA to every student, it had to run without any of those.

## Version 2: on the web, on free plans

```mermaid
graph LR
  U[Browser / installed PWA] --> A[Next.js on Vercel]
  A -->|15-minute internal JWT| B[FastAPI + LangGraph<br/>on Render, 512 MB]
  B --> G[Groq / Gemini APIs]
  B --> P[(Pinecone<br/>vectors, embeddings, rerank)]
  B --> PG[(Supabase PostgreSQL)]
  B --> R[(Upstash Redis)]
```

| Part | Version 1 (cluster) | Version 2 (web) | What the move required |
|---|---|---|---|
| Language model | Qwen3-32B on two vLLM GPU nodes | Groq (`gpt-oss-120b`) and Google Gemini 3.x through one OpenAI-compatible router | Gemini is a reasoning model: thinking can only be lowered, `max_tokens` counts thinking tokens, and tool calls carry a signature that must be echoed back. The router absorbs all of this so call sites don't change |
| Who pays for answers | The university's GPUs | A shared platform key, or the user's own Gemini or Groq key | Daily quotas in Redis: 3 questions without a key, 20 with one, and a platform cap of 180 a day. Users' keys are encrypted with Fernet before they reach PostgreSQL |
| Vectors | Qdrant | Pinecone serverless, 768-dimension `llama-text-embed-v2` | Metadata had to be cleaned for Pinecone's limits, and access filters rewritten in its filter language |
| Embeddings and reranking | A GPU service on Node 4 | Pinecone's hosted embedding; Voyage `rerank-3-lite`, with Pinecone's `bge-reranker-v2-m3` as fallback | Pinecone's free plan allows only 500 rerank requests a month, so reranking moved to Voyage's 200M free tokens. A rerank wait bounded by the time left in the request, and a lexical fallback when no reranker is available |
| Lexical search | — | A compact BM25 index built into the image | One copy only: a single uvicorn process, since each extra worker would hold its own index |
| Backend host | Node 1 | Render free plan, one 512 MB instance | `requirements-lite.txt` without torch, transformers or Whisper; migrations and seeds run at boot, because free instances have no shell |
| Frontend | Node 1 behind NGINX | Vercel, deployed by GitHub Actions on every push to `main` | Login stays in NextAuth; the backend trusts only a short-lived internal JWT |
| Database and cache | PostgreSQL and Redis on Node 1 | Supabase (session pooler) and Upstash | Render can't reach Supabase's IPv6-only direct host, so the backend uses the pooler |
| Speech | Whisper in-process (still the local fallback) | Groq `whisper-large-v3-turbo` | No torch on the 512 MB host |
| Monitoring | Prometheus and Grafana | Query traces and latency logs in PostgreSQL, shown on an admin dashboard; LangSmith tracing with inputs hidden | — |
| Deploys | A self-hosted runner and rsync | Vercel from Actions; Render from the [blueprint](../render.yaml); semantic-release tags `vX.Y.Z` | — |

## How the pipeline grew

Moving hosts was the start. Most of the work since went into answers that are grounded and
correct:

| When | What changed |
|---|---|
| Oct 2026 | The original code is brought into this repository |
| Nov 2026 | LangChain retrieval upgrades; a free Render deployment with BM25; the launch corpus with access-gated public retrieval; durable conversation memory in PostgreSQL; per-request call budgets and routing to users' own keys; quality guards that make AURA say it doesn't know when no passage is relevant enough. `v1.0.0` |
| Late Nov 2026 | Campus Pulse, where students review courses, food and facilities anonymously; citations checked against the exact source lines; grounded answers about faculty, curricula and facilities |
| Dec 2026 | A single planning call that picks the folders to search; exact lookups for course codes, credits and policy files; retrieval across all 53 source folders; five waves of fixes for security, retrieval, ingestion, timetables and calendar sync; per-tier timeouts with fast failover; acronym and typo-tolerant relevance checks. `v1.0.1` |

## What the move cost

- **Cold starts.** Render's free instance sleeps when idle, so the first question after a quiet
  spell waits for the server to start.
- **Questions are rationed.** Without their own key, a user gets 3 questions a day, because every
  answer costs the shared platform key.
- **Less control over the model.** A hosted model can change or be rate-limited, and Gemini's
  reasoning adds latency: in one recorded run a streamed Gemini answer took 27 s against Groq's 2 s
  ([evidence](../reports/phase5/live-validation/RESULTS.md)).
- **Some features wait.** Google Calendar sync is built and tested but switched off in production.
  Injecting saved user memory into every prompt is also off.
