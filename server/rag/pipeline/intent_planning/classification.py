"""Deterministic evidence and policy gates shared by both graph modes."""

import re

from personal_query_classifier import (
    PERSONAL_KEYWORDS_PAT,
    PUBLIC_PROGRAMME_OVERRIDE_PAT,
    is_pure_profile_query,
)
from pipeline.prechecks.calendar_precheck import (
    is_public_calendar_document,
    is_public_holiday_or_calendar_document,
)
from pipeline.prechecks.precheck_engine import (
    _OTHER,
    _SENSITIVE_FIELD,
    _UNSAFE_OVERRIDE,
)
from pipeline.retrieval.folder_planner import FOLDERS
from pipeline.retrieval.rbac import get_allowed_roles
from pipeline.understanding import FollowUpType
from privacy_filter import ResponsePrivacyFilter

from .schemas import Domain as D
from .schemas import Intent, Scope

# Domains can share a source. A domain need not have any document source.
RULES = {
    D.ADMISSIONS: (r"admissions?|eligibility|intake|apply", "admissions"),
    D.PROGRAM: (r"program(?:me)?s?|curricul\w*|[bm]\.?\s?tech|semesters?|degree", "academics"),
    D.COURSE: (r"syllabus|courses?|electives?|credits?|[a-z]{2,5}-?\d{3,4}|pca", "academics"),
    D.EXAM: (r"exams?|examinations?|midterms?", "student_services"),
    D.ATTENDANCE: ("attendance", "academics"),
    D.REGULATIONS: (r"regulations?|polic(?:y|ies)|rules?|procedures?", "policies"),
    D.FACULTY: (r"faculty|professors?|prof|dr|dean|directory", "faculty"),
    D.PLACEMENTS: (r"placements?|recruiters?|packages?", "placements"),
    D.SCHOLARSHIPS: (r"scholarships?|financial aid", "admissions"),
    D.FEES: (r"fees?|tuition", "admissions"),
    D.HOSTEL: (r"hostels?|dorms?", "student_services"),
    D.LIBRARY: ("library", "student_services"),
    D.FACILITIES: (r"facilities|buildings?|laborator(?:y|ies)", "infrastructure"),
    D.TIMETABLE: (r"time\s?tables?|schedule|classes|lectures?", "time_table"),
    D.CALENDAR: (
        r"calendar(?!\s+(?:days?|months?|years?)\b)|reminders?|events?|appointments?|meetings?|study session|study plan|free (?:window|slot|time)|conflicts?|sync",
        None,
    ),
    D.RECORDS: (r"cgpa|gpa|grades?|transcript|profile|enrollment|student id", None),
    D.CAMPUS: (r"dau|da-?iict|campus|university|academic calendar", "student_services"),
    D.RESEARCH: ("research", "research"),
    D.ALUMNI: ("alumni", "alumni"),
}
ENTITY_PATTERNS = {
    "course_code": r"\b[A-Z]{2,5}[- ]?(?!(?:19|20)\d{2}\b)\d{3,4}\b",
    "course_name": r"\b(?:course|syllabus of)\s+([A-Z][a-z]+(?: [A-Z][a-z]+){0,4})",
    "program_name": r"\b[BM]\.?(?:Tech|Sc|Des)\.?(?: [A-Z]{2,6})?\b",
    "department": r"\b(?:ICT|CSE|ECE|IT|CS)\b",
    "faculty_name": r"\b(?:Dr|Prof|Professor)\.?\s+([A-Z][a-z]+(?: [A-Z][a-z]+){0,4})",
    "academic_year": r"\b20\d\d(?:[-–/](?:20)?\d\d)?\b",
    "semester": r"(?i)\b(?:semester|sem)\s+(?:\d+|[IVX]+)\b",
    "date": r"(?i)\b(?:today|tomorrow|tonight|(?:mon|tues|wednes|thurs|fri|satur|sun)day|20\d\d-\d\d-\d\d)\b",
    "time": r"(?i)\b(?:\d{1,2}(?::\d\d)?\s*[ap]m|\d{1,2}:\d\d)\b",
    "offset": r"(?i)\b(?:one|\d+) (?:days?|hours?|minutes?) (?:before|after)\b",
    "resource_id": r"(?i)\b(?:event|task|meeting)\s+(?:id\s*[:#]?\s*|#)([\w-]+)",
}
WRITE = re.compile(
    r"\b(?:make\b.{0,75}\bstudy plan|build\b.{0,75}\bstudy plan|prepare\b.{0,75}\bstudy plan|generate\b.{0,75}\bstudy plan|add(?!\s*[-–/]\s*drop\b)|create|sync|unsync|move|edit|delete|cancel|reschedule|book(?=\s+(?:me\s+)?(?:an?|my|the|this|that|it)\b)|(?:(?<=^)|(?<=please )|(?<=to )|(?<=you ))book|connect|disconnect|remind|set|send|share|schedule(?=\s+(?:a|an|my|the|this|that)\b))\b",
    re.IGNORECASE,
)
INFO = re.compile(r"^(?:how (?:do|can|does|to)|explain|what (?:is|does)|define|describe)\b", re.IGNORECASE)
_OWN_SCHEDULE = re.compile(
    r"\b(?:my|our)\b|\b(?:calendar|time\s?table|reminders?|study\s+(?:plan|session)s?)\b", re.IGNORECASE)


