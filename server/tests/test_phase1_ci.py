"""Check memory-fixture preparation and the CI budget without Docker locally."""

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / ".github/scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_memory_fixture_preserves_chunks_and_builds_entities(tmp_path):
    script = load_script("prepare_memory_metadata")
    chunks = [{"chunk_id": "one", "text": "Policy text", "relative_path": "policy.md",
               "faculty_name": "Test Faculty", "authorization": ["public"]}]
    source = tmp_path / "chunks.json"
    source.write_text(json.dumps(chunks), encoding="utf-8")
    output = tmp_path / "vectors"
    assert script.prepare(source, output) == {"chunks": 1, "source_files": 1, "embedding_calls": 0}
    assert json.loads((output / "metadata.json").read_text()) == chunks
    assert json.loads((output / "entity_index.json").read_text())["faculty_name"] == {"Test Faculty": ["one"]}
    assert not list(output.glob("*.npy"))


def test_chunk_preparation_covers_every_source_and_propagates_errors(tmp_path):
    script = load_script("prepare_memory_metadata")
    data = tmp_path / "data"
    data.mkdir()
    (data / "one.md").write_text("One")
    (data / "two.md").write_text("Two")
    seen = []
    def process(path):
        seen.append(path.name)
        return [{"chunk_id": path.stem, "text": path.read_text()}]
    output = tmp_path / "chunks.json"
    script.build_chunks(data, output, process)
    assert seen == ["one.md", "two.md"]
    assert len(json.loads(output.read_text())) == 2
    coverage = script.build_chunks(data, output, lambda path: [])
    assert coverage == {"source_documents": 2, "fallback_documents": ["one.md", "two.md"],
                        "fallback_reasons": {"one.md": "no_chunks", "two.md": "no_chunks"}}
    fallback = json.loads(output.read_text())
    assert {c["text"] for c in fallback} == {"One", "Two"}
    assert all(c["memory_fixture_fallback"] for c in fallback)
    report = script.prepare(output, tmp_path / "vectors", coverage)
    assert report["source_documents"] == report["source_files"] == 2
    assert report["fallback_documents"] == ["one.md", "two.md"]
    def broken(path):
        raise RuntimeError("Chunking failed")
    with pytest.raises(RuntimeError, match="Chunking failed"):
        script.build_chunks(data, output, broken)


def test_malformed_frontmatter_is_preserved_in_reported_memory_fallback(tmp_path):
    script = load_script("prepare_memory_metadata")
    data = tmp_path / "data"
    data.mkdir()
    source = data / "broken.md"
    source.write_text('---\ntitle: "unterminated\n---\nPolicy content', encoding="utf-8")
    def process(path):
        raise yaml.YAMLError("Malformed source front matter")
    output = tmp_path / "chunks.json"
    coverage = script.build_chunks(data, output, process)
    assert coverage["fallback_reasons"] == {"broken.md": "invalid_frontmatter"}
    chunks = json.loads(output.read_text())
    assert "Policy content" in " ".join(c["text"] for c in chunks)
    assert all(c["memory_fixture_fallback"] for c in chunks)


@pytest.mark.parametrize("chunks", [[], {}, [{"chunk_id": "missing-text"}]])
def test_empty_or_invalid_corpus_cannot_pass_memory_test(tmp_path, chunks):
    script = load_script("prepare_memory_metadata")
    source = tmp_path / "chunks.json"
    source.write_text(json.dumps(chunks))
    with pytest.raises(ValueError):
        script.prepare(source, tmp_path / "vectors")


def test_memory_fixture_refuses_existing_embeddings(tmp_path):
    source = tmp_path / "chunks.json"
    source.write_text(json.dumps([{"chunk_id": "one", "text": "Policy"}]))
    output = tmp_path / "vectors"
    output.mkdir()
    (output / "embeddings.npy").write_bytes(b"unused")
    with pytest.raises(ValueError, match="must not contain embeddings"):
        load_script("prepare_memory_metadata").prepare(source, output)


@pytest.mark.parametrize("counter", ["memory.peak", "memory/memory.max_usage_in_bytes"])
def test_cgroup_peak_counter_and_limit(tmp_path, counter):
    script = load_script("render_memory_probe")
    path = tmp_path / counter
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(400 * 1024 * 1024))
    assert script.peak_memory(tmp_path) == 400 * 1024 * 1024
    script.enforce_memory_limit(script.peak_memory(tmp_path))
    with pytest.raises(RuntimeError, match="450 MiB"):
        script.enforce_memory_limit(450 * 1024 * 1024)


