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


def test_baseline_workflow_requires_approval_and_verified_ingestion_artifact():
    config = workflow("evaluate-corpus.yml")
    job = config["jobs"]["baseline"]
    steps = job["steps"]
    approval = next(step for step in steps if step.get("name") == "Check explicit quota approval")
    assert "RUN_BASELINE_180_TURNS" in approval["run"]
    assert "RUN_BASELINE_SMOKE_3_TURNS" in approval["run"]
    assert approval["env"]["SMOKE_ONLY"] == "${{ inputs.smoke_only }}"
    assert job["env"]["GROQ_MODEL"] == "openai/gpt-oss-120b"
    assert job["env"]["AURA_UNICODE_CITATIONS"] == "true"
    assert job["env"]["AURA_UNIFIED_PLANNER"] == "true"
    assert job["env"]["RERANKER_MODE"] == "pinecone"
    download = next(step for step in steps if step.get("uses", "").startswith("actions/download-artifact@"))
    assert download["with"]["name"] == "ingested-corpus"
    assert download["with"]["run-id"] == "${{ inputs.ingestion_run_id }}"
    assert job["env"]["PINECONE_EMBED_DIMENSION"] == "768"
    assert job["env"]["AURA_CORPUS_VERSION"] == "1"
    assert job["env"]["LLM_PROVIDER_ORDER"] == "groq"
    assert config["concurrency"]["cancel-in-progress"] is False
    caller = workflow("ci.yml")["jobs"]["baseline"]
    assert caller["with"]["smoke_only"] == "${{ inputs.baseline_smoke_only }}"
    assert caller["with"]["resume_run_id"] == "${{ inputs.baseline_resume_run_id }}"
    assert "inputs.check == 'baseline'" in caller["if"]
    assert caller["permissions"]["actions"] == "read"


def test_baseline_validation_receives_no_secrets_and_skips_live_work_without_approval():
    config = workflow("evaluate-corpus.yml")
    assert "secrets." not in json.dumps(config["jobs"]["validate"])
    assert config["jobs"]["baseline"]["if"] == "inputs.approval != ''"
    assert config["jobs"]["baseline"]["needs"] == "validate"
    inputs = config.get("on", config.get(True))
    for trigger in inputs.values():
        assert trigger["inputs"]["approval"]["default"] == ""
        assert trigger["inputs"]["smoke_only"]["default"] is False
    caller = workflow("ci.yml")
    assert all("inputs.baseline_approval != ''" in value for value in caller["jobs"]["baseline"]["secrets"].values())
    assert len(caller.get("on", caller.get(True))["workflow_dispatch"]["inputs"]) <= 10


def test_baseline_checkpoint_download_is_separate_from_ingestion_and_always_uploaded():
    job = workflow("evaluate-corpus.yml")["jobs"]["baseline"]
    resume = next(step for step in job["steps"] if step.get("with", {}).get("name") == "corpus-baseline"
                  and step.get("uses", "").startswith("actions/download-artifact@"))
    assert resume["if"] == "inputs.resume_run_id != ''"
    assert resume["with"]["path"] == "phase2-resume/"
    assert resume["with"]["run-id"] == "${{ inputs.resume_run_id }}"
    upload = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert upload["if"] == "always()"
    run = next(step for step in job["steps"] if step.get("name", "").startswith("Run the approved"))
    assert "--resume phase2-resume/baseline.json" in run["run"]
    assert run["timeout-minutes"] < job["timeout-minutes"]
