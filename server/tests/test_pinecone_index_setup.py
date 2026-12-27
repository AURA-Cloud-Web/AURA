import copy
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import msgspec
from pinecone.models.indexes.index import IndexModel
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def setup_script(monkeypatch):
    spec = importlib.util.spec_from_file_location("setup_pinecone_index", ROOT / "scripts/setup_pinecone_index.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("PINECONE_API_KEY", "synthetic-test-credential")
    return module


def service(script, existing=False):
    payload = {"name": "aura", "schema": copy.deepcopy(script.SCHEMA),
               "deployment": copy.deepcopy(script.DEPLOYMENT), "host": "aura.invalid",
               "status": {"ready": True, "state": "Ready"}, "deletion_protection": "enabled"}
    description = msgspec.convert(payload, type=IndexModel)
    index = SimpleNamespace(describe_index_stats=Mock(return_value={"total_vector_count": 0}))
    indexes = SimpleNamespace(list=Mock(return_value=[description] if existing else []),
                              create=Mock(return_value=description), describe=Mock(return_value=description))
    client = SimpleNamespace(indexes=indexes, index=Mock(return_value=index))
    return client, Mock(return_value=client), payload


def test_preview_never_loads_sdk_or_constructs_client(setup_script, monkeypatch):
    monkeypatch.setitem(sys.modules, "pinecone", None)
    factory = Mock(side_effect=AssertionError("Must not connect"))
    result = setup_script.setup(client_factory=factory)
    assert result["schema"]["fields"]["_values"] == {"type": "dense_vector", "dimension": 768, "metric": "cosine"}
    assert result["deployment"] == {"deployment_type": "managed", "cloud": "aws", "region": "us-east-1"}
    assert not result["applied"]
    assert result["embedding_calls"] == result["vector_writes"] == 0
    factory.assert_not_called()


@pytest.mark.parametrize("missing", ["approval", "GITHUB_ACTIONS", "PYTHON_DOTENV_DISABLED", "PINECONE_API_KEY"])
def test_live_setup_requires_approval_ci_and_secret(setup_script, monkeypatch, missing):
    approval = setup_script.APPROVAL
    if missing == "approval":
        approval = ""
    else:
        monkeypatch.delenv(missing)
    factory = Mock(side_effect=AssertionError("Must not connect"))
    with pytest.raises(setup_script.SetupError):
        setup_script.setup(True, approval, factory)
    factory.assert_not_called()


def test_creates_exact_vector_index_using_current_sdk_response_model(setup_script):
    client, factory, _ = service(setup_script)
    result = setup_script.setup(True, setup_script.APPROVAL, factory)
    client.indexes.create.assert_called_once_with(name="aura", schema=setup_script.SCHEMA,
        deployment=setup_script.DEPLOYMENT, read_capacity={"mode": "OnDemand"}, deletion_protection="enabled", timeout=180)
    client.indexes.describe.assert_not_called()
    assert result["created"] and result["ready"] and result["host_available"]
    assert result["vector_count"] == result["embedding_calls"] == result["vector_writes"] == 0
    assert "aura.invalid" not in json.dumps(result)
    assert "synthetic-test-credential" not in json.dumps(result)
    assert not hasattr(client, "inference")  # Setup cannot call embedding.


def test_rerun_verifies_matching_empty_index_without_creating_or_modifying_it(setup_script):
    client, factory, _ = service(setup_script, existing=True)
    result = setup_script.setup(True, setup_script.APPROVAL, factory)
    assert not result["created"]
    client.indexes.describe.assert_called_once_with("aura")
    client.indexes.create.assert_not_called()
    assert not hasattr(client.indexes, "delete")
    assert not hasattr(client.indexes, "configure")


@pytest.mark.parametrize("change", ["dimension", "metric", "region", "document_index", "not_ready", "no_host", "occupied", "deletion_protection"])
def test_existing_wrong_or_occupied_index_is_never_changed(setup_script, change):
    client, factory, payload = service(setup_script, existing=True)
    if change in {"dimension", "metric"}:
        payload["schema"]["fields"]["_values"][change] = "wrong"
    elif change == "region":
        payload["deployment"]["region"] = "wrong"
    elif change == "document_index":
        payload["schema"] = {"fields": {"chunk_text": {"type": "string"}}}
    elif change == "not_ready":
        payload["status"]["ready"] = False
    elif change == "no_host":
        payload["host"] = None
    elif change == "deletion_protection":
        payload["deletion_protection"] = "disabled"
    else:
        client.index.return_value.describe_index_stats.return_value = {"total_vector_count": 1}
    client.indexes.describe.return_value = payload
    with pytest.raises(setup_script.SetupError):
        setup_script.setup(True, setup_script.APPROVAL, factory)
    client.indexes.create.assert_not_called()


def test_other_project_indexes_block_creation_without_printing_names(setup_script):
    client, factory, _ = service(setup_script)
    client.indexes.list.return_value = [{"name": "another-project-index"}]
    with pytest.raises(setup_script.SetupError, match="fresh project"):
        setup_script.setup(True, setup_script.APPROVAL, factory)
    client.indexes.create.assert_not_called()


def test_cli_does_not_log_provider_exception_details(setup_script, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(setup_script, "setup", Mock(side_effect=RuntimeError("sensitive-placeholder")))
    monkeypatch.setattr(sys, "argv", ["setup_pinecone_index.py", "--output", str(tmp_path / "result.json")])
    assert setup_script.main() == 1
    assert "sensitive-placeholder" not in capsys.readouterr().out
    assert not (tmp_path / "result.json").exists()


def test_workflow_default_is_credential_free_preview_with_separate_live_gate():
    workflow = yaml.safe_load((ROOT / ".github/workflows/setup-pinecone-index.yml").read_text())
    triggers = workflow.get("on", workflow.get(True))
    assert set(triggers) == {"workflow_dispatch", "workflow_call"}
    assert all(trigger["inputs"]["apply"]["default"] is False for trigger in triggers.values())
    assert "secrets." not in json.dumps(workflow["jobs"]["verify"])
    create = workflow["jobs"]["create"]
    assert create["if"] == "inputs.apply == true || inputs.inspect_only == true"
    assert create["needs"] == "verify"
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert workflow["concurrency"]["group"] == "${{ inputs.inspect_only == true && 'aura-corpus-inspection' || 'aura-corpus-ingestion' }}"
    live = next(step for step in create["steps"] if "PINECONE_API_KEY" in step.get("env", {}))
    assert live["env"]["PINECONE_API_KEY"] == "${{ secrets.PINECONE_API_KEY }}"
    assert "--apply" in live["run"] and "--approval" in live["run"]
    caller = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    assert caller["jobs"]["index-setup"]["uses"] == "./.github/workflows/setup-pinecone-index.yml"
    assert "inputs.index_setup_apply == true" in caller["jobs"]["index-setup"]["secrets"]["PINECONE_API_KEY"]
    inputs = caller.get("on", caller.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["index_setup_apply"]["default"] is False
    assert inputs["index_setup_inspect"]["default"] is False
    assert inputs["check"]["default"] == "phase1"
    assert "inputs.index_setup_inspect == true" in caller["concurrency"]["group"]
    assert caller["jobs"]["fresh-database"]["if"] == (
        "${{ !cancelled() && (needs.changes.outputs.database == 'true' || "
        "(github.event_name == 'workflow_dispatch' && inputs.index_setup_inspect != true)) }}")


def test_inspection_reports_settings_without_creation_or_host_disclosure(setup_script):
    client, factory, payload = service(setup_script, existing=True)
    payload["schema"]["fields"]["text"] = {"type": "string"}
    client.indexes.describe.return_value = payload
    result = setup_script.setup(approval=setup_script.APPROVAL, client_factory=factory, inspect_only=True)
    assert not result["applied"]
    assert result["observed"]["schema_fields"] == ["_values", "text"]
    assert result["observed"]["dimension"] == 768
    assert result["observed"]["vector_count"] == 0
    assert "aura.invalid" not in json.dumps(result)
    assert "synthetic-test-credential" not in json.dumps(result)
    client.indexes.create.assert_not_called()
    client.index.return_value.describe_index_stats.assert_called_once()


def test_inspection_can_report_in_progress_uploads_without_changing_the_index(setup_script):
    client, factory, _ = service(setup_script, existing=True)
    client.index.return_value.describe_index_stats.return_value = {"total_vector_count": 9600}
    result = setup_script.setup(approval=setup_script.APPROVAL, client_factory=factory, inspect_only=True)
    assert result["observed"]["vector_count"] == 9600
    assert not result["applied"]
    client.indexes.create.assert_not_called()


def test_real_sdk_serializes_the_reserved_vector_creation_request(setup_script, monkeypatch):
    from pinecone import Pinecone
    client, _, payload = service(setup_script)
    sdk = Pinecone(api_key="synthetic-test-credential")
    try:
        indexes = sdk.indexes
        monkeypatch.setattr(indexes, "list", Mock(return_value=[]))
        post = Mock(return_value=SimpleNamespace(content=json.dumps(payload).encode()))
        monkeypatch.setattr(indexes._http, "post", post)
        monkeypatch.setattr(indexes, "_poll_until_ready", Mock(return_value=msgspec.convert(payload, type=IndexModel)))
        monkeypatch.setattr(sdk, "index", client.index)
        result = setup_script.setup(True, setup_script.APPROVAL, Mock(return_value=sdk))
        request = json.loads(post.call_args.kwargs["content"])
        assert post.call_args.args == ("/indexes",)
        assert request["name"] == "aura"
        assert request["schema"] == setup_script.SCHEMA
        assert request["deployment"] == setup_script.DEPLOYMENT
        assert request["read_capacity"] == {"mode": "OnDemand"}
        assert request["deletion_protection"] == "enabled"
        assert result["vector_count"] == 0
    finally:
        sdk.close()


@pytest.mark.parametrize("typed", [False, True])
def test_server_reserved_sparse_slot_is_allowed_without_reconfiguring_index(setup_script, typed):
    client, factory, payload = service(setup_script, existing=True)
    payload["schema"]["fields"]["_sparse_values"] = {"type": "sparse_vector"}
    client.indexes.describe.return_value = msgspec.convert(payload, type=IndexModel) if typed else payload
    result = setup_script.setup(True, setup_script.APPROVAL, factory)
    assert not result["created"]
    assert result["vector_count"] == 0
    client.indexes.create.assert_not_called()


def test_optional_reserved_slot_cannot_hide_integrated_embedding(setup_script):
    client, factory, payload = service(setup_script, existing=True)
    payload["schema"]["fields"]["_sparse_values"] = {"type": "string", "embed": {"model": "wrong"}}
    client.indexes.describe.return_value = payload
    with pytest.raises(setup_script.SetupError):
        setup_script.setup(True, setup_script.APPROVAL, factory)
    client.indexes.create.assert_not_called()
