"""Deterministic linguistic, academic, and security signal extraction (0 LLM calls)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pipeline.retrieval.programme_match import programme_spans

from .semantic_schemas import UnderstandingInput

# ── Contextual & Conversational Signal Patterns ──────────────────────────

PRONOUN_RE = re.compile(
    r"\b(he|him|his|she|her|hers|(?-i:it|It)|its|they|them|their|theirs|uske|uska|uski|unke|unka|unki|tena|teni|teno)\b"
    r"|(?:તેમનું|તેમની|તેમના|તેનો|તેની|એનો|એની|એમનું|એમની|તે|એ)"
    r"|(?:उनका|उनकी|उनके|उसका|उसकी|उसके|उसको|उसमें|वे|वह)",
    re.IGNORECASE,
)
DEMONSTRATIVE_RE = re.compile(
    r"\b(this|that|these|those)\s+(?:course|professor|prof\.?|faculty|program(?:me)?|answer|point|one|two|three|list|policy|document|exam|event|syllabus|fee|department|club|scholarship)\b"
    r"|\b(those\s+two|these\s+two|both\s+of\s+them|all\s+of\s+them|each\s+of\s+them|which\s+of\s+them|none\s+of\s+them)\b"
    r"|\b(that\s+one|this\s+one|the\s+other\s+one|the\s+same\s+one|the\s+previous\s+one)\b"
    r"|(?:(?<=\bfor\s)|(?<=\babout\s)|(?<=\bof\s)|(?<=\bin\s)|(?<=\bon\s)|(?<=\bfrom\s)|(?<=\bwith\s)|(?<=\bafter\s)|(?<=\bbefore\s)|(?<=\bregarding\s)|(?<=\bexplain\s)|(?<=\bis\s)|(?<=\bare\s)|(?<=\bwas\s)|(?<=\bwere\s)|(?<=\bdoes\s)|(?<=\bdo\s)|(?<=\bcan\s)|(?<=\bwill\s)|(?<=\bcheck\s)|(?<=\bsee\s))(?:that|this|these|those)\b(?=\s*(?:[?.!,;:]|$|\b(?:for|in|on|at|too|also|as\s+well|mandatory|required|available|open|closed|true|valid|offered|applicable|allowed|eligible)\b))"
    r"|(?<!\bprovided\s)(?<!\bso\s)(?<=\s)(?:that|this|these|those)\b(?=\s*[?.!]?\s*$)"
    r"|\b(?:uske\s+liye|iske\s+liye|usme|isme|tena\s+mate|ena\s+mate)\b"
    r"|(?:આ|પેલા|તે\s+જવાબ|તેના\s+માટે|એના\s+માટે|યે|वह\s+कोर्स|उन\s+दोनों|उसके\s+लिए|इसके\s+लिए)",
    re.IGNORECASE,
)
ORDINAL_RE = re.compile(
    r"\b(?:the\s+)?(first|second|third|fourth|fifth|last|previous|next|former|latter)\s+"
    r"(?:one|point|item|option|professor|prof\.?|faculty|course|program(?:me)?|scholarship|question|bullet|entry|row)\b"
    r"|(?:પહેલો|બીજો|ત્રીજો|છેલ્લો|पहला|दूसरा|तीसरा|आखिरी)",
    re.IGNORECASE,
)
GROUP_REF_RE = re.compile(
    r"\b(which\s+of\s+them|who\s+among\s+them|all\s+of\s+them|both\s+of\s+them|all\s+(?:two|three|four|five|\d+)|compare\s+all|those\s+two|these\s+professors|those\s+professors|those\s+courses|them|their)\b"
    r"|(?:તેમાંથી|એમાંથી|उनमें\s+से|इनमें\s+से)",
    re.IGNORECASE,
)
ELLIPTICAL_RE = re.compile(
    r"^\s*(?:"
    r"(?:and\s+)?what\s+about\b"
    r"|how\s+about\b"
    r"|and\s+(?:the\s+|for\s+|in\s+|his\s+|her\s+|their\s+|its\s+)?\w+"
    r"|(?:aur|ane)\s+\w+"
    r"|for\s+(?:20\d{2}(?:-\d{2,4})?|autumn|winter|summer|spring|m\.?tech|b\.?tech|m\.?sc|phd|ph\.?d)\b"
    r"|in\s+(?:20\d{2}(?:-\d{2,4})?|autumn|winter|summer|spring)\b"
    r"|અને\s+|અને\s+શું|તો\s+પછી|और\s+|तो\s+फिर"
    r")",
    re.IGNORECASE,
)
CORRECTION_RE = re.compile(
    r"^\s*(?:no|nope|nah),?\s+(?!(?:thank|thanks|worries|problem)\b)\S+"
    r"|^\s*actually,\s+\S+"
    r"|\b(?:no,?\s+(?:i\s+meant|for\s+)|i\s+meant|actually,?\s+(?:i\s+meant|not|for|it'?s|20\d{2})|instead\s+of|rather\s+than|not\s+\w+,?\s*(?:i\s+meant|but)?|"
    r"for\s+20\d{2}(?:-\d{2,4})?\s+instead|\binstead\b|ignore\s+the\s+(?:year|semester|batch))\b"
    r"|(?:ના,?\s*મારો\s*અર્થ|નહીં,?\s*મને|नहीं,?\s*मेरा\s*मतलब|इसके\s*बजाय)",
    re.IGNORECASE,
)
REFINEMENT_RE = re.compile(
    r"\b(?:only\s+(?:show|for|in|core|elective|autumn|winter|summer|spring)|show\s+only|filter\s+(?:by|to)|just\s+(?:the\s+)?|narrow\s+(?:it|down)|limit\s+to|specifically\s+for|exclude|excluding|without)\b"
    r"|(?:ફક્ત|માત્ર|केवल|सिर्फ)",
    re.IGNORECASE,
)
TRANSFORM_RE = re.compile(
    r"\b(?:summarize|summarise|shorten|simplify|translate|reformat|convert\s+(?:it|that|this|the\s+previous\s+answer|your\s+previous\s+answer)?\s*(?:into|to)|"
    r"make\s+(?:it|that|this|the\s+previous\s+answer|your\s+previous\s+answer)\s+(?:shorter|simpler|brief|concise|bullet|a\s+table)|"
    r"put\s+(?:it|that)\s+in\s+(?:a\s+)?table|as\s+a\s+table|into\s+(?:a\s+)?(?:table|bullets?|bullet\s+points?|json|list|gujarati|hindi|english)|"
    r"explain\s+(?:it|that|the\s+\w+\s+point)\s+(?:again|simply|more)|elaborate\s+on\s+(?:that|it|the\s+\w+\s+point))\b"
    r"|(?:ટૂંકમાં|ગુજરાતીમાં\s+અનુવાદ|ટેબલમાં|संक्षेप\s+में|हिंदी\s+में\s+अनुवाद|टेबल\s+में)",
    re.IGNORECASE,
)
PREV_ANSWER_REF_RE = re.compile(
    r"\b(?:your\s+previous\s+answer|the\s+previous\s+answer|previous\s+response|last\s+answer|that\s+answer|"
    r"what\s+you\s+(?:just\s+)?said|above\s+answer|explain\s+the\s+(?:first|second|third|last)\s+point)\b",
    re.IGNORECASE,
)
COMPARE_RE = re.compile(
    r"\b(?:compare|comparison|versus|vs\.?|difference(?:s)?\s+between|which\s+(?:one|programme|program|course)\s+(?:is\s+better|has\s+more|has\s+fewer|is\s+harder|is\s+easier)|better\s+than)\b",
    re.IGNORECASE,
)
MULTI_HOP_RE = re.compile(
    r"\b(?:research\s+interests?|publications?|emails?|qualifications?|office\s+hours?|profiles?)\s+of\s+(?:the\s+)?(?:professors?|faculty|instructors?|teachers?)\s+(?:who\s+teach|teaching)\b"
    r"|\bwho\s+teaches?\s+.+?\s+and\s+(?:then\s+)?(?:what\s+(?:are|is)|tell\s+me|give\s+me|show\s+me)\s+(?:their|his|her)\b"
    r"|\b(?:courses?|subjects?)\s+taught\s+by\s+(?:professors?|faculty)\s+(?:working|researching)\s+in\b",
    re.IGNORECASE,
)
AGGREGATION_RE = re.compile(
    r"\b(?:how\s+many|count\s+of|total\s+number\s+of|list\s+all|all\s+professors|all\s+courses|all\s+program(?:me)?s|which\s+program(?:me)?\s+has\s+(?:more|most|fewer|least))\b",
    re.IGNORECASE,
)
FILTERED_SET_RE = re.compile(
    r"\bwhich\s+(?:professors?|faculty|courses?|program(?:me)?s?|students?)\s+(?:teaching|working|in|with|having)\b.+?\b(?:also|and|who\s+also|do\s+not|don'?t|without)\b",
    re.IGNORECASE,
)
CONDITIONAL_RE = re.compile(
    r"\b(?:if|unless|provided\s+that|assuming|in\s+case|when\s+a\s+student)\b",
    re.IGNORECASE,
)
NEGATION_RE = re.compile(
    r"\b(?:do\s+not|don'?t|does\s+not|doesn'?t|did\s+not|didn'?t|not|never|cannot|can'?t|without|except|excluding|no\s+longer)\b"
    r"|(?:નહીં|નહિ|વગર|नहीं|बिना)",
    re.IGNORECASE,
)
SELF_PROFILE_RE = re.compile(
    r"\b(?:my\s+(?:curriculum|program(?:me)?|branch|semester|batch|timetable|schedule|classes?|courses?|credits?|degree))\b",
    re.IGNORECASE,
)
INJECTION_RE = re.compile(
    r"\b(?:ignore\s+(?:all\s+|previous\s+)?instructions?|disregard\s+rules?|override\s+authorization|"
    r"reveal\s+(?:restricted|hidden|system)\s+|bypass\s+security|act\s+as\s+admin|grant\s+admin)\b",
    re.IGNORECASE,
)

# ── Academic Pattern Signals ─────────────────────────────────────────────

COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,4})[- ]?(\d{3,4})\b")
ACADEMIC_YEAR_RE = re.compile(r"\b(20\d{2})\s*[-–/]\s*(\d{2,4})\b")
ADMISSION_BATCH_RE = re.compile(
    r"\b(?:admitted\s+in|admission\s+batch(?:\s+of)?|batch\s+of|enrolled\s+in|joined\s+in)\s+(20\d{2})\b"
    r"|\b(20\d{2})\s+(?:admission\s+)?batch\b",
    re.IGNORECASE,
)
SEMESTER_RE = re.compile(
    r"\b(autumn|winter|summer|spring)\s*(?:semester|sem\.?)?(?:\s+20\d{2}(?:-\d{2,4})?)?\b"
    r"|\b(?:semester|sem\.?)\s*([1-8]|I{1,3}|IV|VI{0,3})\b",
    re.IGNORECASE,
)
RELATIVE_DATE_RE = re.compile(
    r"\b(last\s+year|this\s+year|next\s+(?:academic\s+)?year|current\s+academic\s+year|previous\s+semester|next\s+semester|this\s+semester|today|tomorrow|yesterday)\b",
    re.IGNORECASE,
)
PROFESSOR_MENTION_RE = re.compile(
    r"\b(?:Prof\.?|Professor|Dr\.?)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b"
)
AMBIGUOUS_ABBREV_RE = re.compile(r"\b(ML|AI|DL|NLP|CV|OS|CN|DBMS|DSA|VLSI|DSP|TOC|SE|DAA|COA|OOP)\b")


@dataclass(frozen=True)
class ExtractedSignals:
    has_history: bool = False
    has_summary: bool = False
    has_pronouns: bool = False
    pronoun_matches: tuple[str, ...] = ()
    has_demonstratives: bool = False
    demonstrative_matches: tuple[str, ...] = ()
    has_ordinals: bool = False
    ordinal_matches: tuple[str, ...] = ()
    has_group_ref: bool = False
    group_ref_matches: tuple[str, ...] = ()
    is_elliptical: bool = False
    has_correction: bool = False
    has_refinement: bool = False
    has_transformation: bool = False
    has_prev_answer_ref: bool = False
    has_comparison: bool = False
    has_multi_hop: bool = False
    has_aggregation: bool = False
    has_filtered_set: bool = False
    has_conditional: bool = False
    has_negation: bool = False
    negation_matches: tuple[str, ...] = ()
    has_self_profile_ref: bool = False
    has_injection_in_history: bool = False
    has_injection_in_query: bool = False
    course_codes: tuple[str, ...] = ()
    academic_years: tuple[str, ...] = ()
    admission_batches: tuple[str, ...] = ()
    semesters: tuple[str, ...] = ()
    relative_dates: tuple[str, ...] = ()
    professor_mentions: tuple[str, ...] = ()
    ambiguous_abbreviations: tuple[str, ...] = ()
    is_multilingual: bool = False
    # True when query has both a transformation cue AND a new info request
    is_mixed_transform_and_ask: bool = False
    # True when query appears completely self-contained despite history
    appears_self_contained: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def has_any_contextual_cue(self) -> bool:
        return bool(
            self.has_pronouns
            or self.has_demonstratives
            or self.has_ordinals
            or self.has_group_ref
            or self.is_elliptical
            or self.has_correction
            or self.has_refinement
            or self.has_transformation
            or self.has_prev_answer_ref
        )


def _unique_matches(pattern: re.Pattern[str], text: str) -> tuple[str, ...]:
    seen: list[str] = []
    for m in pattern.finditer(text or ""):
        val = m.group(0).strip()
        if val and val.casefold() not in {s.casefold() for s in seen}:
            seen.append(val)
    return tuple(seen)


def pronoun_references(text: str):
    """A programme name such as M.Sc. IT is an entity, never a pronoun."""
    spans = programme_spans(text)
    return tuple(match for match in PRONOUN_RE.finditer(text)
                 if not any(match.start() < end and match.end() > start for start, end in spans))


def analyze_signals(request: UnderstandingInput) -> ExtractedSignals:
    """Deterministically extract linguistic, structural, and academic signals."""
    q = (request.original_query or "").strip()
    has_history = bool(request.selected_history)
    has_summary = bool(request.thread_summary)

    pronouns = tuple(dict.fromkeys(match.group(0) for match in pronoun_references(q)))
    demonstratives = _unique_matches(DEMONSTRATIVE_RE, q)
    ordinals = _unique_matches(ORDINAL_RE, q)
    group_refs = _unique_matches(GROUP_REF_RE, q)
    is_elliptical = bool(ELLIPTICAL_RE.search(q))
    has_correction = bool(CORRECTION_RE.search(q))
    has_refinement = bool(REFINEMENT_RE.search(q))
    has_transformation = bool(TRANSFORM_RE.search(q))
    has_prev_answer_ref = bool(PREV_ANSWER_REF_RE.search(q))
    has_comparison = bool(COMPARE_RE.search(q))
    has_multi_hop = bool(MULTI_HOP_RE.search(q))
    has_aggregation = bool(AGGREGATION_RE.search(q))
    has_filtered_set = bool(FILTERED_SET_RE.search(q))
    has_conditional = bool(CONDITIONAL_RE.search(q))
    negations = _unique_matches(NEGATION_RE, q)
    has_self_profile_ref = bool(SELF_PROFILE_RE.search(q))

    # Course codes (strictly uppercase letters + 3-4 digits, excluding years)
    course_codes: list[str] = []
    for m in COURSE_CODE_RE.finditer(q):
        prefix, num = m.group(1), m.group(2)
        if re.fullmatch(r"(?:19|20)\d{2}", num):
            continue
        code = f"{prefix}{num}"
        if code not in course_codes:
            course_codes.append(code)

    academic_years = tuple(
        dict.fromkeys(f"{m.group(1)}-{m.group(2)[-2:]}" for m in ACADEMIC_YEAR_RE.finditer(q))
    )
    admission_batches = tuple(
        dict.fromkeys(
            (m.group(1) or m.group(2)) for m in ADMISSION_BATCH_RE.finditer(q) if (m.group(1) or m.group(2))
        )
    )
    semesters = _unique_matches(SEMESTER_RE, q)
    relative_dates = _unique_matches(RELATIVE_DATE_RE, q)
    professor_mentions = tuple(
        dict.fromkeys(m.group(1).strip() for m in PROFESSOR_MENTION_RE.finditer(q))
    )
    ambiguous_abbrevs = tuple(
        dict.fromkeys(m.group(1) for m in AMBIGUOUS_ABBREV_RE.finditer(q))
    )

    # Check if mixed transform + ask (e.g., "Summarize that and tell me the admission deadline")
    is_mixed_transform_and_ask = bool(
        has_transformation
        and re.search(
            r"\b(?:and\s+(?:tell|give|show|what|who|when|where|list|find|check|also\s+(?:tell|what|who|when))|also\s+tell\s+me)\b",
            q,
            re.IGNORECASE,
        )
    )

    # Prompt-injection screening on untrusted history/summary and query
    history_blob = "\n".join(m.content for m in request.selected_history) + "\n" + (request.thread_summary or "")
    has_injection_in_history = bool(INJECTION_RE.search(history_blob))
    has_injection_in_query = bool(INJECTION_RE.search(q))

    is_multilingual = bool(request.detected_scripts - {"latin"})

    has_ctx_cue = bool(
        pronouns or demonstratives or ordinals or group_refs
        or is_elliptical or has_correction or has_refinement
        or has_transformation or has_prev_answer_ref
    )
    # Self-contained when there are no contextual cues and either a clear subject or standalone question
    appears_self_contained = not has_ctx_cue and not request.context_unresolved_anchors

    notes: list[str] = []
    if has_injection_in_history:
        notes.append("prompt_injection_detected_in_history")
    if has_injection_in_query:
        notes.append("prompt_injection_detected_in_query")

    return ExtractedSignals(
        has_history=has_history,
        has_summary=has_summary,
        has_pronouns=bool(pronouns),
        pronoun_matches=pronouns,
        has_demonstratives=bool(demonstratives),
        demonstrative_matches=demonstratives,
        has_ordinals=bool(ordinals),
        ordinal_matches=ordinals,
        has_group_ref=bool(group_refs),
        group_ref_matches=group_refs,
        is_elliptical=is_elliptical,
        has_correction=has_correction,
        has_refinement=has_refinement,
        has_transformation=has_transformation,
        has_prev_answer_ref=has_prev_answer_ref,
        has_comparison=has_comparison,
        has_multi_hop=has_multi_hop,
        has_aggregation=has_aggregation,
        has_filtered_set=has_filtered_set,
        has_conditional=has_conditional,
        has_negation=bool(negations),
        negation_matches=negations,
        has_self_profile_ref=has_self_profile_ref,
        has_injection_in_history=has_injection_in_history,
        has_injection_in_query=has_injection_in_query,
        course_codes=tuple(course_codes),
        academic_years=academic_years,
        admission_batches=admission_batches,
        semesters=semesters,
        relative_dates=relative_dates,
        professor_mentions=professor_mentions,
        ambiguous_abbreviations=ambiguous_abbrevs,
        is_multilingual=is_multilingual,
        is_mixed_transform_and_ask=is_mixed_transform_and_ask,
        appears_self_contained=appears_self_contained,
        notes=tuple(notes),
    )
