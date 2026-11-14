"""Upload one reviewed corpus to a fresh index; dry runs never import this path."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import time

from ingestion_report import EMBEDDING_DIMENSION, EMBEDDING_MODEL, TOKEN_BUDGET
from pipeline.ingestion.build_retrieval_bundle import seal
from pipeline.retrieval.pinecone_client import (
    MAX_METADATA_BYTES, PINECONE_EMBED_BATCH, PineconeIndexAdapter, _get,
)

APPROVAL = "INGEST_CORPUS_ONCE"


class IngestionError(ValueError):
    """An actionable, credential-free validation failure."""


def validate(chunks, report, approval):
    if approval != APPROVAL:
        raise IngestionError("Explicit owner approval is required")
    if report.get("documents_only") is not False or report.get("errors") != []:
        raise IngestionError("A successful full dry run is required")
    if report.get("chunk_id_mode") != "hierarchical":
        raise IngestionError("The launch index requires heading-aware chunk IDs")
    if report.get("embedding_model") != EMBEDDING_MODEL or report.get("embedding_dimension") != EMBEDDING_DIMENSION:
        raise IngestionError("Embedding contract differs from the launch decision")
    encoded = json.dumps(chunks, ensure_ascii=False).encode()
    if hashlib.sha256(encoded).hexdigest() != report.get("chunks_sha256"):
        raise IngestionError("Chunks differ from the reviewed dry run")
    if not chunks or len(chunks) != report.get("chunks"):
        raise IngestionError("Chunk count differs from the reviewed dry run")
    estimated = sum((len(chunk["text"]) + 3) // 4 for chunk in chunks)
    if estimated != report.get("estimated_tokens") or estimated >= TOKEN_BUDGET:
        raise IngestionError("Token estimate differs or exceeds the ingestion budget")
    for chunk in chunks:
        if len(json.dumps(chunk, ensure_ascii=False).encode()) > MAX_METADATA_BYTES - 256:
            raise IngestionError("Chunk metadata would exceed the vector-store limit")


def execute(chunks, report, output_dir, approval, client_factory=None, sleep=time.sleep):
    validate(chunks, report, approval)
    if not os.environ.get("PINECONE_API_KEY") or not os.environ.get("PINECONE_INDEX_HOST"):
        raise IngestionError("PINECONE_API_KEY and PINECONE_INDEX_HOST must be Actions secrets")
    if os.environ.get("PINECONE_INDEX", "aura") != "aura" or os.environ.get("PINECONE_NAMESPACE", ""):
        raise IngestionError("The launch corpus requires index aura and the default namespace")
    if client_factory is None:
        from pinecone import Pinecone
        client_factory = Pinecone
    client = client_factory(api_key=os.environ["PINECONE_API_KEY"])
    description = client.indexes.describe("aura")
    fields = _get(_get(description, "schema"), "fields", {})
    vector = fields.get("_values")
    deployment = _get(description, "deployment")
    sparse_ok = True
    if "_sparse_values" in fields:
        from pinecone.models.indexes.schema import SparseVectorField
        sparse = fields["_sparse_values"]
        sparse_ok = (isinstance(sparse, SparseVectorField)
                     or isinstance(sparse, dict) and sparse.get("type") == "sparse_vector")
    if ("_values" not in fields or not set(fields) <= {"_values", "_sparse_values"} or not sparse_ok
            or _get(vector, "dimension") != EMBEDDING_DIMENSION or _get(vector, "metric") != "cosine"
            or _get(deployment, "cloud") != "aws" or _get(deployment, "region") != "us-east-1"
            or not _get(_get(description, "status"), "ready", False)):
        raise IngestionError("Index must be a ready vector index, 768-dimensional cosine, AWS us-east-1")
    configured_host = os.environ["PINECONE_INDEX_HOST"].removeprefix("https://").rstrip("/")
    described_host = (_get(description, "host") or "").removeprefix("https://").rstrip("/")
    if configured_host != described_host:
        raise IngestionError("Index host does not match index aura in the supplied account")
    index = client.index(host=configured_host)
    if _get(index.describe_index_stats(), "total_vector_count") != 0:
        raise IngestionError("Index is not empty; refusing another full ingestion")
    adapter = PineconeIndexAdapter(index)
    calls = 0
    corpus_version = report['chunks_sha256'][:16]
    for start in range(0, len(chunks), PINECONE_EMBED_BATCH):
        batch = chunks[start:start + PINECONE_EMBED_BATCH]
        for attempt in range(4):
            try:
                calls += 1
                result = client.inference.embed(
                    model=EMBEDDING_MODEL, inputs=[chunk["text"] for chunk in batch],
                    parameters={"input_type": "passage", "dimension": EMBEDDING_DIMENSION, "truncate": "END"},
                )
                break
            except Exception as exc:
                if getattr(exc, "status_code", None) not in {429, 503} or attempt == 3:
                    raise
                # Do not log provider exception strings, headers or credentials.
                print(f"Temporary embedding failure; retry {attempt + 1}/3")
                sleep(10 * 2 ** attempt)
        vectors = [_get(item, "values") for item in _get(result, "data", [])]
        if len(vectors) != len(batch):
            raise IngestionError("Embedding service returned a partial batch")
        for vector in vectors:
            if not isinstance(vector, (list, tuple)) or len(vector) != EMBEDDING_DIMENSION:
                raise IngestionError("Embedding service returned the wrong dimension")
            if not all(isinstance(value, (float, int)) and math.isfinite(value) for value in vector):
                raise IngestionError("Embedding service returned non-finite vectors")
            if not any(vector):
                raise IngestionError("Embedding service returned an empty vector")
        for chunk in batch:
            chunk["embedding_model"] = f"pinecone/{EMBEDDING_MODEL}"
            chunk["corpus_version"] = corpus_version
        adapter.upsert_chunks([chunk["chunk_id"] for chunk in batch], vectors, batch, batch_size=32)
        print(f"Uploaded {start + len(batch)}/{len(chunks)} chunks")
    # Index statistics are eventually consistent. Never call a partial upload done.
    count = None
    for attempt in range(13):
        count = _get(index.describe_index_stats(), "total_vector_count")
        if count == len(chunks):
            break
        if attempt < 12:
            sleep(5)
    if count != len(chunks):
        raise IngestionError("Pinecone count does not equal the metadata record count")
    output_dir.mkdir(parents=True, exist_ok=True)
    metadata_path = output_dir / "metadata.json"
    metadata_path.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    final = {**report, "embedding_calls": calls, "vector_writes": len(chunks),
             "pinecone_count": count, "corpus_version": corpus_version}
    seal(output_dir, final, corpus_version=corpus_version)
    (output_dir / 'corpus-version.env').write_text(f'AURA_CORPUS_VERSION={corpus_version}\n', encoding='utf-8')
    (output_dir / "ingestion-result.json").write_text(json.dumps(final, indent=2) + "\n", encoding="utf-8")
    return final


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--approval", default="")
    args = parser.parse_args()
    try:
        execute(json.loads(args.chunks.read_text(encoding="utf-8")),
                json.loads(args.report.read_text(encoding="utf-8")), args.output, args.approval)
    except IngestionError as exc:
        print(f"Ingestion stopped: {exc}")
        return 1
    except Exception as exc:
        print(f"Ingestion failed ({type(exc).__name__}); inspect service status before retrying")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
