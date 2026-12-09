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
    stats = ((root / name).stat() for name in names)
    stamp = tuple((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                  for info in stats)
    return validate_bundle(str(root), stamp)
