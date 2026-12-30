"""Conservative lexical eligibility when calibrated reranker scores are absent."""
import os
import re
import unicodedata

from rapidfuzz import fuzz
from rapidfuzz.distance import DamerauLevenshtein

from .abbreviations import definitions, requested_abbreviation
from .section_intent import title_aliases
from .course_codes import declared_codes, normalize_codes, referenced_codes
from .topic_query import _INSTITUTION, normalize_lookup_phrasing
from .word_forms import normalize_degrees, word_root

_STOPWORDS = frozenset("""a an the is are was were be been being do does did at by
for from in of on to with and or as it its this that these those my me i we our
his her their them they he she you your us whom under towards according
what which who whom whose when where why how can could would should will shall
may must please tell give show find about university dau daiict dhirubhai ambani
program programme latest current upcoming next available information details
""".split())


def quality_guards_enabled() -> bool:
    return os.getenv("AURA_RAG_QUALITY_GUARDS", "false").strip().lower() == "true"


def rescue_ranked_enabled() -> bool:
    """Let the last-chance rescue follow the reranker's order more closely."""
    return os.getenv("AURA_RAG_RESCUE_RANKED_EVIDENCE", "false").strip().lower() == "true"


def gte_rescue_enabled() -> bool:
    return os.getenv("AURA_GTE_EVIDENCE_RESCUE", "false").strip().lower() == "true"


def question_words_relaxed() -> bool:
    return os.getenv("AURA_RAG_RELAX_QUESTION_WORDS", "false").strip().lower() == "true"


# Formatting variants must not turn an individual's initials or an identifier
# into several independent matches. Keep years, numbers and alphanumerics exact.
_DOTTED = re.compile(r"\b(?:[a-z]{1,2}\.)+[a-z]\b\.?", re.I | re.ASCII)
_IDENTIFIER = re.compile(r"\b([a-z]{1,5})[-‐‑–](\d{3,})\b", re.I | re.ASCII)


# DAU's dual degree programmes are its BS-MS programmes. With quality guards
# on, treat the two names as one phrase so either wording finds the other's
# passages.
_DUAL_DEGREE = re.compile(r"\b(?:bs\s*[-‐‑–+/&]?\s*ms|dual[\s-]+degrees?)\b")


def _terms(text: str) -> set[str]:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"['’]s\b", "", text)
    if quality_guards_enabled():
        text = _DUAL_DEGREE.sub(" bsms ", text)
    text = normalize_degrees(text)
    text = _DOTTED.sub(lambda match: match[0].replace(".", ""), text)
    text = _IDENTIFIER.sub(r"\1\2", text)
    return {word_root(word) for word in re.findall(r"[^\W_]+", text) if word not in _STOPWORDS}


# A query can use a reporting verb or a document descriptor that the source
# omits ("what does the guide say about ...?"). Discount only these words,
# never an arbitrary missing name, identifier, year, negation or attribute.
_LOOKUP_WORDS = _terms("describe explain say show list give obtain earn get take happen "
                       "cover guide document information detail need recommend highlight")
# Verbs a question uses to ask about a record ("what did X publish", "which tool
# did Y build"). Pages list the record without repeating the verb, so with
# AURA_RAG_RELAX_QUESTION_WORDS on they are discounted like the words above.
# The names and topics in the question must still all appear in the passage.
_QUESTION_VERBS = _terms("publish published write wrote written present presented build built "
                         "develop developed have has had gave given win won join joined "
                         "teach taught study studied hold held collaborate collaborated "
                         "receive received author authored")
# Common relations expressed differently in headings, prose and tables. Add
# evidence-side equivalents; these do not remove a requested constraint.
DURATION = re.compile(r"\b(?:\d+|one|two|three|four|five|six)[ -](?:years?|months?|semesters?)\b", re.I)
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_DATE = re.compile(rf"\b(?:(?:\d{{1,2}}\s+{_MONTH}|{_MONTH}\s+\d{{1,2}}),?\s+\d{{4}}|\d{{1,2}}[-/]\d{{1,2}}[-/]\d{{4}})\b", re.I)
_RESEARCH = re.compile(r"\b(?:speciali[sz]ation|research (?:interests?|areas?))\b", re.I)


