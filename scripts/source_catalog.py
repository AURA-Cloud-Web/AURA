"""Reconcile the full data tree with a staged retrieval bundle, without network access."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend([str(ROOT / "server"), str(ROOT / "server/rag")])

from pipeline.ingestion.build_retrieval_bundle import collect_canonical_sources, source_file_hash, source_roles


def catalog(data, bundle):
    records, aliases, errors = collect_canonical_sources(data)
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    rows = json.loads((bundle / "metadata.json").read_text(encoding="utf-8"))
    sources = {name: (source_file_hash(raw), source_roles(meta)) for _, name, raw, meta, _ in records}
    issues = defaultdict(set)
    active_paths = {"data/" + name for name in (*sources, *aliases)}
    for _, name, _, meta, _ in records:
        references = meta.get("source_documents", [])
        if not isinstance(references, list) or any(
            not isinstance(ref, str) or ref not in active_paths or ref == "data/" + name
            for ref in references
        ):
            issues[name].add("invalid_source_reference")
        if not str(meta.get("title") or "").strip():
            issues[name].add("missing_title")
    counts = Counter()
    for row in rows:
        path = row["relative_path"]
        name = path.removeprefix("data/")
        counts[name] += 1
        if name not in sources:
            issues[name].add("unexpected_source")
            continue
        parts = name.split("/")
        if (not path.startswith("data/") or row.get("cluster") != parts[0]
                or row.get("subclusters") != parts[1:-1]):
            issues[name].add("folder_mismatch")
        digest, roles = sources[name]
        if digest != row.get("file_hash"):
            issues[name].add("stale_content")
        try:
            if source_roles(row) != roles:
                issues[name].add("authorization_mismatch")
        except ValueError:
            issues[name].add("invalid_authorization")
    coverage = manifest["coverage"]
    for name in sources.keys() | coverage.keys():
        if not counts[name] or counts[name] != coverage.get(name):
            issues[name].add("coverage_mismatch")
    published = manifest.get("aliases", {})
    for name in aliases.keys() | published.keys():
        if aliases.get(name) != published.get(name) or aliases.get(name) not in sources:
            issues[name].add("alias_mismatch")

    folders = defaultdict(list)
    kinds = Counter()
    for path in sorted(data.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(data)
        name = relative.as_posix()
        if name in sources:
            entry = {"kind": "source", "chunks": counts[name]}
        elif name in aliases:
            entry = {"kind": "alias", "target": aliases[name]}
        else:
            entry = {"kind": "support" if path.suffix != ".md" or path.name.lower() == "readme.md" else "invalid"}
        kinds[entry["kind"]] += 1
        folders[relative.parent.as_posix()].append({"file": path.name, **entry})

    return {"summary": {"files": sum(kinds.values()), "directories": len(folders), **kinds,
                        "chunks": len(rows), "invalid_sources": len(errors),
                        "issues": dict(Counter(issue for group in issues.values() for issue in sorted(group)))},
            "folders": dict(folders), "issues": {k: sorted(v) for k, v in sorted(issues.items())}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--bundle", type=Path, default=ROOT / "server/rag/pipeline/vector_store")
    parser.add_argument("--output", type=Path, help="Internal only. Includes restricted filenames.")
    args = parser.parse_args()
    report = catalog(args.data, args.bundle)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], sort_keys=True))
    if report["issues"] or report["summary"]["invalid_sources"]:
        raise SystemExit(1)
