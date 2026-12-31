"""Route simple published programme-fee lookups to their admissions schedules.

A regulator's inspection report may contain an old OCR table of many degrees:
a matching "fee structure" heading is not evidence that a numeric row belongs
to the named degree, admission year or category. This route uses the existing
public admissions chunks only; it does not infer amounts from scrape dates or
extrapolate a student's current bill from an earlier admission rate.
"""
from collections import defaultdict
from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from .programme_match import programme_spans, programmes_in

_FEE = re.compile(r"\b(?:fees?|tuition)\b", re.I)
_EXCLUDED = re.compile(
    r"\b(?:ugc|proforma|inspection|annexure|audit|board|minutes|scholarships?|waiver|refunds?|"
    r"reimbursements?|fines?|late fee|loans?|stipends?|receipts?|invoices?|dues?|outstanding|"
    r"paid|payment (?:method|status|portal|deadline)|compare|versus|vs|other|all programmes?)\b", re.I)
_NRI = re.compile(r"\b(?:nri|dafs|foreign(?: national)?|international)\b", re.I)
_GUJARAT = re.compile(r"\b(?:gujarat|acpc)\b", re.I)
_ALL_INDIA = re.compile(r"\ball[ -]india\b", re.I)
_YEAR = re.compile(r"\b(20\d{2})(?:\s*[-–/]\s*(20\d{2}|\d{2}))?\b")
_FEE_SECTION = re.compile(r"^(?:tuition\s+)?fees?\s+(?:structure|schedule)$", re.I)
_AMOUNT = re.compile(r"(?:₹|\brs\.?|\binr\b|\bus\s*\$|\busd\b|\$)\s*\d", re.I)
_TUITION = re.compile(r"\btuition\s+fees?\b", re.I)
_REVISION = re.compile(r"\b(?:subject to revision|fees? (?:are|may be) revised)\b", re.I)
# A direct request may carry a year/category and a fee component, but must not
# bypass the planner for another action/question or an invented degree.
_ALLOWED = set((
    "what whats is are how much many tell me please can could you do does of for in the a an to "
    "fee fees tuition structure schedule cost costs amount charge charges per semester sem year "
    "annual annually yearly monthly total registration admission admissions new current latest "
    "today batch cohort academic category domestic indian student students program programme degree "
    "first second third fourth 1st 2nd 3rd 4th semesterwise semwise with and including hostel food "
    "caution deposit refundable daiiict daiict dau at kitni kitna hai btech"
).split())


@dataclass(frozen=True)
class FeeRequest:
    programme: str
    year: int | None = None
    category: str | None = None


def fee_request(query):
    """Recognize single-programme fee requests without swallowing adjacent tasks."""
    query = query or ""
    if len(query) > 350 or not _FEE.search(query) or _EXCLUDED.search(query):
        return None
    if query.count("?") > 1 or re.search(r"\b(?:my|mine|our|i)\b", query, re.I):
        return None
    if re.search(r"\bhostel\b", query, re.I) and not re.search(r"\btuition\b", query, re.I):
        return None
    named = programmes_in(query)
    spans = programme_spans(query)
    if len(named) == 1 and len(spans) == 1:
        programme = next(iter(named))
        start, end = spans[0]
        remainder = query[:start] + " " + query[end:]
    elif not named and re.search(r"\bb\.?\s*tech\b", query, re.I):
        programme = "btech"
        remainder = re.sub(r"\bb\.?\s*tech\b\.?", " ", query, count=1, flags=re.I)
    else:
        return None

    categories = [label for pattern, label in (
        (_NRI, "nri"), (_GUJARAT, "gujarat"), (_ALL_INDIA, "all-india"),
    ) if pattern.search(remainder)]
    if len(categories) > 1:
        return None
    for pattern in (_NRI, _GUJARAT, _ALL_INDIA):
        remainder = pattern.sub(" ", remainder)
    years = list(_YEAR.finditer(remainder))
    if len(years) > 1:
        return None
    year = int(years[0][1]) if years else None
    if years and years[0][2]:
        end = years[0][2]
        if int(end) != (year + 1 if len(end) == 4 else (year + 1) % 100):
            return None
    remainder = _YEAR.sub(" ", remainder)
    words = set(re.findall(r"[a-z0-9]+", remainder.casefold()))
    if words - _ALLOWED - {"s", "1", "2", "3", "4", "5", "6", "7", "8"}:
        return None
    return FeeRequest(programme, year, categories[0] if categories else None)


