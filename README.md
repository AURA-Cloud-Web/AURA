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
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/chat-answer-dark.png">
    <img alt="A guest asks AURA 'What is the hostel curfew time at DAU?'. AURA answers that residents must be back on campus by midnight and may not be outside between midnight and 6 AM except for medical emergencies, gives the date its sources were fetched, and lists two cited sources with line ranges: Hostel Rules and Regulations, lines 20 to 27, and Hostel Allotment Policy, lines 42 to 59." src="docs/assets/chat-answer-light.png" width="100%">
  </picture>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/stats-dark.svg">
    <img alt="27,818 passages from 1,638 campus documents, searched hybrid. 4,984 tests pass in CI on main: 4,650 backend, 334 frontend. 276 MB: steady backend memory, in one free 512 MB instance. From 4 servers we ran, a GPU cluster, to none: free cloud plans." src="docs/assets/stats-light.svg" width="100%">
  </picture>
</p>

What students need to know about their university is spread over hundreds of web pages and PDFs:
curricula, credit rules, hostel rules, fee notices, faculty pages. AURA reads all of it and answers
in plain words, with a citation to the exact source lines. When nothing it holds answers the
question, it says so instead of guessing.

- **Answers come from the university's own text.** Hybrid search over 1,638 documents, a reranker,
  and a relevance floor below which AURA declines to answer. Citations are checked against the
  source lines they point to.
- **It knows who is asking.** Sign-in is limited to `@dau.ac.in` Google accounts. Students get
  their own timetable, and their cohort is worked out from their student ID. Documents carry access
  labels, so a guest never retrieves text meant for students or faculty.
- **Students can add what documents don't say.** Campus Pulse collects anonymous reviews of
  courses, professors, dishes and facilities, checks them before saving, and shows them next to
  the official sources, kept separate. It sits in one menu in the message box.
- **It runs for free.** Vercel, Render, Supabase, Upstash and Pinecone on free plans, with
  reranking on AWS Lambda. Users can add their own Groq or Gemini keys to ask more, and admins
  manage a pool of shared Groq keys that AURA rotates through.
- **It's an installable PWA,** with voice input, an offline page, Google Calendar sync for
  timetables, and push notifications when a class changes.

> [!IMPORTANT]
> **Free plans have limits.** The backend sleeps when idle, so the first question after a quiet
> spell waits for it to start. Without their own API key a user gets 3 questions a day, and each
> shared key serves 180 a day, because every answer costs the shared key. When the server is
> full, a question waits in a queue and is retried before AURA asks the user to try again.

## Two versions, one project

