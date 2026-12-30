"""Evaluate explicit constraints over authorized, typed rows before top-k truncation."""
import re
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise

from .programme_match import programme_spans
from .rbac import get_allowed_roles
from .word_forms import normalize_degrees, word_root

_NUM = r"\d{1,7}(?:\.\d{1,2})?"
_MONEY = r"(?:(?:₹|rs\.?|rupees?|inr)\s*)?"
_BOUND = re.compile(
    rf"(?<![a-z])(?P<op>at least|no less than|at most|no more than|up to|upto|within|under|below|"
    rf"less than|cheaper than|fewer than|over|above|more than|greater than|exactly|<=|>=|<|>|=)"
    rf"\s*{_MONEY}(?P<n>{_NUM})(?![\d.])"
)
_RANGE = re.compile(rf"(?:between|from)\s+{_MONEY}({_NUM})\s*(?:and|to|-)\s*{_MONEY}({_NUM})(?![\d.])")
_CODE = re.compile(r"\b([a-z]{2,4})[- ]?(\d{3,4}[a-z]?)\b")
_PRICE = re.compile(r"\bItem: (.+?)\. Price \(₹\): ₹([\d.]+?)(?:\. |$)", re.MULTILINE)
_COURSE = re.compile(r"^Course Name: (.+)\nCourse Code: ([A-Z]{2,4}\d{3,4}[A-Z]?)\nSemester: (.+)\nCredits: (\d+(?:\.\d+)?)\s*$", re.MULTILINE)
_POLICY = re.compile(
    r"Field: Course Code\. Details: ([A-Z]{2,4}\d{3,4}[A-Z]?)\.\s+"
    r"Field: Course Name\. Details: ([^\n]+?)\.\s+"
    r"(?:Field: [^\n]+\n)*?Field: Credits\. Details: (?:\d+(?:\.\d+)?-){0,3}(\d+(?:\.\d+)?)(?=[ .\n]|$)"
)
_SEATS = re.compile(r"^Program: (B\.Tech .+?)\. All-India: (\d+)\. Gujarat \(ACPC\): (\d+)\. NRI / Foreign National \(DAFS\): (\d+)\.", re.MULTILINE)
_GRADE = re.compile(r"^Letter Grade: ([A-Z][A-Z+-]?)\. (?:Grade )?Points: (\d+(?:\.\d+)?)(?:\. |\.?$)", re.MULTILINE)
_ROMAN = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x")


@dataclass
class Fact:
    label: str
    value: Decimal
    meta: dict


def _bounds(text):
    checks = []
    for span in _RANGE.finditer(text):
        low, high = map(Decimal, span.groups())
        checks.append(lambda x, lo=low, hi=high: lo <= x <= hi)
    text = _RANGE.sub(" ", text)
    for match in _BOUND.finditer(text):
        op, value = match["op"], Decimal(match["n"])
        if op in ("at least", "no less than", ">="):
            checks.append(lambda x, v=value: x >= v)
        elif op in ("at most", "no more than", "up to", "upto", "within", "<="):
            checks.append(lambda x, v=value: x <= v)
        elif op in ("under", "below", "less than", "cheaper than", "fewer than", "<"):
            checks.append(lambda x, v=value: x < v)
        elif op in ("exactly", "="):
            checks.append(lambda x, v=value: x == v)
        else:
            checks.append(lambda x, v=value: x > v)
    return _BOUND.sub(" ", text), (lambda x: all(test(x) for test in checks)) if checks else None


def _authorized_chunks(chunks, ctx, marker):
    role = ctx.effective_role if ctx else "public"
    scope = getattr(ctx, "academic_scope", None)
    roles = set(get_allowed_roles(role))
    if role == "student" and scope is None:
        roles = {"public"}
    for meta in chunks:
        text = meta.get("text") or ""
        if not text or marker not in text:
            continue
        labels = meta.get("authorization") or []
        if not roles.intersection([labels] if isinstance(labels, str) else labels):
            continue
        if scope is not None and not scope.document_is_eligible(meta):
            continue
        yield meta