_ANSWER_CUES = (
    (r"\b(?:how long|duration)\b", DURATION),
    (r"\b(?:when|date)\b", _DATE),
    (r"\b(?:books?|textbooks?|references?)\b", re.compile(r"\b(?:textbooks?|reference books?|bibliography)\b", re.I)),
    (r"\b(?:e-?mail)\b", re.compile(r"@|\[at\]", re.I)),
    (r"\b(?:page|website|link)\b", re.compile(r"https?://", re.I)),
    (r"\bwho can apply\b", re.compile(r"\b(?:eligible|eligibility|invites applications)\b", re.I)),
)


def answer_matcher(query):
    """Return a cheap cue for ranking, never a substitute for subject evidence."""
    if _RESEARCH.search(query):
        return lambda m: bool(m.get("h3") or _RESEARCH.search(str(m.get("h2") or "")))
    for intent, pattern in _ANSWER_CUES:
        if re.search(intent, query, re.I):
            return lambda m: pattern.search(str(m.get("text") or ""))
    if re.search(r"\b(?:subjects?|fields?)\b", query, re.I):
        return lambda m: True  # use full lexical coverage for subject lists
    return None


_EQUIVALENTS = (
    ("apply", r"\b(?:invites applications|eligible candidates|eligibility|applications?|how\s+to\s+apply|admission\s+(?:process|procedure))\b"),
    ("intake", r"\b(?:admissions?|intake|academic\s+year|session|autumn|winter)\b"),
    ("offer", r"\b(?:offers?|offered|offering|available|provides?|program\s+listing|list\s+of\s+programs?|conducts?)\b"),
    ("campus", r"\b(?:dhirubhai\s+ambani|da-?iict|dau|on[- ]campus|institute)\b"),
    ("facility", r"\b(?:facilit(?:y|ies)|amenities|furnishings?|accommodation)\b"),
    ("medical", r"\b(?:medic(?:al|ine)?|illness|sick(?:ness)?|health|hospital(?:i[sz]ation)?)\b"),
    ("procedure", r"\b(?:procedur\w*|process|steps?|guidelines?|rules?|provisions?|polic(?:y|ies)|apply|application)\b"),
    ("allowed", r"\b(?:allow\w*|permitt\w*|eligible|eligibility|provisions?|concept\s+of|may\s+opt|no\s+formal\s+concept)\b"),
    ("relaxation", r"\b(?:relaxation|exempt(?:ion|ed)?|condon(?:e|ation)|provisions?|adjustment|re-?examination)\b"),
    ("declared", r"\b(?:declar\w*|announc\w*|publish\w*|releas\w*)\b"),
    ("announced", r"\b(?:announc\w*|declar\w*|publish\w*|releas\w*)\b"),
    ("page", r"https?://"),
    ("field", r"\b(?:disciplines?|fields? of study)\b"),
    ("qualify", r"\b(?:eligible|eligibility|awards? .{0,40} to students|admitted through)\b"),
    ("serve", r"\b(?:retired as|held the position of|served as)\b"),
    ("cost", r"\bprice\b|₹"),
    ("open", r"\b(?:commences?|begins?|starts?)\b"),
    ("teach", r"\b(?:instructor|lecturer|taught by)\b"),
    ("qualification", r"\b(?:eligibility|qualifications?|\d{1,2}th pass)\b"),
    ("duration", DURATION.pattern),
    ("maximum", r"\b(?:up to|at most)\b"),
    ("minimum", r"\b(?:at least|no less than)\b"),
    ("required", r"\b(?:must|eligibility|eligible|requirements?)\b"),
    ("lead", r"\bled by\b"),
    ("chose", r"\bchosen\b"),
    ("won", r"\b(?:awarded|won|winner|selected for (?:the )?best)\b"),
    ("work", r"\b(?:employer|company|employed)\b"),
    ("keep", r"\b(?:retention|retained|stored)\b"),
    ("retain", r"\b(?:retentions?|kept)\b"),
    ("issue", r"\b(?:provides?|provided|providing|grants?|granted|authoriz\w*)\b"),
    ("held", r"\b(?:celebrat\w*|organiz\w*|conduct\w*|took place|takes place|hosted|scheduled)\b"),
    ("decide", r"\bdecisions?\b"),
    ("december", r"\bdec\.?(?=\s+\d|\b)"),
    ("scheduled", r"\b(?:timetable|timetables|timings?|\d{1,2}:\d{2}\s*[-–]\s*\d{1,2}:\d{2})\b"),
    ("number", r"\b(?:contact\s+no\.?|phone\s*no\.?|telephone|phone)\b|\bno\.?(?=\s*:|\s*\(?\+?\d)"),
    ("time", r"\b(?:\d{1,2}:\d{2}|\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?)|midnight|noon)\b"),
    ("award", r"\b(?:conferred|granted|bestowed|(?:doctorate|ph\.?d\.?|degree)\s+from)\b"),
)
_NUMBER = re.compile(r"\b(?:\d[\d,.]*|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand)\b", re.I)


