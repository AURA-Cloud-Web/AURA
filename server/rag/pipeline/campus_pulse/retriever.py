"""Read-only community evidence. Guests receive counts and aggregates only."""
import base64
import binascii
import hashlib
import json
import re

from db.connection import query
from pipeline.redis_client import _get_redis

from . import MIN_REVIEWS, entities

CATEGORIES = {"course", "professor", "food", "hostel", "tip"}


def ttl(category):
    return 21600 if category == "course" else 300


def versions():
    return {r["category"]: r["version"] for r in query("SELECT category,version FROM campus_pulse_versions")}


def _summary(category, entity, search, excerpts):
    params = [category]
    conditions = ["e.category=%s"]
    if entity:
        conditions.append("e.entity_id=%s")
        params.append(entity)
    where = " AND ".join(conditions)
    if category == "hostel":
        if search:
            where += " AND i.issue_type=%s"
            params.append(search)
        rows = query(f"""SELECT e.title,i.issue_type,i.confirmations,i.resolved_votes FROM campus_hostel_issues i
                         JOIN campus_entities e USING(entity_id) WHERE {where} AND i.status='open'
                         AND i.expires_at>now() ORDER BY i.created_at DESC LIMIT 8""", tuple(params))
        return "\n".join(f"{r['title']}: {r['issue_type']}, {r['confirmations']} report(s), "
                         f"{r['resolved_votes']} resolution vote(s)." for r in rows) or "No active matching student reports."
    where += " AND r.status='published'"
    if category == "food":
        if not excerpts:
            # Vendor names come from the student/faculty directory.
            where += " AND e.entity_id NOT LIKE 'food:vendor-%%'"
        where += " AND r.created_at >= now() - interval '24 hours'"
    if search:
        where += " AND r.search_tsv @@ plainto_tsquery('english',%s)"
        params.append(search)
    threshold = f"HAVING count(DISTINCT r.author_hash) >= {MIN_REVIEWS}" if category == "professor" else ""
    rows = query(f"""SELECT e.title,e.code,r.metrics->>'dish' AS dish,count(*) AS n,round(avg(overall_rating),1) AS rating,
                     round(avg((metrics->>'workload')::int),1) AS workload,
                     round(avg((metrics->>'grading')::int),1) AS grading,
                     round(avg((metrics->>'exam_difficulty')::int),1) AS exams,
                     round(100*avg((metrics->>'attendance_strict')::boolean::int)) AS strict
                     FROM campus_reviews r JOIN campus_entities e USING(entity_id) WHERE {where}
                     GROUP BY e.entity_id,r.metrics->>'dish' {threshold} ORDER BY max(r.created_at) DESC,e.entity_id LIMIT 6""", tuple(params))
    lines = []
    for row in rows:
        metrics = [f"{key} {row[key]}/5" for key in ("workload", "grading", "exams") if row[key] is not None]
        if row["strict"] is not None:
            metrics.append(f"{row['strict']}% described attendance as strict")
        name = (row["code"] + " — " if row["code"] else "") + row["title"]
        if row["dish"]:
            name += " — " + row["dish"]
        lines.append(f"{name}: {row['rating']}/5 from {row['n']} review(s). " + ", ".join(metrics))
    if rows and excerpts and category != "professor":
        sample = query(f"""SELECT left(body,200) AS excerpt FROM campus_reviews r JOIN campus_entities e USING(entity_id)
                           WHERE {where} ORDER BY upvotes DESC,r.created_at DESC LIMIT 2""", tuple(params))
        lines.extend("Anonymous student feedback: " + r["excerpt"] for r in sample)
    return "\n".join(lines) or "No matching published student reviews."


def document(category, entity, search, student):
    if category not in CATEGORIES:
        raise ValueError("Unknown Campus Pulse category")
    version = versions()[category]
    key = json.dumps([category, entity, search, student, version])
    cache_key = "pulse:summary:v2:" + hashlib.sha256(key.encode()).hexdigest()
    client = _get_redis()
    if client:
        try:
            cached = client.get(cache_key)
            if cached:
                return cached
        except Exception:
            pass
    summary = _summary(category, entity, search, student)
    # 2400 bytes (~600 tokens) keeps aggregate rows and student review excerpts intact.
    text = ("Campus Pulse — anonymous student reports (" + category + ")\n" + summary).encode()[:2400].decode(errors="ignore")
    if client:
        try:
            client.set(cache_key, text, ex=ttl(category))
        except Exception:
            pass
    return text


def source_document(path, student):
    match = re.fullmatch(r"campus_pulse/(course|professor|food|hostel|tip)/([a-zA-Z0-9_-]{1,64}|_all)(?:/([A-Z2-7]{1,448}))?\.md", path)
    if not match:
        raise ValueError("Invalid Campus Pulse source")
    category, slug, encoded = match.groups()
    entity = "" if slug == "_all" else f"{category}:{slug}"
    try:
        search = base64.b32decode(encoded + "=" * (-len(encoded) % 8)).decode() if encoded else ""
    except (UnicodeError, binascii.Error) as exc:
        raise ValueError("Invalid Campus Pulse search") from exc
    if len(search) > 70:
        raise ValueError("Invalid Campus Pulse search")
    if entity and not query("SELECT 1 FROM campus_entities WHERE category=%s AND entity_id=%s", (category, entity)):
        raise ValueError("Unknown Campus Pulse subject")
    return document(category, entity, search, student)


def retrieve(filters, student):
    category, terms = filters["category"], filters["lookup_terms"]
    rows = entities.matches(category, terms)
    if not student and any(row["entity_id"].startswith("food:vendor-") for row in rows):
        return None
    if len(rows) > 1 or (terms and not rows):
        return None
    entity = rows[0]["entity_id"] if rows else ""
    search = filters.get("search", "")
    text = document(category, entity, search, student)
    slug = entity.split(":", 1)[1] if entity else "_all"
    if search:
        slug += "/" + base64.b32encode(search.encode()).decode().rstrip("=")
    return {"path": f"campus_pulse/{category}/{slug}.md", "title": "Campus Pulse · " + (rows[0]["title"] if rows else category),
            "text": text}


def append_source(result, evidence, builder):
    sources = list(result.get("sources", []))
    citations = dict(result.get("citation_map", {}))
    used_ids = [int(value) for value in re.findall(r'<doc id="(\d+)"', result.get("context", ""))]
    doc_id = max([0, *used_ids, *citations]) + 1
    source = {"title": evidence["title"], "path": evidence["path"], "cluster": "Campus Pulse"}
    doc = builder._render_doc(doc_id, {**source, "relative_path": source["path"], "category": "student feedback"},
                              builder._sanitize_chunk_text(evidence["text"]))
    context = result.get("context") or "<context>\n</context>"
    citations[doc_id] = len(sources)
    return {**result, "context": context.replace("</context>", doc + "\n</context>", 1),
            "sources": [*sources, source], "citation_map": citations}
