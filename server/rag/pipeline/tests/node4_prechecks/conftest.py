from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from pipeline.input_processing import InputProcessor
from pipeline.prechecks import PreCheckRequest, run_prechecks

FIXED_NOW = datetime(2026, 12, 17, 10, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
AUTH = {"erp_id": "student_001", "name": "Meet", "role": "student"}
THREAD = "thread_001"
_DEFAULT_IDENTITY = object()


def make_task(**overrides):
    values = {
        "task_id": "task_101",
        "erp_id": "student_001",
        "thread_id": THREAD,
        "status": "WAITING_FOR_CONFIRMATION",
        "current_revision": 1,
        "plan_hash": "current-plan-hash",
        "expires_at": (FIXED_NOW + timedelta(minutes=5)).isoformat(),
        "objective": "move IT314 event to 2026-12-18 at 11:00",
        "current_plan": "move IT314 event to 2026-12-18 at 11:00",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def assess(query, *, processed=None, identity=_DEFAULT_IDENTITY, **kwargs):
    processed = processed if processed is not None else InputProcessor().process({"query": query})
    values = {"thread_id": THREAD, "now": FIXED_NOW}
    values.update(kwargs)
    request = PreCheckRequest(query=query, processed_query=processed,
                              identity=AUTH if identity is _DEFAULT_IDENTITY else identity, **values)
    return run_prechecks(request)


@pytest.fixture
def fixed_now():
    return FIXED_NOW


@pytest.fixture
def authenticated_user():
    return AUTH


@pytest.fixture
def pending_task():
    return make_task()


@pytest.fixture
def process_query():
    return lambda query: InputProcessor().process({"query": query})


@pytest.fixture
def evaluate():
    return assess
