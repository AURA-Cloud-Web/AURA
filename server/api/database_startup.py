"""Render startup. Keep liveness available until schema and seeds are ready."""
import asyncio
import logging
import os

from starlette.responses import JSONResponse

from db import migrate

logger = logging.getLogger(__name__)


def prepare():
    try:
        migrate.run(os.environ["AUTH_DB_URL"])
    except SystemExit as exc:
        raise RuntimeError("Database migration failed") from exc
    from db.seeds import seed_timetable
    seed_timetable.seed()
    if os.getenv("AURA_CAMPUS_PULSE_ENABLED") == "true":
        from db.seeds import seed_campus_entities
        seed_campus_entities.seed()


class DatabaseStartup:
    def __init__(self):
        self.ready = False
        self.task = None

    async def start(self, on_ready):
        # Only failures opening the migration connection are retryable.
        while True:
            try:
                await asyncio.to_thread(prepare)
            except migrate.DatabaseUnavailable:
                logger.warning("Database not yet reachable. Retrying startup in 30 seconds.")
                await asyncio.sleep(30)
                continue
            except Exception:
                logger.exception("Startup blocked. Check migrations and seed data before redeploying.")
                return
            break
        try:
            await on_ready()
        except Exception:
            logger.exception("Service initialization failed after database preparation.")
            return
        self.ready = True

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


class StartupGate:
    def __init__(self, app, bootstrap):
        self.app = app
        self.bootstrap = bootstrap

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not self.bootstrap.ready and scope["path"] != "/health":
            response = JSONResponse({"status": "starting"}, status_code=503, headers={"Retry-After": "30"})
            return await response(scope, receive, send)
        if scope["type"] == "websocket" and not self.bootstrap.ready:
            return await send({"type": "websocket.close", "code": 1013})
        await self.app(scope, receive, send)
