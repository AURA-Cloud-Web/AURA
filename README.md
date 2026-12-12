<p align="center">
  <img alt="AURA" src="aura/public/aura-logo.svg" height="72">
</p>

<h1 align="center">AURA</h1>

<p align="center">
  <strong>The campus AI for Dhirubhai Ambani University, answering from the university's own documents and citing them.</strong><br>
  Programmes, courses, policies, faculty, timetables and student reviews, asked in plain words.<br>
  It started on a self-hosted GPU cluster and now runs on the web, on free plans.
</p>

<p align="center">
  <a href="https://github.com/AURA-Cloud-Web/AURA/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/AURA-Cloud-Web/AURA/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/AURA-Cloud-Web/AURA/actions/workflows/deploy.yml"><img alt="Deploy" src="https://github.com/AURA-Cloud-Web/AURA/actions/workflows/deploy.yml/badge.svg"></a>
  <a href="https://github.com/AURA-Cloud-Web/AURA/releases"><img alt="Release" src="https://img.shields.io/github/v/release/AURA-Cloud-Web/AURA?color=f2622e"></a>
  <a href="https://aura-dau-web.vercel.app"><img alt="Live: aura-dau-web.vercel.app" src="https://img.shields.io/badge/live-aura--dau--web.vercel.app-f2622e"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-f2622e"></a>
</p>

<p align="center">
  <a href="https://aura-dau-web.vercel.app"><b>Try it</b></a> &nbsp;·&nbsp;
  <a href="#two-versions-one-project">Two versions</a> &nbsp;·&nbsp;
  <a href="#inside">Inside</a> &nbsp;·&nbsp;
  <a href="#how-it-works">How it works</a> &nbsp;·&nbsp;
  <a href="#quick-start">Quick start</a> &nbsp;·&nbsp;
  <a href="#documentation">Documentation</a>
</p>

<p align="center">
  <img alt="The AURA chat as a guest: a sidebar with New chat and Report a Bug, the AURA mark in the middle, the line 'Your campus AI for programs, admissions, timetables, and everything DAU', four suggested questions about programmes, admissions, hostels and scholarships, and a message box showing 3 messages left." src="reports/phase6/guest-chat.png" width="100%">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/stats-dark.svg">
    <img alt="26,658 chunks from 1,675 campus documents, searched hybrid. 1,689 tests pass in CI on main: 1,477 pipeline, 212 frontend. 512 MB: the whole backend fits one free Render instance. From 4 servers we ran, a GPU cluster, to none: free cloud plans." src="docs/assets/stats-light.svg" width="100%">
  </picture>
</p>

What students need to know about their university is spread over hundreds of web pages and PDFs:
curricula, credit rules, hostel rules, fee notices, faculty pages. AURA reads all of it and answers
in plain words, with a citation to the exact source. When nothing it holds answers the question,
it says so instead of guessing.

- **Answers come from the university's own text.** Hybrid search over 1,675 documents, a reranker,
  and a relevance floor below which AURA declines to answer. Citations are checked against the
  source lines they point to.
- **It knows who is asking.** Sign-in is limited to `@dau.ac.in` Google accounts. Students get
  their own timetable, and their cohort is worked out from their student ID. Documents carry access
  labels, so a guest never retrieves text meant for students or faculty.
- **Students can add what documents don't say.** Campus Pulse collects anonymous reviews of
  courses, professors, dishes and facilities, checks them before saving, and shows them next to
  the official sources, kept separate.
- **It runs for free.** Vercel, Render, Supabase, Upstash and Pinecone, all on free plans.
  Users can add their own Groq or Gemini key to ask more.
- **It's an installable PWA,** with voice input, an offline page and push notifications when a
  class changes.

> [!IMPORTANT]
> **Free plans have limits.** The backend sleeps when idle, so the first question after a quiet
> spell waits for it to start. Without their own API key a user gets 3 questions a day, and the
> whole platform 180, because every answer costs the shared key. Google Calendar sync is built
> but switched off in production.

## Two versions, one project

