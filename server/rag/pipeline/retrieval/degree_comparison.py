"""Compare complete, explicitly named public degree policies without remote inference."""
import re

from .programme_match import programme_spans, programmes_in


def _targets(query):
    if not re.search(r"\b(compare|comparison|vs|versus|differences?)\b", query, re.I):
        return []
    spans = programme_spans(query)
    if len(spans) != 2:
        return []
    names = [query[start:end] for start, end in spans]
    targets = [programmes_in(name) for name in names]
    if any(len(ids) != 1 for ids in targets) or targets[0] == targets[1]:
        return []
    # Reject extra qualifiers, personal questions and year-specific requests.
    for start, end in reversed(spans):
        query = query[:start] + " " + query[end:]
    words = set(re.findall(r"\w+", query.lower()))
    if not words.intersection({"requirements", "credits", "graduation"}):
        return []
    allowed = set(
        "please compare comparison vs versus difference differences between the in of for and with "
        "including academic graduation degree award requirements minimum total credits compulsory "
        "mandatory courses core subjects foundation electives elective cpi programmes programs".split()
    )
    if words - allowed:
        return []
    return [(name, next(iter(ids))) for name, ids in zip(names, targets)]


def _award(text):
    # The first clause states the completion rule. Require the final clause
    # as well so a split passage cannot silently drop part of the requirements.
    items = re.split(r"(?m)^[a-z]\.\s+", text)[1:]
    if re.findall(r"(?m)^([a-z])\. ", text) != list("abcdef"):
        return None
    if not re.search(r"Minimum \d+ total (?:course )?credits", text) or not all(i.strip() for i in items):
        return None
    if not all(word in text.lower() for word in ("foundation", "elective")):
        return None
    return [" ".join(item.split()).replace(" - ", " · ") for item in items]


def degree_comparison(query, chunks):
    targets = _targets(query)
    if not targets:
        return None
    policies = {key: [] for _, key in targets}
    mandatory = {}
    for meta in chunks:
        path = meta.get("relative_path") or ""
        if not path.startswith("data/academics/academic_requirements/"):
            continue
        roles = meta.get("authorization") or []
        if "public" not in ([roles] if isinstance(roles, str) else roles):
            continue
        if meta.get("applicability_scope") != "curriculum" or meta.get("is_latest") is False:
            continue
        # Specialisations can share a parent programme_id. Match the full title.
        ids = programmes_in(meta.get("title") or "")
        if len(ids) != 1 or not ids.issubset(policies):
            continue
        text = meta.get("text") or ""
        if "award of degree" in (meta.get("h2") or "").lower():
            if items := _award(text):
                policies[next(iter(ids))].append((meta, items))
        if count := re.search(r"(\d+) mandatory .*core courses", meta.get("h3") or "", re.I):
            courses = re.findall(r"(?m)^\d+\. (.+)$", text)
            if len(courses) == int(count[1]):
                mandatory[path] = (meta, courses)

    if any(len(matches) != 1 for matches in policies.values()):
        return None
    lines, sources = [], []
    # Coursework and whole-degree totals may have different denominators.
    # Retain the policy labels rather than subtracting incomparable figures.
    summary = []
    for name, key in targets:
        meta, _ = policies[key][0]
        text = meta["text"]
        credits = re.search(r"Minimum (\d+ total (?:course )?credits)", text)[1]
        additional = re.search(r"Plus a minimum of (\d+ credits from [^.]+)", text, re.I)
        if additional:
            credits += " + " + additional[1]
        foundation = re.search(r"(\d+) foundation", text)
        cpi = re.search(r"Minimum Final CPI of (\d+\.\d+)", text)
        summary.append(f"| {name} | {credits} | {foundation[1] if foundation else 'See policy'} | "
                       f"{cpi[1] if cpi else 'See policy'} |")
    lines.extend(["| Programme | Minimum credits | Foundation credits | Minimum final CPI |",
                  "|---|---|---|---|", *summary, ""])
    for name, key in targets:
        meta, items = policies[key][0]
        year = meta.get("academic_year")
        lines.append(f"### {name}" + (f" ({year} policy)" if year else ""))
        lines.extend(f"- {item}" for item in items)
        evidence = [meta]
        if core := mandatory.get(meta["relative_path"]):
            evidence.append(core[0])
            lines.append("- **Mandatory specialisation courses** — " + ", ".join(core[1]))
        for source in evidence:
            sources.append({**{k: source.get(k) for k in ("title", "cluster", "start_line", "end_line", "academic_year", "authorization")},
                            "path": source["relative_path"], "file": source["relative_path"]})
        lines.append("")
    return {"answer": "\n".join(lines).strip(), "sources": sources}
