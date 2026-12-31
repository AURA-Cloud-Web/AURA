import asyncio
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import database_startup as startup


def test_transient_outage_keeps_only_liveness_and_then_recovers(monkeypatch):
    boot = startup.DatabaseStartup()
    app = FastAPI()
    app.add_middleware(startup.StartupGate, bootstrap=boot)
    app.get("/health")(lambda: {"status": "online"})
    app.get("/health/ready")(lambda: {"status": "ready"})
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.get("/health/ready").status_code == 503
    assert client.post("/chat").status_code == 503
    prepare = Mock(side_effect=[startup.migrate.DatabaseUnavailable(), None])
    monkeypatch.setattr(startup, "prepare", prepare)
    started = AsyncMock()
    with monkeypatch.context() as patch:
        patch.setattr(asyncio, "sleep", AsyncMock())
        asyncio.run(boot.start(started))
    assert prepare.call_count == 2
    started.assert_awaited_once()
    assert client.get("/health/ready").status_code == 200


def test_failed_sql_stays_unready_without_replaying(monkeypatch):
    boot = startup.DatabaseStartup()
    prepare = Mock(side_effect=RuntimeError("bad SQL"))
    monkeypatch.setattr(startup, "prepare", prepare)
    started = AsyncMock()
    asyncio.run(boot.start(started))
    assert not boot.ready
    prepare.assert_called_once()
    started.assert_not_awaited()


def test_service_failure_stays_unready_without_replaying_preparation(monkeypatch, caplog):
    boot = startup.DatabaseStartup()
    prepare = Mock()
    monkeypatch.setattr(startup, "prepare", prepare)
    started = AsyncMock(side_effect=RuntimeError("warmup failed"))
    asyncio.run(boot.start(started))
    assert not boot.ready
    prepare.assert_called_once()
    started.assert_awaited_once()
    assert "Service initialization failed" in caplog.text
