"""DAU academic ontology grounded in AURA's vector_store metadata and entity index."""
from __future__ import annotations

import re

ENTITY_TYPES: frozenset[str] = frozenset({
    # People
    "PERSON", "FACULTY", "VISITING_FACULTY", "ALUMNI", "ADMINISTRATOR",
    # Courses & offerings
    "COURSE", "COURSE_OFFERING", "COURSE_CODE", "COURSE_SECTION",
    # Programmes & curricula
    "PROGRAMME", "DEGREE", "SPECIALIZATION", "CURRICULUM", "CURRICULUM_VERSION",
    # Temporal
    "ACADEMIC_YEAR", "ADMISSION_BATCH", "SEMESTER", "ACADEMIC_PERIOD",
    # Events & deadlines
    "EVENT", "EVENT_EDITION", "EXAMINATION", "DEADLINE", "ADMISSION_CYCLE",
    # Policies & financial aid
    "POLICY", "POLICY_VERSION", "SCHOLARSHIP",
    # Organizations & campus
    "DEPARTMENT", "ORGANIZATION", "COMMITTEE", "CLUB", "RESEARCH_CENTRE", "FACILITY",
    # Research
    "RESEARCH_AREA", "PUBLICATION", "RESEARCH_PROJECT",
    # Fallback
    "UNKNOWN",
})

ACADEMIC_ATTRIBUTES: frozenset[str] = frozenset({
    "research_interests",
    "qualifications",
    "designation",
    "email",
    "office_hours",
    "course_instructor",
    "grading_policy",
    "attendance_policy",
    "course_credits",
    "syllabus",
    "prerequisites",
    "eligibility",
    "fees",
    "intake",
    "admission_deadline",
    "event_date",
    "event_location",
    "curriculum",
    "publications",
})

RELATIONSHIP_PREDICATES: frozenset[str] = frozenset({
    "TEACHES",
    "RESEARCHES",
    "AFFILIATED_WITH",
    "REQUIRES",
    "APPLIES_TO",
    "GOVERNS",
    "OCCURS_AT",
})

# Programme alias normalization (aligned with pipeline/retrieval/programme_match.py)
PROGRAMME_ALIASES: dict[str, tuple[str, str]] = {
    "b.tech ict": ("btech-ict", "B.Tech. (ICT)"),
    "btech ict": ("btech-ict", "B.Tech. (ICT)"),
    "b.tech. (ict)": ("btech-ict", "B.Tech. (ICT)"),
    "b.tech ict-cs": ("btech-ict-cs", "B.Tech. (Honours) in ICT with minor in Computational Science"),
    "ict-cs": ("btech-ict-cs", "B.Tech. (Honours) in ICT with minor in Computational Science"),
    "b.tech mnc": ("btech-mnc", "B.Tech. (Mathematics and Computing)"),
    "btech mnc": ("btech-mnc", "B.Tech. (Mathematics and Computing)"),
    "mnc": ("btech-mnc", "B.Tech. (Mathematics and Computing)"),
    "mathematics and computing": ("btech-mnc", "B.Tech. (Mathematics and Computing)"),
    "b.tech evd": ("btech-evd", "B.Tech. (EVD)"),
    "evd": ("btech-evd", "B.Tech. (EVD)"),
    "b.tech csai": ("btech-csai", "B.Tech. (CS and AI)"),
    "b.tech cs and ai": ("btech-csai", "B.Tech. (CS and AI)"),
    "m.tech ict": ("mtech-ict", "M.Tech. (ICT)"),
    "mtech ict": ("mtech-ict", "M.Tech. (ICT)"),
    "m.tech csml": ("mtech-csml", "M.Tech. (CS&ML)"),
    "m.tech ec": ("mtech-ec", "M.Tech. (EC)"),
    "m.tech": ("mtech", "M.Tech."),
    "b.tech": ("btech", "B.Tech."),
    "m.sc ds": ("msc-ds", "M.Sc. (Data Science)"),
    "m.sc data science": ("msc-ds", "M.Sc. (Data Science)"),
    "m.sc it": ("msc-it", "M.Sc. (IT)"),
    "m.sc aa": ("msc-aa", "M.Sc. (Agriculture Analytics)"),
    "m.des cd": ("mdes-cd", "M.Des. (Communication Design)"),
    "ph.d": ("phd", "Ph.D."),
    "phd": ("phd", "Ph.D."),
}

