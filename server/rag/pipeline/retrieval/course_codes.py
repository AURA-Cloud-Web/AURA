"""Match catalogue identifiers across display spellings without changing source text."""
import re

# Use horizontal whitespace so codes cannot be assembled across lines in a table.
_CODE = re.compile(r"\b([a-z]{2,5})[ \t]*[-‐‑–]?[ \t]*(\d{3,4})\b", re.I | re.ASCII)


def asks_about_course_contents(query):
    """Distinguish a request for a file from a question the file must answer."""
    return bool(
        re.search(r"\b(?:syllabus|course (?:file|policy))\b", query, re.I)
        and re.search(r"\b(?:does|did|is|are|was|were|whether|part of|cover(?:s|ed)?|"
                      r"include(?:s|d)?|topics?|chapters?|units?|mentioned|taught|weightage)\b", query, re.I)
    )


def declared_codes(metadata):
    """A structured field can hold one code, cross-listed codes, or a legacy list."""
    raw = metadata.get("course_code") or ""
    values = raw if isinstance(raw, list) else [raw]
    codes = set()
    for value in values:
        for part in re.split(r"[/,;]", str(value)):
            match = _CODE.fullmatch(part.strip())
            if match:
                codes.add(match[1].upper() + match[2])
    return codes


def normalize_codes(text, known):
    """Join variants only for known codes, leaving ordinary phrases like 'in 2026' alone."""
    if not known:
        return text

    def replace(match):
        code = match[1].upper() + match[2]
        return code if code in known else match[0]
    return _CODE.sub(replace, text)


def referenced_codes(question, known=()):
    codes = set()
    for match in _CODE.finditer(question):
        code = match[1].upper() + match[2]
        # Do not turn quantity phrases or a free-standing year into identifiers.
        if code not in known and any(c.isspace() for c in match[0]):
            if match[1].lower() in {"for", "of", "in", "at", "by", "over", "than", "from", "to", "about"}:
                continue
            if re.fullmatch(r"(?:19|20)\d{2}", match[2]):
                continue
        codes.add(code)
    return codes


def offering_term(metadata):
    """Read the term independently of the course title or source PDF name."""
    for field in ("semester", "relative_path", "title"):
        match = re.search(r"\b(autumn|winter)\b", str(metadata.get(field) or ""), re.I)
        if match:
            return match[1].lower()
    return ""


def prefer_course_offerings(query, ranked):
    """Order competing versions of the same policy section, preserving other ranks."""
    from pipeline.ingestion.chunking.metadata_extractors import normalize_academic_year_label

    if len(ranked) < 2 or re.search(
        r"\b(previous|older|past|historical|history|last|compare\w*|difference|changes?|vs|versus|all offerings)\b",
        query, re.I,
    ):
        return ranked

    terms = set(re.findall(r"\b(autumn|winter)\b", query.lower()))
    year = normalize_academic_year_label(query)
    # Count a full range such as 2026–2027 as one offering.
    years = re.findall(r"\b(20\d{2})(?:\s*[-–/]\s*(?:20)?\d{2})?\b", query)
    if len(terms) > 1 or len(years) > 1:
        return ranked

    requested = referenced_codes(query)
    groups = {}
    for index, hit in enumerate(ranked):
        meta = hit.get("metadata") or {}
        if not isinstance(meta.get("is_latest"), bool):
            continue
        codes = declared_codes(meta)
        if requested:
            codes &= requested  # Include earlier cross-listed versions of a named course.
        if not codes or not meta.get("h2"):
            continue
        label = meta.get("academic_year") or ""
        season = offering_term(meta)
        matches = (not terms or season in terms) and (not year or year == label)
        if years and not year:
            # A bare Winter 2026 is the second half of AY 2025-26.
            matches = matches and label[:4] == str(int(years[0]) - (season == "winter"))
        key = (frozenset(codes), meta["h2"])
        priority = (label, season == "winter", meta["is_latest"]) if matches else None
        groups.setdefault(key, {})[index] = priority

    result = list(ranked)
    for entries in groups.values():
        if len(entries) < 2:
            continue
        # Keep a requested offering ahead of the default. Do not promote a
        # different year when no candidate matches the user's restriction.
        best = max((rank for rank in entries.values() if rank is not None), default=None)
        if best is None:
            continue
        ordered = sorted(entries, key=lambda idx: entries[idx] == best, reverse=True)
        for dest, source in zip(entries, ordered):
            result[dest] = ranked[source]
    return result


