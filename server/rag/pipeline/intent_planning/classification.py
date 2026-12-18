"""Deterministic evidence and policy gates shared by both graph modes."""

import re

from personal_query_classifier import (
    PERSONAL_KEYWORDS_PAT,
    PUBLIC_PROGRAMME_OVERRIDE_PAT,
    is_pure_profile_query,
)
from pipeline.prechecks.calendar_precheck import is_public_calendar_document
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
    D.COURSE: (r"syllabus|courses?|credits?|[a-z]{2,5}-?\d{3,4}|pca", "academics"),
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
        r"calendar|reminders?|events?|appointments?|meetings?|study session|study plan|free (?:window|slot|time)|conflicts?|sync",
        None,
    ),
    D.RECORDS: (r"cgpa|gpa|grades?|transcript|profile|enrollment|student id", None),
    D.CAMPUS: (r"dau|da-?iict|campus|university|academic calendar", "student_services"),
    D.RESEARCH: ("research", "research"),
    D.ALUMNI: ("alumni", "alumni"),
}
ENTITY_PATTERNS = {
    "course_code": r"\b[A-Z]{2,5}[- ]?\d{3,4}\b",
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
    r"\b(?:make\b.{0,75}\bstudy plan|build\b.{0,75}\bstudy plan|prepare\b.{0,75}\bstudy plan|generate\b.{0,75}\bstudy plan|add|create|sync|unsync|move|edit|delete|cancel|reschedule|book|connect|disconnect|remind|set|send|share|schedule a)\b",
    re.IGNORECASE,
)
INFO = re.compile(r"^(?:how (?:do|can|does|to)|explain|what (?:is|does)|define|describe)\b", re.IGNORECASE)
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


def domains(text):
    return tuple(
        domain
        for domain, (pattern, _) in RULES.items()
        if re.search(r"\b(?:" + pattern + r")\b", text, re.IGNORECASE)
    )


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
    if re.fullmatch(r"(hi|hello|hey)[!. ]*", text, re.IGNORECASE):
        return Intent.GREETING
    if is_public_calendar_document(q.original_text) and is_public_calendar_document(text):
        return Intent.PUBLIC
    if D.CALENDAR in tags and INFO.search(text) and WRITE.search(text):
        return Intent.PUBLIC
    if D.CALENDAR in tags and WRITE.search(text):
        return Intent.PERSONAL
    if D.TIMETABLE in tags or (D.CALENDAR in tags and "academic calendar" not in text.lower()):
        return Intent.TIMETABLE
    if (
        PRIVATE.search(text)
        or is_pure_profile_query(text)
        or (PERSONAL_KEYWORDS_PAT.search(text) and not PUBLIC_PROGRAMME_OVERRIDE_PAT.search(text))
    ):
        return Intent.PERSONAL
    if tags:
        return Intent.PUBLIC
    return Intent.UNKNOWN
