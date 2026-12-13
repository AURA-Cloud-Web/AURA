"""Validate corpus metadata and prepare a quota-free ingestion report.

Use --documents-only for a lightweight source audit. Full chunking belongs in CI.
No embedding or vector-service client is imported by this script.
"""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys

from audit_corpus import authorization, parse_document

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "server"))
sys.path.append(str(ROOT / "server/rag"))
from api.academic_scope_persist import _DEPT_TO_PROGRAMME  # noqa: E402
from pipeline.ingestion.build_retrieval_bundle import source_aliases, source_corpus_hash, source_file_hash  # noqa: E402
from pipeline.ingestion.chunking.metadata_extractors import extract_academic_applicability  # noqa: E402
from pipeline.retrieval.pinecone_client import MAX_METADATA_BYTES  # noqa: E402

EMBEDDING_MODEL = "llama-text-embed-v2"
EMBEDDING_DIMENSION = 768
TOKEN_BUDGET = 4_000_000


def student_accessible(roles):
    return bool(set(roles) & {"public", "student"})


def summarize_records(records):
    scopes, programmes, missing = Counter(), Counter(), Counter()
    for record in records:
        scope = record.get("applicability_scope") or "missing"
        scopes[scope] += 1
        programmes[record.get("programme_id") or "none"] += 1
        if scope in {"curriculum", "programme"}:
            for field in ("admission_year_from", "admission_year_to"):
                if not isinstance(record.get(field), int) or isinstance(record.get(field), bool):
                    missing[field] += 1
    return {"applicability_scope": dict(sorted(scopes.items())),
            "programme_id": dict(sorted(programmes.items())),
            "missing_required_admission_years": dict(missing)}


def consolidate_repeated_chunks(chunks):
    """Keep one identical same-document occurrence per deterministic ID."""
    unique, by_id, repetitions = [], {}, Counter()
    position_fields = {"chunk_index", "total_chunks", "start_line", "end_line"}
    for chunk in chunks:
        chunk_id = chunk.get("chunk_id")
        if not chunk_id:
            raise ValueError("Missing chunk ID")
        if chunk_id in by_id:
            canonical = by_id[chunk_id]
            if ({k: v for k, v in canonical.items() if k not in position_fields}
                    != {k: v for k, v in chunk.items() if k not in position_fields}):
                differences = sorted(k for k in canonical.keys() | chunk.keys()
                                     if k not in position_fields and canonical.get(k) != chunk.get(k))
                raise ValueError(f"Conflicting content or metadata under the same chunk ID: {differences}")
            repetitions[chunk_id] += 1
        else:
            by_id[chunk_id] = chunk
            unique.append(dict(chunk))
    for index, chunk in enumerate(unique):
        chunk["chunk_index"] = index
        chunk["total_chunks"] = len(unique)
    return unique, dict(repetitions)


