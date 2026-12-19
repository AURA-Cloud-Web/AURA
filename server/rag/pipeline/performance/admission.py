"""Process-local limits for existing synchronous provider and retrieval work."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
import os
import time
from threading import BoundedSemaphore, Lock

from pipeline.model_call_budget import _limit, in_chat_request, remaining_seconds
from pipeline.performance.profiling import track

_lock = Lock()
_provider_slots: dict[str, BoundedSemaphore] = {}
_provider_waiters: dict[str, int] = {}
_dense_executor = None
_dense_slots = None


def provider_slot(provider):
    with _lock:
        slot = _provider_slots.get(provider)
        if slot is None:
            slot = BoundedSemaphore(_limit(f"LLM_{provider.upper()}_MAX_ACTIVE", 16))
            _provider_slots[provider] = slot
        if slot.acquire(blocking=False):
            return slot
        if not in_chat_request():
            return None
        waiting = _provider_waiters.get(provider, 0)
        if waiting >= _limit("AURA_PROVIDER_MAX_WAITERS", 16):
            return None
        _provider_waiters[provider] = waiting + 1
    try:
        expires = time.monotonic() + _limit("AURA_PROVIDER_WAIT_MS", 50) / 1000
        with track("provider_queue_wait"):
            while True:
                timeout = min(expires - time.monotonic(), remaining_seconds())
                if timeout <= 0:
                    return None
                if slot.acquire(timeout=min(timeout, .02)):
                    return slot
    finally:
        with _lock:
            _provider_waiters[provider] -= 1


def submit_dense(fn, *args):
    """Only submit work when a worker is available. The caller may run inline."""
    global _dense_executor, _dense_slots
    with _lock:
        if _dense_executor is None:
            size = _limit("AURA_DENSE_WORKERS", 8)
            _dense_executor = ThreadPoolExecutor(max_workers=size, thread_name_prefix="aura-dense")
            _dense_slots = BoundedSemaphore(size)
    if not _dense_slots.acquire(blocking=False):
        return None
    try:
        future = _dense_executor.submit(copy_context().run, fn, *args)
    except BaseException:
        _dense_slots.release()
        raise
    future.add_done_callback(lambda _: _dense_slots.release())
    return future

@contextmanager
def overlap_dense(fn, *args, enabled=True):
    parallel = enabled and in_chat_request() and os.getenv("AURA_PARALLEL_DENSE", "true").lower() == "true"
    future = submit_dense(fn, *args) if parallel else None

    def result():
        seconds = remaining_seconds()
        if future is None:
            return fn(*args)
        with track("dense_join_wait"):
            return future.result(timeout=seconds)

    try:
        yield result
    finally:
        if future is not None:
            future.cancel()