AURA began in [Aura-DAU/aura](https://github.com/Aura-DAU/aura), built at the university by a team
of fourteen students to run on its own hardware. This repository is version 2, **AURA V2
Reloaded**: a team of three continued it and moved it to the open web. Most of the pipeline was
rebuilt along the way.

| | Version 1: self-hosted | Version 2: on the web (this repository) |
|---|---|---|
| Model | Qwen3-32B-AWQ on **two vLLM GPU nodes**, behind a queue-aware router with a circuit breaker | **Groq and Gemini** behind one OpenAI-compatible router with failover, key rotation and users' own keys |
| Retrieval | Qdrant; bge-m3 embeddings and a bge reranker on a GPU | **Pinecone** vectors and embeddings, BM25 and an entity index; a **GTE reranker on AWS Lambda**, Pinecone as backup |
| Hosting | Four machines: gateway, two GPU nodes, retrieval and monitoring | **Vercel, Render (512 MB), Supabase, Upstash, AWS Lambda** |
| Operations | NGINX, Prometheus and Grafana, CD over SSH from a self-hosted runner | Query traces and an admin dashboard; deploys from GitHub Actions and a Render blueprint; corpus changes published incrementally from CI |

The whole story, with what each change required and what it cost, is in
[docs/evolution.md](docs/evolution.md). The cluster's files are archived in
[legacy/gpu-cluster/](legacy/gpu-cluster/).

## Inside

<table>
  <tr>
    <td width="50%" valign="top">
      <b>A state machine, not one long prompt</b><br>
      Each turn runs through a LangGraph graph: safety and wellness checks, understanding the message in the context of the conversation, then one planning call whose plan is validated before anything runs. Only then do personal tools, reviews or retrieval start. Any node can end the turn early, so a greeting or an unsafe request never reaches the answer model. <a href="server/rag/pipeline/aura_chat_graph.py">Code</a>
    </td>
    <td width="50%" valign="top">
      <b>Hybrid retrieval that is allowed to say no</b><br>
      Dense search, BM25 and an entity index for each planned folder, fused with RRF and reranked by a GTE ModernBERT model on AWS Lambda, with <code>bge-reranker-v2-m3</code> on Pinecone as backup. A passage must clear an absolute and a relative score, or AURA says it couldn't find the answer. On 165 audit questions, search finds the answer passages for 91% and every answer fact reaches the model for 83%. <a href="docs/architecture.md#retrieval">How</a> · <a href="docs/architecture.md#how-well-it-works">Measured</a>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Citations checked against the source</b><br>
      Every citation must point to lines that exist in the cited file. Sources the answer didn't use are dropped, and figures or dates the passages don't support get a caution. <a href="server/rag/pipeline/retrieval/table_citations.py">Code</a>
    </td>
    <td valign="top">
      <b>Two providers, many keys, one interface</b><br>
      The router speaks the OpenAI API to Groq and Gemini and absorbs Gemini's reasoning-model quirks. It rotates through every saved Groq key: a key that hits its limit is tried last until it resets, and an outage moves to the other provider first. <a href="server/rag/pipeline/inference_router.py">Code</a>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Access control at retrieval time</b><br>
      Every passage carries an access label, and every search filters on the user's role and academic scope. Admin rights come from live, unrevoked bindings, never from a token claim alone. A student can also be an admin without losing their timetable or student answers. <a href="server/rag/access_control.py">Code</a>
    </td>
    <td valign="top">
      <b>Fair use of a shared key</b><br>
      One daily counter per person in Redis: 3 questions, or 20 for each active key of their own, up to 100. Own keys are encrypted with Fernet before they are stored. A disconnect stops the remaining stages and refunds the question. <a href="server/rag/pipeline/rate_limiter.py">Code</a>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Anonymous, moderated reviews</b><br>
      A review's author is an HMAC of their university email: the same student is recognised, never named. Deterministic checks reject abuse before anything is saved, and the student confirms before it is posted. <a href="server/rag/pipeline/campus_pulse/">Code</a>
    </td>
    <td valign="top">
      <b>A backend that fits in 512 MB</b><br>
      No torch and no local models. The keyword index is stored as arrays and passage text as one UTF-8 buffer, so steady use fell from 421 MB to 276 MB and the backend answers four questions at once. Migrations run at boot because the free plan has no shell. <a href="server/Dockerfile.render">Dockerfile</a>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Corpus updates without a full re-index</b><br>
      A change under <code>data/</code> on <code>main</code> re-chunks only new and modified files, removes stale passages, rebuilds the entity index and manifest, and publishes the vectors to Pinecone from CI. <a href="docs/incremental-ingestion.md">How</a>
    </td>
    <td valign="top">
      <b>A timetable that follows the student</b><br>
      Students sync their timetable and study sessions to Google Calendar with reminders, and get a push notification when a class changes. Faculty manage office hours and appointment requests. <a href="server/rag/pipeline/google_calendar/">Code</a>
    </td>
  </tr>
</table>

> [!TIP]
> **If you read one page:** [docs/evolution.md](docs/evolution.md), on what it took to move a RAG
> system from two GPUs and a vector database we ran ourselves to hosted APIs and free plans.

## What it looks like

<p align="center">
  <img alt="Eight desktop screens in light and dark: the guest chat with 'What can I help you find?' and four suggested questions; the student dashboard with next class, today's schedule, study goals, a weekly timetable and Google Calendar sync; the faculty dashboard with a weekly teaching schedule and office hours; and the admin dashboard with query telemetry and a table of recent queries." src="docs/assets/aura-themes.png" width="45.5%">
  <img alt="The same guest, student, faculty and admin screens on a phone, in light and dark, with a bottom bar for Chat, Dashboard and Settings." src="docs/assets/aura-mobile.png" width="53.5%">
</p>

<sub>Guest chat and the student, faculty and admin dashboards, on a desktop and on a phone, in
light and dark. The dashboards are shown with demo accounts and sample data.</sub>

## How it works

```mermaid
graph LR
  U[Browser / PWA] --> A[Next.js on Vercel<br/>NextAuth · BFF]
  A -->|SSE · 15-minute JWT| B[FastAPI on Render]
  B --> G{LangGraph}
  G -->|guardrails · plan · answer| L[Groq / Gemini]
  G -->|dense search| P[(Pinecone)]
  G -->|rerank| R2[GTE on AWS Lambda]
  G -->|BM25 · entities| X[In-process index]
  B --> PG[(Supabase PostgreSQL)]
  B --> R[(Upstash Redis)]
```

1. **The frontend signs the user in** and calls the backend with a short-lived internal JWT. The
   backend never sees a Google token.
2. **The backend admits the request:** a per-client rate limit, the daily quota, a place in the
   answer queue, and a time and model-call budget for the whole turn.
3. **The message is understood in context, then planned.** One planning call decides the intent
   and the corpus folders to search, and the plan is validated before it is dispatched.
4. **Retrieval** runs dense, BM25 and entity searches for each folder under the user's access
   filter, fuses and reranks them, and drops anything below the relevance floor.
5. **The answer streams back** with citations that were checked against their source lines. The
   trace (stages, timings, provider, fallbacks) is saved for the admin dashboard.

Each step in detail: [docs/architecture.md](docs/architecture.md).

**Stack:** Next.js 16, React 19, Tailwind CSS 4, NextAuth and Serwist on the frontend; FastAPI,
LangGraph and LangChain on Python 3.11 behind it; PostgreSQL with 32 SQL migrations, Redis and
Pinecone. Models: `gpt-oss-120b` and `gpt-oss-20b` on Groq, Gemini 3.x, a GTE ModernBERT reranker
(ONNX INT8 on AWS Lambda) with `bge-reranker-v2-m3` as backup, `llama-text-embed-v2`, and
`whisper-large-v3-turbo` for voice.

## What's enforced

| When | What happens |
|---|---|
| No passage is relevant enough | AURA says it couldn't find the information instead of answering from unrelated text |
| A guest asks a personal question | the personal tools refuse; guests only search public documents |
| A document is labelled for students or faculty | it's filtered out of the search itself for anyone else, not hidden afterwards |
| An admin's binding is revoked | admin routes refuse on the next request, whatever the token says |
| A message shows signs of distress | it gets a fixed, reviewed reply with campus counselling contacts and never reaches the answer model |
| The browser disconnects mid-answer | the remaining stages stop and the question is refunded |
| The server is already answering four questions | the question is queued and retried up to three times before a friendly busy message |
| A provider fails or times out | the router moves to the next provider; with a user's own key, only that user's keys are used |
| A shared key hits its limit | the next saved key is tried, without using up a retry or the question's call budget |
| The Lambda reranker keeps failing | it pauses for 60 s and Pinecone reranks; if both are unavailable, passages with a strong dense score are kept and a conservative lexical check decides the rest |
| A retrieval bundle file is altered | its SHA-256 no longer matches the manifest and the backend refuses to load it |
| The corpus changes | cached answers are keyed by corpus version, so a new corpus never serves an old answer |

**What isn't proven yet.** The 4,984 tests pass in CI, and a hosted end-to-end run answered with
a valid citation in 5 s ([evidence](reports/phase5/live-validation/RESULTS.md)). On a
[500-question retrieval benchmark](reports/rerankers-500/README.md) over public documents, the
labelled passage reached the answer context for 437 questions (87.4%) with the GTE reranker. In
a [larger passage test](docs/architecture.md#a-larger-passage-test) finished on 27 December, the
right passage reached the answer model for 91.0% of 14,830 questions. Both measure evidence, not
generated answers. The 180-turn evaluation against the
[question sets](server/rag/eval/) (60 questions, each asked three times) has run on two
candidates. Between them, answers returning the expected source rose from 76/165 (46%) to 123/165
(75%), and repeat agreement from 80.14% to 88.26%
([first review](reports/advanced-ai/RELEASE_EVALUATION_REVIEW.md),
[follow-up](reports/advanced-ai/PUBLIC_PROGRAMME_RETRIEVAL_REVIEW.md)); repeat agreement missed
the planned 90% gate, and the release owner approved an 85% cutoff. A 100-question run through
the production chat path ([ACE-100](reports/ace100/ACE100_VALIDATION_REPORT.md)) recorded 29 passes,
50 degraded answers and 21 failures. After fixes, the combined results were 30 passes,
66 degraded answers and 4 failures. Only 28 questions were rechecked, seven of them twice.
The release verdict remained “not ready”. Run `python scripts/summarize_ace100.py` to
recalculate those totals from the saved verdicts. On a
110-question [answer audit](docs/architecture.md#how-good-the-answers-are), 84 answers passed on
27 December, up from 45 on 15 December. The team knew those questions while fixing AURA; on 20
questions kept aside, 19 passed. Code and documents have changed since that run. Accuracy on all student questions is still unmeasured.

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
| `EMBEDDING_PROVIDER`, `RERANKER_MODE` | `pinecone` and `pinecone`, to use hosted models. Production reranks on [AWS Lambda](docs/lambda-reranker.md) |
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
[Corpus ingestion](.github/workflows/ingest-corpus.yml), first as a dry run. Later changes to
`data/` are published incrementally ([how](docs/incremental-ingestion.md)). Data scripts are
described in [scripts/README.md](scripts/README.md).

</details>

<details>
<summary><b>Tests</b></summary>
<br>

```bash
cd aura && npm run lint && npm run type-check && npm test    # 334 tests
npm run test:e2e                                             # Playwright smoke tests

cd server/rag && pip install -r ../requirements.txt pytest
PYTHONPATH=..:. pytest pipeline/tests ../tests/test_institution_resolver_and_privacy.py \
  --ignore=pipeline/tests/test_dls_pipeline.py \
  --ignore=pipeline/tests/test_ingestion_metadata.py \
  --ignore=pipeline/tests/test_write_tool_removal.py        # 4,650 tests, as CI runs them
cd .. && PYTHONPATH=.:rag pytest tests                       # API, database and ingestion tests
```

CI runs the frontend lint, type check, tests and a production build; the backend tests; a
fresh-database migration test, run twice under four database role setups; a check that answer
passages are found in every indexed folder; and a check that procedure evidence is found for 19
campus situations.

</details>

## Repository layout

```
aura/                 Next.js PWA: app routes, chat UI, dashboards, service worker, BFF API routes
server/
  api/                FastAPI app, auth, middleware, routes
  db/                 migrations, seeds, timetable import
  rag/                the AI pipeline: LangGraph graph, retrieval, generation, guardrails,
                      memory, timetable agent, Campus Pulse, Google Calendar, evaluation sets
services/             optional local embedding and reranker service
data/                 the corpus: Markdown documents from public university sources
scripts/              corpus audit, incremental ingestion and retrieval checks
reports/              evidence from each hardening phase and evaluation
docs/                 architecture, evolution, reranker, ingestion and calendar notes
legacy/gpu-cluster/   the archived self-hosted deployment
```

## Documentation

| Page | Read it for |
|---|---|
| [Architecture](docs/architecture.md) | The path from a message to a cited answer, step by step |
| [Evolution](docs/evolution.md) | Version 1 on GPUs, version 2 on the web, and what changed between them |
| [Lambda reranker](docs/lambda-reranker.md) | The GTE reranker on AWS Lambda, its fallback and how to roll back |
| [Incremental ingestion](docs/incremental-ingestion.md) | How a change to the corpus reaches Pinecone without a full re-index |
| [Retrieval benchmark](reports/rerankers-500/README.md) | 500 questions over public documents, and where evidence drops out |
| [Calendar](docs/calendar/CALENDAR_AGENT_AND_MCP_COMPLETE_TECHNICAL_DOCUMENTATION.md) | Google Calendar sync, study goals and faculty appointments |
| [GPU cluster](legacy/gpu-cluster/README.md) | The archived four-node deployment: vLLM, Qdrant, monitoring, CD |
| [Backend](server/README.md) | Running the API, production settings, Campus Pulse |
| [RAG runbook](server/rag/README.md) | Local setup of the pipeline |
| [Releases](RELEASES.md) | How versions and GitHub Releases are cut |
| [Launch checkpoint](reports/phase6/LAUNCH_CHECKPOINT.md) | What was verified before launch, and what wasn't |
| [Development notes](docs/notes/) | The launch plan and integration notes written during the work |
| [Contributing](CONTRIBUTING.md) | Branches, commits, checks and pull requests |
| [Security](SECURITY.md) | How to report a vulnerability |

## Team

AURA V2 Reloaded is built and maintained by [Madhav Thesiya](https://github.com/madhavthesiya),
[Parth Agrawal](https://github.com/ParthAgrawal-07) and [Meet Virugama](https://github.com/Meetvirugama).

AURA grew out of [Aura-DAU/aura](https://github.com/Aura-DAU/aura), built by GDG On Campus and the
AI Club at Dhirubhai Ambani University under the supervision of
[Prof. Arpit Rana](https://www.linkedin.com/in/arpitrana/). Thanks to everyone on that team.

AURA is a student project. It is not an official service of Dhirubhai Ambani University.

## License

[MIT](LICENSE) for this repository's own work. Code that came from the original repository stays
under that repository's terms; see [NOTICE](NOTICE).

### Releasing changes across the API and website

Before publishing, GitHub Actions checks the Render readiness response for the
deployed commit. It reads BACKEND_URL from the production Vercel pull. If Vercel
hides that value, configure the GitHub Actions variable AURA_READY_ORIGIN with
the same public HTTPS API base URL. The gate allows an earlier commit in the
100-commit checkout only when every Render build input is unchanged. After
40 unsuccessful attempts the previous site stays live. Check Render and rerun
the production workflow on main after recovery. For changes that require a new API contract, use separate PRs.

1. Merge the backward-compatible API and migration first. Keep old request and response fields working.
2. Check the deployed revision in Render against the merged backend commit, check
   `/health/ready`, and exercise both versions of the affected endpoint with test data.
   Stop here if either response fails its contract or the deployment is pending.
3. Merge the frontend consumer and verify its smoke tests on Vercel. Keep the previous API
   contract until rollback to the previous frontend is no longer needed.

The site uses `npm ci` in `aura/`. Commit changes to `package-lock.json` with package changes.
Install optional document processing dependencies separately with `pip install -r scripts/requirements.txt`.