def prepare(data_dir, process_file=None, documents_only=False):
    files = sorted(data_dir.rglob("*.md"))
    if not files:
        raise ValueError("No source documents")
    sources, file_hashes, documents = [], {}, {}
    for path in files:
        raw = path.read_text(encoding="utf-8")
        name = path.relative_to(data_dir).as_posix()
        relative = "data/" + name
        file_hashes[name] = source_file_hash(raw)
        metadata, body, problem = parse_document(raw)
        if problem or not authorization(metadata):
            raise ValueError(f"Invalid front matter or authorization: {relative}")
        if not body.strip():
            raise ValueError(f"Empty source: {relative}")
        documents[name] = (metadata, body)
        sources.append({"relative_path": relative, "authorization": authorization(metadata), "file_hash": file_hashes[name],
                        **extract_academic_applicability(metadata, Path(relative), body)})

    # Validate and hash every source, but only embed canonical records.
    aliases = source_aliases(documents)
    selected = [(path, source) for path, source in zip(files, sources)
                if path.relative_to(data_dir).as_posix() not in aliases and path.name.lower() != "readme.md"]
    sources = [source for _, source in selected]
    required = sorted({programme for programme, _ in _DEPT_TO_PROGRAMME.values()})
    coverage = {programme: {"documents": [], "student_accessible_documents": []} for programme in required}
    for source in sources:
        programme = source.get("programme_id")
        if programme in coverage:
            coverage[programme]["documents"].append(source["relative_path"])
            if student_accessible(source["authorization"]):
                coverage[programme]["student_accessible_documents"].append(source["relative_path"])
    report = {
        "corpus_sha256": source_corpus_hash(file_hashes), "source_documents": len(files),
        "embedding_model": EMBEDDING_MODEL, "embedding_dimension": EMBEDDING_DIMENSION,
        "embedding_calls": 0, "vector_writes": 0, "documents_only": documents_only,
        "aliases": aliases, "canonical_documents": len(selected),
        "documents": summarize_records(sources), "programme_coverage": coverage,
        "missing_programmes": [p for p, c in coverage.items() if not c["documents"]],
        "programmes_without_student_access": [p for p, c in coverage.items() if not c["student_accessible_documents"]],
        "superadmin_only_documents": [s["relative_path"] for s in sources if s["authorization"] == ["superadmin"]],
        "token_budget": TOKEN_BUDGET, "estimated_tokens": None,
        "token_estimation_method": "Sum ceil(chunk Unicode characters / 4); heuristic, not provider billing tokens",
        "chunks": None, "errors": [],
        "repeated_chunk_occurrences_omitted": 0, "same_document_repetitions": [],
        "chunking_failures": [],
        "chunk_id_mode": "hierarchical" if os.getenv("AURA_HIERARCHICAL_CHUNK_IDS", "false").lower() == "true" else "legacy",
    }
    if documents_only:
        return report, []
    if process_file is None:
        # The production tokenizer is an offline ingestion dependency, never a
        # runtime dependency and never loaded for a metadata-only audit.
        sys.path.append(str(ROOT / "server/rag/pipeline/ingestion/chunking"))
        from process_corpus import process_markdown_file
        process_file = process_markdown_file
    chunks, seen = [], set()
    for path, source in selected:
        try:
            file_chunks = process_file(path)
            if not file_chunks:
                raise ValueError("Source generated no chunks")
            file_chunks, repetitions = consolidate_repeated_chunks(file_chunks)
            file_ids = {chunk["chunk_id"] for chunk in file_chunks}
            if file_ids & seen:
                raise ValueError("Chunk ID already exists in another document")
            for chunk in file_chunks:
                if not isinstance(chunk.get("text"), str) or not chunk["text"].strip():
                    raise ValueError("Empty chunk")
                if authorization(chunk) != source["authorization"]:
                    raise ValueError("Chunk authorization differs from source")
                chunk["file_hash"] = source["file_hash"]
        except ValueError as exc:
            report["chunking_failures"].append({"relative_path": source["relative_path"], "failure": str(exc)})
            continue
        if repetitions:
            report["same_document_repetitions"].append({"relative_path": source["relative_path"],
                                                       "omitted_by_chunk_id": repetitions})
            report["repeated_chunk_occurrences_omitted"] += sum(repetitions.values())
        seen.update(file_ids)
        chunks.extend(file_chunks)
    report["chunks"] = len(chunks)
    report["chunks_sha256"] = hashlib.sha256(json.dumps(chunks, ensure_ascii=False).encode()).hexdigest()
    report["chunk_metadata"] = summarize_records(chunks)
    report["estimated_tokens"] = sum((len(chunk["text"]) + 3) // 4 for chunk in chunks)
    sizes = [(chunk, len(json.dumps(chunk, ensure_ascii=False).encode())) for chunk in chunks]
    report["max_chunk_metadata_bytes"] = max((size for _, size in sizes), default=0)
    report["oversized_chunks"] = [{"chunk_id": chunk["chunk_id"], "bytes": size}
                                   for chunk, size in sizes if size > MAX_METADATA_BYTES - 256]
    if report["oversized_chunks"]:
        report["errors"].append("oversized_chunk_metadata")
    report["chunked_documents"] = len(selected) - len(report["chunking_failures"])
    if report["chunking_failures"]:
        report["errors"].append("chunk_validation_failed")
    if report["estimated_tokens"] >= TOKEN_BUDGET:
        report["errors"].append("estimated_tokens_at_or_above_budget")
    if report["missing_programmes"]:
        report["errors"].append("missing_programmes")
    if report["programmes_without_student_access"]:
        report["errors"].append("programmes_without_student_access")
    if report["chunk_metadata"]["missing_required_admission_years"]:
        report["errors"].append("missing_required_admission_years")
    return report, chunks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chunks-output", type=Path)
    parser.add_argument("--documents-only", action="store_true")
    args = parser.parse_args()
    report, chunks = prepare(args.data_dir, documents_only=args.documents_only)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.chunks_output and not report["errors"] and not args.documents_only:
        args.chunks_output.parent.mkdir(parents=True, exist_ok=True)
        args.chunks_output.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("source_documents", "chunks", "estimated_tokens", "errors")}))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
