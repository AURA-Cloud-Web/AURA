"""Build an ephemeral memory-test corpus from chunks, without embeddings."""

import argparse
import json
from pathlib import Path
import sys
import uuid
import yaml


def fallback_chunks(path, data_dir):
    # CI-only: keep memory measurements conservative when the production
    # curriculum extractor drops a source. Never used for real ingestion.
    from pipeline.ingestion.chunking.line_splitter import LineTextSplitter
    from pipeline.ingestion.chunking.parser import extract_frontmatter
    raw = path.read_text(encoding="utf-8")
    try:
        metadata, body = extract_frontmatter(raw)
    except yaml.YAMLError:
        metadata, body = {}, raw
    texts = LineTextSplitter().split_text(body.strip() or raw.strip())
    if not texts:
        raise ValueError(f"Empty source document: {path.relative_to(data_dir)}")
    relative = "data/" + path.relative_to(data_dir).as_posix()
    return [{**metadata, "chunk_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"memory:{relative}:{i}:{text}")),
             "text": text, "relative_path": relative, "path": str(path),
             "memory_fixture_fallback": True}
            for i, text in enumerate(texts)]


def build_chunks(data_dir, chunks_path, process_file=None):
    if process_file is None:
        root = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(root / "server/rag/pipeline/ingestion/chunking"))
        from process_corpus import process_markdown_file
        process_file = process_markdown_file
    files = sorted(data_dir.rglob("*.md"))
    if not files:
        raise ValueError("Memory test requires source documents")
    chunks = []
    fallbacks = []
    fallback_reasons = {}
    for path in files:
        reason = "no_chunks"
        try:
            file_chunks = process_file(path)
        except yaml.YAMLError:
            file_chunks = []
            reason = "invalid_frontmatter"
        if not file_chunks:
            file_chunks = fallback_chunks(path, data_dir)
            fallbacks.append(path.relative_to(data_dir).as_posix())
            fallback_reasons[fallbacks[-1]] = reason
        chunks.extend(file_chunks)
    from pipeline.ingestion.chunking.chunk_quality import annotate_duplicate_chunks
    chunks, _ = annotate_duplicate_chunks(chunks)
    chunks_path.parent.mkdir(parents=True, exist_ok=True)
    chunks_path.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    return {"source_documents": len(files), "fallback_documents": fallbacks,
            "fallback_reasons": fallback_reasons}


def prepare(chunks_path, output_dir, coverage=None):
    chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("Memory test requires a nonempty chunk corpus")
    for chunk in chunks:
        if not isinstance(chunk, dict) or not chunk.get("chunk_id") or not chunk.get("text"):
            raise ValueError("Every memory-test chunk needs an id and text")
    output_dir.mkdir(parents=True, exist_ok=True)
    if list(output_dir.glob("*.npy")):
        raise ValueError("Memory fixture must not contain embeddings")
    metadata = output_dir / "metadata.json"
    if chunks_path.resolve() == metadata.resolve() and (output_dir / "manifest.json").is_file():
        from pipeline.retrieval.artifacts import validate_bundle
        names = ("manifest.json", "metadata.json", "entity_index.json")
        stamp = tuple((output_dir / name).stat().st_mtime_ns for name in names)
        validate_bundle(str(output_dir), stamp)
    else:
        metadata.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
        from pipeline.ingestion.build_entity_index import build_entity_index
        build_entity_index(metadata, output_dir / "entity_index.json")
    report = {"chunks": len(chunks), "embedding_calls": 0,
              "source_files": len({c.get("relative_path") or c.get("path") for c in chunks})}
    if coverage:
        report.update(coverage)
    (output_dir / "memory_fixture_report.json").write_text(json.dumps(report), encoding="utf-8")
    return report


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root / "server"), str(root / "server/rag")]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chunks", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--data", type=Path, help="Generate chunks from all source documents first (CI only)")
    args = parser.parse_args()
    coverage = build_chunks(args.data, args.chunks) if args.data else None
    print(json.dumps(prepare(args.chunks, args.output, coverage)))