def _lookup_terms(query):
    text = re.sub(
        r"\b(?:how (?:many|much|long)|(?:are|is|were|was)\s+there|what (?:kind|type) of|"
        r"what happens?(?:\s+(?:if|when|during))?|due\s+to|falls? under|counts? toward[s]?|according to)\b",
        " ",
        query,
        flags=re.I,
    )
    text = re.sub(r"\b(?:if|during)\b", " ", text, flags=re.I)
    text = re.sub(r"\bwant(?:s|ed)?\s+to(?:\s+do)?\b", " ", text, flags=re.I)
    text = re.sub(r"\b(?:should\s+i|i\s+should|to)\s+contact\b", " ", text, flags=re.I)
    text = re.sub(r"\bworks?\s+on\b", " ", text, flags=re.I)
    text = re.sub(r"\btime\s+slots?\b", "time", text, flags=re.I)
    text = re.sub(r"\bminor\s+degree\b", "minor", text, flags=re.I)
    text = re.sub(r"\bwhich (?:subjects|fields) (?:do|does|did)\b", " ", text, flags=re.I)
    text = re.sub(r"\bwhich room hosts?\b", "room", text, flags=re.I)
    text = re.sub(r"\bwhat happened (?:on|at|during)\b", " ", text, flags=re.I)
    terms = _terms(text) - _LOOKUP_WORDS
    if question_words_relaxed():
        terms -= _QUESTION_VERBS
    return terms


def _term_in_evidence(term: str, evidence: set[str]) -> bool:
    if term in evidence:
        return True
    if not (len(term) >= 6 and term.isalpha()):
        return False
    for ev in evidence:
        if not (len(ev) >= 6 and ev.isalpha() and ev[0] == term[0] and abs(len(ev) - len(term)) <= 1):
            continue
        if DamerauLevenshtein.distance(term, ev) == 1:
            return True
        if len(term) == len(ev) and sorted(term) == sorted(ev) and fuzz.ratio(term, ev) >= 85:
            return True
    return False


def _terms_match(required: set[str], evidence: set[str]) -> bool:
    if not required or not required.intersection(evidence):
        return False
    fuzzy = 0
    for term in required:
        if term in evidence:
            continue
        if not _term_in_evidence(term, evidence):
            return False
        fuzzy += 1
        if fuzzy > 2:
            return False
    return True


_EDUCATION_QUERY = re.compile(
    r"\b(?:where did .+ study|which (?:institution|university)|where (?:did|was))\b", re.I
)
_DOCTORATE = re.compile(r"\b(?:ph\.?\s*d|doctorate)\b", re.I)
_EDUCATION_FRAME = _terms("prof professor dr education study get earn obtain receive "
                          "institution university degree doctorate phd complete pursue")
_EVENT_FRAME = _terms("dates when run held take place conducted event")


def _field_supported(query, terms, metadata, evidence):
    """Match the subject and field value together, without dropping qualifiers."""
    education = (metadata.get("h2") or "").casefold() == "education" and _EDUCATION_QUERY.search(query)
    dates = re.search(r"\b(?:dates?|when)\b", query, re.I)
    if not (education or dates):
        return False
    body = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "",
                  str(metadata.get("text") or ""), flags=re.M)
    if education:
        name = _terms(str(metadata.get("title") or ""))
        if len(name) >= 2 and name == terms - _EDUCATION_FRAME and body.strip():
            return bool(_DOCTORATE.search(body) if _DOCTORATE.search(query) else
                        re.search(r"\bstudy\b", query, re.I))
    if dates and _DATE.search(body):
        subject = terms - _EVENT_FRAME
        if len(subject) >= 2 and subject <= evidence and subject & _terms(body):
            return bool(re.search(r"\b(?:held|conducted|scheduled|took place)\b", body, re.I))
    return False


