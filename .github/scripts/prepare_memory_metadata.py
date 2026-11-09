"""Build an ephemeral memory-test corpus from chunks, without embeddings."""

import argparse
import json
from pathlib import Path
import sys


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
    for path in files:
        file_chunks = process_file(path)
        if not file_chunks:
            raise ValueError(f"No chunks generated for {path.relative_to(data_dir)}")
        chunks.extend(file_chunks)
    from pipeline.ingestion.chunking.chunk_quality import annotate_duplicate_chunks
    chunks, _ = annotate_duplicate_chunks(chunks)
    chunks_path.parent.mkdir(parents=True, exist_ok=True)
    chunks_path.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")


def prepare(chunks_path, output_dir):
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
    metadata.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    from pipeline.ingestion.build_entity_index import build_entity_index
    build_entity_index(metadata, output_dir / "entity_index.json")
    report = {"chunks": len(chunks), "embedding_calls": 0,
              "source_files": len({c.get("relative_path") or c.get("path") for c in chunks})}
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
    if args.data:
        build_chunks(args.data, args.chunks)
    print(json.dumps(prepare(args.chunks, args.output)))
