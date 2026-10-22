"""One-off remediation: canonicalize program_name metadata.

Ingestion (pre-fix) wrote raw regex-extracted programme strings ('B Tech',
'MTech ICT', 'Ph D', OCR junk sentences...) while retrieval filters on
canonical names like "B.Tech. (ICT)". This script patches metadata.json (the BM25
store and the source of truth for the vector index) in place, writing a
timestamped .bak first.

Pinecone metadata is overwritten by upserting, so after this script run
embeddings/upload_to_pinecone.py to push the corrected records (idempotent).

Modeled on normalize_course_codes.py (PR #320).

Usage:
    python normalize_program_names.py [path/to/metadata.json]
"""

import json
import os
import shutil
import sys
import time
from collections import Counter

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(
    0,
    os.path.join(_SCRIPT_DIR, "..", "rag", "pipeline", "ingestion", "chunking"),
)
from program_names import canonicalize_program_value  # noqa: E402

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_SCRIPT_DIR, "..", ".env"))
except ImportError:
    pass

DEFAULT_METADATA_PATH = os.path.join(
    _SCRIPT_DIR, "..", "rag", "pipeline", "vector_store", "metadata.json"
)


def _distinct_values(chunks):
    values = Counter()
    for chunk in chunks:
        val = chunk.get("program_name")
        if not val:
            continue
        for v in (val if isinstance(val, list) else [val]):
            values[str(v)] += 1
    return values


def patch_metadata(metadata_path):
    print(f"Loading metadata from {metadata_path}...")
    with open(metadata_path, "r", encoding="utf-8") as f:
        chunks = json.load(f)

    before = _distinct_values(chunks)
    print(f"Before: {len(chunks)} chunks, {len(before)} distinct program_name values")

    rewritten = 0
    removed = 0
    for chunk in chunks:
        if "program_name" not in chunk:
            continue
        raw = chunk["program_name"]
        canonical = canonicalize_program_value(raw)
        if canonical is None:
            del chunk["program_name"]
            removed += 1
        elif canonical != raw:
            chunk["program_name"] = canonical
            rewritten += 1

    backup_path = f"{metadata_path}.{time.strftime('%Y%m%d-%H%M%S')}.bak"
    shutil.copy2(metadata_path, backup_path)
    print(f"Backup written to {backup_path}")

    with open(metadata_path, "w", encoding="utf-8") as f:
        json.dump(chunks, f, ensure_ascii=False)

    after = _distinct_values(chunks)
    print(f"metadata.json: rewrote {rewritten}, removed {removed} program_name values")
    print(f"After: {len(after)} distinct program_name values:")
    for value, count in after.most_common():
        print(f"  {count:6d}  {value}")
    return chunks


def main():
    metadata_path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_METADATA_PATH
    metadata_path = os.path.abspath(metadata_path)
    patch_metadata(metadata_path)
    print("Finished! Now run embeddings/upload_to_pinecone.py to push the corrected metadata to Pinecone.")


if __name__ == "__main__":
    main()
