import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from source_catalog import catalog


def test_catalog_covers_support_files_aliases_and_index_drift(tmp_path):
    data = tmp_path / "data"
    folder = data / "events/talks"
    folder.mkdir(parents=True)
    raw = "---\ntitle: A talk\nurl: https://example.org/talk\nauthorization: [faculty]\n---\n# A talk\n"
    for name in ("a.md", "b.md"):
        (folder / name).write_text(raw)
    (folder / "source.pdf").write_bytes(b"")
    path = "events/talks/a.md"
    manifest = {"coverage": {path: 1}, "aliases": {"events/talks/b.md": path}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    row = {"relative_path": "data/" + path, "file_hash": hashlib.sha256(raw.encode()).hexdigest(),
           "authorization": ["faculty"], "cluster": "events", "subclusters": ["talks"]}
    metadata = tmp_path / "metadata.json"
    metadata.write_text(json.dumps([row]))
    report = catalog(data, tmp_path)
    assert not report["issues"]
    assert [r["kind"] for r in report["folders"]["events/talks"]] == ["source", "alias", "support"]
    metadata.write_text(json.dumps([dict(row, file_hash="old", authorization=["public"], subclusters=[])]))
    assert catalog(data, tmp_path)["issues"][path] == ["authorization_mismatch", "folder_mismatch", "stale_content"]