def _public(meta):
    roles = meta.get("authorization") or ()
    return "public" in ([roles] if isinstance(roles, str) else roles)


def _official_admissions(meta):
    path = meta.get("relative_path") or ""
    if not path.startswith("data/admissions/") or not _public(meta):
        return False
    try:
        source = urlsplit(meta.get("url") or "")
        host = source.hostname or ""
    except (ValueError, TypeError):
        return False
    return (source.scheme == "https"
            and (host == "daiict.ac.in" or host.endswith(".daiict.ac.in")
                 or host == "dau.ac.in" or host.endswith(".dau.ac.in"))
            and meta.get("chunk_id") and meta.get("text"))


def _year(page):
    # A fee page may not carry an academic_year field; verify the year against
    # its own admission date section, not document_year (can be scraped_date).
    from pipeline.ingestion.chunking.metadata_extractors import (
        academic_year_start, normalize_academic_year_label,
    )
    labels = {academic_year_start(normalize_academic_year_label(str(m.get("academic_year") or "")))
              for m in page} - {None}
    title_year = academic_year_start(normalize_academic_year_label(page[0].get("title") or ""))
    if title_year:
        labels.add(title_year)
    if len(labels) == 1:
        return next(iter(labels))
    if labels:
        return None
    dates = {int(y) for m in page
             if re.search(r"\b(?:important dates|admission schedule|admission timeline)\b", m.get("h2") or "", re.I)
             for y in re.findall(r"\b(20\d{2})\b", m["text"])}
    return next(iter(dates)) if len(dates) == 1 else None


def _category(title):
    if _NRI.search(title):
        return "nri"
    if _GUJARAT.search(title):
        return "gujarat"
    if _ALL_INDIA.search(title):
        return "all-india"
    if re.search(r"\bdomestic\b", title, re.I):
        return "domestic"
    return "general"


def _section(meta):
    return (meta.get("h2") or "").strip()


def _programme_heading(meta):
    # H4 is embedded in the indexed chunk text rather than a metadata field.
    heading = (meta.get("h3") or "") + " " + " ".join(re.findall(r"^H4: (.+)$", meta["text"], re.M))
    return programmes_in(heading)


def _fee_rows(page, programme, category, page_category):
    rows, revision = [], []
    for m in page:
        if not _FEE_SECTION.fullmatch(_section(m)):
            continue
        title = (m.get("h3") or "").strip()
        section_category = _category(title)
        if section_category == "general":
            section_category = page_category
        if section_category != category:
            continue
        if re.search(r"loan|refund|scholarship", title, re.I):
            continue
        text = m.get("core_text") or m["text"]
        named = _programme_heading(m)
        # A general schedule may be followed by a different branch's extra
        # charges. Never expose its amounts as another programme's own fees.
        if named and programme not in named:
            for line in text.splitlines():
                if _REVISION.search(line):
                    revision.append({**m, "text": line.strip(), "core_text": line.strip(),
                                     "context_before": "", "context_after": ""})
            continue
        if _TUITION.search(text) and _AMOUNT.search(text):
            rows.append((bool(named), m))
        elif _REVISION.search(text):
            revision.append(m)
    # Refuse a document without a primary tuition amount; a numeric extra
    # charge in a specialization subsection is not its tuition schedule.
    if not any(not specific for specific, _ in rows):
        return []
    rows.sort(key=lambda item: (item[0], item[1].get("chunk_index", 0)))
    return [m for _, m in rows] + revision


