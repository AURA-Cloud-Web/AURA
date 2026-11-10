import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def workflow(name):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))


def test_ingestion_defaults_to_dry_run_and_keeps_secrets_out_of_preparation():
    config = workflow("ingest-corpus.yml")
    triggers = config.get("on", config.get(True))
    assert set(triggers) == {"workflow_dispatch", "workflow_call"}
    for trigger in triggers.values():
        assert trigger["inputs"]["dry_run"]["default"] is True
    assert config["permissions"] == {"contents": "read"}
    prepare = config["jobs"]["prepare"]
    assert "secrets." not in json.dumps(prepare)
    assert prepare["env"]["PYTHON_DOTENV_DISABLED"] == "1"
    assert prepare["env"]["AURA_HIERARCHICAL_CHUNK_IDS"] == "true"
    assert "scripts/execute_ingestion.py" not in json.dumps(prepare)
    assert "ingestion_report.py" in json.dumps(prepare)
    ingest = config["jobs"]["ingest"]
    assert ingest["if"] == "inputs.dry_run == false"
    assert ingest["needs"] == "prepare"
    assert ingest["env"]["PINECONE_API_KEY"] == "${{ secrets.PINECONE_API_KEY }}"
    assert ingest["env"]["PINECONE_INDEX_HOST"] == "${{ secrets.PINECONE_INDEX_HOST }}"
    assert "--approval" in json.dumps(ingest)
    assert config["concurrency"]["cancel-in-progress"] is False


def test_existing_dispatch_entry_selects_corpus_without_exposing_secrets_in_dry_run():
    config = workflow("ci.yml")
    inputs = config.get("on", config.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["corpus_dry_run"]["default"] is True
    assert inputs["check"]["default"] == "phase1"
    corpus = config["jobs"]["corpus"]
    assert corpus["uses"] == "./.github/workflows/ingest-corpus.yml"
    assert "inputs.check == 'corpus'" in corpus["if"]
    assert corpus["with"]["dry_run"] == "${{ inputs.corpus_dry_run }}"
    assert all("inputs.corpus_dry_run == false" in value for value in corpus["secrets"].values())
