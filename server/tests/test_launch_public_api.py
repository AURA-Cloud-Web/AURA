"""Contract checks for the production ASGI entry points."""
import os
from pathlib import Path
import subprocess
import sys
import time

import jwt
from fastapi.testclient import TestClient

from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
from api.middleware.public_api import create_public_api


def test_production_registration_and_warmup():
    # Production route registration happens at import time. Use a fresh
    # interpreter so a dev configuration loaded by another test cannot leak in.
    code = """
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient
from api import api, app, deps
for application in (api.app, app.app):
    graph = object()
    build = Mock(return_value=graph)
    module = SimpleNamespace(AuraChatGraph=build)
    with patch.object(deps, "_aura", None), \\
         patch.dict(sys.modules, {"pipeline.aura_chat_graph": module}), \\
         patch("pipeline.timetable.notifier.start_scheduler"), \\
         patch("pipeline.timetable.notifier.stop_scheduler"), TestClient(application) as client:
        build.assert_called_once_with()
        assert deps.get_aura().chatbot is graph
        build.assert_called_once_with()
        for path in ("/docs", "/redoc", "/openapi.json", "/metrics"):
            assert client.get(path).status_code == 404, path
        assert client.get("/health").status_code == 200
        for origin in ("https://example.test", "http://localhost:3000", "https://example.test.invalid"):
            result = client.options("/chat", headers={"Origin": origin, "Access-Control-Request-Method": "POST"})
            expected = origin if origin == "https://example.test" else None
            assert result.headers.get("access-control-allow-origin") == expected

with patch.dict(os.environ, {"AURA_WARMUP": "0"}), patch.object(deps, "_aura", None), TestClient(app.app):
    assert deps._aura is None

graph = object()
build = Mock(side_effect=[RuntimeError("test graph setup error"), graph])
with patch.object(deps, "_aura", None), \\
     patch.dict(sys.modules, {"pipeline.aura_chat_graph": SimpleNamespace(AuraChatGraph=build)}), \\
     TestClient(app.app) as client:
    assert client.get("/health").status_code == 200
    assert deps._aura is None
    assert deps.get_aura().chatbot is graph
    assert build.call_count == 2
"""
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ, ENV="production", PROD_FRONTEND_ORIGIN="https://example.test",
               INTERNAL_JWT_SECRET="test-only-internal", INTERNAL_RESOLVE_SECRET="test-only-resolve",
               REDIS_URL="redis://localhost:1/0", AURA_CALENDAR_SYNC_ENABLED="false",
               AURA_WARMUP="1", PYTHON_DOTENV_DISABLED="1",
               PYTHONPATH=os.pathsep.join((str(root / "server"), str(root / "server/rag"))))
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True, timeout=60)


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


def _token(erp_id, secret="test-only-internal"):
    claims = {"erpId": erp_id, "role": "student", "iss": INTERNAL_JWT_ISSUER,
              "aud": INTERNAL_JWT_AUDIENCE, "exp": int(time.time()) + 60}
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def test_signed_requests_behind_one_proxy_use_identity_buckets(monkeypatch):
    monkeypatch.setenv("AURA_IP_REQUESTS_PER_MINUTE", "1")
    monkeypatch.setenv("INTERNAL_JWT_SECRET", "test-only-internal")
    monkeypatch.setenv("INTERNAL_RESOLVE_SECRET", "test-only-resolve")
    app = create_public_api()

    @app.get("/status")
    def status():
        return {"ok": True}

    proxy = TestClient(app, client=("10.0.0.1", 1000))

    def get(**headers):
        return proxy.get("/status", headers=headers).status_code

    assert get(Authorization=f"Bearer {_token('A')}") == 200
    assert get(Authorization=f"Bearer {_token('A')}") == 429
    assert get(Authorization=f"Bearer {_token('B')}") == 200
    # A token that does not verify falls back to the shared peer bucket.
    assert get(Authorization=f"Bearer {_token('C', secret='wrong')}") == 200
    assert get(Authorization="Bearer forged") == 429
    for _ in range(3):
        assert get(**{"X-Internal-Secret": "test-only-resolve"}) == 200
    assert get(**{"X-Internal-Secret": "wrong"}) == 429


def test_exact_origins_only_in_production(monkeypatch):
    import pytest
    from api.middleware.public_api import cors_origins

    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("PROD_FRONTEND_ORIGIN", "https://site.test/")
    monkeypatch.setenv("AURA_EXTRA_CORS_ORIGINS", "https://other.test, https://site.test")
    assert cors_origins() == ["https://site.test", "https://other.test"]
    for bad in ("*", "https://*.test", "http://site.test", "https://user@site.test", "https://site.test/path",
                "https://site.test:bad", "https://localhost", "https://site.test?next=foo", "null", ""):
        monkeypatch.setenv("PROD_FRONTEND_ORIGIN", bad)
        with pytest.raises(RuntimeError):
            cors_origins()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("AURA_ENV", raising=False)
    assert "http://localhost:3000" in cors_origins()
