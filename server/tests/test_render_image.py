"""Render build layout and the citation endpoint's real source-file contract."""

import os
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
import yaml

from api import api as production_api
from api.auth import Identity, require_identity


def test_render_build_uses_repo_root():
    root = Path(__file__).resolve().parents[2]
    if not (root / "render.yaml").is_file():
        pytest.skip("Build metadata is checked from the checkout, not copied into the image")
    service = yaml.safe_load((root / "render.yaml").read_text(encoding="utf-8"))["services"][0]
    assert service["dockerContext"] == "."
    assert {"server/**", "data/**", ".dockerignore", "render.yaml"} <= set(service["buildFilter"]["paths"])
    dockerfile = (root / service["dockerfilePath"]).read_text(encoding="utf-8")
    assert "COPY server/ /app/server/" in dockerfile
    assert "COPY data/ /app/data/" in dockerfile
    assert "COPY server/requirements-lite.lock.txt ./requirements-lite.lock.txt" in dockerfile
    platform_keys = {entry["key"] for entry in service["envVars"]}
    assert "GROQ_API_KEY" in platform_keys
    assert "GEMINI_API_KEY" not in platform_keys
    assert next(entry["value"] for entry in service["envVars"] if entry["key"] == "GROQ_MODEL") == "openai/gpt-oss-120b"
    assert next(entry["value"] for entry in service["envVars"] if entry["key"] == "AURA_UNICODE_CITATIONS") == "true"


@pytest.mark.parametrize("prefix", ["", "data/"])
def test_document_endpoint_reads_packaged_corpus(prefix):
    root = Path(__file__).resolve().parents[2]
    assert production_api.DATA_ROOT == (root / "data").resolve()
    if os.environ.get("AURA_TEST_RENDER_IMAGE") == "1":
        assert production_api.DATA_ROOT == Path("/app/data")
    path = "careers/careers_current_position.md"
    expected = (production_api.DATA_ROOT / path).read_text(encoding="utf-8")
    app = production_api.app
    app.dependency_overrides[require_identity] = lambda: Identity("GUEST", "guest")
    try:
        response = TestClient(app).get(f"/documents/{prefix}{path}")
    finally:
        app.dependency_overrides.pop(require_identity, None)
    assert response.status_code == 200
    assert response.json() == {
        "path": path, "content": expected, "total_lines": expected.count("\n") + 1,
    }
