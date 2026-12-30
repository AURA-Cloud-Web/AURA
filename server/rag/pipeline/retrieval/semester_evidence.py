"""Find whole curriculum tables independently of lexical and semantic rank."""
import re

from .programme_match import programmes_in
from .query_planner import canonicalize_informal_semester

_TOPIC = re.compile(r"\b(?:subjects?|courses?|curriculum|syllabus|electives?|credits?|modules?|coursework)\b", re.I)
_UNRELATED = re.compile(
    r"\b(?:compare|vs|versus|timetable|exams?|fees?|feedback|reviews?|attendance|registration|register(?:ing)?|fail(?:ed|ing)?|"
    r"backlogs?|probation|minimum|maximum|overload|faculty|teach\w*|prerequisites?|20\d\d|[a-z]{2,4}\d{3})\b", re.I)
_ROW = re.compile(r"^\s*Sr\.?\s*No\.?\s*:\s*(\d+)\b.*?Course Title:\s*\S", re.I | re.M)


def semester_request(query):
    """Match one named programme and semester, leaving comparisons and policy questions alone."""
    if not query or not _TOPIC.search(query) or _UNRELATED.search(query):
        return None
    if _LIST.search(query) or _RANGE.search(query):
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


_TERM = r"(?:\d{1,2}|[ivx]+)\b"
_LIST = re.compile(
    rf"\bsem(?:ester)?s?\s+{_TERM}(?:\s*(?:,\s*(?:and\s+)?|&\s*|and\s+)"
    rf"(?:sem(?:ester)?s?\s+)?{_TERM})+", re.I)


def requested_terms(query):
    """Return all explicitly requested terms or decline ambiguous combinations."""
    if not query or not _TOPIC.search(query) or _UNRELATED.search(query):
        return ()
    match = _RANGE.search(query) or _LIST.search(query)
    if not match:
        return ()
    rest = _ALL.sub(" ", query[:match.start()] + " " + query[match.end():])
    if re.search(r"\bsem(?:ester)?s?\b|\b\d+\b", rest, re.I):
        return ()
    numbers = tuple(_number(label) for label in re.findall(rf"\b{_TERM}", match[0], re.I))
    if not all(1 <= n <= len(_TERMS) for n in numbers) or len(set(numbers)) != len(numbers):
        return ()
    if match.re is _RANGE:
        return tuple(range(numbers[0], numbers[1] + 1)) if numbers[0] < numbers[1] else ()
    return numbers


def _paired_table(hit, terms):
    """Read side-by-side semester columns in a single cohort policy passage."""
    text = hit["metadata"]["text"]
    selected = []
    for n in terms:
        # A trailing total alone cannot prove that the passage includes
        # the first row. Require the preceding table boundary for later pairs.
        start = text.find(f"Semester {n}:")
        if n > 2 and (start < 0 or not re.search(r"Total\**\. L-T-P-C:[^\n]*\n\s*[^\n]*$", text[:start])):
            return None
        cells = re.findall(rf"\bSemester {n}: (.*?)(?=\. Semester \d+:|\.$)", text, re.M)
        if not cells or not cells[-1].replace("*", "").startswith("Total. L-T-P-C:"):
            return None
        slots = [cell for cell in cells[:-1] if ". L-T-P-C:" in cell
                 and not re.search(r"\b(?:honou?rs?|overload)\b", cell, re.I)]
        if (not slots or any("Total" in cell for cell in cells[:-1])
                or any(". L-T-P-C:" not in cell and "overload" not in cell.lower() for cell in cells[:-1])):
            return None
        selected.append(f"Semester {n}: {len(slots)} listed slot" + ("s" if len(slots) != 1 else ""))
    note = ("[Computed from the table, excluding honours and overload slots. "
            "Alternatives in a row count once. Listed slots may differ from required enrolments. "
            + "; ".join(selected) + "]")
    excerpt = text + "\n" + note
    return {**hit, "metadata": {**hit["metadata"], "text": excerpt, "core_text": excerpt}}


