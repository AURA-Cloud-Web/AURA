"""One-off remediation: normalize course_code metadata (e.g. 'CT 101' -> 'CT101').

Patches metadata.json in place (timestamped .bak first). Pinecone metadata is
overwritten by upserting, so afterwards run embeddings/upload_to_pinecone.py to
push the corrected records (idempotent).

Usage:
    python normalize_course_codes.py [path/to/metadata.json]
"""
import json
import os
import re
import shutil
import sys
import time

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_METADATA_PATH = os.path.join(
    _SCRIPT_DIR, "..", "rag", "pipeline", "vector_store", "metadata.json"
)


def normalize_course_code(code_raw):
    """Normalize a single course code (e.g. 'CT 101' -> 'CT101')."""
    return re.sub(r"[\s\-]", "", str(code_raw)).upper()


def main():
    path = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_METADATA_PATH)
    print(f"Loading {path}...")
    with open(path, "r", encoding="utf-8") as f:
        chunks = json.load(f)

    updated = 0
    for chunk in chunks:
        raw = chunk.get("course_code")
        if not raw:
            continue
        if isinstance(raw, list):
            new_val = [normalize_course_code(c) for c in raw]
        else:
            new_val = normalize_course_code(raw)
        if new_val != raw:
            chunk["course_code"] = new_val
            updated += 1

    if updated:
        backup = f"{path}.{time.strftime('%Y%m%d-%H%M%S')}.bak"
        shutil.copy2(path, backup)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(chunks, f, ensure_ascii=False)
        print(f"Backup written to {backup}")

    print(f"Finished! Processed {len(chunks)} chunks, updated {updated}.")
    if updated:
        print("Now run embeddings/upload_to_pinecone.py to push the corrected metadata to Pinecone.")


if __name__ == "__main__":
    main()