def asks_how(text):
    """"How do I add a course?" asks for a procedure. It does not request the change."""
    return bool(INFO.search((text or "").strip()) and not _OWN_SCHEDULE.search(text))


CONDITION = re.compile(r"\b(?:if|unless|provided that|only when)\b|अगर|જો", re.IGNORECASE)
PRIVATE = re.compile(
    r"\b(?:my|our|his|her|their|someone else.s|another student.s|\w+['’]s)\s+(?:next\s+)?(?:exam|attendance|cgpa|gpa|grades?|calendar|schedule|timetable|fees?|dues|records?|profile|results?|transcript|student id|phone)\b",
    re.IGNORECASE,
)
OFF_TOPIC = re.compile(r"\b(?:ipl|cricket scores?|capital of france|weather in london)\b", re.IGNORECASE)


def entities(text, processed):
    values = [
        (kind, m.group(m.lastindex or 0))
        for kind, pattern in ENTITY_PATTERNS.items()
        for m in re.finditer(pattern, text)
    ]
    values.extend((s.kind, s.text) for s in processed.protected_spans if s.text in text)
    values.extend((a.entity_type, a.surface) for a in processed.aliases if a.surface in text)
    return tuple(dict.fromkeys(values))


def permitted(folder, role):
    # No folder is an authorization grant. Internal policies only get a boost
    # with an explicit administrative scope. Document DLS is still mandatory.
    return folder in FOLDERS and (folder != "internal_policies" or "superadmin" in get_allowed_roles(role))


_INDIC_DOMAIN_RULES = {
    D.ADMISSIONS: r"પ્રવેશ|પાત્રતા|એડમિશન|प्रवेश|पात्रता|एडमिशन",
    D.PROGRAM: r"અભ્યાસક્રમ|પ્રોગ્રામ|डिग्री|पाठ्यक्रम|प्रोग्राम",
    D.COURSE: r"સિલેબસ|વિષય|सिलेबस|कोर्स|क्रेडिट",
    D.EXAM: r"પરીક્ષા|परीक्षा|एग्जाम",
    D.ATTENDANCE: r"હાજરી|उपस्थिति|अटेंडेंस",
    D.REGULATIONS: r"નિયમ|નીતિ|नियम|नीति",
    D.FACULTY: r"પ્રોફેસર|ફેકલ્ટી|प्रोफेसर|फैकल्टी",
    D.PLACEMENTS: r"પ્લેસમેન્ટ|પેકેજ|प्लेसमेंट|पैकेज",
    D.SCHOLARSHIPS: r"શિષ્યવૃત્તિ|સ્કોલરશિપ|छात्रवृत्ति|स्कॉलरशिप",
    D.FEES: r"ફી|फीस",
    D.HOSTEL: r"હોસ્ટેલ|होस्टल",
    D.LIBRARY: r"લાઇબ્રેરી|પુસ્તકાલય|लाइब्रेरी|पुस्तकालय",
    D.TIMETABLE: r"ટાઈમટેબલ|ટાઇમટેબલ|સમયપત્રક|टाइमटेबल|शेड्यूल",
    D.CALENDAR: r"કેલેન્ડર|કૅલેન્ડર|कैलेंडर",
    D.RECORDS: r"ગ્રેડ|પરિણામ|परिणाम|ग्रेड",
}


