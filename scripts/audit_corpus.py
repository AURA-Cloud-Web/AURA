"""Read-only corpus checks for authorization, YAML and duplicate sources."""

import argparse
from collections import Counter, defaultdict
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
        "dates": {key: str(metadata[key]) for key in ("scraped_date", "reverified_date") if metadata.get(key)},
        "sha256": hashlib.sha256(raw).hexdigest(),
        "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "body_chars": len(body), "issues": issues,
    }


def audit(data_dir):
    records = [document_record(path, data_dir) for path in sorted(data_dir.rglob("*.md"))]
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
    return {
        "corpus_sha256": digest.hexdigest(),
        "summary": {"documents": len(records),
                    "issues": dict(Counter(issue for r in records for issue in r["issues"])),
                    "authorization": dict(Counter(",".join(r["authorization"] or ["missing_or_invalid"]) for r in records)),
                    "duplicate_body_groups": len(duplicates), "shared_source_groups": len(source_groups)},
        "issues": issues, "duplicate_bodies": duplicates, "shared_sources": source_groups,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--strict", action="store_true", help="Fail on YAML or authorization problems")
    args = parser.parse_args()
    report = audit(args.data_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report["summary"], sort_keys=True))
    if args.strict and report["issues"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
