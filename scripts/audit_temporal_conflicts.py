#!/usr/bin/env python3
"""Read-only, whole-tree temporal/conflict triage for the AURA knowledge base.

The manifest stores paths, hashes, counts and candidate flags, not document
contents, names, emails, phone numbers or personal numeric records. A reported
candidate is a review queue, never proof that two dated facts conflict.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess

from audit_corpus import authorization, parse_document, source_key

YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
AY = re.compile(r"\b(?:20)?\d{2}\s*[-–_/]\s*(?:20)?\d{2}\b")
NUMBER = re.compile(r"(?<![\w.])\d+(?:[,.]\d+)*(?!\w)")
CURRENCY = re.compile(r"(?:₹|\bRs\.?|\bINR\b|\bUSD\b|\bUS\s*\$|\$)\s*\d", re.I)
PERCENT = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|percent)\b", re.I)
EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", re.I)
PHONE = re.compile(r"(?<!\d)(?:\+91[- .]?)?(?:\(?0?\d{2,4}\)?[- .]?)?\d{7,10}(?!\d)")
URL = re.compile(r"https?://[^\s<>\])]+", re.I)
PROGRAMME = re.compile(r"\b(?:b[ .-]*tech|m[ .-]*tech|m[ .-]*sc|m[ .-]*des|bs[ -–]*ms|ph[ .-]*d)\b", re.I)
TOPICS = {
    "fee": r"\b(?:fees?|tuition|caution deposit|registration charge|refund|hostel rent|scholarship amount)\b",
    "admission": r"\b(?:admissions?|intake|seats?|cutoffs?|merit list|counselling|eligibility)\b",
    "calendar": r"\b(?:deadline|last date|registration date|classes begin|exam(?:ination)?|holiday|semester|orientation)\b",
    "academic": r"\b(?:credits?|cgpa|cpi|spi|grade|attendance|course load|backlog|curriculum|prerequisite)\b",
    "hostel": r"\b(?:hostel|residence|mess|food court|curfew|room allotment|visitor)\b",
    "policy": r"\b(?:policy|rules?|regulation|fine|penalty|effective|with effect from|revised|amendment)\b",
    "contact": r"\b(?:contact|helpline|office hours|dean|registrar|director|chairperson|phone|email)\b",
    "events": r"\b(?:event|workshop|conference|seminar|convocation|festival|competition|award)\b",
    "placement": r"\b(?:placements?|salary|package|ctc|stipend|recruiters?)\b",
}
TOPICS = {key: re.compile(value, re.I) for key, value in TOPICS.items()}
ARCHIVAL_ROOTS = {"alumni", "achievements", "announcements", "events", "news_articles", "careers", "cep", "research"}
ARCHIVAL_PATH = re.compile(r"(?:^|/)(?:course policies|timetable|lab|ugc|rankings|reports|newsletters|meetings|batches)(?:/|$)")


def walk_json(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from walk_json(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_json(item)
    elif value is not None:
        yield str(value)


def read_data(path):
    """Yield all textual content/cells, with no network or model use."""
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=False)
        try:
            lines = [str(sheet.title) + "\n" for sheet in book.worksheets]
            for sheet in book.worksheets:
                for row in sheet.iter_rows(values_only=True):
                    lines.append(" | ".join(str(cell) if cell is not None else "" for cell in row))
            return "\n".join(lines), {}, "xlsx_cells"
        finally:
            book.close()
    if suffix == ".pdf":
        result = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, check=True)
        text = result.stdout.decode("utf-8", errors="replace")
        if not text.strip():
            raise ValueError("image_only_pdf")
        return text, {}, "pdf_text"
    raw = path.read_text(encoding="utf-8-sig")
    if suffix == ".json":
        return "\n".join(walk_json(json.loads(raw))), {}, "json_values"
    if suffix == ".md":
        meta, body, issue = parse_document(raw)
        mode = "markdown" if issue is None else "markdown_" + issue
        return body, meta, mode
    return raw, {}, "plain_text"


def canonical_title(title):
    title = AY.sub(" ", title or "")
    title = YEAR.sub(" ", title)
    return " ".join(re.findall(r"[a-z0-9]+", title.casefold()))


def historic(path):
    parts = Path(path).parts
    return len(parts) > 1 and (parts[1] in ARCHIVAL_ROOTS or bool(ARCHIVAL_PATH.search(path)))


def scan(root: Path):
    tracked = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z", "--", "data"])
    paths = sorted(p.decode() for p in tracked.split(b"\0") if p)
    records, candidates = {}, []
    sources, titles, bodies, numeric = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for rel in paths:
        path = root / rel
        raw = path.read_bytes()
        record = {"path": rel, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                  "mode": "", "access": "not_applicable", "historical_or_series": historic(rel)}
        records[rel] = record
        try:
            text, meta, mode = read_data(path)
        except (ValueError, OSError, subprocess.CalledProcessError, UnicodeError) as exc:
            record.update(mode="read_error:" + type(exc).__name__, status="blocked")
            continue
        record.update(mode=mode, status="scanned", lines=len(text.splitlines()),
                      years=len(YEAR.findall(text)), academic_year_patterns=len(AY.findall(text)),
                      numbers=len(NUMBER.findall(text)), currency=len(CURRENCY.findall(text)),
                      percentages=len(PERCENT.findall(text)), emails=len(EMAIL.findall(text)),
                      phone_patterns=len(PHONE.findall(text)), links=len(URL.findall(text)),
                      programme_mentions=len(PROGRAMME.findall(text)))
        for key, pattern in TOPICS.items():
            record[key] = len(pattern.findall(text))
        try:
            roles = authorization(meta)
        except ValueError:
            roles = None
        if meta:
            record["access"] = "public" if roles and "public" in roles else "restricted_or_unknown"
        record["metadata_year"] = str(meta.get("academic_year", meta.get("document_year", "")) or "")
        record["is_latest"] = meta.get("is_latest", "")
        body = re.sub(r"\s+", " ", text).strip()
        if body:
            bodies[hashlib.sha256(body.encode()).hexdigest()].append(rel)
        try:
            key = source_key(meta.get("url"))
        except ValueError:
            key = None
        if key:
            sources[key].append(rel)
        title = canonical_title(meta.get("title", ""))
        if title:
            titles[title].append(rel)
        # Numeric comparisons are candidates only, and limited to public
        # operational files; no claim text or values enter output.
        if record["access"] != "public" or record["historical_or_series"]:
            continue
        heading = ""
        for line_no, line in enumerate(text.splitlines(), 1):
            if line.startswith("#"):
                heading = line
            # Currency/percent/range lines sharing a normalized sentence are
            # especially useful for locating divergent duplicated guidance.
            if not NUMBER.search(line) or not (CURRENCY.search(line) or PERCENT.search(line)
                    or any(TOPICS[k].search(heading + " " + line) for k in ("fee", "academic", "calendar", "admission", "hostel", "policy"))):
                continue
            values = tuple(NUMBER.findall(line))
            anchor = NUMBER.sub("#", line.casefold())
            anchor = re.sub(r"[^a-z#]+", " ", anchor).strip()
            if len(anchor) < 16 or len(anchor.split()) < 3 or EMAIL.search(line) or PHONE.search(line):
                continue
            numeric[anchor].append((rel, line_no, values))
    for kind, groups in (("same_source_url", sources), ("same_title_without_date", titles), ("duplicate_body", bodies)):
        for group in groups.values():
            unique = sorted(set(group))
            if len(unique) > 1:
                candidates.append({"kind": kind, "locations": [{"path": path} for path in unique]})
    for group in numeric.values():
        paths = {p for p, _, _ in group}
        values = {v for _, _, v in group}
        if len(paths) > 1 and len(values) > 1:
            candidates.append({"kind": "similar_numeric_claim_different_value",
                               "locations": [{"path": p, "body_line": n} for p, n, _ in group]})
    for candidate in candidates:
        for location in candidate["locations"]:
            record = records[location["path"]]
            record["candidate_groups"] = record.get("candidate_groups", 0) + 1
    return list(records.values()), candidates


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--reviewed", type=Path, help="JSON mapping of paths to human-review dispositions")
    args = parser.parse_args()
    records, candidates = scan(args.root)
    dispositions = json.loads(args.reviewed.read_text()) if args.reviewed else {}
    for record in records:
        record["review_disposition"] = dispositions.get(record["path"], "automated_scan_only")
        record.setdefault("candidate_groups", 0)
    keys = list(dict.fromkeys(key for row in records for key in row))
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    with args.manifest.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, keys, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    args.candidates.write_text(json.dumps(candidates, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({
        "files": len(records), "formats": dict(Counter(r["mode"] for r in records)),
        "statuses": dict(Counter(r["status"] for r in records)),
        "candidates": dict(Counter(c["kind"] for c in candidates)),
        "review": dict(Counter(r["review_disposition"] for r in records)),
    }, indent=2))


if __name__ == "__main__":
    main()