def test_missing_peak_counter_fails_closed(tmp_path):
    with pytest.raises(RuntimeError, match="counter"):
        load_script("render_memory_probe").peak_memory(tmp_path)


def test_memory_profile_separates_process_memory_from_file_cache(tmp_path):
    (tmp_path / "memory.current").write_text("4096")
    (tmp_path / "memory.peak").write_text("8192")
    (tmp_path / "memory.stat").write_text("anon 1024\nfile 2048\nslab 512\n")
    status = tmp_path / "status"
    status.write_text("Name:\tpython\nVmRSS:\t3 kB\nVmHWM:\t4 kB\n")
    sample = load_script("render_memory_probe").memory_snapshot("bm25", tmp_path, status)
    assert sample == {"stage": "bm25", "VmRSS": 3072, "VmHWM": 4096,
                      "memory.current": 4096, "memory.peak": 8192,
                      "anon": 1024, "file": 2048, "slab": 512}


def test_memory_workflow_is_limited_and_has_no_service_keys():
    workflow = yaml.safe_load((ROOT / ".github/workflows/render-memory.yml").read_text(encoding="utf-8"))
    # PyYAML's YAML 1.1 loader treats the GitHub Actions key `on` as True.
    assert set(workflow.get("on", workflow.get(True))) == {"workflow_dispatch", "workflow_call", "pull_request"}
    job = workflow["jobs"]["memory"]
    steps = job["steps"]
    probe = next(s["run"] for s in steps if s.get("name") == "Force pipeline startup under Render free limits")
    assert "--memory=512m" in probe and "--cpus=0.1" in probe
    assert "--network aura-memory-ci" in probe
    assert "secrets." not in json.dumps(workflow)
    assert {"postgres", "redis"} <= job["services"].keys()


def test_existing_ci_workflow_can_dispatch_phase1_from_feature_branch():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert "workflow_dispatch" in workflow.get("on", workflow.get(True))
    jobs = workflow["jobs"]
    assert jobs["render-memory"]["uses"] == "./.github/workflows/render-memory.yml"
    assert jobs["render-memory"]["if"] == "github.event_name == 'workflow_dispatch' && (inputs.check == 'phase1' || inputs.check == 'integration' || inputs.check == '')"
    assert "fresh-database" in jobs
    for name, suite in (("frontend", "site"), ("browser", "site"), ("backend", "backend"), ("integration", "backend")):
        assert jobs[name]["needs"] == "changes"
        assert jobs[name]["if"] == (
            "${{ !cancelled() && (needs.changes.outputs." + suite + " == 'true' || "
            "(github.event_name == 'workflow_dispatch' && inputs.check == 'integration')) }}")


def test_memory_preparation_preserves_sealed_artifact_bytes(tmp_path):
    import hashlib
    output = tmp_path / "vectors"
    output.mkdir()
    chunks = [{"chunk_id": "one", "text": "A public fact"}]
    (output / "metadata.json").write_text(json.dumps(chunks, indent=2))
    (output / "entity_index.json").write_text('{}\n')
    hashes = {name: hashlib.sha256((output / name).read_bytes()).hexdigest()
              for name in ("metadata.json", "entity_index.json")}
    (output / "manifest.json").write_text(json.dumps({"sha256": hashes}))
    load_script("prepare_memory_metadata").prepare(output / "metadata.json", output)
    assert all(hashlib.sha256((output / name).read_bytes()).hexdigest() == digest for name, digest in hashes.items())


def test_memory_probe_opts_into_unified_query_without_credentials():
    workflow = yaml.safe_load((ROOT / '.github/workflows/render-memory.yml').read_text())
    steps = workflow['jobs']['memory']['steps']
    command = next(s['run'] for s in steps if s.get('name') == 'Force pipeline startup under Render free limits')
    assert '-e AURA_UNIFIED_PLANNER=true' in command
    assert 'secrets.' not in json.dumps(workflow)


def test_memory_check_uses_committed_ingestion_without_overwriting_it_from_sources():
    workflow = yaml.safe_load((ROOT / ".github/workflows/render-memory.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["memory"]["steps"]
    prepare = next(step["run"] for step in steps if step.get("name", "").startswith("Prepare committed memory metadata"))
    assert "server/rag/pipeline/vector_store/metadata.json server/rag/pipeline/vector_store" in prepare
    assert "--data" not in prepare
    assert "processed_chunks/chunks.json" not in prepare
    assert "server/tests/test_ingested_corpus.py" in next(
        step["run"] for step in steps if step.get("name") == "Lightweight Phase 1 regression tests")