def curriculum_range(pipeline, query, scope):
    """Select requested tables from a single eligible curriculum."""
    interval = requested_terms(query)
    if not (interval or _ALL.search(query)) or not _TOPIC.search(query) or _UNRELATED.search(query):
        return []
    if not interval and re.search(r"\bsem(?:ester)?s?\s+(?:[ivx]+|\d+)\b|\d+(?:st|nd|rd|th) sem", query, re.I):
        return []
    named = programmes_in(query)
    if len(named) != 1:
        return []
    programme, = named
    first, last = (interval[0], interval[-1]) if interval else (1, None)
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    groups, summaries, sections, awards, rules = {}, {}, {}, [], {}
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
        if programmes_in(m.get("title") or "") != named:
            continue
        key = (m["relative_path"], m.get("academic_year"))
        if not (match or award or summary or block):
            if interval:
                for line in m.get("text", "").splitlines():
                    if (re.search(r"\b(?:split|both parts|instead of|in lieu of)\b", line, re.I)
                            and any(_number(label) in interval for label in re.findall(
                                rf"\bsem(?:ester)?\s+({_TERM})", line, re.I))):
                        rules.setdefault(key, {}).setdefault(m["chunk_id"], (m, []))[1].append(line)
            continue
        hit = {"id": m["chunk_id"], "metadata": m, "score": 1.0, "questions": [1]}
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
        count = _table(m, n, _TERMS[n-1]) if 1 <= n <= len(_TERMS) else 0
        if not count:
            continue
        groups.setdefault(key, {}).setdefault(n, []).append(_with_count(hit, count))
    # Prefer original tables with codes and credits to generated summaries.
    # Never stitch different files together to fill a missing semester.
    candidates = []
    for priority, documents in enumerate((groups, summaries)):
        for tables in documents.values():
            end = last or max(tables)
            terms = interval or range(first, end + 1)
            if len(terms) > 1 and all(len(tables.get(i, ())) == 1 for i in terms):
                candidates.append(((len(terms), -priority), [tables[i][0] for i in terms]))
    # Some programmes use contiguous policy passages with multiple semesters
    # per passage. Keep adjacent chunks together, including continued rows.
    for passages in sections.values():
        passages.sort(key=lambda h: h["metadata"].get("start_line", 0))
        if interval and scope and getattr(scope, "admission_year", None):
            for hit in passages:
                meta = hit["metadata"]
                if meta.get("academic_year") and (table := _paired_table(hit, interval)):
                    candidates.append(((len(interval), 1), [table]))
        labels = {_number(s) for h in passages for s in re.findall(
            r"(?im)^\**semester (\d+|[ivx]+)\b", h["metadata"]["text"])}
        if (len(labels) > 1 and labels == set(interval or range(first, (last or max(labels)) + 1))
                and all(b["metadata"]["start_line"] <= a["metadata"]["end_line"] + 1
                        for a, b in zip(passages, passages[1:]))):
            candidates.append(((len(labels), -2), passages))
    if not candidates:
        return []
    candidates.sort(key=lambda item: item[0], reverse=True)
    if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
        return []
    selected = candidates[0][1]
    source = selected[0]["metadata"]
    for meta, lines in rules.get((source["relative_path"], source.get("academic_year")), {}).values():
        text = "\n".join(lines)
        selected.append({"id": meta["chunk_id"], "score": 1.0, "questions": [1],
                         "metadata": {**meta, "text": text, "core_text": text}})
    if len(awards) == 1 and re.search(r"\b(?:graduation|graduate|degree requirements|award)\b", query, re.I):
        selected.extend(awards)
    return selected


def semester_context(pipeline, query, role, scope):
    """Use a complete, authorized multi-term table before running ranked search."""
    if not requested_terms(query) or (role == "student" and scope is None):
        return None
    hits = curriculum_range(pipeline, query, scope)
    if not hits:
        return None
    built = pipeline.builder.build(hits, retrieval_intent="general", requires_complete_list=True)
    if len(built["included"]) != len(hits) or any(
        hit["metadata"]["text"].strip() not in built["evidence_texts"].get(i, "")
        for i, hit in enumerate(hits, 1)
    ):
        return None
    return {**built, "chunks": hits, "packed_chunks": hits, "standalone_query": query,
            "top_k_after_rerank": len(hits), "plan": {"intent": "overview", "requires_complete_list": True}}
