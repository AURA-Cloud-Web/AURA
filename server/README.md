# AURA Backend Server

FastAPI gateway + RAG pipeline for the DAU AURA PWA.

## Layout

```
server/
  api/           # FastAPI app, auth, route modules
  db/            # Postgres connection + migrations
  rag/           # AURA RAG pipeline, timetable agent, eval
  docs/          # Schema notes
  scripts/       # One-off validation helpers
```

## Setup

```bash
cd server/rag
cp .env.example .env   # fill AUTH_DB_URL, GROQ, Pinecone, JWT secrets
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cd ..
python db/migrate.py
```

## Run API

From `server/` (so `api` and `db` import cleanly; `rag` is also on the path):

```bash
uvicorn api.api:app --host 127.0.0.1 --port 8000 --reload
# equivalent: uvicorn api.app:app --host 127.0.0.1 --port 8000 --reload
```

## Production hardening checklist

Set `ENV=production` (or `AURA_ENV=production`). Startup fails if required secrets are missing.

| Variable | Purpose |
|----------|---------|
| `PROD_FRONTEND_ORIGIN` | CORS allowlist for the Next.js origin (required in production) |
| `INTERNAL_JWT_SECRET` | Shared HS256 secret with Next.js (≥256-bit) |
| `INTERNAL_RESOLVE_SECRET` | Header secret for `/internal/resolve-identity` |
| `REDIS_URL` | Shared question quota across workers (falls back to in-memory if unset) |
| `INTERNAL_RESOLVE_ALLOWLIST` | Optional comma-separated IPs/CIDRs allowed to call `/internal/*` |

**Network isolation:** Do not expose FastAPI `/internal/*` to the public internet. Prefer binding the API to a private network/VPC and only allow the Next.js BFF. Use `INTERNAL_RESOLVE_ALLOWLIST` as defense-in-depth when the API is reachable from more than one host.

## Tests

```bash
cd server/rag
pytest pipeline/tests
```

See [rag/README.md](rag/README.md) for RAG-specific notes. Database schema overview: [docs/database_schema.md](docs/database_schema.md).

## Campus Pulse

Campus Pulse is enabled in the Render image. It is a chat feature for course reviews, dining feedback, hostel reports and campus tips. Students can draft feedback and reply with `confirm` or `discard` in the same thread within five minutes. Guests see counts and averages. Signed-in students can also read moderated review excerpts. Official documents and peer feedback have separate citations.

The Render image migrates and seeds the catalogue at startup. In other deployments, from the repository root, use the existing migration account for migrations and the application connection for the seed. Re-running the seed refreshes entity aliases from the corpus.

```bash
python server/db/migrate.py
PYTHONPATH=server:server/rag python server/db/seeds/seed_campus_entities.py
```

Both commands use `AUTH_DB_URL`. Configure `REDIS_URL` and a stable `INTERNAL_RESOLVE_SECRET`, then enable `AURA_CAMPUS_PULSE_ENABLED=true` on the backend and restart it. Hybrid questions also use the existing retrieval bundle and configured inference providers. Start with “Post an IT314 review: the labs helped with the project, 4/5.” A draft expires automatically. Publishing a second review for the same subject in the same term updates the first one.

The Campus Pulse tests stub model responses. Set `PULSE_TEST_POSTGRES_URL` and `PULSE_TEST_REDIS_URL` to disposable test services to exercise real publication, locking and caching. The database test uses its own schema and expects the existing `aura_app` role.
