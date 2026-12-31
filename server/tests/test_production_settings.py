"""The settings of the live service are documented, and none of them switches a protection off."""

import re
from pathlib import Path

import pytest
import yaml

from pipeline.retrieval.bm25_retriever import access_filter_off

ROOT = Path(__file__).resolve().parents[2]


def live_settings():
    (service,) = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))["services"]
    image = (ROOT / "server/Dockerfile.render").read_text(encoding="utf-8")
    block = image[image.index("ENV PYTHONUNBUFFERED"):image.index("EXPOSE")]
    return {s["key"] for s in service["envVars"]} | set(re.findall(r"^\s+([A-Z_0-9]+)=", block, re.MULTILINE))


def test_every_live_setting_is_in_an_example_file():
    known = set()
    for name in ("server/rag/.env.example", "aura/.env.example"):
        known |= set(re.findall(r"^#? ?([A-Z][A-Z_0-9]+)=", (ROOT / name).read_text(encoding="utf-8"), re.MULTILINE))
    of_the_host = {"PORT", "HOME", "PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED"}
    assert live_settings() - known - of_the_host == set()


@pytest.mark.parametrize("name", ["DISABLE_DLS_FILTER", "DISABLE_PINECONE_DLS_FILTER"])
def test_the_access_filter_cannot_be_switched_off_in_production(monkeypatch, name):
    from api.app import _validate_production_config

    for key in ("PROD_FRONTEND_ORIGIN", "INTERNAL_JWT_SECRET", "INTERNAL_RESOLVE_SECRET", "REDIS_URL"):
        monkeypatch.setenv(key, "set")
    monkeypatch.setenv("ENV", "production")
    _validate_production_config()
    monkeypatch.setenv(name, "true")
    assert not access_filter_off()
    with pytest.raises(RuntimeError, match=name):
        _validate_production_config()
    monkeypatch.setenv("ENV", "development")
    assert access_filter_off()


def test_the_small_index_is_the_default(monkeypatch, tmp_path):
    from pipeline.retrieval.bm25_retriever import BM25Retriever

    monkeypatch.delenv("AURA_COMPACT_BM25", raising=False)
    path = tmp_path / "metadata.json"
    path.write_text('[{"chunk_id": "a", "text": "Library opening hours"}]', encoding="utf-8")
    assert BM25Retriever(str(path))._compact
