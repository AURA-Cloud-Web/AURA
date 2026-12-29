"""Find whole curriculum tables independently of lexical and semantic rank."""
import re

from .programme_match import programmes_in
from .query_planner import canonicalize_informal_semester

_TOPIC = re.compile(r"\b(?:subjects?|courses?|curriculum|syllabus|electives?|credits?|modules?|coursework)\b", re.I)
_UNRELATED = re.compile(
    r"\b(?:compare|vs|versus|timetable|exams?|fees?|feedback|reviews?|attendance|registration|"
    r"backlogs?|probation|minimum|maximum|overload|faculty|teach\w*|prerequisites?|20\d\d|[a-z]{2,4}\d{3})\b", re.I)
_ROW = re.compile(r"^\s*Sr\.?\s*No\.?\s*:\s*(\d+)\b.*?Course Title:\s*\S", re.I | re.M)


def semester_request(query):
    """Match one named programme and semester, leaving comparisons and policy questions alone."""
    if not query or not _TOPIC.search(query) or _UNRELATED.search(query):
        return None
    query = re.sub(r"\bsem(?:ester)?[ .-]*(?=\d)", "semester ", query, flags=re.I)
    if len(re.findall(r"\bsem(?:ester)?s?\b", query, re.I)) != 1:
        return None
    if re.search(r"\b(?:and|or|to)\s+(?:\d+|[ivx]+)\b", query, re.I):
        return None
    named = programmes_in(query)
    term = canonicalize_informal_semester(query, {})
    if len(named) == 1 and term:
        return next(iter(named)), term["semester"], term["semester_roman"]
    return None


def _table(meta, number, roman):
    heading = str(meta.get("h3") or "").strip().lower()
    text = meta.get("text") or ""
    if heading in (f"semester {number}", f"semester {roman.lower()}"):
        # Count numbered slots, never totals, credit ranges or alternatives
        # within one row. A trailing total and contiguous numbering distinguish
        # a complete table from a chunk cut mid-semester.
        rows = [int(n) for n in _ROW.findall(text)]
        if rows and rows == list(range(1, len(rows) + 1)) and re.search(
            r"\btotal credits?\b", text, re.I
        ):
            return len(rows)
    return 0


def semester_evidence(pipeline, query, scope):
    request = semester_request(query)
    if not request:
        return []
    programme, number, roman = request
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    tables, sections, summaries = [], [], []
    for meta in getattr(lexical, "chunks", ()):
        if meta.get("programme_id") != programme or meta.get("applicability_scope") != "curriculum":
            continue
        roles = meta.get("authorization") or []
        if "public" not in ([roles] if isinstance(roles, str) else roles):
            continue
        if scope is not None and not scope.document_is_eligible(meta):
            continue
        title = meta.get("title") or ""
        if re.search(r"\b(?:minor|honou?rs)\b", title, re.I) and not re.search(
            r"\b(?:minor|honou?rs)\b", query, re.I
        ):
            continue
        named = programmes_in(title)
        if named and programme not in named:
            continue
        hit = {"id": meta["chunk_id"], "metadata": meta, "score": 1.0, "questions": [1]}
        count = _table(meta, number, roman)
        if count:
            tables.append(_with_count(hit, count))
            continue
        text = meta.get("text") or ""
        # Some policies place several semester tables in a single chunk.
        # Select the matching block without treating a chunk boundary as
        # proof that every course has been retrieved.
        block = re.search(
            rf"(?im)^\**semester (?:{roman}|{number})\b[^\n]*\n(?:Course: [^\n]+(?:\n|$))+",
            text,
        )
        if block:
            excerpt = block[0].strip()
            section = {**hit, "metadata": {**meta, "text": excerpt, "core_text": excerpt}}
            if re.match(r"\s*\**Semester \w+\b", text[block.end():], re.I):
                section = _with_count(section, excerpt.count("\nCourse: "))
            sections.append(section)
        elif (meta.get("h1") == "Semester Curriculum Overview"
              and str(meta.get("semester")).upper() in (roman, str(number))):
            rows = [line for line in text.splitlines() if line.startswith("- ")]
            if rows and all(" | " in line for line in rows):
                summaries.append(_with_count(hit, len(rows)))
    # Never add rows from different versions of the curriculum together.
    complete = [s for s in sections if "listed_slots" in s]
    return (tables or complete or summaries or sections)[:3]


def _with_count(hit, count):
    # Keep the source and line span intact. Distinguish the arithmetic from
    # quoted material and avoid implying an individual enrolment obligation.
    meta = hit["metadata"]
    note = f"[Computed from this semester list: {count} listed slots, counting alternatives in a row once.]"
    text = meta["text"] + "\n" + note
    return {**hit, "listed_slots": count, "metadata": {**meta, "text": text, "core_text": text}}