_QUESTION_FRAME = re.compile(
    r"^\s*(?:what|which|where|when|who|how|are|is|do|does|can|tell|show|list|give|find|explain|describe)\b",
    re.I,
)


_EXPANSION = re.compile(
    r"\b(?:full (?:name|form)|expansion) of (?:the )?([a-z][a-z-]{1,11})\b"
    r"|\b([a-z][a-z-]{1,11}) stand(?:s)? for\b", re.I,
)
_YEAR_RANGE = re.compile(r"\b((?:19|20)\d{2})[-–/](\d{2}|\d{4})\b")
_PAIRED = re.compile(r"\b(?:what|which) (?:field|subject|discipline|topic) is (?:paired|combined|listed) with (.+)", re.I)


def _document_relation(query, metadata, visible, body):
    """Match question wording against a definition, heading or dateline, keeping subject constraints."""
    text = str(metadata.get("text") or "")
    title = str(metadata.get("title") or "")
    expansion = _EXPANSION.search(query)
    if expansion:
        key = (expansion[1] or expansion[2]).upper()
        context = _terms(query[:expansion.start()] + " " + query[expansion.end():])
        if not context <= _terms(visible):
            return False
        if key in definitions(text):
            return True
        # A full section heading can spell out an acronym used in its parent title.
        if len(key) >= 3 and re.search(r"\b" + re.escape(key) + r"\b", title):
            for level in ("h1", "h2", "h3"):
                heading = str(metadata.get(level) or "").strip()
                words = re.findall(r"[A-Za-z]+", heading)
                if "".join(w[0].upper() for w in words) == key and heading in text:
                    return True
        return False

    if not title or title not in text:
        return False
    if re.search(r"\b(?:what|which) year\b", query, re.I):
        # Report years must be present in the source, never taken from scraped_date.
        subject = _terms(query) - {"year"}
        if len(subject) >= 2 and subject <= _terms(title):
            for start, end in _YEAR_RANGE.findall(title):
                if str(int(start) + 1).endswith(end):
                    return True
    if re.search(r"\bwhen\b.*\bissued\b", query, re.I):
        subject = _terms(query) - _terms("issued")
        first_line = body.strip().partition("\n")[0].strip(" *")
        if len(subject) >= 2 and subject <= _terms(title) and _DATE.fullmatch(first_line):
            return True
    pair = _PAIRED.match(query.strip())
    if pair:
        subject = re.split(r"\s+(?:in|on|for|at)\s+", pair[1], maxsplit=1, flags=re.I)[0].strip(" ?.")
        if len(_terms(subject)) >= 2 and _terms(pair[1]) <= _terms(title):
            return bool(re.search(r"\b" + re.escape(subject) + r"\s+(?:and|&)\s+\w+", title, re.I))
    return False