def teaching_assignment(metadata, question, *, require_slot=False):
    """Use the cited overview rows, never the unordered faculty search tags."""
    text = metadata.get("text") or ""

    def field(name):
        match = re.search(r"^Field: \*\*" + re.escape(name) + r"\*\*\. Details: (.+)$", text, re.M)
        return match[1].removesuffix(".") if match else ""

    teachers = field("Instructor(s)")
    slot = field("Slot")
    if not teachers or re.match(r"^(?:not (?:stated|specified|available|provided)|TBA|TBD|N/A|none)\b", teachers, re.I):
        return ""
    if not slot and (require_slot or not re.search(r"\b(?:who|instructor|faculty|professor)\b", question, re.I)):
        return ""
    sections = dict(re.findall(r"Section ([A-Z]): ([^;]+)", teachers))
    requested = re.findall(r"\bsec(?:tion)?\.?\s*[-:]?\s*([A-Z])\b", question, re.I)
    if len(requested) == 1:
        section = requested[0].upper()
        if section in sections:
            teachers = f"Section {section}: {sections[section]}"
        elif sections:
            teachers = f"No assignment listed for Section {section}. Listed sections: {teachers}"
        elif not slot:
            return ""  # A general instructor row does not identify a particular section.
    label = "Instructors" if ";" in teachers or "section assignments not specified" in teachers else "Instructor"
    return f"**{label}** — {teachers}" + (f"\n\n**Slot** — {slot}" if slot else "")


def slot_assignment(metadata, question):
    """Select only the requested course row from a multi-course timetable."""
    if metadata.get("category") != "Academics - Teaching Assignments":
        return ""
    codes = referenced_codes(question)
    if len(codes) != 1:
        return ""
    code = codes.pop()
    for line in metadata.get("text", "").splitlines():
        row = re.fullmatch(r"Course code: (.+?)\. Course: (.+?)\. Category: .+?\. Instructor\(s\): (.+)\.", line)
        if row and code in row[1].split("/"):
            return f"**{row[1]} — {row[2]}**\n\n**Instructor(s)** — {row[3]}"
    return ""


def match_course_title(reference, overviews):
    """Require a unique visible course, allowing one typo in a substantial word."""
    from rapidfuzz.distance import DamerauLevenshtein

    name = re.sub(r"\b(?:in |for )?(?:winter|autumn|20\d{2}[-–/]\d{2,4}|sec(?:tion)?\.?[ -]?[a-z])\b",
                  " ", reference.casefold())
    words = re.findall(r"\w+", name)
    if not words:
        return []

    matches = {0: {}, 1: {}}
    for hit in overviews:
        meta = hit["metadata"]
        codes = tuple(sorted(declared_codes(meta)))
        if not codes:
            continue
        title = meta.get("h1") or meta.get("title") or ""
        title = re.split(r"\s+(?:winter|autumn)\s+(?:semester\s+)?20\d\d", title, flags=re.I)[0]
        tokens = re.findall(r"\w+", _CODE.sub("", title.casefold()))
        if len(tokens) != len(words):
            continue
        differences = [(a, b) for a, b in zip(words, tokens) if a != b]
        if differences:
            if len(differences) != 1:
                continue
            a, b = differences[0]
            if min(len(a), len(b)) < 5 or not (a.isalpha() and b.isalpha()):
                continue
            if DamerauLevenshtein.distance(a, b, score_cutoff=1) > 1:
                continue
        matches[len(differences)].setdefault(codes, []).append(hit)

    best = matches[0] or matches[1]
    return next(iter(best.values())) if len(best) == 1 else []
