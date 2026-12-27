"""Limits and start-up when more than one backend process runs."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import uuid

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import make_dsn, parse_dsn
import pytest
from fastapi.testclient import TestClient

from api.middleware import public_api
from api.middleware.public_api import create_public_api
from pipeline import rate_limiter, redis_client


class FakeRedis:
    """One Redis seen by every app in the test."""

    def __init__(self):
        self.counts = {}

    def increment(self, key, ttl_seconds):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]


def make_server():
    app = create_public_api()
    app.add_api_route("/status", lambda: {"ok": True})
    return TestClient(app, client=("192.0.2.1", 1000))


@pytest.fixture
def limit_of_four(monkeypatch):
    monkeypatch.setenv("AURA_IP_REQUESTS_PER_MINUTE", "4")
    monkeypatch.setattr(public_api.time, "time", lambda: 1_800_000_030.0)  # half past a minute
    monkeypatch.setattr(public_api.time, "monotonic", lambda: 1000.0)


def test_servers_share_one_limit(limit_of_four, monkeypatch):
    fake = FakeRedis()
    monkeypatch.setenv("AURA_SHARED_RATE_LIMIT", "true")
    monkeypatch.setattr(redis_client, "increment", fake.increment)
    servers = [make_server(), make_server()]
    answers = [servers[n % 2].get("/status") for n in range(6)]
    assert [answer.status_code for answer in answers] == [200] * 4 + [429] * 2
    assert answers[-1].headers["Retry-After"] == "30"
    assert "192.0.2.1" not in "".join(fake.counts)


def test_each_server_still_limits_when_redis_is_down(limit_of_four, monkeypatch):
    monkeypatch.setenv("AURA_SHARED_RATE_LIMIT", "true")
    monkeypatch.setattr(redis_client, "increment", lambda *a, **k: None)
    server = make_server()
    assert [server.get("/status").status_code for _ in range(5)] == [200] * 4 + [429]


def test_one_server_makes_no_redis_call(limit_of_four, monkeypatch):
    monkeypatch.delenv("AURA_SHARED_RATE_LIMIT", raising=False)
    monkeypatch.setattr(redis_client, "increment", lambda *a, **k: pytest.fail("no network call needed"))
    assert make_server().get("/status").status_code == 200


def test_guests_cannot_use_up_the_shared_allowance(monkeypatch):
    monkeypatch.setenv("AURA_PLATFORM_DAILY_CAP", "10")
    monkeypatch.setenv("AURA_GUEST_DAILY_SHARE", "50")
    monkeypatch.setattr("pipeline.inference_router.InferenceRouter.platform_key_count", staticmethod(lambda: 1))
    rate_limiter.reset_store_for_tests()
    try:
        # One person clearing the guest cookie before each question.
        for visit in range(5):
            rate_limiter.question_reservation(f"GUEST-{visit}", "guest", 0).reserve()
        with pytest.raises(rate_limiter.QuotaExceeded) as refused:
            rate_limiter.question_reservation("GUEST-6", "guest", 0).reserve()
        assert refused.value.platform and refused.value.limit == 5
        rate_limiter.question_reservation("s@dau.ac.in", "student", 0).reserve()
        assert rate_limiter.platform_quota()["remaining"] == 4
        # A failed question gives its place back to the next guest.
        monkeypatch.setenv("AURA_GUEST_DAILY_SHARE", "60")
        reservation = rate_limiter.question_reservation("GUEST-7", "guest", 0)
        reservation.reserve()
        reservation.refund()
        rate_limiter.question_reservation("GUEST-8", "guest", 0).reserve()
    finally:
        rate_limiter.reset_store_for_tests()


def test_without_the_setting_guests_have_no_separate_cap(monkeypatch):
    monkeypatch.delenv("AURA_GUEST_DAILY_SHARE", raising=False)
    assert rate_limiter.GUEST_BUCKET not in rate_limiter.question_reservation("GUEST-1", "guest", 0).buckets


def test_servers_that_start_together_migrate_once():
    dsn = os.getenv("AURA_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Requires a disposable Postgres service (AURA_TEST_POSTGRES_DSN)")
    name = "start_" + uuid.uuid4().hex[:12]
    admin = psycopg2.connect(dsn)
    admin.autocommit = True
    admin.cursor().execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    server = Path(__file__).resolve().parents[1]
    env = {**os.environ, "AUTH_DB_URL": make_dsn(**{**parse_dsn(dsn), "dbname": name}), "PYTHON_DOTENV_DISABLED": "1"}
    try:
        def start(_):
            return subprocess.run([sys.executable, "db/migrate.py"], cwd=server, env=env,
                                  capture_output=True, text=True, timeout=60)
        with ThreadPoolExecutor(4) as pool:
            runs = list(pool.map(start, range(4)))
        assert [run.returncode for run in runs] == [0] * 4, "\n".join(run.stdout + run.stderr for run in runs)
        assert sum("already applied" in run.stdout for run in runs) == 3
    finally:
        admin.cursor().execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()