def fallback_relevance(query: str, metadata: dict) -> float:
    # Fusion ranks, BM25 scores and boosted retrieval order are not calibrated
    # probabilities. Require every substantive query term in the evidence;
    # two terms prevent generic one-word matches from opening the gate.
    abbreviation = requested_abbreviation(query)
    if abbreviation and abbreviation in definitions(metadata.get("text") or ""):
        return 1.0
    codes = declared_codes(metadata)
    # Keep a spaced department prefix attached to its number in the fallback;
    # otherwise "IT 402" loses "it" as a stop word and matches any "402".
    refs = referenced_codes(query, codes)
    normalized_query = normalize_codes(query, refs)
    normalized_query = normalize_lookup_phrasing(normalized_query)
    terms = _terms(normalized_query)
    visible = " ".join(str(metadata.get(key) or "") for key in ("title", "h1", "h2", "h3", "text"))
    evidence = _terms(normalize_codes(visible, refs))
    # Use the same coordinated title spellings as initial retrieval, but
    # require independent body evidence for the requested attribute.
    aliases = title_aliases(str(metadata.get("title") or ""))
    if aliases:
        aliases = {word_root(a) for a in aliases if re.search(rf"\b{a}\b", normalized_query, re.I)}
    if aliases and terms - aliases and terms <= evidence | aliases:
        body = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "",
                      str(metadata.get("text") or ""), flags=re.M)
        if (terms - aliases) & _terms(body):
            return 1.0
    from .service_hours import hours_rank, hours_request, schedule_fields
    request = hours_request(query)
    if request and hours_rank(request, schedule_fields(metadata)):
        return 1.0
    if _field_supported(normalized_query, terms, metadata, evidence):
        return 1.0
    if not terms:
        if (
            _QUESTION_FRAME.search(normalized_query)
            and re.search(r"\bprogram(?:me)?s?\b", normalized_query, re.I)
        ):
            headings = " ".join(str(metadata.get(k) or "") for k in ("title", "h1", "h2", "h3"))
            body_text = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "", str(metadata.get("text") or ""), flags=re.M)
            if ({"program", "programm"} & _terms(headings)) and len(_terms(body_text)) >= 2:
                title_terms = _terms(str(metadata.get("title") or ""))
                h1_terms = _terms(str(metadata.get("h1") or ""))
                return 0.95 if ("about" in title_terms or "overview" in h1_terms) else 0.8
        return 0.0
    if len(terms) == 1:
        # A bare identifier is specific only when the chunk identifies that
        # course. An incidental mention or a stale metadata tag is insufficient.
        term = next(iter(terms))
        if term.upper() in codes and term in evidence:
            headings = " ".join(str(metadata.get(k) or "") for k in ("title", "h1", "h2", "h3"))
            identity = re.search(r"^Course Code:\s*([^\n]+)$", str(metadata.get("text") or ""), re.M | re.I)
            if identity and normalize_codes(identity[1].strip(), codes).lower() == term:
                return 1.0
            return float(metadata.get("applicability_scope") == "course" and
                         term in _terms(normalize_codes(headings, codes)))
        has_institution = bool(
            _INSTITUTION.search(normalized_query)
            or re.search(r"\buniversity\b", normalized_query, re.I)
        )
        is_question = bool(
            _QUESTION_FRAME.search(normalized_query)
            and len(re.findall(r"[^\W_]+", normalized_query)) >= 2
        )
        if has_institution or is_question:
            headings = " ".join(str(metadata.get(k) or "") for k in ("title", "h1", "h2", "h3"))
            body_text = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "", str(metadata.get("text") or ""), flags=re.M)
            body_terms = _terms(body_text)
            if len(body_terms) >= 2:
                path_parts = str(metadata.get("relative_path") or "").replace("\\", "/").split("/")
                folder_terms = (
                    _terms(" ".join(path_parts[1:-1]))
                    if len(path_parts) > 2 and path_parts[0] == "data"
                    else set()
                )
                if term in _terms(headings):
                    title_terms = _terms(str(metadata.get("title") or ""))
                    h1_terms = _terms(str(metadata.get("h1") or ""))
                    h2_exact = str(metadata.get("h2") or "").strip().casefold() == term
                    if "about" in title_terms or "overview" in h1_terms or h2_exact:
                        return 0.95
                    return 0.8
                if not has_institution and term in folder_terms:
                    return 0.8
                if not has_institution and term in body_terms:
                    return 0.6
        return 0.0
    # A programme title repeats on every section. Prefer the section with
    # an actual duration even when other sections repeat all query terms.
    if re.search(r"\b(?:how long|duration)\b", query, re.I):
        duration = DURATION.search(str(metadata.get("text") or ""))
        subject = _lookup_terms(normalized_query) - _terms("degree duration")
        if duration and len(subject) >= 2 and subject <= evidence:
            return 1.0
    if re.search(r"\bfull name of\b", query, re.I):
        subject = terms - _terms("full name")
        if subject <= evidence and any(word_root(key.lower()) in subject for key in definitions(visible)):
            return 1.0
    if len(terms) >= 2 and _terms_match(terms, evidence):
        return 1.0

    anchors = _lookup_terms(normalized_query)
    if len(anchors) < 2:
        return 0.0
    # Require every remaining anchor. A fact-specific question must match
    # passage content as well as any title the passage inherits.
    body = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "", str(metadata.get("text") or ""), flags=re.M)
    body_terms = _terms(normalize_codes(body, refs))
    if _document_relation(normalized_query, metadata, visible, body):
        return 1.0
    # Bibliographies list titles and authors, seldom repeating "books".
    # Require both a reading-list heading and a nonempty numbered list.
    if anchors.intersection(_terms("books textbooks references")) and re.search(
        r"\b(?:reference books?|textbooks?|references|bibliography)\b",
        " ".join(str(metadata.get(k) or "") for k in ("h2", "h3")), re.I
    ) and re.search(r"^\s*(?:\d+[.)]|[-*])\s+\S.{12,}", body, re.M):
        body_terms.update(_terms("books textbooks references"))
        evidence.update(_terms("books textbooks references"))
    for word, pattern in _EQUIVALENTS:
        root = word_root(word)
        if root in anchors:
            if root not in body_terms and re.search(pattern, body, re.I):
                body_terms.add(root)
            if root not in evidence and re.search(pattern, visible, re.I):
                evidence.add(root)
    if re.search(r"\bhow long\b", query, re.I) and re.search(r"\b(?:degree|program(?:me)?)\b", visible, re.I):
        anchors.discard(word_root("degree"))
    if re.search(r"\bwho provides?\b", query, re.I) and re.search(r"\badministered (?:by|through)\b", body, re.I):
        anchors -= _terms("provide services")
    rel_path_norm = str(metadata.get("relative_path") or "").replace("\\", "/")
    is_faculty_profile = rel_path_norm.startswith("data/faculty/") or bool(metadata.get("faculty_name"))
    if is_faculty_profile and (
        re.search(r"\b(?:which|what|who)\b", normalized_query, re.I)
        or re.search(r"\b(?:should\s+i|i\s+should|to)\s+contact\b", normalized_query, re.I)
    ) and re.search(r"\b(?:professor|prof\.?|faculty|teacher|instructor|guide|advisor)\b", normalized_query, re.I):
        role_roots = _terms("professor faculty")
        evidence.update(role_roots)
        if re.search(r"@|\[at\]|\b079-", visible, re.I) or "contact" in _terms(
            " ".join(str(metadata.get(k) or "") for k in ("h2", "h3"))
        ):
            evidence.add(word_root("contact"))
            body_terms.add(word_root("contact"))
        if not _RESEARCH.search(query) and (
            re.search(r"\b(?:research|specialization|specialisation|biography|publications|openings|teaching)\b",
                      " ".join(str(metadata.get(k) or "") for k in ("h1", "h2", "h3")), re.I)
            or (str(metadata.get("h1") or "").strip().casefold() == "faculty" and "@" in visible)
        ):
            research_root = word_root("research")
            evidence.add(research_root)
            body_terms.add(research_root)
        if (
            re.search(r"\blow[- ]level\s+systems?\b", normalized_query, re.I)
            and re.search(
                r"\b(?:operating\s+systems?|embedded\s+systems?|systems?\s+programming|"
                r"computer\s+architecture|hardware\s+security|vlsi|compilers?|kernel)\b",
                body, re.I,
            )
        ):
            low_terms = _terms("low level system")
            evidence.update(low_terms)
            body_terms.update(low_terms)
    if "page" in anchors and anchors <= evidence and re.search(r"https?://", body):
        if anchors - {"page"} <= _terms(str(metadata.get("title") or "")):
            return 1.0
    if _RESEARCH.search(query):
        name = anchors - _terms("research interests areas specialization")
        # Directory cards can list topics after the contact block without
        # a label. Require a matching person heading and a separate list.
        heading = str(metadata.get("h3") or "").split("](")[0]
        directory_topics = (
            str(metadata.get("relative_path", "")).startswith("data/faculty/")
            and len(name) >= 2 and name <= _terms(heading)
            and re.search(r"(?:@|\[at\])[^\n]+\n\s*\n[A-Za-z][^\n,]+,[^\n,]+,[^\n,]+", body)
        )
        if directory_topics or _RESEARCH.search(visible):
            evidence.update(_terms("research interests areas"))
            if body_terms and len(name) >= 2:
                body_terms.add(word_root("research"))
                if anchors <= evidence and (directory_topics or _RESEARCH.search(str(metadata.get("h2") or ""))):
                    return 1.0
    if not anchors.intersection(body_terms):
        return 0.0
    # Folder provenance can identify the type of record (such as an alumni
    # profile); the answer itself still needs a matching passage.
    path = str(metadata.get("relative_path") or "").replace("\\", "/").split("/")
    if len(path) > 2 and path[0] == "data":
        evidence.update(_terms(path[1]))
    if re.search(r"\bhow long\b", query, re.I) and not re.search(
        r"\b(?:seconds?|minutes?|hours?|days?|weeks?|months?|semesters?|years?|permanent(?:ly)?|indefinite(?:ly)?)\b", body, re.I
    ):
        return 0.0
    if re.search(r"\bhow (?:many|much)\b", query, re.I):
        # In a quantity question "are offered" is a question frame. Keep
        # "offered" substantive for questions that ask about availability.
        if re.search(r"\b(?:are|is|were|was) offered\b", query, re.I):
            anchors.discard(word_root("offered"))
    if re.search(r"\b(?:how (?:many|much)|quantity)\b", query, re.I):
        if not _NUMBER.search(body):
            return 0.0
        anchors -= _terms("quantity")
    if re.search(r"\bamount\b", query, re.I):
        if not _NUMBER.search(body):
            return 0.0
        anchors -= _terms("amount")
    if len(anchors) < 2 or not _terms_match(anchors, evidence):
        return 0.0
    if re.match(r"\s*what (?:is|are|(?:kind|type) of)\b", query, re.I):
        for sentence in re.split(r"[.!?\n]", body):
            if re.search(r"\b(?:is|are)\b", sentence, re.I) and _terms_match(anchors, _terms(sentence)):
                return 0.95
    return 0.8


