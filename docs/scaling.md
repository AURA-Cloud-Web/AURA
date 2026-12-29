# Running more than one backend

AURA runs one backend today, because Render's free plan gives one instance. Nothing in the code
needs it to be one. This page says what the servers share, how to try several on your own machine,
and what to change on Render.

## What the servers share

| State | Where it lives | With several servers |
|---|---|---|
| Accounts, chats, timetables, bookings | PostgreSQL | Shared |
| Daily question quotas, cached answers | Redis | Shared |
| Requests per minute | Memory, or Redis with `AURA_SHARED_RATE_LIMIT=true` | Turn the setting on |
| Class reminders, nightly calendar sync | Claimed in Redis or PostgreSQL | One server does each run |
| Database migrations at start-up | A lock in PostgreSQL | One server at a time |
| Search index and entity names | Memory, read from the image | The same in each |
| Bug report screenshots | Local disk | Keep `AURA_BUG_REPORT_SCREENSHOTS=false` |
| Circuit breakers, route p95 | Memory | Each server keeps its own |

A browser needs no fixed server: every request carries its own signed token.

## Try it

```bash
cp server/rag/.env.example server/.env   # then fill in the keys
docker compose -f deploy/scale/docker-compose.yml up --build --scale api=3
python scripts/check_scaling.py http://localhost:8080 --servers 3
```

nginx sends each request to the server with the fewest open ones, passes streamed answers on at
once, and leaves out a server that fails. A request that is on its way to a server at the moment it
crashes can still get a `502`. Change the number of servers with `--scale api=N`.

Each server needs about 300 MB of memory and up to `AUTH_DB_POOL_MAX` database connections. Keep
servers × `AUTH_DB_POOL_MAX` below the limit of your PostgreSQL plan.

## How much one backend can take

`scripts/load_test.py` opens the dashboard as many students at once: timetable, calendar status,
bookings, notifications, events and goals, then a pause of about five seconds. It reads only, runs
against a server on your own computer only, and leaves out the AI answers, which cost quota.

```bash
cd server
AURA_IP_REQUESTS_PER_MINUTE=1000000 PYTHONPATH=.:rag uvicorn api.api:app --port 8000
# in another terminal, with the INTERNAL_JWT_SECRET of that server
python scripts/load_test.py http://localhost:8000 --students 10 25 50 100
```

Measured on 28 December 2026, with the Autumn 2026-27 timetable loaded and PostgreSQL and Redis on
the same machine. "Served well" means no failed request and 95 of 100 answers within a second.

| CPU for the backend | Students at once | Requests per second | Half within | 95% within |
|---|---|---|---|---|
| One core | 100 | 74 | 6 ms | 152 ms |
| One core | 150 | 88 | 232 ms | 825 ms |
| A tenth of a core, like Render's free plan | 10 | 8 | 94 ms | 201 ms |

At 200 students on one core, and at 20 on a tenth of one, 95% took more than a second. These two
were run with an empty timetable, which is lighter. No request failed and memory stayed at about
150 MB (without the search index, which only the AI answers use), so the processor is the limit. The live server also waits for Supabase over the network, so
expect it to be slower than this.

## On Render

Render's own load balancer spreads requests, so nginx is not needed there. On a paid instance type:

1. Set `AURA_SHARED_RATE_LIMIT` to `"true"` in [render.yaml](../render.yaml).
2. Change `plan` and add `numInstances: 2`, or a `scaling` block to follow the load.
3. Check the database connection limit as above.
