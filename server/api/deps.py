# Shared FastAPI dependencies (lazy AURA init, speech/chat concurrency).
import asyncio
from contextlib import asynccontextmanager
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

_aura = None
_aura_lock = threading.Lock()

# Serialize Whisper jobs — concurrent ffmpeg/transcription is expensive.
speech_queue_lock = asyncio.Semaphore(3 if os.getenv("SPEECH_PROVIDER", "").strip().lower() == "groq" else 1)


@asynccontextmanager
async def speech_slot(identity):
    """Keep local transcription serial and bound hosted work and queue waits."""
    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool
    from pipeline.rate_limiter import QuotaExceeded, QuotaReservation

    try:
        await asyncio.wait_for(speech_queue_lock.acquire(), timeout=3)
    except TimeoutError as exc:
        raise HTTPException(503, "Voice input is busy. Try again shortly.", headers={"Retry-After": "3"}) from exc
    try:
        key = "voice:" + identity.erp_id
        reservation = QuotaReservation(key, {key: 30})
        try:
            await run_in_threadpool(reservation.reserve)
        except QuotaExceeded as exc:
            raise HTTPException(429, "Daily voice input limit reached. You can still type your question.") from exc
        yield
    finally:
        speech_queue_lock.release()


# Cap concurrent RAG/LLM asks so a burst of authenticated users cannot pin
# every worker on long-running inference. Override via CHAT_CONCURRENCY.
# Size this to what ONE api replica should push at the vLLM pool: roughly
# (pool's real concurrent-sequence capacity / number of api replicas). Too high
# just converts queueing here into 429 storms at vLLM; scale out with more
# replicas rather than a giant per-process limit.
_chat_limit = max(1, int(os.getenv("CHAT_CONCURRENCY", "4")))
chat_queue_lock = asyncio.Semaphore(_chat_limit)

# Load-shedding budget: how long a request may WAIT for a concurrency slot
# before it's rejected with a retryable 503 instead of queueing unbounded. Under
# a 1000-user burst the semaphore's waiter queue would otherwise grow without
# bound — every waiter pinning a socket + request buffers — until the event loop
# starves or the process OOMs. A bounded wait turns overload into fast, honest
# backpressure the client can retry. Tune with CHAT_QUEUE_WAIT_TIMEOUT.
CHAT_QUEUE_WAIT_TIMEOUT = float(os.getenv("CHAT_QUEUE_WAIT_TIMEOUT", "8"))

# Seconds the client is told to wait before retrying a shed ask. Kept in one
# place so the 503 header, the JSON body, and the edge's matching Retry-After
# stay aligned.
CHAT_RETRY_AFTER_SECONDS = 5


def get_aura():
    # Keep graph construction out of module import so startup controls when it runs.
    global _aura
    if _aura is None:
        with _aura_lock:
            if _aura is None:
                from rag import AURA  # noqa: PLC0415 — deferred heavy import
                aura = AURA()
                # The wrapper is lazy. Build the graph before publishing it to
                # other threads so warm-up and the first request share one graph.
                _ = aura.chatbot
                _aura = aura
    return _aura


_RETRY_WARMUP_SECONDS = 30
_next_warmup = 0.0


def is_ready() -> bool:
    """True once the chat graph is built. After a failed start, tries again now and then."""
    global _next_warmup
    if _aura is not None or os.getenv("AURA_WARMUP", "1") == "0":
        return True
    now = time.monotonic()
    if now >= _next_warmup:
        _next_warmup = now + _RETRY_WARMUP_SECONDS

        def retry():
            try:
                get_aura()
            except Exception as exc:
                logger.error("[deps] AURA is not ready: %s", exc)

        threading.Thread(target=retry, name="aura-warmup", daemon=True).start()
    return False


async def warm_aura() -> None:
    # Wait before accepting requests while keeping graph construction off the event loop.
    try:
        await asyncio.to_thread(get_aura)
        logger.info("[deps] AURA warm-up complete.")
    except Exception as exc:
        logger.warning("[deps] AURA warm-up failed (will lazy-init on first /chat): %s", exc)


def start_background_services() -> None:
    """Initialize startup job recovery, push notifications, and Google Calendar workers."""
    from api import egress

    egress.watch()

    from pipeline.google_calendar import calendar_sync_enabled, validate_calendar_configuration
    from pipeline.google_calendar.scheduler import start_scheduler as gcal_start, scheduler_enabled
    from pipeline.timetable.notifier import start_scheduler as timetable_start

    if calendar_sync_enabled():
        diag = validate_calendar_configuration()
        for warn in diag.get("warnings", []):
            logger.warning("[calendar] %s", warn)
        for err in diag.get("errors", []):
            logger.error("[calendar] %s", err)
        try:
            from pipeline.google_calendar.sync_status import recover_stale_jobs

            recovered = recover_stale_jobs()
            if recovered:
                logger.warning("[calendar] Recovered %d stale sync job(s) on startup.", recovered)
        except Exception as exc:
            logger.warning("[calendar] Startup stale-job recovery skipped: %s", exc)

    if scheduler_enabled():
        timetable_start()
        if calendar_sync_enabled():
            try:
                gcal_start()
            except Exception as gcal_exc:
                logger.warning(
                    "Google Calendar scheduler could not start (calendar integration may not be configured): %s",
                    gcal_exc,
                )
        try:
            from pipeline.timetable.goal_monitor import start_goal_monitor

            start_goal_monitor()
        except Exception as gm_exc:
            logger.warning("Phase 3 goal monitor could not start: %s", gm_exc)
        from pipeline import log_retention

        log_retention.start()
    else:
        logger.info("[deps] Background schedulers disabled via AURA_SCHEDULER_ENABLED.")


def stop_background_services() -> None:
    """Gracefully stop schedulers, retry workers, and background sync executors.

    The host stops this process soon after asking it to end, so the quick steps go first
    and waiting for calendar syncs comes last.
    """
    try:
        from api import error_tracking
        from pipeline import log_retention

        log_retention.stop()
        # The next write may be seconds away, and errors just before a stop matter most.
        error_tracking.tracker.write()
    except Exception:
        logger.warning("Error saving the last error reports.", exc_info=True)

    try:
        from pipeline.timetable.notifier import stop_scheduler as timetable_stop

        timetable_stop()
    except Exception:
        logger.warning("Error stopping timetable notification scheduler.", exc_info=True)

    try:
        from pipeline.google_calendar.scheduler import stop_scheduler as gcal_stop

        gcal_stop()
    except Exception:
        logger.warning("Error stopping Google Calendar scheduler.", exc_info=True)

    try:
        from pipeline.timetable.goal_monitor import stop_goal_monitor

        stop_goal_monitor()
    except Exception:
        logger.warning("Error stopping Phase 3 goal monitor.", exc_info=True)

    try:
        from pipeline.google_calendar.sync_job import shutdown_executor

        shutdown_executor(wait=True)
    except Exception:
        logger.warning("Error shutting down Google Calendar sync executor.", exc_info=True)
