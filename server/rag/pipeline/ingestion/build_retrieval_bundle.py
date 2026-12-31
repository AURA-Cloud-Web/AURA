"""Build lexical/entity files and coverage manifest without contacting Pinecone.

Run from repo root: PYTHONPATH=server:server/rag python -m
pipeline.ingestion.build_retrieval_bundle --output /path/to/new/bundle
Publish this directory together with vectors generated from its metadata.json.
"""
import argparse
import hashlib
import os
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path


def chunking_fingerprint(data, *, code=None):
    """Track shared inputs even when an individual document has not changed."""
    root = code or Path(__file__).with_name("chunking")
    inputs = {p.name: source_file_hash(p.read_text(encoding="utf-8")) for p in root.glob("*.py")}
    for key in ("AURA_HIERARCHICAL_CHUNK_IDS", "EMBEDDING_PROVIDER"):
        inputs[key] = os.getenv(key, "").strip().lower()
    faculty = data / "faculty"
    for path in sorted(faculty.rglob("*.md")):
        if path.parent == faculty or path.stem.endswith("_list") or path.stem == "adjunct_faculty":
            continue
        match = re.search(r"^title:[ \t]*([^\r\n]+)", path.read_text(encoding="utf-8"), re.M)
        inputs[path.relative_to(data).as_posix()] = match.group(1).strip() if match else path.stem
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def source_file_hash(text):
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def source_corpus_hash(relative_file_hashes):
    digest = hashlib.sha256()
    for name, file_hash in sorted(relative_file_hashes.items()):
        digest.update(f"{name}\0{file_hash}\n".encode("utf-8"))
    return digest.hexdigest()


def source_roles(metadata):
    from access_control import ROLE_ALLOWED_SETS
    value = metadata.get('authorization', metadata.get('authorisation'))
    roles = [value] if isinstance(value, str) else value
    if not isinstance(roles, list) or not roles or not all(isinstance(role, str) for role in roles):
        raise ValueError('Missing or invalid authorization')
    aliases = {'guest': 'public', 'admin': 'admin_staff'}
    roles = sorted({aliases.get(role, role) for role in roles})
    if not set(roles) <= ROLE_ALLOWED_SETS['superadmin']:
        raise ValueError('Unknown authorization role')
    if 'authorization' in metadata and 'authorisation' in metadata:
        if source_roles({'authorization': metadata['authorisation']}) != roles:
            raise ValueError('Conflicting authorization fields')
    return roles


def deduplicate_chunks(chunks):
    unique, documents = {}, defaultdict(list)
    for chunk in chunks:
        key = chunk['chunk_id']
        if key in unique:
            old = unique[key]
            if any(old.get(k) != chunk.get(k) for k in ('text', 'relative_path', 'authorization')):
                raise ValueError(f'Conflicting records share chunk ID {key}')
            continue
        unique[key] = dict(chunk)
        documents[chunk['document_id']].append(unique[key])
    for rows in documents.values():
        for index, row in enumerate(rows):
            row.update(chunk_index=index, total_chunks=len(rows))
    return list(unique.values()), len(chunks) - len(unique)


# Prefer the curated copies with explicit audience metadata and current policy details.
CANONICAL_SOURCE_ALIASES = {
    "faculty/daiict_ac_in_sites_default_files_other_files_faculty_handbook_pdf.md": "policies/employment/faculty_handbook.md",
}


def source_aliases(documents):
    """Map reviewed copies and exact matches to one source per audience and scope.

    documents maps data-relative paths to (metadata, body). Similarity scores
    are deliberately excluded: shared templates can describe different cohorts.
    """
    from pipeline.ingestion.chunking.metadata_extractors import extract_academic_applicability

    scopes = {}
    for name, (metadata, body) in documents.items():
        scope = extract_academic_applicability(metadata, Path("data") / name, body)
        scopes[name] = (tuple(source_roles(metadata)), tuple(sorted(scope.items())))

    aliases = {}
    seen = {}
    for name in sorted(documents, key=lambda n: ("_v2" in Path(n).stem, n)):
        canonical = CANONICAL_SOURCE_ALIASES.get(name)
        if canonical in documents and scopes[name] == scopes[canonical]:
            aliases[name] = canonical
            continue
        metadata, body = documents[name]
        url = metadata.get("url")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")) or not body.strip():
            continue
        key = (url, " ".join(body.split()), scopes[name])
        if key in seen:
            aliases[name] = seen[key]
        else:
            seen[key] = name
    # A reviewed target can itself be an exact copy of another document.
    return {name: aliases.get(target, target) for name, target in aliases.items()}