def retrieval_fallback(query: str, candidates: list) -> list:
    questions = query.splitlines()
    return [{**candidate, "retrieval_fallback": True,
             "relevance_score": max((fallback_relevance(q, candidate.get("metadata", {}))
                                     for q in questions), default=0.0)}
            for candidate in candidates]


# A high relevance score for a generic fee, date or policy does not establish
# the existence of a specific programme, facility or organisation.
_NAMED_SUBJECT = re.compile(
    r"\bthe\s+(?:DAU(?:['’]s)?\s+)?([a-z]{3,})\s+"
    r"(?:program(?:me)?|club|society|scholarship|fellowship|parking|laboratory|lab)\b",
    re.I,
)
_LEADERSHIP = re.compile(
    r"\b(?:who (?:heads|chairs|leads|directs)|(?:head|chair|director) of) "
    r"(?:the )?([a-z]+(?: [a-z]+){0,2}) (?:department|centre|center|institute)\b", re.I,
)
_ROLE = re.compile(r"\b(?:head|hod|chair(?:person|man|woman)?|director|lead|dean|led by)\b", re.I)
_GENERIC_MODIFIERS = _terms(
    "new old entire main general regular student campus research online academic "
    "summer winter doctoral undergraduate postgraduate degree honours university "
    "current annual official nearest first last free public private same other"
)


def subject_supported(query, candidates):
    """Reject unsupported subject names without requiring every sibling to repeat them."""
    leadership = _LEADERSHIP.search(query)
    match = leadership or _NAMED_SUBJECT.search(query)
    if not match or re.search(r"\b(?:and|or|versus|vs)\b", query, re.I):
        return True
    anchors = _terms(match[1]) - _GENERIC_MODIFIERS
    if not anchors:
        return True
    for candidate in candidates:
        meta = candidate.get("metadata") or {}
        text = " ".join(str(meta.get(key) or "") for key in ("title", "h1", "h2", "h3", "text"))
        if leadership:
            # A biography may list several institutions and unrelated roles.
            # Require a local connection or a heading that identifies the unit.
            heading = " ".join(str(meta.get(k) or "") for k in ("title", "h1", "h2", "h3"))
            for role in _ROLE.finditer(text):
                nearby = text[max(0, role.start() - 90):role.end() + 90]
                if anchors <= _terms(heading + " " + nearby):
                    return True
            continue
        evidence = _terms(text)
        if all(_term_in_evidence(term, evidence) for term in anchors):
            return True
        if match[1].upper() in definitions(text):
            return True
    return False