# Known research areas & ambiguous abbreviations in DAU curriculum/faculty corpus
AMBIGUOUS_COURSE_ABBREVIATIONS: dict[str, tuple[str, ...]] = {
    "ML": ("Machine Learning",),
    "AI": ("Artificial Intelligence",),
    "DL": ("Deep Learning",),
    "NLP": ("Natural Language Processing",),
    "CV": ("Computer Vision",),
    "OS": ("Operating Systems",),
    "CN": ("Computer Networks",),
    "DBMS": ("Database Management Systems",),
    "DSA": ("Data Structures and Algorithms",),
    "VLSI": ("VLSI Design",),
    "DSP": ("Digital Signal Processing",),
    "TOC": ("Theory of Computation",),
    "SE": ("Software Engineering",),
    "DAA": ("Design and Analysis of Algorithms",),
    "COA": ("Computer Organization and Architecture",),
    "OOP": ("Object Oriented Programming",),
}

RESEARCH_AREA_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Machine Learning", re.compile(r"\b(?:machine\s+learning)\b", re.IGNORECASE)),
    ("Natural Language Processing", re.compile(r"\b(?:natural\s+language\s+processing|nlp)\b", re.IGNORECASE)),
    ("Computer Vision", re.compile(r"\b(?:computer\s+vision)\b", re.IGNORECASE)),
    ("Deep Learning", re.compile(r"\b(?:deep\s+learning)\b", re.IGNORECASE)),
    ("Artificial Intelligence", re.compile(r"\b(?:artificial\s+intelligence)\b", re.IGNORECASE)),
    ("Cryptography", re.compile(r"\b(?:cryptography|information\s+security|cyber\s+security)\b", re.IGNORECASE)),
    ("VLSI", re.compile(r"\b(?:vlsi(?:\s+design)?)\b", re.IGNORECASE)),
    ("Signal Processing", re.compile(r"\b(?:signal\s+processing|dsp)\b", re.IGNORECASE)),
    ("Data Science", re.compile(r"\b(?:data\s+science|big\s+data)\b", re.IGNORECASE)),
    ("Wireless Communications", re.compile(r"\b(?:wireless\s+communications?|5g|6g)\b", re.IGNORECASE)),
    ("Robotics", re.compile(r"\b(?:robotics|autonomous\s+systems?)\b", re.IGNORECASE)),
)

ATTRIBUTE_EXTRACTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("grading_policy", re.compile(r"\b(?:grading\s+policy|grading\s+scheme|grading\s+criteria)\b", re.IGNORECASE)),
    ("attendance_policy", re.compile(r"\b(?:attendance\s+policy|attendance\s+rule|minimum\s+attendance)\b", re.IGNORECASE)),
    ("course_credits", re.compile(r"\b(?:credits?|credit\s+structure)\b", re.IGNORECASE)),
    ("syllabus", re.compile(r"\b(?:syllabus|course\s+outline|topics?\s+covered)\b", re.IGNORECASE)),
    ("prerequisites", re.compile(r"\b(?:pre-?requisites?|prereqs?)\b", re.IGNORECASE)),
    ("eligibility", re.compile(r"\b(?:eligibility|eligible|admission\s+requirements?)\b", re.IGNORECASE)),
    ("intake", re.compile(r"\b(?:seats?|intake|seat\s+matrix)\b", re.IGNORECASE)),
    ("fees", re.compile(r"\b(?:fees?|tuition|hostel\s+fee|fee\s+structure)\b", re.IGNORECASE)),
    ("admission_deadline", re.compile(r"\b(?:admission\s+deadline|application\s+deadline|last\s+date\s+to\s+apply)\b", re.IGNORECASE)),
    ("research_interests", re.compile(r"\b(?:research\s+interests?|research\s+areas?)\b", re.IGNORECASE)),
    ("publications", re.compile(r"\b(?:publications?|research\s+papers?)\b", re.IGNORECASE)),
    ("qualifications", re.compile(r"\b(?:qualifications?|educational\s+background)\b", re.IGNORECASE)),
    ("designation", re.compile(r"\b(?:designation|position|title)\b", re.IGNORECASE)),
    ("email", re.compile(r"\b(?:e-?mail(?:\s+address)?)\b", re.IGNORECASE)),
    ("office_hours", re.compile(r"\b(?:office\s+hours?)\b", re.IGNORECASE)),
    ("course_instructor", re.compile(r"\b(?:who\s+teaches?|instructors?|faculty\s+teaching)\b", re.IGNORECASE)),
    ("event_date", re.compile(r"\b(?:when\s+(?:is|was|did)|dates?\s+of\s+(?:the\s+)?event)\b", re.IGNORECASE)),
    ("event_location", re.compile(r"\b(?:where\s+(?:is|was)|venue\s+of)\b", re.IGNORECASE)),
    ("curriculum", re.compile(r"\b(?:curriculum|mandatory\s+courses?|course\s+structure)\b", re.IGNORECASE)),
)
