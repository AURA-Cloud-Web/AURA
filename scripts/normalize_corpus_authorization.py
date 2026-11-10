"""Preview/apply the owner-approved access policy without changing source bodies."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

import yaml

from audit_corpus import authorization, parse_document


def decide(metadata, policy):
    existing = authorization(metadata)
    if existing:
        return existing, "preserve_existing"
    url = metadata.get("url")
    parsed = urlsplit(url) if isinstance(url, str) else None
    if parsed and parsed.scheme in {"http", "https"}:
        if parsed.hostname in policy["authenticated_hosts"]:
            return sorted(policy["authenticated_roles"]), "authenticated_source"
        if parsed.hostname in policy["public_hosts"] and parsed.path.strip("/"):
            return sorted(policy["public_roles"]), "public_source"
    return sorted(policy["unknown_roles"]), "source_review_required"


def update_header(content, roles):
    metadata, body, problem = parse_document(content)
    if problem not in (None, "missing_frontmatter"):
        raise ValueError("Repair malformed front matter before assigning authorization")
    existing = metadata.get("authorization")
    if isinstance(existing, list) and set(existing) == set(roles) and "authorisation" not in metadata:
        return content
    newline = "\r\n" if "\r\n" in content else "\n"
    match = re.match(r"^(\ufeff)?---\r?\n(.*?)\r?\n---(?:\r?\n|$)", content, re.DOTALL)
    value = json.dumps(roles)
    if not match:
        bom = "\ufeff" if content.startswith("\ufeff") else ""
        rest = content[len(bom):]
        return bom + f"---{newline}authorization: {value}{newline}---{newline}" + rest
    header = match[2]
    node = yaml.compose(header)
    replacements = []
    keys = [key.value for key, _ in node.value]
    for key, val in node.value:
        if key.value in {"authorization", "authorisation"}:
            name = key.value if len(set(keys) & {"authorization", "authorisation"}) == 2 else "authorization"
            end = val.end_mark.index
            # Block sequence marks may include the newline before the next key.
            suffix = newline if header[key.start_mark.index:end].endswith("\n") else ""
            replacements.append((key.start_mark.index, end, f"{name}: {value}" + suffix))
    if not replacements:
        header += newline + f"authorization: {value}"
    else:
        for start, end, replacement in sorted(replacements, reverse=True):
            header = header[:start] + replacement + header[end:]
    result = content[:match.start(2)] + header + content[match.end(2):]
    updated_metadata, updated_body, problem = parse_document(result)
    if problem or authorization(updated_metadata) != roles:
        raise AssertionError("Authorization update produced an invalid header")
    if updated_body != body:
        raise AssertionError("Authorization update changed the document body")
    return result


def normalize(data_dir, policy, apply=False):
    changes, review, decisions = [], [], Counter()
    pending = []
    for path in sorted(data_dir.rglob("*.md")):
        content = path.read_bytes().decode("utf-8")
        metadata, body, problem = parse_document(content)
        if problem not in (None, "missing_frontmatter"):
            raise ValueError(f"Invalid front matter: {path.relative_to(data_dir)}")
        roles, reason = decide(metadata, policy)
        decisions[reason] += 1
        if reason == "source_review_required":
            review.append(path.relative_to(data_dir).as_posix())
        updated = update_header(content, roles)
        if updated != content:
            changes.append({"path": path.relative_to(data_dir).as_posix(),
                            "roles": roles, "reason": reason,
                            "body_sha256": hashlib.sha256(body.encode()).hexdigest()})
            pending.append((path, updated))
    # Validate the complete corpus before writing any document.
    if apply:
        for path, updated in pending:
            path.write_bytes(updated.encode("utf-8"))
    return {"applied": apply, "changed_documents": len(changes), "decisions": dict(decisions),
            "review_required": review, "changes": changes}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--policy", type=Path, default=Path("reports/phase2/access-policy.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    policy = json.loads(args.policy.read_text(encoding="utf-8"))
    report = normalize(args.data_dir, policy, apply=args.apply)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("applied", "changed_documents", "decisions")}))
