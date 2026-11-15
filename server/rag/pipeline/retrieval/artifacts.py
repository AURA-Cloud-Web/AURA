"""Runtime contract for an immutable, versioned lexical/entity artifact bundle."""
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path


def artifact_dir():
    return Path(os.getenv('AURA_RETRIEVAL_ARTIFACT_DIR') or Path(__file__).resolve().parents[1] / 'vector_store')


@lru_cache(maxsize=4)
def validate_bundle(directory, stamp):
    root = Path(directory)
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    for name in ('metadata.json', 'entity_index.json'):
        with (root / name).open('rb') as handle:
            digest = hashlib.file_digest(handle, 'sha256').hexdigest()
        if digest != manifest['sha256'][name]:
            raise ValueError(f'Retrieval artifact checksum mismatch: {name}')
    return manifest


def require_bundle():
    root = artifact_dir()
    names = ('manifest.json', 'metadata.json', 'entity_index.json')
    stamp = tuple(((root / name).stat().st_mtime_ns, (root / name).stat().st_size,
                   (root / name).stat().st_ino) for name in names)
    # Publishing a new manifest must invalidate validation even when filesystem
    # timestamps collide. Data files belong to that immutable manifest.
    with (root / 'manifest.json').open('rb') as handle:
        stamp += (hashlib.file_digest(handle, 'sha256').hexdigest(),)
    return validate_bundle(str(root), stamp)
