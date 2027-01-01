"""Read-only corpus checks for authorization, YAML and duplicate sources."""

import argparse
from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit, urlunsplit

import yaml

ROLE_TAGS = {
    "public", "student", "faculty", "faculty_coord", "faculty_convenor_ug",
    "faculty_convenor_pg", "dean_students", "dean_faculty", "dean_academic",
    "registrar", "admin_staff", "superadmin",
}


def parse_document(text):
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    match = re.match(r"^---\n(.*?)\n---(?:\n|$)", text, re.DOTALL)
    if not match:
        return {}, text, "missing_frontmatter"
    try:
        metadata = yaml.safe_load(match[1])
    except yaml.YAMLError:
        return {}, text[match.end():], "malformed_yaml"
    if not isinstance(metadata, dict):
        return {}, text[match.end():], "invalid_frontmatter"
    return metadata, text[match.end():], None


def authorization(metadata):
    value = metadata.get("authorization", metadata.get("authorisation"))
    if value is None:
        return None
    roles = [value] if isinstance(value, str) else value
    if not isinstance(roles, list) or not roles or not all(isinstance(r, str) for r in roles):
        raise ValueError("Authorization must be a role or nonempty list of roles")
    aliases = {"guest": "public", "admin": "admin_staff"}
    roles = sorted({aliases.get(role, role) for role in roles})
    if not set(roles) <= ROLE_TAGS:
        raise ValueError("Unknown authorization role")
    if "authorization" in metadata and "authorisation" in metadata:
        other = authorization({"authorization": metadata["authorisation"]})
        if other != roles:
            raise ValueError("Conflicting authorization fields")
    return roles


def source_key(url):
    if not isinstance(url, str):
        return None
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or not parsed.path.strip("/"):
        return None
    # A fragment or query can identify a distinct source; never discard them.
    return urlunsplit(("https", parsed.netloc.lower().removeprefix("www."),
                       unquote(parsed.path).rstrip("/"), parsed.query, parsed.fragment))


def date_evidence(metadata):
    """Use labelled provenance only. Never infer policy validity from a scrape."""
    fields = ("scraped_date", "reverified_date", "effective_date", "effective_year",
              "academic_year", "synthesis_date", "published_date", "authored_date")
    dates = {key: str(metadata[key]) for key in fields if metadata.get(key)}
    if dates:
        return dates
    source = str(metadata.get("source", ""))
    stamp = re.search(r"\(scraped (\d{4}-\d\d-\d\d)\)\s*$", source, re.I)
    if stamp:
        try:
            return {"source_scraped_date": date.fromisoformat(stamp[1]).isoformat()}
        except ValueError:
            return {}
    title = str(metadata.get("title", ""))
    if metadata.get("source_type") == "XLSX":
        labels = set()
        for value in (title, str(metadata.get("source_file", ""))):
            for year, end in re.findall(r"(?<!\d)(20\d\d)[–_-](\d{4}|\d{2})(?!\d|[–_-]\d{2}(?!\d))", value):
                if not str(int(year) + 1).endswith(end):
                    return {}
                labels.add(f"{year}-{int(year) + 1}")
        if len(labels) == 1:
            return {"workbook_academic_year": labels.pop()}
    minutes = re.search(r"\bminutes\s+(20\d\d)$", title, re.I)
    return {"minutes_year": minutes[1]} if minutes else {}


def document_record(path, data_dir):
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    metadata, body, problem = parse_document(text)
    issues = [problem] if problem else []
    try:
        roles = authorization(metadata)
        if roles is None:
            issues.append("missing_authorization")
    except ValueError:
        roles = None
        issues.append("invalid_authorization")
    body = re.sub(r"\s+", " ", body).strip()
    return {
        "path": path.relative_to(data_dir).as_posix(), "title": metadata.get("title"),
        "url": metadata.get("url"), "authorization": roles,
        "dates": date_evidence(metadata),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "body_chars": len(body), "issues": issues,
    }