AURA began in [Aura-DAU/aura](https://github.com/Aura-DAU/aura), built at the university by a team
of ten to run on its own hardware. This repository continues it with a team of three, and moves
it to the open web. Most of the pipeline was rebuilt along the way.

| | Version 1: self-hosted | Version 2: on the web (this repository) |
|---|---|---|
| Model | Qwen3-32B-AWQ on **two vLLM GPU nodes**, behind a queue-aware router with a circuit breaker | **Groq and Gemini** behind one OpenAI-compatible router with failover, and users' own keys |
| Retrieval | Qdrant; bge-m3 embeddings and a bge reranker on a GPU | **Pinecone** vectors and embeddings, **Voyage** reranking, plus BM25 and an entity index |
| Hosting | Four machines: gateway, two GPU nodes, retrieval and monitoring | **Vercel, Render (512 MB), Supabase, Upstash** |
| Operations | NGINX, Prometheus and Grafana, CD over SSH from a self-hosted runner | Query traces and an admin dashboard; deploys from GitHub Actions and a Render blueprint |

The whole story, with what each change required and what it cost, is in
[docs/evolution.md](docs/evolution.md). The cluster's files are archived in
[legacy/gpu-cluster/](legacy/gpu-cluster/).

## Inside

<table>
  <tr>
    <td width="50%" valign="top">
      <b>A state machine, not one long prompt</b><br>
      Each turn runs through a LangGraph graph: guardrails, one planning call, then personal tools, reviews or retrieval. Any node can end the turn early, so a greeting or an unsafe request never reaches the answer model. <a href="server/rag/pipeline/aura_chat_graph.py">Code</a>
    </td>
    <td width="50%" valign="top">
      <b>Hybrid retrieval that is allowed to say no</b><br>
      Dense search, BM25 and an entity index for each planned folder, fused with RRF and reranked by Voyage's <code>rerank-3-lite</code>, with Pinecone's <code>bge-reranker-v2-m3</code> as the fallback. A chunk must clear an absolute and a relative score, or AURA says it couldn't find the answer. <a href="docs/architecture.md#retrieval">How</a>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Citations checked against the source</b><br>
      Every citation must point to lines that exist in the cited file. Sources the answer didn't use are dropped, and figures or dates the passages don't support get a caution. <a href="server/rag/pipeline/retrieval/table_citations.py">Code</a>
    </td>
    <td valign="top">
      <b>Two providers, one interface</b><br>
      The router speaks the OpenAI API to Groq and Gemini, absorbing Gemini's reasoning-model quirks: thinking that can only be lowered, output limits that count thinking, tool-call signatures. A failure moves to the next provider. <a href="server/rag/pipeline/inference_router.py">Code</a>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Access control at retrieval time</b><br>
      Every chunk carries an access label, and every search filters on the user's role and academic scope. Admin rights come from live, unrevoked bindings, never from a token claim alone. <a href="server/rag/access_control.py">Code</a>
    </td>
    <td valign="top">
      <b>Fair use of a shared key</b><br>
      One daily counter per person in Redis: 3 questions, or 20 with their own key, which is encrypted with Fernet before it is stored. A disconnect stops the remaining stages and refunds the question. <a href="server/rag/pipeline/rate_limiter.py">Code</a>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Anonymous, moderated reviews</b><br>
      A review's author is an HMAC of their university email: the same student is recognised, never named. Deterministic checks reject abuse before anything is saved, and the student confirms before it is posted. <a href="server/rag/pipeline/campus_pulse/">Code</a>
    </td>
    <td valign="top">
      <b>A backend that fits in 512 MB</b><br>
      No torch and no local models: embeddings and reranking are hosted, the BM25 index is compacted and loaded once, and migrations run at boot because the free plan has no shell. <a href="server/Dockerfile.render">Dockerfile</a>
    </td>
  </tr>
</table>

> [!TIP]
> **If you read one page:** [docs/evolution.md](docs/evolution.md), on what it took to move a RAG
> system from two GPUs and a vector database we ran ourselves to hosted APIs and free plans.

## What it looks like

<p align="center">
  <img alt="The API keys page on a desktop: 2 of 3 questions left today, a note that adding a key raises the daily limit from 3 to 20, and a form each for a Groq key and a Google Gemini key." src="reports/phase4/api-keys-desktop.png" width="70%">
  <img alt="The same API keys page on a phone." src="reports/phase4/api-keys-mobile.png" width="24.5%">
</p>

<sub>Settings, API keys: a user adds their own Groq or Gemini key to raise their daily limit. The
key is encrypted before it is stored and only its last four characters are shown again.</sub>

## How it works

```mermaid
graph LR
  U[Browser / PWA] --> A[Next.js on Vercel<br/>NextAuth · BFF]
  A -->|SSE · 15-minute JWT| B[FastAPI on Render]
  B --> G{LangGraph}
  G -->|guardrails · plan| L[Groq / Gemini]
  G -->|dense · rerank| P[(Pinecone)]
  G -->|BM25 · entities| X[In-process index]
  B --> PG[(Supabase PostgreSQL)]
  B --> R[(Upstash Redis)]
```

1. **The frontend signs the user in** and calls the backend with a short-lived internal JWT. The
   backend never sees a Google token.
2. **The backend admits the request:** a per-client rate limit, the daily quota, and a time and
   model-call budget for the whole turn.
3. **One planning call** decides the intent and the corpus folders to search, and checks safety.
4. **Retrieval** runs dense, BM25 and entity searches for each folder under the user's access
   filter, fuses and reranks them, and drops anything below the relevance floor.
5. **The answer streams back** with citations that were checked against their source lines. The
   trace (stages, timings, provider, fallbacks) is saved for the admin dashboard.

Each step in detail: [docs/architecture.md](docs/architecture.md).

**Stack:** Next.js 16, React 19, Tailwind CSS 4, NextAuth and Serwist on the frontend; FastAPI,
LangGraph and LangChain on Python 3.11 behind it; PostgreSQL with 24 SQL migrations, Redis and
Pinecone. Models: `gpt-oss-120b` and `gpt-oss-20b` on Groq, Gemini 3.x, Voyage `rerank-3-lite`
(Pinecone `bge-reranker-v2-m3` as fallback), `llama-text-embed-v2`, and `whisper-large-v3-turbo` for voice.

## What's enforced

| When | What happens |
|---|---|
| No passage is relevant enough | AURA says it couldn't find the information instead of answering from unrelated text |
| A guest asks a personal question | the personal tools refuse; guests only search public documents |
| A document is labelled for students or faculty | it's filtered out of the search itself for anyone else, not hidden afterwards |
| An admin's binding is revoked | admin routes refuse on the next request, whatever the token says |
| A message shows signs of distress | it gets a fixed, reviewed reply with campus counselling contacts and never reaches the answer model |
| The browser disconnects mid-answer | the remaining stages stop and the question is refunded |
| A provider fails or times out | the router moves to the next provider; with a user's own key, only that user's keys are used |
| The reranker fails or is busy | a conservative lexical check takes its place; after a failure, hosted reranking pauses for 60 s |
| A retrieval bundle file is altered | its SHA-256 no longer matches the manifest and the backend refuses to load it |
| The corpus changes | cached answers are keyed by corpus version, so a new corpus never serves an old answer |

**What isn't proven yet.** The 1,689 tests pass in CI, and a hosted end-to-end run answered with
a valid citation in 5 s ([evidence](reports/phase5/live-validation/RESULTS.md)). The 180-turn
evaluation against the [question sets](server/rag/eval/) (60 questions, each asked three times) has
run on two candidates. Between them, answers returning the expected source rose from 76/165 (46%)
to 123/165 (75%), and repeat agreement from 80.14% to 88.26%
([first review](reports/advanced-ai/RELEASE_EVALUATION_REVIEW.md),
[follow-up](reports/advanced-ai/PUBLIC_PROGRAMME_RETRIEVAL_REVIEW.md)). Repeat agreement missed
the planned 90% gate, and the release owner approved an 85% cutoff. Accuracy on all student
questions is still unmeasured.

## Quick start

The fastest way is the [live site](https://aura-dau-web.vercel.app): choose **Continue as Guest**.

To run it yourself you need Node.js 22, Python 3.11, Docker, a Groq key and a Pinecone index
loaded with the corpus.

```bash
git clone https://github.com/AURA-Cloud-Web/AURA.git && cd AURA
docker compose up -d db                     # PostgreSQL on localhost:5434
```

**Backend**, from `server/`:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-lite.txt        # or requirements.txt for local models
cp rag/.env.example rag/.env                # see the table below
python db/migrate.py
uvicorn api.api:app --host 127.0.0.1 --port 8000 --reload
```

| In `server/rag/.env` | Value |
|---|---|
| `AUTH_DB_URL` | `postgresql://aura_app:pass@localhost:5434/aura_auth` |
| `GROQ_API_KEY` | your Groq key (and `GEMINI_API_KEY`, optional) |
| `PINECONE_API_KEY`, `PINECONE_INDEX` | your index |
| `EMBEDDING_PROVIDER`, `RERANKER_MODE` | `pinecone` and `voyage`, like production; without `VOYAGE_API_KEY`, reranking falls back to Pinecone |
| `INTERNAL_JWT_SECRET`, `INTERNAL_RESOLVE_SECRET` | any long random strings; the frontend needs the same two |
| `LLM_KEY_VAULT_KEY` | a Fernet key, to enable users' own keys |

**Frontend**, from `aura/`:

```bash
npm ci
cp .env.example .env.local                  # NEXTAUTH_SECRET, the two shared secrets, Google OAuth
npm run dev                                 # http://localhost:3000
```

Without Google OAuth credentials, set `ENABLE_DEMO_ACCOUNTS=true` and the demo passwords in
`.env.local` to sign in as the demo student, faculty member or admin.

<details>
<summary><b>Loading the corpus into Pinecone</b></summary>
<br>

The retrieval bundle for the current corpus (`metadata.json`, `entity_index.json` and
`manifest.json`) is in [server/rag/pipeline/vector_store/](server/rag/pipeline/vector_store/).
The vectors have to be in your own index: run the manual workflows
[Empty Pinecone index setup](.github/workflows/setup-pinecone-index.yml), then
[Corpus ingestion](.github/workflows/ingest-corpus.yml), first as a dry run. Data scripts are
described in [scripts/README.md](scripts/README.md).

</details>

<details>
<summary><b>Tests</b></summary>
<br>

```bash
cd aura && npm run lint && npm run type-check && npm test    # 212 tests
npm run test:e2e                                             # Playwright smoke tests

cd server/rag && pip install -r ../requirements.txt pytest
PYTHONPATH=..:. pytest pipeline/tests                        # 1,477 tests
cd .. && PYTHONPATH=.:rag pytest tests                       # API, database and ingestion tests
```

CI runs the frontend checks and a production build, the pipeline tests, a fresh-database
migration test run twice, and a check that answer passages are found in every indexed folder.

</details>

## Repository layout

```
aura/                 Next.js PWA: app routes, chat UI, dashboard, service worker, BFF API routes
server/
  api/                FastAPI app, auth, middleware, routes
  db/                 migrations, seeds, timetable import
  rag/                the AI pipeline: LangGraph graph, retrieval, generation, guardrails,
                      memory, timetable agent, Campus Pulse, Google Calendar, evaluation sets
services/             optional local embedding and reranker service
data/                 the corpus: 1,675 Markdown documents from public university sources
scripts/              corpus audit, ingestion and retrieval checks
reports/              evidence from each hardening phase
docs/                 architecture, evolution, development notes
legacy/gpu-cluster/   the archived self-hosted deployment
```

## Documentation

| Page | Read it for |
|---|---|
| [Architecture](docs/architecture.md) | The path from a message to a cited answer, step by step |
| [Evolution](docs/evolution.md) | Version 1 on GPUs, version 2 on the web, and what changed between them |
| [GPU cluster](legacy/gpu-cluster/README.md) | The archived four-node deployment: vLLM, Qdrant, monitoring, CD |
| [Backend](server/README.md) | Running the API, production settings, Campus Pulse |
| [RAG runbook](server/rag/README.md) | Local setup of the pipeline |
| [Releases](RELEASES.md) | How versions and GitHub Releases are cut |
| [Launch checkpoint](reports/phase6/LAUNCH_CHECKPOINT.md) | What was verified before launch, and what wasn't |
| [Development notes](docs/notes/) | The launch plan and integration notes written during the work |
| [Contributing](CONTRIBUTING.md) | Branches, commits, checks and pull requests |
| [Security](SECURITY.md) | How to report a vulnerability |

## Team

Built and maintained by [Madhav Thesiya](https://github.com/madhavthesiya),
[Parth Agrawal](https://github.com/ParthAgrawal-07) and [Meet Virugama](https://github.com/Meetvirugama).

AURA grew out of [Aura-DAU/aura](https://github.com/Aura-DAU/aura), built by GDG On Campus and the
AI Club at Dhirubhai Ambani University under the supervision of
[Prof. Arpit Rana](https://www.linkedin.com/in/arpitrana/). Thanks to everyone on that team.

AURA is a student project. It is not an official service of Dhirubhai Ambani University.

## License

[MIT](LICENSE) for this repository's own work. Code that came from the original repository stays
under that repository's terms; see [NOTICE](NOTICE).