def collect_canonical_sources(data):
    """Return (canonical_records, aliases, errors) sorted deterministically without broadening auth."""
    chunking = Path(__file__).parent / 'chunking'
    if str(chunking) not in sys.path:
        sys.path.insert(0, str(chunking))
    from parser import extract_frontmatter

    records, documents, errors = [], {}, []
    for path in sorted(data.rglob('*.md'), key=lambda p: ('_v2' in p.stem, str(p))):
        relative = path.relative_to(data).as_posix()
        # Directory READMEs are contributor inventories, not university facts.
        if path.name.lower() == 'readme.md':
            continue
        try:
            raw = path.read_text(encoding='utf-8')
            metadata, body = extract_frontmatter(raw)
            roles = source_roles(metadata)
            # Scanned policies sometimes repeat a classification in page
            # footers. Check every copy before alias resolution in both builds.
            if "public" in roles and (
                str(metadata.get("classification", "")).strip().casefold() == "confidential"
                or re.search(r"""^[ \t>*#-]*classification[ \t]*:[ \t*“"'‘]*confidential\b""", body, re.I | re.M)
            ):
                raise ValueError("Confidential document has public authorization")
            documents[relative] = (metadata, body)
            records.append((path, relative, raw, metadata, body))
        except Exception as exc:
            errors.append(f'{relative}: {type(exc).__name__}: {exc}')
    aliases = source_aliases(documents)
    return [record for record in records if record[1] not in aliases], aliases, errors


def build(data, output):
    chunking = Path(__file__).parent / 'chunking'
    if str(chunking) not in sys.path:
        sys.path.insert(0, str(chunking))
    from process_corpus import process_markdown_file
    output.mkdir(parents=True, exist_ok=False)
    chunks, coverage = [], {}
    records, aliases, errors = collect_canonical_sources(data)
    for path, relative, raw, metadata, body in records:
        try:
            roles = source_roles(metadata)
            rows = process_markdown_file(path)
            file_hash = source_file_hash(raw)
            for row in rows:
                if source_roles(row) != roles:
                    raise ValueError('Chunk authorization differs from source')
                row['authorization'] = roles
                row['file_hash'] = file_hash
            coverage[relative] = len(rows)
            if body.strip() and not rows:
                errors.append(f'{relative}: zero chunks')
            chunks.extend(rows)
        except Exception as exc:
            errors.append(f'{relative}: {type(exc).__name__}: {exc}')
    chunks, duplicate_rows = deduplicate_chunks(chunks)
    counts = Counter(c['relative_path'].removeprefix('data/') for c in chunks)
    coverage.update(counts)
    manifest = {'chunking_sha256': chunking_fingerprint(data), 'coverage': coverage, 'aliases': aliases, 'errors': errors,
                'duplicate_chunk_rows_removed': duplicate_rows, 'chunk_count': len(chunks)}
    (output / 'coverage.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8', newline='\n')
    if errors:
        raise ValueError(f'{len(errors)} ingestion errors; see {output / "coverage.json"}')
    (output / 'metadata.json').write_text(json.dumps(chunks, ensure_ascii=False), encoding='utf-8', newline='\n')
    return seal(output, manifest)


def seal(output, manifest=None, corpus_version=None):
    """Rebuild entity mappings and checksums after embedding stamps metadata."""
    from pipeline.ingestion.build_entity_index import build_entity_index
    if manifest is None:
        manifest = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('errors'):
        raise ValueError('Cannot seal a bundle with ingestion errors')
    chunks = json.loads((output / 'metadata.json').read_text(encoding='utf-8'))
    if not chunks or len({c['chunk_id'] for c in chunks}) != len(chunks):
        raise ValueError('Bundle must contain nonempty, uniquely identified chunks')
    manifest['chunk_count'] = len(chunks)
    build_entity_index(output / 'metadata.json', output / 'entity_index.json')
    manifest['sha256'] = {name: hashlib.sha256((output / name).read_bytes()).hexdigest()
                          for name in ('metadata.json', 'entity_index.json')}
    manifest['corpus_version'] = corpus_version or hashlib.sha256(json.dumps(manifest['sha256'], sort_keys=True).encode()).hexdigest()[:16]
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8', newline='\n')
    return manifest



if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path('data'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seal', action='store_true', help='Reseal an existing bundle after embedding metadata changes')
    args = parser.parse_args()
    report = seal(args.output.resolve()) if args.seal else build(args.data.resolve(), args.output.resolve())
    print(f"Built {report['chunk_count']} chunks; version {report['corpus_version']}")