def near_duplicates(records, data_dir):
    """Find similar bodies for review only. Never infer identity or permissions."""
    prefixes = defaultdict(list)
    candidates = []
    pairs = []
    for record in records:
        _, body, _ = parse_document((data_dir / record["path"]).read_text(encoding="utf-8"))
        words = re.findall(r"\w+", body.casefold())
        phrases = {" ".join(words[i:i + 5]) for i in range(len(words) - 4)}
        if len(phrases) < 30:
            continue
        # At 90% Jaccard similarity, at most 10% of either set is absent
        # from the other. Their sorted prefixes must share a phrase.
        prefix = sorted(phrases)[:len(phrases) // 10 + 1]
        matches = {i for phrase in prefix for i in prefixes[phrase]}
        for i in sorted(matches):
            other, previous = candidates[i]
            if other["body_sha256"] == record["body_sha256"]:
                continue  # Already in the exact-body report.
            if 10 * min(len(phrases), len(previous)) < 9 * max(len(phrases), len(previous)):
                continue
            common = len(phrases & previous)
            union = len(phrases) + len(previous) - common
            if 10 * common >= 9 * union:
                pairs.append({
                    "paths": [other["path"], record["path"]],
                    "similarity": round(common / union, 4),
                    "authorization": [other["authorization"], record["authorization"]],
                })
        for phrase in prefix:
            prefixes[phrase].append(len(candidates))
        candidates.append((record, phrases))
    return pairs


def index_duplicates(metadata_path):
    """Report repeated IDs and equal passages without copying text into the report."""
    chunks = json.loads(metadata_path.read_text(encoding="utf-8"))
    ids = Counter()
    groups = defaultdict(list)
    for chunk in chunks:
        ids[chunk["chunk_id"]] += 1
        text = " ".join(chunk["text"].split())
        if text:
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            groups[digest].append({
                "path": chunk["relative_path"], "chunk_id": chunk["chunk_id"],
                "authorization": authorization(chunk),
            })
    repeated = [rows for rows in groups.values() if len(rows) > 1]
    return {
        "chunks": len(chunks),
        "duplicate_ids": sorted(key for key, count in ids.items() if count > 1),
        "repeated_passage_groups": len(repeated),
        "extra_occurrences": sum(len(rows) - 1 for rows in repeated),
        "repeated_passages": repeated,
    }


def audit(data_dir, *, check_near=False, index_metadata=None):
    records = [document_record(path, data_dir) for path in sorted(data_dir.rglob("*.md"))
               if path.name.lower() != "readme.md"]  # directory READMEs are not indexed
    bodies, sources = defaultdict(list), defaultdict(list)
    digest = hashlib.sha256()
    for record in records:
        digest.update(f"{record['path']}\0{record['sha256']}\n".encode())
        if record["body_chars"]:
            bodies[record["body_sha256"]].append(record)
        key = source_key(record["url"])
        if key:
            sources[key].append(record)
    duplicates = [group for group in bodies.values() if len(group) > 1]
    source_groups = [group for group in sources.values() if len(group) > 1]
    issues = [r for r in records if r["issues"]]
    report = {
        "corpus_sha256": digest.hexdigest(),
        "provenance_dates": {r["path"]: r["dates"] for r in records
                             if r["dates"].keys() & {"workbook_academic_year", "minutes_year",
                                                    "source_scraped_date", "authored_date"}},
        "missing_dates": [r["path"] for r in records if not r["dates"]],
        "summary": {"documents": len(records), "missing_dates": sum(not r["dates"] for r in records),
                    "issues": dict(Counter(issue for r in records for issue in r["issues"])),
                    "authorization": dict(Counter(",".join(r["authorization"] or ["missing_or_invalid"]) for r in records)),
                    "duplicate_body_groups": len(duplicates), "shared_source_groups": len(source_groups)},
        "issues": issues, "duplicate_bodies": duplicates, "shared_sources": source_groups,
    }
    if check_near:
        report["near_duplicates"] = near_duplicates(records, data_dir)
        report["summary"]["near_duplicate_pairs"] = len(report["near_duplicates"])
    if index_metadata:
        report["index"] = index_duplicates(index_metadata)
        report["summary"]["repeated_passage_groups"] = report["index"]["repeated_passage_groups"]
        report["summary"]["duplicate_chunk_ids"] = len(report["index"]["duplicate_ids"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-dates", action="store_true", help="Fail if any document lacks date metadata")
    parser.add_argument("--strict", action="store_true", help="Fail on YAML or authorization problems")
    parser.add_argument("--near-duplicates", action="store_true",
                        help="Flag pairs sharing at least 90%% of their combined five-word phrases")
    parser.add_argument("--index-metadata", type=Path, help="Also inspect a retrieval metadata.json")
    args = parser.parse_args()
    report = audit(args.data_dir, check_near=args.near_duplicates, index_metadata=args.index_metadata)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report["summary"], sort_keys=True))
    if (args.strict and report["issues"]) or (args.require_dates and report["missing_dates"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