def _admission_pages(chunks, request):
    pages = defaultdict(list)
    for m in chunks:
        if _official_admissions(m):
            pages[m["relative_path"]].append(m)
    candidates = []
    for page in pages.values():
        title = page[0].get("title") or ""
        named = programmes_in(title)
        # Only an individual admissions page, or the shared UG admission
        # page with explicit evidence that the requested programme is in it.
        if not named and re.search(r"\bundergraduate admissions\b", title, re.I):
            for m in page:
                if re.search(r"\b(?:intake|programmes?|programs?|seats?)\b", _section(m), re.I):
                    named.update(programmes_in(m["text"]))
        target = request.programme
        if ((target == "btech" and not any(p.startswith("btech-") for p in named))
                or (target != "btech" and target not in named)):
            continue
        year = _year(page)
        if year is None or (request.year is not None and request.year != year):
            continue
        # Superseded sources are not current evidence, but a specifically
        # requested admission year may intentionally use an archived schedule.
        if request.year is None and page[0].get("is_latest") is False:
            continue
        page_category = _category(title)
        categories = {_category(m.get("h3") or "") for m in page if _FEE_SECTION.fullmatch(_section(m))}
        categories.discard("general")
        # Some admissions pages publish two fee tables under category-specific
        # subheadings rather than having separate category-specific pages.
        categories = categories or {page_category}
        for category in sorted(categories):
            if request.category is not None and category != request.category:
                continue
            if request.category is None and category == "nri":
                continue
            rows = _fee_rows(page, target, category, page_category)
            if rows:
                candidates.append((year, category, rows))
    if not candidates:
        return []
    latest = max(year for year, _, _ in candidates)
    # Keep each matching admissions category (never substitute one for
    # another); if both domestic categories differ, the answer can say so.
    return [(year, category, rows) for year, category, rows in candidates if year == latest]


def fee_context(pipeline, query):
    request = fee_request(query)
    if request is None:
        return None
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    pages = _admission_pages(getattr(lexical, "chunks", ()), request)
    # A recognised lookup lacking its own authoritative schedule must not fall
    # through to a cross-programme OCR fragment or today's price for old batch.
    no_evidence = {"chunks": [], "packed_chunks": [], "context": "", "sources": [],
                   "citation_map": {}, "standalone_query": query, "top_k_after_rerank": 0,
                   "abstention_reason": "fee_schedule_unavailable"}
    if not pages:
        return no_evidence
    primary, extra = [], []
    for year, category, rows in pages:
        for index, m in enumerate(rows):
            # Derive the admission year from source-labelled dates (not scrape
            # dates), retaining the original path, URL, ID and line range.
            meta = {**m, "academic_year": str(year)}
            hit = {"id": m["chunk_id"], "metadata": meta, "score": 1.0, "questions": [1]}
            (primary if index == 0 else extra).append(hit)
    hits = primary + extra
    built = pipeline.builder.build(hits, retrieval_intent="general", requires_complete_list=True)
    if built["included"][:len(primary)] != list(range(len(primary))) or any(
        not _TUITION.search(built["evidence_texts"].get(i, ""))
        or not _AMOUNT.search(built["evidence_texts"].get(i, ""))
        for i in range(1, len(primary) + 1)
    ):
        return no_evidence
    packed = [hits[i] for i in built["included"]]
    return {**built, "chunks": packed, "packed_chunks": packed, "standalone_query": query,
            "top_k_after_rerank": len(packed), "plan": {"intent": "overview", "fee_evidence": True}}


FEE_EVIDENCE_ADDENDUM = (
    "The context is a published admissions fee schedule, not a student's billing record. "
    "State the source admission year and category explicitly; do not reuse amounts from earlier chat messages without current evidence. Distinguish per-semester tuition, "
    "registration, one-time refundable deposit, and separate hostel or other charges. Cite the "
    "matching programme's source. If no category was specified, label the applicable domestic "
    "category or categories; do not assume NRI rates. Fees may change; do not extrapolate "
    "a future amount or present the admission rate as an exact current payable for a continuing "
    "student. For that amount, ask for the relevant admission cohort, category and semester "
    "and refer to the current university fee notice or Finance Office."
)