_TERMS = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X")
_RANGE = re.compile(
    r"\bsem(?:ester)?s?\s+(\d{1,2}|[ivx]+)\s*(?:to|through|[-–—])\s*"
    r"(?:sem(?:ester)?\s+)?(\d{1,2}|[ivx]+)\b", re.I)
_ALL = re.compile(r"\b(?:semester[- ]wise|all semesters|every semester|full curriculum|complete curriculum)\b", re.I)


def _number(label):
    label = label.upper()
    if label.isdigit():
        return int(label)
    return _TERMS.index(label) + 1 if label in _TERMS else 0


def curriculum_range(pipeline, query, scope):
    """Select consecutive complete tables from a single eligible curriculum."""
    interval = _RANGE.search(query)
    if not (interval or _ALL.search(query)) or not _TOPIC.search(query) or _UNRELATED.search(query):
        return []
    if not interval and re.search(r"\bsem(?:ester)?\s+(?:[ivx]+|\d+)\b|\d+(?:st|nd|rd|th) sem", query, re.I):
        return []
    named = programmes_in(query)
    if len(named) != 1:
        return []
    programme, = named
    first, last = (map(_number, interval.groups()) if interval else (1, None))
    if interval and not 1 <= first < last <= len(_TERMS):
        return []
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    groups, summaries, sections, awards = {}, {}, {}, []
    for m in getattr(lexical, "chunks", ()):
        if (m.get("applicability_scope") != "curriculum" or m.get("is_latest") is False
                or m.get("programme_id") != programme or not m.get("relative_path")):
            continue
        roles = m.get("authorization") or []
        if "public" not in ([roles] if isinstance(roles, str) else roles):
            continue
        if scope is not None and not scope.document_is_eligible(m):
            continue
        match = re.fullmatch(r"Semester (\d{1,2}|[ivx]+)", m.get("h3") or "", re.I)
        award = "award of degree" in (m.get("h2") or "").lower()
        summary = m.get("h1") == "Semester Curriculum Overview"
        block = "course structure by semester" in (m.get("h3") or "").lower()
        if not (match or award or summary or block) or programmes_in(m.get("title") or "") != named:
            continue
        hit = {"id": m["chunk_id"], "metadata": m, "score": 1.0, "questions": [1]}
        key = (m["relative_path"], m.get("academic_year"))
        if summary:
            n = _number(str(m.get("semester")))
            rows = [line for line in m["text"].splitlines() if line.startswith("- ")]
            if n and rows and all(" | " in line for line in rows):
                summaries.setdefault(key, {}).setdefault(n, []).append(hit)
            continue
        if block:
            sections.setdefault(key, []).append(hit)
            continue
        if award:
            if re.search(r"\bminimum \d+ total (?:course )?credits", m["text"], re.I):
                awards.append(hit)
            continue
        n = _number(match[1])
        if not 1 <= n <= len(_TERMS) or not _table(m, n, _TERMS[n-1]):
            continue
        groups.setdefault(key, {}).setdefault(n, []).append(hit)
    # Prefer original tables with codes and credits to generated summaries.
    # Never stitch different files together to fill a missing semester.
    candidates = []
    for priority, documents in enumerate((groups, summaries)):
        for tables in documents.values():
            end = last or max(tables)
            terms = range(first, end + 1)
            if end > first and all(len(tables.get(i, ())) == 1 for i in terms):
                candidates.append(((len(terms), -priority), [tables[i][0] for i in terms]))
    # Some programmes use contiguous policy passages with multiple semesters
    # per passage. Keep adjacent chunks together, including continued rows.
    for passages in sections.values():
        passages.sort(key=lambda h: h["metadata"]["start_line"])
        labels = {_number(s) for h in passages for s in re.findall(
            r"(?im)^\**semester (\d+|[ivx]+)\b", h["metadata"]["text"])}
        if (len(labels) > 1 and labels == set(range(first, (last or max(labels)) + 1))
                and all(b["metadata"]["start_line"] <= a["metadata"]["end_line"] + 1
                        for a, b in zip(passages, passages[1:]))):
            candidates.append(((len(labels), -2), passages))
    if not candidates:
        return []
    candidates.sort(key=lambda item: item[0], reverse=True)
    if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
        return []
    selected = candidates[0][1]
    if len(awards) == 1 and re.search(r"\b(?:graduation|graduate|degree requirements|award)\b", query, re.I):
        selected.extend(awards)
    return selected
