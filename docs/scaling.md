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

## On Render

Render's own load balancer spreads requests, so nginx is not needed there. On a paid instance type:

1. Set `AURA_SHARED_RATE_LIMIT` to `"true"` in [render.yaml](../render.yaml).
2. Change `plan` and add `numInstances: 2`, or a `scaling` block to follow the load.
3. Check the database connection limit as above.
