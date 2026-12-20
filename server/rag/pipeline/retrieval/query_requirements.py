"""Deterministic pre-analysis and requirement extraction for query planning.

Runs with zero LLM calls before ``QueryPlanner.plan_turn()`` to extract
high-confidence entities, comparison sides, requested facets/attributes,
and corpus-grounded candidate folders.  Downstream ``plan_validator`` uses
the resulting ``QueryRequirements`` to audit semantic coverage and expand
under-decomposed plans before retrieval begins.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from .folder_planner import FOLDERS, canonicalize_folder
from .programme_match import programme_spans

logger = logging.getLogger(__name__)


# ── Data contracts ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class DetectedEntity:
    field: str          # program_name | course_code | faculty_name | event_name | semester | alumni_name
    value: str
    confidence: float   # 0.0..1.0; only >= 0.75 is hard-enforced in coverage
    source: str = "deterministic"


@dataclass(frozen=True)
class ComparisonSide:
    label: str
    entity: dict[str, str]
    query: str
    folders: tuple[str, ...]


@dataclass
class QueryRequirements:
    original_query: str
    resolved_query: str
    structure: str = "single"  # single | multi_part | comparison
    entities: list[DetectedEntity] = field(default_factory=list)
    comparison_sides: list[ComparisonSide] = field(default_factory=list)
    required_facets: list[str] = field(default_factory=list)
    facet_folders: dict[str, list[str]] = field(default_factory=dict)
    candidate_folders: list[str] = field(default_factory=list)
    required_sections: list[str] = field(default_factory=list)
    has_private_scope: bool = False
    is_standalone_public: bool = False
    unresolved_references: list[str] = field(default_factory=list)

    def high_confidence_entities(self, min_conf: float = 0.75) -> list[DetectedEntity]:
        return [e for e in self.entities if e.confidence >= min_conf]

    def to_planner_hints(self) -> dict:
        """Compact hint payload passed alongside the user query to the LLM planner."""
        hints: dict = {"structure": self.structure}
        hi_entities = self.high_confidence_entities()
        if hi_entities:
            grouped: dict[str, list[str]] = {}
            for ent in hi_entities:
                grouped.setdefault(ent.field, [])
                if ent.value not in grouped[ent.field]:
                    grouped[ent.field].append(ent.value)
            hints["detected_entities"] = {
                k: (v[0] if len(v) == 1 else v) for k, v in grouped.items()
            }
        if self.comparison_sides:
            hints["comparison_sides"] = [s.label for s in self.comparison_sides]
        if self.required_facets:
            hints["required_facets"] = list(self.required_facets)
        if self.candidate_folders:
            hints["candidate_folders"] = list(self.candidate_folders[:4])
        return hints


# ── Patterns & canonical registries ─────────────────────────────────────────

_PRIVATE_SCOPE_RE = re.compile(
    r"\b(?:my|mine|cgpa|cpi|grades?|marks|attendance|fee\s+dues|home\s+address|"
    r"personal\s+phone|mobile\s+number|phone\s+number|hostel\s+room|password|"
    r"disciplinary\s+record|medical\s+record|transcripts?|"
    r"private\s+records?|personal\s+records?|student\s+records?|restricted\s+records?|confidential)\b",
    re.IGNORECASE,
)

_UNRESOLVED_PRONOUN_RE = re.compile(
    r"^\s*(?:it|that|this|they|them|those|these|he|she|his|her|their|its)\b[\s?.!]*$"
    r"|\b(?:the\s+(?:first|second|third|other|previous|above)\s+one)\b"
    r"|(?:^|\b(?:what|how)\s+about\s+)(?:it|that|this|they|them|those|these|that\s+one)\b[\s?.!]*$"
    r"|\b(?:about|for|of|in|on|with|to|from)\s+(?:it|that|this|they|them|those|these)\b[\s?.!]*$",
    re.IGNORECASE,
)

_EXPLETIVE_IT_RE = re.compile(
    r"\b(?:is|was)\s+it\s+(?:true|false|possible|allowed|required|mandatory|rumou?red)\s+(?:that|whether)\b"
    r"|\bit\s+(?:is|was)\s+(?:true|said|rumou?red|stated|mentioned)\s+that\b",
    re.IGNORECASE,
)
_PERSON_PRONOUN_RE = re.compile(r"\b(?:he|she|him|his|her)\b", re.IGNORECASE)
_PLURAL_PRONOUN_RE = re.compile(r"\b(?:they|them|their)\b", re.IGNORECASE)
_NEUTER_PRONOUN_RE = re.compile(r"(?-i:\b(?:it|It|its|Its)\b)")
_PERSON_ANTECEDENT_RE = re.compile(
    r"\b(?:professors?|prof\.?|faculty|dean|director|registrar|warden|proctor|officer|"
    r"convener|coordinator|chair(?:person|man)|head|instructor|teacher|lecturer|"
    r"student|alumni|alumnus|dr\.?|mr\.?|ms\.?|mrs\.?|who|someone|anyone|person)\b",
    re.IGNORECASE,
)
_CONCRETE_SUBJECT_RE = re.compile(
    r"\b(?:hostels?|halls?\s+of\s+residence|library|resource\s+cent(?:re|er)|canteen|cafeteria|mess|"
    r"convener|coordinator|chair(?:person|man)|dean|director|registrar|warden|proctor|officer|"
    r"faculty|professors?|prof\.?|dau|daiict|university|campus|clubs?|committees?|sbg|"
    r"synapse|concours|ifest|iprs|departments?|schools?|cent(?:re|er)s?|program(?:me)?s?|"
    r"courses?|scholarships?|fellowships?|placements?|sports\s+complex)\b",
    re.IGNORECASE,
)


def _mask_programme_spans(text: str) -> str:
    spans = programme_spans(text)
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def _has_unresolved_pronoun(raw: str, entities: list[DetectedEntity]) -> bool:
    masked = _mask_programme_spans(raw)
    if _UNRESOLVED_PRONOUN_RE.search(masked):
        return True
    has_person_subject = bool(
        any(e.field == "faculty_name" and e.confidence >= 0.75 for e in entities)
        or _PERSON_ANTECEDENT_RE.search(masked)
    )
    if _PERSON_PRONOUN_RE.search(masked) and not has_person_subject:
        return True
    has_concrete_subject = bool(
        any(e.confidence >= 0.75 and e.field in {"program_name", "course_code", "event_name"} for e in entities)
        or _CONCRETE_SUBJECT_RE.search(masked)
    )
    if _PLURAL_PRONOUN_RE.search(masked) and not (has_person_subject or has_concrete_subject):
        return True
    expletive_stripped = _EXPLETIVE_IT_RE.sub(" ", masked)
    return bool(_NEUTER_PRONOUN_RE.search(expletive_stripped) and not has_concrete_subject)

# Ordered from most specific to most general so "BS-MS Data Science" matches before "BS-MS".
_PROGRAMME_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bb\.?\s*s\.?\s*[-–/]\s*m\.?\s*s\.?\s*\(?\s*data\s+science\s*\)?\b", re.IGNORECASE), "BS-MS Data Science"),
    (re.compile(r"\bb\.?\s*s\.?\s*[-–/]\s*m\.?\s*s\.?\b", re.IGNORECASE), "BS-MS"),
    (re.compile(r"\bm\.?\s*sc\.?\s*(?:\(?\s*data\s+science\s*\)?|\bds\b)", re.IGNORECASE), "M.Sc. Data Science"),
    (re.compile(r"\bm\.?\s*sc\.?\s*(?:\(?\s*(?:information\s+technology|it)\s*\)?)", re.IGNORECASE), "M.Sc. IT"),
    (re.compile(r"\bm\.?\s*sc\.?\s*(?:\(?\s*agriculture\s+analytics\s*\)?|\baa\b)", re.IGNORECASE), "M.Sc. Agriculture Analytics"),
    (re.compile(r"\bm\.?\s*sc\.?\b", re.IGNORECASE), "M.Sc."),
    (re.compile(r"\bb\.?\s*tech\.?\s*(?:\(?\s*honou?rs\s*\)?\s*(?:in\s+)?)?(?:ict\s*(?:with\s+)?(?:minor\s+in\s+)?cs|ict\s*[-–/]\s*cs|\bict\s*\(\s*cs\s*\))", re.IGNORECASE), "B.Tech ICT (CS)"),
    (re.compile(r"\bb\.?\s*tech\.?\s*(?:\(?\s*mnc\s*\)?|mathematics\s+and\s+computing)", re.IGNORECASE), "B.Tech MnC"),
    (re.compile(r"\bb\.?\s*tech\.?\s*(?:\(?\s*evd\s*\)?|electronics\s+and\s+vlsi\s+design)", re.IGNORECASE), "B.Tech EVD"),
    (re.compile(r"\bb\.?\s*tech\.?\s*(?:\(?\s*csai\s*\)?|computer\s+science\s+and\s+ai)", re.IGNORECASE), "B.Tech CSAI"),
    (re.compile(r"\bb\.?\s*tech\.?\s*(?:\(?\s*ict\s*\)?)", re.IGNORECASE), "B.Tech ICT"),
    (re.compile(r"\bb\.?\s*tech\.?\b", re.IGNORECASE), "B.Tech"),
    (re.compile(r"\bm\.?\s*tech\.?\s*(?:\(?\s*ict\s*\)?)", re.IGNORECASE), "M.Tech ICT"),
    (re.compile(r"\bm\.?\s*tech\.?\s*(?:\(?\s*ec\s*\)?|electronics\s+and\s+communication)", re.IGNORECASE), "M.Tech EC"),
    (re.compile(r"\bm\.?\s*tech\.?\b", re.IGNORECASE), "M.Tech"),
    (re.compile(r"\bm\.?\s*des\.?\b", re.IGNORECASE), "M.Des"),
    (re.compile(r"\bph\.?\s*d\.?(?!\s+qualifications?\b)", re.IGNORECASE), "Ph.D."),
    (re.compile(r"\bll\.?\s*m\.?\b", re.IGNORECASE), "LL.M."),
    (re.compile(r"\bm\.?\s*b\.?\s*a\.?\b", re.IGNORECASE), "MBA"),
)

_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,4})[- ]?(\d{3,4}[A-Z]?)\b")
_COURSE_CODE_STOP = {"DAU", "ICT", "MNC", "EVD", "CSAI", "UG", "PG", "JEE", "GATE", "CAT", "ACPC", "DAFS", "NRI", "INR", "CGPA", "CPI"}

_SEMESTER_MAP = {
    "1": 1, "i": 1, "1st": 1, "first": 1,
    "2": 2, "ii": 2, "2nd": 2, "second": 2,
    "3": 3, "iii": 3, "3rd": 3, "third": 3,
    "4": 4, "iv": 4, "4th": 4, "fourth": 4,
    "5": 5, "v": 5, "5th": 5, "fifth": 5,
    "6": 6, "vi": 6, "6th": 6, "sixth": 6,
    "7": 7, "vii": 7, "7th": 7, "seventh": 7,
    "8": 8, "viii": 8, "8th": 8, "eighth": 8,
}
_ROMAN_MAP = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII"}
_SEMESTER_RE = re.compile(
    r"\b(?:sem(?:ester)?\s*([1-8]|i{1,3}|iv|v|vi{0,3}|vii{0,2}|viii|1st|2nd|3rd|[4-8]th|"
    r"first|second|third|fourth|fifth|sixth|seventh|eighth))\b|"
    r"\b([1-8]|1st|2nd|3rd|[4-8]th|first|second|third|fourth|fifth|sixth|seventh|eighth)\s*sem(?:ester)?\b",
    re.IGNORECASE,
)

_EVENT_RE = re.compile(
    r"\b((?:\d{1,2}(?:st|nd|rd|th)\s+)?(?:convocation|synapse|concours|ifest|i\.?fest|"
    r"(?:19|20)\d{2}\s+(?:workshop|conference|seminar|symposium|summit|festival)))\b",
    re.IGNORECASE,
)

_COMPARISON_TRIGGER_RE = re.compile(
    r"\b(?:compare|comparing|comparison|versus|vs\.?|differences?\s+between|"
    r"differ(?:s|ence)?|compared\s+(?:to|with)|"
    r"(?:higher|lower|cheaper|costlier|more|less|fewer|better|longer|shorter)\b.{0,40}\bthan\b|"
    r"which\s+(?:(?:one|program(?:me)?|degree|course)\s+)?(?:has|is|offers)\s+"
    r"(?:higher|lower|cheaper|costlier|more|less|fewer|better|longer|shorter))\b",
    re.IGNORECASE,
)

_CLAUSE_COMPARISON_RE = re.compile(
    r"(?:please\s+)?(?:compare|(?:what(?:'s| is| are)\s+the\s+)?differences?\s+between)\s+"
    r"(?:(.{2,60}?)\s+(?:of|for|between)\s+)?(.{2,100}?)\s+(?:and|with|vs\.?|versus)\s+(.{2,100})",
    re.IGNORECASE,
)
_VS_COMPARISON_RE = re.compile(r"(.{2,100}?)\s+(?:vs\.?|versus)\s+(.{2,100})", re.IGNORECASE)

# Domain facet registry: (facet_name, regex, default_folders, required_sections, label_for_query)
_FACET_SPECS: tuple[tuple[str, re.Pattern, tuple[str, ...], tuple[str, ...], str], ...] = (
    (
        "fees",
        re.compile(r"\b(?:tuition|fee\s+structure|fees?|cost|charges?|refund)\b", re.IGNORECASE),
        ("admissions", "student_services"),
        ("Fee", "Fees Structure", "Tuition"),
        "fees",
    ),
    (
        "admissions",
        re.compile(
            r"\b(?:admissions?|intake|(?<!placement\s)(?<!placements\s)eligib(?:le|ility)|how\s+to\s+apply|"
            r"application\s+(?:process|deadline|dates?|form)|cut-?off|seats?|selection\s+criteria)\b",
            re.IGNORECASE,
        ),
        ("admissions", "academics"),
        ("Admissions", "Eligibility", "Requirements"),
        "admissions eligibility",
    ),
    (
        "scholarships",
        re.compile(r"\b(?:scholarships?|fellowships?|financial\s+aid|fee\s+waiver|merit\s+aid)\b", re.IGNORECASE),
        ("admissions", "student_services"),
        ("Scholarship", "Financial Assistance"),
        "scholarships",
    ),
    (
        "placements",
        re.compile(
            r"\b(?:placements?|recruiters?|highest\s+package|average\s+package|ctc|"
            r"categoriz(?:ation|e)|category\s+[a-z0-9]|tier\s+[1-3]|dream\s+offer|"
            r"super\s+dream|placement\s+(?:policy|rules?|cell|stats|statistics))\b",
            re.IGNORECASE,
        ),
        ("placements", "policies"),
        ("Placements", "Placement Policy", "Categorization"),
        "placements",
    ),
    (
        "hostel",
        re.compile(
            r"\b(?:hostels?|halls?\s+of\s+residence|\bhor\b|mess|warden|curfew|"
            r"room\s+allotment|laundry|dhobi|accommodation)\b",
            re.IGNORECASE,
        ),
        ("student_services", "infrastructure"),
        ("Hostel", "Hall of Residence"),
        "hostel",
    ),
    (
        "policy",
        re.compile(
            r"\b(?:polic(?:y|ies)|rules?|regulations?|guidelines?|disciplinary|anti[- ]ragging|"
            r"malpractice|code\s+of\s+conduct|medical\s+leave|leave\s+policy|leave\s+of\s+absence|"
            r"attendance\s+(?:rule|policy|requirement)|dx\s+grade|patent\s+policy|"
            r"consultancy\s+policy|supersedes?)\b",
            re.IGNORECASE,
        ),
        ("policies", "student_services"),
        ("Policy", "Regulations", "Rules"),
        "policy and rules",
    ),
    (
        "curriculum",
        re.compile(
            r"\b(?:curriculum|syllabus|syllabi|courses?\s+(?:offered|structure)|"
            r"credit\s+(?:structure|requirements?)|credits?|electives?|program(?:me)?\s+structure)\b",
            re.IGNORECASE,
        ),
        ("academics",),
        ("Curriculum", "Courses", "Credits"),
        "curriculum",
    ),
    (
        "infrastructure",
        re.compile(
            r"\b(?:infrastructure|facilit(?:y|ies)|laborator(?:y|ies)|buildings?|"
            r"campus\s+facilit(?:y|ies)|sports\s+complex|medical\s+facilit(?:y|ies))\b",
            re.IGNORECASE,
        ),
        ("infrastructure", "student_services"),
        ("Infrastructure", "Facilities"),
        "infrastructure and facilities",
    ),
    (
        "faculty",
        re.compile(
            r"\b(?:professors?|prof\.?|faculty|dean|director|registrar|warden|sports\s+officer|"
            r"chief\s+proctor|convener|coordinator|chair(?:person|man)|head\s+of|"
            r"research\s+interests?|who\s+teaches|contact\s+for|"
            r"ph\.?\s*d\.?\s+qualifications?|qualifications?)\b",
            re.IGNORECASE,
        ),
        ("faculty", "people", "governance"),
        ("Faculty", "Contact", "Research"),
        "faculty",
    ),
    (
        "research",
        re.compile(r"\b(?:research\s+(?:group|grant|lab|centre|center)|seed\s+grant|publications?|patent)\b", re.IGNORECASE),
        ("research", "policies"),
        ("Research", "Grant", "Policy"),
        "research",
    ),
    (
        "library",
        re.compile(r"\b(?:library|resource\s+centre|resource\s+center)\b", re.IGNORECASE),
        ("student_services", "infrastructure"),
        ("Library", "Resource Centre"),
        "library",
    ),
    (
        "calendar_exams",
        re.compile(
            r"\b(?:academic\s+calendar|holidays?|exam(?:ination)?\s+(?:schedule|dates?|rules?)|"
            r"results?\s+(?:date|declar\w*|announc\w*)|registration\s+dates?)\b",
            re.IGNORECASE,
        ),
        ("student_services", "academics"),
        ("Academic Calendar", "Examination", "Key Dates"),
        "academic calendar and exams",
    ),
    (
        "events",
        re.compile(r"\b(?:convocation|synapse|workshop|conference|seminar|symposium|summit|campus\s+events?)\b", re.IGNORECASE),
        ("events",),
        ("Event", "Schedule"),
        "events",
    ),
    (
        "clubs",
        re.compile(r"\b(?:clubs?|committees?|student\s+government|\bsbg\b|student\s+activities)\b", re.IGNORECASE),
        ("student_faculty", "student_services"),
        ("Clubs", "Committees"),
        "student clubs and committees",
    ),
)

_FACET_BY_NAME = {spec[0]: spec for spec in _FACET_SPECS}


# ── Helpers ─────────────────────────────────────────────────────────────────


def _dedup_folders(folders: Iterable[str]) -> list[str]:
    out: list[str] = []
    for f in folders:
        canon = canonicalize_folder(f)
        if canon and canon in FOLDERS and canon not in out:
            out.append(canon)
    return out


def _extract_programmes(query: str) -> list[DetectedEntity]:
    """Extract distinct canonical programme names in query appearance order."""
    occupied: list[tuple[int, int]] = []
    matches: list[tuple[int, str]] = []

    for pattern, canonical in _PROGRAMME_PATTERNS:
        for match in pattern.finditer(query):
            start, end = match.span()
            if any(not (end <= s or start >= e) for s, e in occupied):
                continue
            occupied.append((start, end))
            matches.append((start, canonical))

    matches.sort(key=lambda item: item[0])
    found: list[DetectedEntity] = []
    seen_values: set[str] = set()
    for _pos, canonical in matches:
        if canonical not in seen_values:
            seen_values.add(canonical)
            found.append(DetectedEntity("program_name", canonical, 0.95, "regex_programme"))
    return found


def _extract_course_codes(query: str) -> list[DetectedEntity]:
    found: list[DetectedEntity] = []
    seen: set[str] = set()
    for m in _COURSE_CODE_RE.finditer(query):
        prefix, digits = m.group(1).upper(), m.group(2).upper()
        if prefix in _COURSE_CODE_STOP:
            continue
        code = f"{prefix}{digits}"
        if code not in seen:
            seen.add(code)
            found.append(DetectedEntity("course_code", code, 0.95, "regex_course_code"))
    if not found:
        try:
            from .query_planner import resolve_course_name_to_code

            resolved = resolve_course_name_to_code(query, {"course_name": query})
            codes = resolved.get("course_code")
            if isinstance(codes, str):
                codes = [codes]
            for c in codes or ():
                if c and c not in seen:
                    seen.add(c)
                    # Inferred course-name matches stay soft hints (< 0.75) so they do not
                    # rewrite user queries that did not explicitly name a course code.
                    found.append(DetectedEntity("course_code", c, 0.60, "course_name_index"))
        except (ImportError, OSError, RuntimeError, ValueError, TypeError) as exc:
            logger.debug("Course name resolution skipped: %s", exc)
    return found


def _extract_semesters(query: str) -> list[DetectedEntity]:
    found: list[DetectedEntity] = []
    seen: set[str] = set()
    for m in _SEMESTER_RE.finditer(query):
        raw = (m.group(1) or m.group(2) or "").lower().strip()
        num = _SEMESTER_MAP.get(raw)
        if num:
            roman = _ROMAN_MAP[num]
            val = f"Semester {roman}"
            if val not in seen:
                seen.add(val)
                found.append(DetectedEntity("semester", val, 0.90, "regex_semester"))
    return found


def _extract_events(query: str) -> list[DetectedEntity]:
    found: list[DetectedEntity] = []
    seen: set[str] = set()
    for m in _EVENT_RE.finditer(query):
        val = " ".join(m.group(1).split()).strip()
        if val and val.casefold() not in seen:
            seen.add(val.casefold())
            found.append(DetectedEntity("event_name", val, 0.85, "regex_event"))
    return found


def _extract_faculty(query: str, faculty_names: Iterable[str] = ()) -> list[DetectedEntity]:
    if not faculty_names:
        return []
    found: list[DetectedEntity] = []
    seen: set[str] = set()
    for name in faculty_names:
        if not isinstance(name, str):
            continue
        clean = " ".join(name.split()).strip()
        if len(clean) < 4:
            continue
        name_pattern = r"\s+".join(re.escape(part) for part in clean.split())
        match = re.search(rf"\b{name_pattern}\b", query, re.IGNORECASE)
        if match and clean.casefold() not in seen:
            seen.add(clean.casefold())
            # Directory guardrail entries may be casefolded. Keep the user's
            # exact surface when that is the only available name so downstream
            # hint validation can bind it to the standalone question.
            surface = query[match.start():match.end()]
            found.append(DetectedEntity("faculty_name", clean if clean != clean.casefold() else surface,
                                        0.95, "directory_match"))
    return found


def _extract_facets(query: str) -> tuple[list[str], dict[str, list[str]], list[str]]:
    facets: list[str] = []
    facet_folders: dict[str, list[str]] = {}
    sections: list[str] = []

    for name, pattern, folders, req_secs, _label in _FACET_SPECS:
        if pattern.search(query):
            facets.append(name)
            resolved_folders = _dedup_folders(folders)
            # Refine hostel + fees -> student_services first
            if name == "fees" and re.search(r"\bhostel\b", query, re.IGNORECASE):
                resolved_folders = _dedup_folders(["student_services", "admissions"])
            # Refine placements without explicit rule/policy/categorization -> placements primary
            if name == "placements" and not re.search(
                r"\b(?:policy|policies|rules?|categoriz\w*|tier|dream|guideline|eligib\w*)\b", query, re.IGNORECASE
            ):
                resolved_folders = ["placements"]
            # Refine faculty without governance/leadership role terms -> faculty & people
            if name == "faculty" and not re.search(
                r"\b(?:convener|coordinator|chair(?:person|man)|dean|director|registrar|committee|governance)\b",
                query,
                re.IGNORECASE,
            ):
                resolved_folders = ["faculty", "people"]
            facet_folders[name] = resolved_folders
            for sec in req_secs:
                if sec not in sections:
                    sections.append(sec)

    # Cross-facet enrichment: hostel + policy needs policies + student_services + infrastructure
    if "hostel" in facets and "policy" in facets:
        facet_folders["hostel"] = _dedup_folders(["student_services", "policies", "infrastructure"])
        facet_folders["policy"] = _dedup_folders(["policies", "student_services"])

    return facets, facet_folders, sections


def _folders_for_entity(entity: DetectedEntity, facets: list[str], facet_folders: dict[str, list[str]]) -> list[str]:
    folders: list[str] = []
    for f in facets:
        folders.extend(facet_folders.get(f, ()))
    if not folders:
        if entity.field == "program_name":
            folders = ["academics", "admissions"]
        elif entity.field == "course_code":
            folders = ["academics"]
        elif entity.field == "faculty_name":
            folders = ["faculty", "people"]
        elif entity.field == "event_name":
            folders = ["events"]
        elif entity.field == "semester":
            folders = ["academics", "student_services"]
    return _dedup_folders(folders)[:3]


def _build_comparison_sides(
    query: str,
    entities: list[DetectedEntity],
    facets: list[str],
    facet_folders: dict[str, list[str]],
) -> list[ComparisonSide]:
    if not _COMPARISON_TRIGGER_RE.search(query):
        return []

    attr_text = " ".join(_FACET_BY_NAME[f][4] for f in facets if f in _FACET_BY_NAME).strip()

    # 1. Prefer high-confidence entities of the same field (e.g., 2+ programmes or 2+ courses)
    by_field: dict[str, list[DetectedEntity]] = {}
    for ent in entities:
        if ent.confidence >= 0.75:
            by_field.setdefault(ent.field, []).append(ent)

    from .comparisons import comparison_parts
    legacy_parts = comparison_parts(query)

    for field_name in ("program_name", "course_code", "faculty_name", "event_name", "semester"):
        group = by_field.get(field_name) or []
        if len(group) >= 2:
            use_legacy_q = bool(legacy_parts and len(legacy_parts) == len(group))
            sides: list[ComparisonSide] = []
            for idx, ent in enumerate(group[:4]):
                side_folders = _folders_for_entity(ent, facets, facet_folders)
                if use_legacy_q:
                    side_q = legacy_parts[idx]
                else:
                    q_parts = [ent.value]
                    if attr_text:
                        q_parts.append(attr_text)
                    q_parts.append("DAU")
                    side_q = " ".join(q_parts)
                sides.append(
                    ComparisonSide(
                        label=ent.value,
                        entity={ent.field: ent.value},
                        query=side_q,
                        folders=tuple(side_folders or ["academics"]),
                    )
                )
            return sides

    # 2. Fallback to clause-level comparison split (handles non-programme comparisons)
    clean = " ".join(query.split()).rstrip("?.!")
    m = _CLAUSE_COMPARISON_RE.fullmatch(clean)
    if m:
        attr, left, right = m.groups()
    else:
        m = _VS_COMPARISON_RE.fullmatch(clean)
        if not m:
            return []
        left, right = m.groups()
        attr = None

    left = left.strip(" ,;:")
    right = right.strip(" ,;:")
    if not left or not right or left.casefold() == right.casefold():
        return []

    shared_folders = _dedup_folders(f for flist in facet_folders.values() for f in flist)[:3] or ["academics"]
    sides = []
    for side_text in (left, right):
        q_str = f"{attr.strip()} {side_text}" if attr and attr.strip() else side_text
        if attr_text and attr_text.casefold() not in q_str.casefold():
            q_str = f"{q_str} {attr_text}"
        sides.append(
            ComparisonSide(
                label=side_text,
                entity={},
                query=q_str.strip(),
                folders=tuple(shared_folders),
            )
        )
    return sides


# ── Public entrypoint ───────────────────────────────────────────────────────


def analyze_request(
    query: str,
    *,
    history: list[dict] | None = None,
    summary: str | None = None,
    faculty_names: Iterable[str] = (),
) -> QueryRequirements:
    """Deterministically analyze a user request into structured ``QueryRequirements``."""
    raw = (query or "").strip()
    if not raw:
        return QueryRequirements(original_query="", resolved_query="")

    has_private = bool(_PRIVATE_SCOPE_RE.search(raw))

    entities: list[DetectedEntity] = []
    entities.extend(_extract_programmes(raw))
    entities.extend(_extract_course_codes(raw))
    entities.extend(_extract_semesters(raw))
    entities.extend(_extract_events(raw))
    entities.extend(_extract_faculty(raw, faculty_names))

    unresolved: list[str] = []
    if not history and not summary and _has_unresolved_pronoun(raw, entities):
        unresolved.append(raw)

    facets, facet_folders, required_sections = _extract_facets(raw)
    comparison_sides = _build_comparison_sides(raw, entities, facets, facet_folders)

    # Candidate folders in deterministic priority order
    candidate_folders: list[str] = []
    for f_name in facets:
        for folder in facet_folders.get(f_name, ()):
            if folder not in candidate_folders:
                candidate_folders.append(folder)
    for ent in entities:
        if ent.confidence >= 0.75:
            for folder in _folders_for_entity(ent, [], {}):
                if folder not in candidate_folders:
                    candidate_folders.append(folder)

    # Determine structure
    distinct_primary_clusters = {
        facet_folders[f][0] for f in facets if facet_folders.get(f)
    }
    if "placements" in facets and len(facet_folders.get("placements") or ()) >= 2:
        distinct_primary_clusters.update(facet_folders["placements"][:2])
    if len(comparison_sides) >= 2:
        structure = "comparison"
    elif len(distinct_primary_clusters) >= 2 or (len(facets) >= 2 and len(candidate_folders) >= 2):
        structure = "multi_part"
    else:
        structure = "single"

    is_standalone_public = bool(
        not has_private
        and not unresolved
        and (
            bool(comparison_sides)
            or bool(facets)
            or any(e.confidence >= 0.75 for e in entities)
        )
    )

    return QueryRequirements(
        original_query=raw,
        resolved_query=raw,
        structure=structure,
        entities=entities,
        comparison_sides=comparison_sides,
        required_facets=facets,
        facet_folders=facet_folders,
        candidate_folders=candidate_folders,
        required_sections=required_sections,
        has_private_scope=has_private,
        is_standalone_public=is_standalone_public,
        unresolved_references=unresolved,
    )