def _facts(chunks, ctx, field, semester, column):
    marker = {"points": "Letter Grade:", "price": "Price (₹):", "credits": "Course Code", "seats": "All-India:"}[field]
    for meta in _authorized_chunks(chunks, ctx, marker):
        text = meta["text"].replace("**", "")
        if field == "price":
            for item, value in _PRICE.findall(text):
                if re.fullmatch(_NUM, value):
                    yield Fact(item, Decimal(value), meta)
        elif field == "points":
            for grade, value in _GRADE.findall(text):
                yield Fact(grade, Decimal(value), meta)
        elif field == "credits":
            if not semester:
                for code, name, value in _POLICY.findall(text):
                    yield Fact(f"{code} — {name}", Decimal(value), meta)
            for name, code, term, value in _COURSE.findall(text):
                if not semester or term.lower().removeprefix("semester ") == semester:
                    yield Fact(f"{code} — {name}", Decimal(value), meta)
        else:
            for line in _SEATS.findall(text):
                value = int(line[column]) if column else sum(map(int, line[1:]))
                yield Fact(line[0], Decimal(value), meta)


def _render(rows, field, operation, codes, column):
    def amount(number):
        unit = field.rstrip("s") if number == 1 else field
        return f"₹{number}" if field == "price" else f"{number} {unit}"

    rows.sort(key=lambda row: (row.value, row.label))
    if operation in ("max", "min") and rows:
        target = rows[-1 if operation == "max" else 0].value
        rows = [r for r in rows if r.value == target]
    if codes and operation in ("sum", "difference", "compare") and {r.label.split()[0] for r in rows} != codes:
        return None
    if not rows:
        return None
    lines = []
    if field == "seats":
        channel = ("All-India + Gujarat + DAFS", "All-India", "Gujarat (ACPC)", "NRI (DAFS)")[column]
        lines.append(f"**B.Tech intake · {channel}**")
    if operation == "compare" and len(rows) == 2:
        if rows[0].value == rows[1].value:
            lines.append("Both have the same value.")
        else:
            lines.append(f"{rows[1].label.split()[0]} has {amount(rows[1].value - rows[0].value)} more than {rows[0].label.split()[0]}.")
    if operation == "sum":
        expression = " + ".join(str(r.value) for r in rows)
        lines.append(f"Total: {expression} = **{amount(sum(r.value for r in rows))}**.")
    elif operation == "difference":
        lines.append(f"Difference: **{amount(rows[-1].value - rows[0].value)}**.")
    elif operation in ("min", "max"):
        lines.append("Lowest listed value" if operation == "min" else "Highest listed value")
    elif operation != "compare":
        noun = {"price": "menu items", "credits": "courses", "points": "letter grades", "seats": "programmes"}[field]
        lines.append(f"I found **{len(rows)}** matching {noun}." if len(rows) > 1 else "I found **1** match.")
        if field == "price":
            lines.append("I counted only items with one listed price.")
    if len(rows) > 15 and operation != "sum":
        lines.append("Showing 15 examples across the matching range.")
        rows = [rows[i * (len(rows) - 1) // 14] for i in range(15)]
    sources = {}
    for row in rows:
        m = row.meta
        sources[m["relative_path"]] = {"title": m.get("title") or m["relative_path"],
                                       "path": m["relative_path"], "cluster": m.get("cluster")}
        lines.append(f"- {row.label} — {amount(row.value)}")
    return {"answer": "\n".join(lines), "sources": list(sources.values())}


def _parse_calculation(query):
    """Return None for unhandled qualifiers rather than silently dropping them."""
    text = normalize_degrees(" ".join(query.casefold().split()).rstrip("?.!"))
    text = text.replace("≤", "<=").replace("≥", ">=")
    if re.search(r"\bcredits?\b", text):
        field = "credits"
    elif re.search(r"\bgrades?\b", text) and re.search(r"\bpoints?\b", text):
        field = "points"
    elif re.search(r"\bseats?\b", text):
        field = "seats"
    elif re.search(r"\b(?:eat|food|canteen|cafeteria|menu|snacks?|dishes|meals?|lunch|breakfast|dinner)\b", text):
        field = "price"
    else:
        return None
    if text.count("?") or re.search(r"\b(?:not|except|unless|without|excluding|instead|either|neither)\b", text):
        return None
    if field != "price" and re.search(r"₹|\b(?:rupees?|inr|rs)\b", text):
        return None
    remaining, check = _bounds(text)
    operations = {"min": "cheapest|lowest|fewest|least", "max": "costliest|highest|most",
                  "difference": "difference|how many more", "sum": "sum|total|combined",
                  "compare": "compare|versus|vs|more credits|fewer credits"}
    operation = next((k for k, words in operations.items() if re.search(rf"\b(?:{words})\b", remaining)), "")
    codes = {"".join(c).upper() for c in _CODE.findall(remaining)} if field == "credits" else set()
    if codes and re.search(r"\b(together|combined|total|sum|add up to)\b", remaining):
        operation = "sum"
        remaining = re.sub(r"\b(together|add up to|give|will|would|if|take|taking|reach)\b", " ", remaining)
    if codes and operation == "compare":
        remaining = re.sub(r"\bor\b", " ", remaining)
    if check and re.search(r"\bor\b", text):
        return None
    if not check and not operation:
        return None
    if operation in ("sum", "difference", "compare") and not 2 <= len(codes) <= 10:
        return None
    if operation in ("difference", "compare") and check:
        return None
    if operation == "difference" and len(codes) != 2:
        return None
    if field == "price" and re.search(r"\b(?:credits?|seats?|fees?|per|each|calories|hours?|people)\b", text):
        return None
    semester = None
    term = re.search(r"\b(?:sem|semester)\s*(10|[1-9]|[ivx]+)\b", remaining)
    if term:
        if field != "credits":
            return None
        semester = _ROMAN[int(term[1])-1] if term[1].isdigit() else term[1]
        remaining = remaining.replace(term[0], " ")
    if codes:
        remaining = _CODE.sub(" ", remaining)
    column = 0
    if field == "seats":
        for i, channel in enumerate(("all[- ]india", "gujarat|acpc", "nri|dafs"), 1):
            if re.search(rf"\b(?:{channel})\b", remaining):
                if column:
                    return None
                column = i
                remaining = re.sub(rf"\b(?:{channel})\b", " ", remaining)
    # Keep substantive modifiers as source filters. Do not strip negation,
    # dietary restrictions, years or other conditions we cannot verify.
    words = set(re.findall(r"\w+", remaining))
    ignored = {
        "what", "is", "are", "which", "options", "available", "to", "eat", "at", "campus", "on", "in",
        "the", "a", "an", "of", "for", "with", "do", "does", "have", "has", "carry", "carries", "how",
        "many", "can", "i", "get", "find", "list", "give", "show", "me", "there", "and", "between",
        "that", "cost", "costs", "priced", "price", "prices", "rupees", "rupee", "inr", "rs", "dau",
        "all", "from", "than", "more", "compare", "versus", "vs", "difference", "sum", "total",
        "combined", "cheapest", "lowest", "fewest", "least", "costliest", "highest", "most",
    }
    ignored.update({"price": "food foods canteen cafeteria menu items item dishes dish",
                    "credits": "courses course subjects subject credits credit fewer",
                    "points": "grades grade points point letter letters worth",
                    "seats": "seats seat programs program programmes programme branches branch"}[field].split())
    filters = words - ignored
    if filters.intersection({"or", "only", "non", "veg", "vegetarian", "vegan"}):
        return None
    return field, semester, column, codes, operation, check, filters


def is_simple_calculation(query):
    """A complete typed request with no free-form subject or extra directives."""
    parsed = _parse_calculation(query)
    return bool(parsed and not parsed[-1])


def answer(query, chunks, ctx):
    parsed = _parse_calculation(query)
    if not parsed:
        return None
    field, semester, column, codes, operation, check, filters = parsed
    records = {}
    conflicts = set()
    roots = {word_root(w) for w in filters}
    for fact in _facts(chunks, ctx, field, semester, column):
        code = fact.label.split()[0]
        if codes and code not in codes:
            continue
        subject = fact.label
        if field in {"credits", "points"}:
            subject += " " + str(fact.meta.get("programme_id") or "") + " " + str(fact.meta.get("title") or "")
        terms = set(re.findall(r"\w+", normalize_degrees(subject.casefold())))
        if roots and not roots <= {word_root(w) for w in terms}:
            continue
        key = code if field == "credits" else fact.label
        if key in records and records[key].value != fact.value:
            conflicts.add(key)
        records.setdefault(key, fact)
    if conflicts and (codes or operation):
        return None
    for key in conflicts:
        del records[key]
    if not records or (codes and not codes <= records.keys()):
        return None
    if operation == "sum" and check:
        rows = list(records.values())
        result = _render(rows, field, operation, codes, column)
        met = check(sum(r.value for r in rows))
        result["answer"] = ("Yes. " if met else "No. ") + result["answer"]
        return result
    matched = [r for r in records.values() if check is None or check(r.value)]
    if not matched and not conflicts:
        source = next(iter(records.values())).meta
        return {"answer": "No matching entries among the accessible records with a single listed value.",
                "sources": [{"title": source.get("title") or source["relative_path"], "path": source["relative_path"]}]}
    result = _render(matched, field, operation, codes, column)
    if result and conflicts:
        result["answer"] += "\n\nEntries with conflicting values were excluded. Specify a programme or year to narrow the search."
    return result


def comparison_parts(query):
    """Split comparisons into evidence searches, keeping named subjects intact."""
    text = " ".join(query.split()).rstrip("?.!")
    # Explicit shared facets may contain conjunctions; they are not subjects.
    shared_facets = None
    facet_match = re.search(r"\s+(?:in terms of|with respect to)\s+([^?;]+)$", text, re.IGNORECASE)
    if facet_match:
        shared_facets = facet_match.group(1).strip()
        text = text[:facet_match.start()]
    elif re.search(r"\b(?:compare|vs\.?|versus|difference(?:s)? between)\b", text, re.IGNORECASE):
        spans = programme_spans(text)
        if len(spans) >= 2 and all(
            re.fullmatch(r"\s*(?:,\s*)?(?:and|with|vs\.?|versus)?\s*", text[left[1]:right[0]], re.IGNORECASE)
            for left, right in pairwise(spans)
        ):
            trailing = text[spans[-1][1]:].strip()
            if re.fullmatch(
                r"(?:fees?|tuition|seats?|intake|eligibility|admission requirements|curriculum|placements?|hostel policies)"
                r"(?:\s+and\s+(?:fees?|tuition|seats?|intake|eligibility|curriculum|placements?))*"
                r"(?:\s+(?:in|for|during)\s+(?:(?:Autumn|Winter)\s+)?20\d{2}[-–/]\d{2,4})?",
                trailing, re.IGNORECASE,
            ):
                shared_facets = trailing
                text = text[:spans[-1][1]]

    def separators_outside_programmes(subjects):
        spans = programme_spans(subjects)
        separators = re.finditer(
            r"\s*(?:,\s*(?:and\s+)?|\s+(?:and|with|vs\.?|versus)\s+)\s*",
            subjects, re.IGNORECASE,
        )
        parts, cursor = [], 0
        for separator in separators:
            if any(separator.start() < end and separator.end() > start for start, end in spans):
                continue
            parts.append(subjects[cursor:separator.start()].strip())
            cursor = separator.end()
        parts.append(subjects[cursor:].strip())
        return parts

    natural = re.fullmatch(
        r"(?:how (?:do|does) )?(.{2,120}?) compare (?:to|with|against) (.{2,120})",
        text, re.IGNORECASE,
    )
    directional = re.fullmatch(
        r"which (?:has|offers) (.{2,60}?),\s*(.{2,120}?) (?:or|and) (.{2,120})",
        text, re.IGNORECASE,
    )
    if natural:
        attribute, terms = None, list(natural.groups())
    elif directional:
        attribute, left, right = directional.groups()
        attribute = re.sub(r"^(?:lower|higher|more|less)\s+", "", attribute, flags=re.IGNORECASE)
        terms = [left, right]
    else:
        match = re.fullmatch(
            r"(?:please )?(?:compare|(?:what(?:'s| is| are) the )?differences? between) "
            r"(?:(.{2,60}?) (?:of|for|between) )?(.{2,240})", text, re.IGNORECASE,
        )
        if match:
            attribute, subjects = match.groups()
            terms = separators_outside_programmes(subjects)
        else:
            match = re.fullmatch(r"(.{2,120}?) (?:vs\.?|versus) (.{2,120})", text, re.IGNORECASE)
            if not match:
                return []
            attribute, terms = None, separators_outside_programmes(text)
    if not 2 <= len(terms) <= 3 or any(not 2 <= len(term) <= 120 for term in terms):
        return []
    for term in terms:
        # An internal conjunction of a recognized programme is part of the name.
        residual = list(term)
        for start, end in programme_spans(term):
            residual[start:end] = " " * (end - start)
        if re.search(r"\b(?:and|versus|vs|or|but|except|not)\b|[?;]", "".join(residual), re.IGNORECASE):
            return []
    if shared_facets:
        attribute = " ".join(part for part in (attribute, shared_facets) if part)
    elif not attribute:
        shared = re.search(
            r"\b(fees?|tuition|eligibility|admission requirements|curriculum|placements?|hostel policies|seats?|intake)$",
            terms[-1], re.IGNORECASE,
        )
        if shared:
            attribute = shared.group()
            terms[-1] = terms[-1][:shared.start()].strip()
            if not terms[-1]:
                return []
    return [
        f"{attribute} {term}" if attribute and not re.search(rf"\b{re.escape(attribute)}\b", term, re.IGNORECASE) else term
        for term in terms
    ]


def structured_answer(pipeline, state):
    ctx = state.get("request_context")
    if getattr(ctx, "pulse_write_only", False):
        return None
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    chunks = getattr(lexical, "chunks", None)
    if not isinstance(chunks, (list, tuple)):
        return None
    if state.get("query_type") == "PUBLIC" and state.get("followup_type") != "transform_previous":
        from .menu_prices import menu_price_request, menu_price_answer
        if request := menu_price_request(state["query"]):
            if result := menu_price_answer(request, chunks, ctx):
                return result
        from .meal_combinations import meal_answer, meal_request
        if request := meal_request(state["query"]):
            return meal_answer(request, _facts(chunks, ctx, "price", None, None))
        from .academic_guidance import attendance_answer, recommend_electives
        if result := attendance_answer(state["query"]) or recommend_electives(state["query"], chunks, ctx):
            return result
        from .degree_comparison import degree_comparison
        if result := degree_comparison(state["query"], chunks):
            return result
    return answer(state["query"], chunks, ctx)


def reasoning_searches(query, parts):
    """Only standalone public reasoning requests may use a safety-checked retry."""
    if re.search(r"\b(my|me|mine|their|his|her|these|those|them|it|this|that|previous|above mentioned)\b", query, re.IGNORECASE):
        return []
    if parts:
        return parts
    if re.search(r"\b(eligible|eligibility|qualify|prerequisites?|requirements?|unless|difference|"
                 r"higher|lower|minimum|maximum|before|after|at least|at most|between)\b", query, re.IGNORECASE):
        return [query]
    return []
