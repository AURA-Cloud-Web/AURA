# Shared FastAPI dependencies (lazy AURA init, speech/chat concurrency).
import asyncio
import logging
import os
import threading

logger = logging.getLogger(__name__)

_aura = None
_aura_lock = threading.Lock()

# Serialize Whisper jobs — concurrent ffmpeg/transcription is expensive.
speech_queue_lock = asyncio.Semaphore(1)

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


async def warm_aura() -> None:
    # Wait before accepting requests while keeping graph construction off the event loop.
    try:
        await asyncio.to_thread(get_aura)
        logger.info("[deps] AURA warm-up complete.")
    except Exception as exc:
        logger.warning("[deps] AURA warm-up failed (will lazy-init on first /chat): %s", exc)
