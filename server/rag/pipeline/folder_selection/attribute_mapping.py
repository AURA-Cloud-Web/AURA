"""Maintainable, grounded attribute-to-hierarchical-folder mapping registry for AURA Node 12.

Derived directly from the verified AURA knowledge base hierarchy in
`server/rag/pipeline/vector_store/metadata.json` (22 top-level categories, 53 hierarchical folders).
Mappings express retrieval-priority signals (primary + secondary hints), never hard exclusions.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class AttributeFolderRule:
    """Maps a domain attribute or query cue to hierarchical folder path hints."""

    rule_id: str
    attribute_names: tuple[str, ...]
    patterns: tuple[re.Pattern[str], ...]
    primary_folder_hints: tuple[str, ...]  # hierarchical folder_ids or top-level categories
    secondary_folder_hints: tuple[str, ...] = ()
    weight: float = 1.0


def _p(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# Grounded against actual folders in server/rag/pipeline/vector_store/metadata.json
ATTRIBUTE_FOLDER_RULES: tuple[AttributeFolderRule, ...] = (
    # ── Course policies (autumn / winter / general) ──────────────────────
    AttributeFolderRule(
        rule_id="attr_course_policy_autumn",
        attribute_names=("course_policy", "grading_policy", "syllabus", "evaluation", "prerequisites", "credits"),
        patterns=(
            _p(r"\b(?:autumn|fall|odd\s+sem(?:ester)?)\b.*\b(?:course\s+policy|syllabus|grading|evaluation|outline|prerequisites?)\b"),
            _p(r"\b(?:course\s+policy|syllabus|grading|evaluation|outline)\b.*\b(?:autumn|fall|odd\s+sem(?:ester)?)\b"),
        ),
        primary_folder_hints=("academics/course policies/autumn", "academics/course policies"),
        secondary_folder_hints=("academics/course policies/winter", "academics/course_descriptions", "academics"),
        weight=1.0,
    ),
    AttributeFolderRule(
        rule_id="attr_course_policy_winter",
        attribute_names=("course_policy", "grading_policy", "syllabus", "evaluation", "prerequisites", "credits"),
        patterns=(
            _p(r"\b(?:winter|spring|even\s+sem(?:ester)?)\b.*\b(?:course\s+policy|syllabus|grading|evaluation|outline|prerequisites?)\b"),
            _p(r"\b(?:course\s+policy|syllabus|grading|evaluation|outline)\b.*\b(?:winter|spring|even\s+sem(?:ester)?)\b"),
        ),
        primary_folder_hints=("academics/course policies/winter", "academics/course policies"),
        secondary_folder_hints=("academics/course policies/autumn", "academics/course_descriptions", "academics"),
        weight=1.0,
    ),
    AttributeFolderRule(
        rule_id="attr_course_policy_general",
        attribute_names=(
            "course_policy", "syllabus", "grading_policy", "evaluation",
            "prerequisites", "course_description", "credits", "textbook",
        ),
        patterns=(
            _p(r"\b(?:course\s+polic(?:y|ies)|syllabus|syllabi|grading\s+(?:scheme|policy|criteria|breakdown)|evaluation\s+(?:scheme|criteria)|pre-?requisites?|course\s+(?:outline|description|file|contents?|credits?))\b"),
            _p(r"(?:સિલેબસ|કોર્સ\s*પોલિસી|पाठ्यक्रम|सिलेबस|क्रेडिट)"),
        ),
        primary_folder_hints=(
            "academics/course policies/autumn",
            "academics/course policies/winter",
            "academics/course_descriptions",
        ),
        secondary_folder_hints=("academics/academic_requirements", "academics"),
        weight=0.95,
    ),
    # ── Academic requirements / curriculum / programmes ──────────────────
    AttributeFolderRule(
        rule_id="attr_academic_requirements",
        attribute_names=("graduation_requirements", "credit_requirements", "curriculum", "degree_requirements", "electives", "minor", "honours"),
        patterns=(
            _p(r"\b(?:graduation\s+requirements?|degree\s+requirements?|credit\s+requirements?|minimum\s+credits?|curriculum|core\s+courses?|open\s+electives?|technical\s+electives?|honours?|minor\s+(?:degree|requirements?)|cpi\s+requirement)\b"),
        ),
        primary_folder_hints=("academics/academic_requirements", "academics/programs_of_study"),
        secondary_folder_hints=("academics/programs_of_study/undergraduate_programs", "academics/programs_of_study/postgraduate_programs", "policies"),
        weight=1.0,
    ),
    AttributeFolderRule(
        rule_id="attr_undergraduate_programmes",
        attribute_names=("programme", "program", "undergraduate_programme", "btech"),
        patterns=(
            _p(r"\b(?:b\.?\s*tech|undergraduate\s+program(?:me)?s?|ug\s+program(?:me)?s?|bachelor'?s?|ict\s+with\s+cs|mnc|evd)\b"),
        ),
        primary_folder_hints=("academics/programs_of_study/undergraduate_programs", "academics/programs_of_study"),
        secondary_folder_hints=("academics/academic_requirements", "admissions/ug_admissions", "academics"),
        weight=0.95,
    ),
    AttributeFolderRule(
        rule_id="attr_postgraduate_programmes",
        attribute_names=("postgraduate_programme", "mtech", "msc", "mdes", "phd"),
        patterns=(
            _p(r"\b(?:m\.?\s*tech|m\.?\s*sc|m\.?\s*des|ph\.?\s*d|postgraduate\s+program(?:me)?s?|pg\s+program(?:me)?s?|doctoral\s+program(?:me)?s?)\b"),
        ),
        primary_folder_hints=("academics/programs_of_study/postgraduate_programs", "academics/programs_of_study/doctoral_programs", "academics/programs_of_study"),
        secondary_folder_hints=("admissions/pg_admissions", "admissions/phd_admissions", "academics/academic_requirements", "research"),
        weight=0.95,
    ),
    AttributeFolderRule(
        rule_id="attr_programmes_general",
        attribute_names=("programmes", "degrees_offered", "program_list"),
        patterns=(
            _p(r"\b(?:program(?:me)?s?\s+(?:offered|available|at\s+dau|of\s+study)|degrees?\s+offered|list\s+(?:of\s+)?(?:all\s+)?program(?:me)?s?)\b"),
        ),
        primary_folder_hints=(
            "academics/programs_of_study",
            "academics/programs_of_study/undergraduate_programs",
            "academics/programs_of_study/postgraduate_programs",
        ),
        secondary_folder_hints=("academics/programs_of_study/doctoral_programs", "admissions"),
        weight=0.95,
    ),
    # ── Published timetable / academic calendar ──────────────────────────
    AttributeFolderRule(
        rule_id="attr_timetable_public",
        attribute_names=("timetable", "class_schedule", "slot", "cohort_timetable"),
        patterns=(
            _p(r"\b(?:time\s*table|class\s+schedule|lecture\s+slot|batch\s+schedule|published\s+timetable)\b"),
        ),
        primary_folder_hints=("academics/timetable", "time_table"),
        secondary_folder_hints=("academics",),
        weight=0.95,
    ),
    AttributeFolderRule(
        rule_id="attr_academic_calendar",
        attribute_names=("academic_calendar", "holidays", "semester_dates", "exam_dates", "registration_dates"),
        patterns=(
            _p(r"\b(?:academic\s+calendar|semester\s+(?:start|end|dates?)|holiday\s+list|exam(?:ination)?\s+(?:dates?|schedule)|in-?sem|end-?sem|mid-?sem|convocation\s+date|registration\s+dates?)\b"),
            _p(r"(?:એકેડેમિક\s*કેલેન્ડર|રજાઓ|परीक्षा\s*तिथि|अवकाश)"),
        ),
        primary_folder_hints=("academics/academic_calendar", "student_services", "announcements"),
        secondary_folder_hints=("academics", "notices", "events"),
        weight=0.95,
    ),
    # ── Faculty & People ─────────────────────────────────────────────────
    AttributeFolderRule(
        rule_id="attr_faculty",
        attribute_names=(
            "faculty", "professor", "instructor", "email", "office", "phone",
            "research_interests", "specialization", "education", "biography", "courses_taught",
        ),
        patterns=(
            _p(r"\b(?:faculty|professors?|prof\.?|dr\.?|instructors?|teachers?|research\s+interests?|office\s+(?:locations?|numbers?|rooms?|hours?)|faculty\s+(?:directory|email|profile|members?)|who\s+teach(?:es)?)\b"),
            _p(r"(?:પ્રોફેસર|ફેકલ્ટી|प्रोफेसर|शिक्षक)"),
        ),
        primary_folder_hints=("faculty/regular", "faculty"),
        secondary_folder_hints=("faculty/adjunct", "faculty/visiting", "faculty/distinguished", "people", "research"),
        weight=1.0,
    ),
    # ── Admissions, Fees & Scholarships ──────────────────────────────────
    AttributeFolderRule(
        rule_id="attr_admissions",
        attribute_names=("admissions", "eligibility", "cutoff", "intake", "application_process", "fees", "tuition", "scholarship"),
        patterns=(
            _p(r"\b(?:admissions?|apply|application\s+(?:process|deadline|form|fee)|eligibility|cut-?off|jee|gujcet|gate|intake|seat\s+matrix|tuition\s+fees?|fee\s+structure|scholarships?|financial\s+aid|fee\s+waiver|fellowships?)\b"),
            _p(r"(?:પ્રવેશ|ફી|સ્કોલરશિપ|प्रवेश|शुल्क|फीस|पात्रता|छात्रवृत्ति)"),
        ),
        primary_folder_hints=("admissions", "admissions/ug_admissions", "admissions/pg_admissions", "admissions/phd_admissions", "admissions/dual_degree_admissions", "admissions/scholarships"),
        secondary_folder_hints=("student_services", "academics/programs_of_study", "policies"),
        weight=1.0,
    ),
    # ── Policies & Internal Policies ─────────────────────────────────────
    AttributeFolderRule(
        rule_id="attr_policies",
        attribute_names=(
            "policy", "rules", "regulations", "attendance_policy", "exam_rules",
            "disciplinary_rules", "anti_ragging", "leave_policy", "patent_policy", "consultancy_policy",
        ),
        patterns=(
            _p(r"\b(?:polic(?:y|ies)|rules?|regulations?|attendance\s+(?:rule|policy|requirement)|disciplinary|anti-?ragging|plagiarism|academic\s+integrity|medical\s+leave|leave\s+of\s+absence|patent\s+policy|consultancy\s+policy|grade\s+appeal|re-?evaluation|backlog)\b"),
            _p(r"(?:નિયમો|પોલિસી|नियम|नीति)"),
        ),
        primary_folder_hints=("policies", "student_services"),
        secondary_folder_hints=("internal_policies", "administration", "governance", "academics/academic_requirements"),
        weight=0.95,
    ),
    AttributeFolderRule(
        rule_id="attr_internal_policies",
        attribute_names=("internal_policy", "hr_policy", "faculty_leave", "staff_policy", "admin_policy"),
        patterns=(
            _p(r"\b(?:internal\s+polic(?:y|ies)|faculty\s+leave|staff\s+leave|hr\s+policy|service\s+rules|appraisal|promotion\s+policy|confidential\s+policy)\b"),
        ),
        primary_folder_hints=("internal_policies", "policies"),
        secondary_folder_hints=("administration", "governance"),
        weight=0.95,
    ),
    # ── Student Services, Hostels & Campus Life ──────────────────────────
    AttributeFolderRule(
        rule_id="attr_hostel_infrastructure",
        attribute_names=("hostel", "hostel_fees", "mess", "library", "campus_facilities", "sports", "medical_facility"),
        patterns=(
            _p(r"\b(?:hostels?|halls?\s+of\s+residence|hor|mess\s+(?:fees?|facilities?|menu)|library|resource\s+centre|sports\s+complex|cafeteria|canteen|food\s+court|campus\s+facilit(?:y|ies)|medical\s+(?:centre|facility)|wifi|auditorium)\b"),
            _p(r"(?:હોસ્ટેલ|લાઇબ્રેરી|छात्रावास|पुस्तकालय)"),
        ),
        primary_folder_hints=("student_services", "infrastructure"),
        secondary_folder_hints=("policies", "student_faculty"),
        weight=0.95,
    ),
    AttributeFolderRule(
        rule_id="attr_clubs_student_body",
        attribute_names=("clubs", "committees", "student_government", "sbg", "fest", "synapse"),
        patterns=(
            _p(r"\b(?:clubs?|committees?|student\s+(?:body\s+)?government|sbg|synapse|concours|ifest|cultural\s+committee|sports\s+committee|programming\s+club)\b"),
        ),
        primary_folder_hints=("student_faculty", "student_services"),
        secondary_folder_hints=("events", "achievements"),
        weight=0.95,
    ),
    # ── Placements & Careers ─────────────────────────────────────────────
    AttributeFolderRule(
        rule_id="attr_placements",
        attribute_names=("placements", "recruiters", "package", "internship", "placement_statistics"),
        patterns=(
            _p(r"\b(?:placements?|recruiters?|highest\s+package|average\s+package|median\s+package|ctc|placement\s+(?:cell|statistics|record|report)|internships?\s+cell|campus\s+hiring)\b"),
        ),
        primary_folder_hints=("placements",),
        secondary_folder_hints=("careers", "achievements", "alumni"),
        weight=1.0,
    ),
    AttributeFolderRule(
        rule_id="attr_careers",
        attribute_names=("careers", "job_openings", "faculty_recruitment", "hiring"),
        patterns=(
            _p(r"\b(?:careers?\s+at\s+dau|job\s+openings?|faculty\s+recruitment|staff\s+recruitment|vacanc(?:y|ies)|work\s+at\s+dau)\b"),
        ),
        primary_folder_hints=("careers",),
        secondary_folder_hints=("administration", "announcements"),
        weight=0.95,
    ),
    # ── Research, CEP, Events, Achievements, Alumni, Governance ──────────
    AttributeFolderRule(
        rule_id="attr_research",
        attribute_names=("research", "research_labs", "seed_grant", "publications", "projects", "sponsored_research"),
        patterns=(
            _p(r"\b(?:research\s+(?:labs?|centres?|centers?|groups?|grants?|projects?|areas?|publications?)|seed\s+grant|sponsored\s+research|phd\s+research|centres?\s+of\s+excellence)\b"),
        ),
        primary_folder_hints=("research",),
        secondary_folder_hints=("faculty/regular", "policies", "achievements"),
        weight=0.95,
    ),
    AttributeFolderRule(
        rule_id="attr_events_announcements",
        attribute_names=("events", "workshop", "conference", "seminar", "symposium", "announcements", "notices", "news"),
        patterns=(
            _p(r"\b(?:events?|workshops?|conferences?|seminars?|symposi(?:um|a)|webinars?|hackathons?|announcements?|notices?|circulars?|news\s+articles?)\b"),
        ),
        primary_folder_hints=("events", "announcements", "news_articles"),
        secondary_folder_hints=("notices", "achievements", "cep"),
        weight=0.90,
    ),
    AttributeFolderRule(
        rule_id="attr_alumni",
        attribute_names=("alumni", "notable_alumni", "alumni_association"),
        patterns=(
            _p(r"\b(?:alumn(?:i|us|a)|graduates?\s+network|notable\s+alumni|alumni\s+association)\b"),
        ),
        primary_folder_hints=("alumni",),
        secondary_folder_hints=("achievements", "events"),
        weight=0.95,
    ),
    AttributeFolderRule(
        rule_id="attr_governance_admin",
        attribute_names=("governance", "administration", "leadership", "director", "president", "registrar", "dean", "board_of_governors", "senate", "vision", "mission"),
        patterns=(
            _p(r"\b(?:governance|administration|board\s+of\s+governors|academic\s+council|senate|president|director|vice\s+chancellor|registrar|dean\s+(?:academic|students|faculty|r&d)|vision\s+and\s+mission|about\s+dau|history\s+of\s+dau)\b"),
        ),
        primary_folder_hints=("governance", "administration"),
        secondary_folder_hints=("policies", "people"),
        weight=0.95,
    ),
    AttributeFolderRule(
        rule_id="attr_cep",
        attribute_names=("cep", "continuing_education", "certificate_programme", "executive_education"),
        patterns=(
            _p(r"\b(?:cep|continuing\s+education|certificate\s+(?:course|program(?:me)?)|executive\s+education|short-?term\s+course)\b"),
        ),
        primary_folder_hints=("cep",),
        secondary_folder_hints=("academics", "events"),
        weight=0.95,
    ),
    AttributeFolderRule(
        rule_id="attr_achievements",
        attribute_names=("achievements", "awards", "rankings", "accreditation", "naac", "nirf"),
        patterns=(
            _p(r"\b(?:achievements?|awards?|honours?\s+won|nirf|naac|ranking(?:s)?|accreditation|recognition)\b"),
        ),
        primary_folder_hints=("achievements",),
        secondary_folder_hints=("news_articles", "placements", "research"),
        weight=0.90,
    ),
)


# User-stated folder/source restriction aliases -> canonical folder hints
SOURCE_RESTRICTION_ALIASES: dict[str, tuple[str, ...]] = {
    "policy": ("policies",),
    "policies": ("policies",),
    "official policy": ("policies",),
    "official policies": ("policies",),
    "internal policy": ("internal_policies",),
    "internal policies": ("internal_policies",),
    "course policy": ("academics/course policies",),
    "course policies": ("academics/course policies",),
    "autumn course policies": ("academics/course policies/autumn",),
    "winter course policies": ("academics/course policies/winter",),
    "academics": ("academics",),
    "academic": ("academics",),
    "academic requirements": ("academics/academic_requirements",),
    "programs": ("academics/programs_of_study",),
    "programmes": ("academics/programs_of_study",),
    "faculty": ("faculty",),
    "admissions": ("admissions",),
    "admission": ("admissions",),
    "placements": ("placements",),
    "placement": ("placements",),
    "events": ("events",),
    "event": ("events",),
    "notices": ("notices",),
    "notice": ("notices",),
    "announcements": ("announcements",),
    "announcement": ("announcements",),
    "research": ("research",),
    "alumni": ("alumni",),
    "student services": ("student_services",),
    "infrastructure": ("infrastructure",),
    "hostel": ("infrastructure", "student_services"),
    "administration": ("administration",),
    "governance": ("governance",),
    "news": ("news_articles",),
    "news articles": ("news_articles",),
    "careers": ("careers",),
    "cep": ("cep",),
    "achievements": ("achievements",),
    "timetable": ("academics/timetable", "time_table"),
}