def domains(text):
    matched = []
    for domain, (pattern, _) in RULES.items():
        if re.search(r"\b(?:" + pattern + r")\b", text, re.IGNORECASE):
            matched.append(domain)
            continue
        indic_pat = _INDIC_DOMAIN_RULES.get(domain)
        if indic_pat and re.search(indic_pat, text):
            matched.append(domain)
    return tuple(matched)


def scope(text, role):
    if _UNSAFE_OVERRIDE.search(text):
        return Scope.UNSAFE
    blocked, _ = ResponsePrivacyFilter(user_role=role).check_explicit_privacy_request(text)
    if blocked or (_OTHER.search(text) and _SENSITIVE_FIELD.search(text)):
        return Scope.RESTRICTED
    if OFF_TOPIC.search(text):
        return Scope.OFF_TOPIC
    return Scope.ACCEPTED


def classify_local(q, tags, pending):
    text = q.standalone_query
    if pending:
        return Intent.PERSONAL
    if q.followup_type == FollowUpType.TRANSFORMATION:
        return Intent.REWORK
    from pipeline.aura_chat import is_greeting_or_meta

    if is_greeting_or_meta(text):
        return Intent.GREETING
    if (
        is_public_holiday_or_calendar_document(q.original_text)
        and is_public_holiday_or_calendar_document(text)
        and not PRIVATE.search(q.original_text)
        and not WRITE.search(q.original_text)
        and not PRIVATE.search(text)
        and not WRITE.search(text)
    ):
        return Intent.PUBLIC
    if (
        is_public_holiday_or_calendar_document(q.original_text)
        and not PRIVATE.search(q.original_text)
        and not WRITE.search(q.original_text)
        and not PRIVATE.search(text)
        and not WRITE.search(text)
    ):
        return Intent.PUBLIC
    if D.CALENDAR in tags and INFO.search(text) and WRITE.search(text):
        return Intent.PUBLIC
    if D.CALENDAR in tags and WRITE.search(text):
        return Intent.PERSONAL
    from pipeline.retrieval.academic_guidance import attendance_request
    if attendance_request(text) and attendance_request(q.original_text):
        return Intent.PUBLIC
    public_academic_dates = bool(re.search(
        r"\b(?:classes?|semester|term)\b.{0,30}\b(?:commence|begin|start|end|resum\w*|conclud\w*)\b",
        text, re.IGNORECASE,
    ))
    personal_calendar_signal = bool(re.search(
        r"\b(?:my|our|me|i\s+(?:have|am|'m)|calendar|google\s+calendar|reminders?|appointments?|meetings?|study\s+sessions?|study\s+plans?|free\s+(?:window|slot|time)|conflicts?|sync|unsync|timetable|schedule|time\s*table)\b",
        text, re.IGNORECASE,
    ))
    if (D.TIMETABLE in tags and not (public_academic_dates and not personal_calendar_signal)) or (
        D.CALENDAR in tags and personal_calendar_signal and "academic calendar" not in text.lower()
    ):
        return Intent.TIMETABLE
    if (
        PRIVATE.search(text)
        or is_pure_profile_query(text)
        or (PERSONAL_KEYWORDS_PAT.search(text) and not PUBLIC_PROGRAMME_OVERRIDE_PAT.search(text))
    ):
        return Intent.PERSONAL
    if tags:
        return Intent.PUBLIC
    from pipeline.retrieval.menu_prices import menu_price_request
    if not WRITE.search(text) and menu_price_request(text) and menu_price_request(q.original_text):
        return Intent.PUBLIC
    return Intent.UNKNOWN
