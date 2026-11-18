"""Contract checks for the production ASGI entry points."""
import os
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient

from api.middleware.public_api import create_public_api


def test_production_registration_and_warmup():
    # Production route registration happens at import time. Use a fresh
    # interpreter so a dev configuration loaded by another test cannot leak in.
    code = """
from unittest.mock import patch
from fastapi.testclient import TestClient
from api import api, app
for application in (api.app, app.app):
    client = TestClient(application)
    for path in ("/docs", "/redoc", "/openapi.json", "/metrics"):
        assert client.get(path).status_code == 404, path
    assert client.get("/health").status_code == 200
with patch.object(api, "warm_aura_in_background") as warm, \\
     patch("pipeline.timetable.notifier.start_scheduler"), \\
     patch("pipeline.timetable.notifier.stop_scheduler"), TestClient(api.app):
    warm.assert_called_once_with()
"""
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ, ENV="production", PROD_FRONTEND_ORIGIN="https://example.test",
               INTERNAL_JWT_SECRET="test-only-internal", INTERNAL_RESOLVE_SECRET="test-only-resolve",
               REDIS_URL="redis://localhost:1/0", AURA_CALENDAR_SYNC_ENABLED="false",
               AURA_WARMUP="1", PYTHON_DOTENV_DISABLED="1", PYTHONPATH="server:server/rag")
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True, timeout=30)


def test_burst_uses_peer_bucket_and_health_stays_available(monkeypatch):
    monkeypatch.setenv("AURA_IP_REQUESTS_PER_MINUTE", "1")
    app = create_public_api()

    @app.get("/status")
    @app.get("/health")
    def status():
        return {"ok": True}

    first = TestClient(app, client=("192.0.2.1", 1000))
    other = TestClient(app, client=("192.0.2.2", 1000))
    assert first.get("/status").status_code == 200
    response = first.get("/status")
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0
    assert response.headers["X-Aura-Shed-By"] == "backend"
    assert other.get("/status").status_code == 200
    assert first.get("/health").status_code == 200
