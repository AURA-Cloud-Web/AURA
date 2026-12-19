"""Stage 15.2 — Versioned Server-Controlled Domain Scope Registry for AURA.

Grounded in AURA's actual institutional domains, vector store folder hierarchy,
personal timetable/calendar/Campus Pulse services, and explicit unsupported
external domains. Strictly separates domain scope from safety, authorization,
and executor capability.
"""
from __future__ import annotations

import hashlib
import json
from typing import Iterable

from .schemas import DomainPolicy, DomainScopeSnapshot, SCOPE_POLICY_VERSION


_SUPPORTED_POLICIES: tuple[DomainPolicy, ...] = (
    DomainPolicy(
        domain_id="academics",
        category="supported_institutional",
        description="DAU programmes, B.Tech/M.Tech/M.Sc/M.Des/PhD curricula, courses, grading, credits, exams, and academic calendar.",
        mapped_folders=("academics", "academics/course policies", "academics/programmes", "academics/curriculum"),
        keywords=(
            "dau", "daiict", "da-iict", "dhirubhai ambani", "b.tech", "btech", "m.tech", "mtech",
            "m.sc", "msc", "m.des", "mdes", "phd", "ict", "mnc", "evd", "honours", "minor",
            "curriculum", "syllabus", "course", "courses", "elective", "electives", "credit", "credits",
            "grading", "grade", "cpi", "spi", "cgpa", "evaluation", "exam", "exams", "examination",
            "insem", "endsem", "midsem", "quiz", "backlog", "supplementary", "makeup", "re-exam",
            "attendance", "academic calendar", "semester", "autumn", "winter", "summer",
            "prerequisite", "prerequisites", "course policy", "course file", "transcript", "convocation",
            "degree", "graduation", "department", "programme", "program", "branch", "slot", "lab", "tutorial",
        ),
        multilingual_keywords=(
            # Gujarati & Romanized Gujarati
            "કોર્સ", "સિલેબસ", "પરીક્ષા", "ગ્રેડિંગ", "ક્રેડિટ", "સેમેસ્ટર", "ડિગ્રી", "હાજરી",
            "ભણતર", "શૈક્ષણિક", "અભ્યાસક્રમ", "pariksha", "abhyaskram", "hajri",
            # Hindi & Romanized Hindi
            "पाठ्यक्रम", "परीक्षा", "ग्रेडिंग", "क्रेडिट", "सेमेस्टर", "डिग्री", "उपस्थिति",
            "कोर्स", "सिलेबस", "shiksha", "vidyalaya", "kaksha",
        ),
    ),
    DomainPolicy(
        domain_id="admissions",
        category="supported_institutional",
        description="DAU admissions, eligibility, JEE/GUJCET/GATE/CAT cutoffs, intake, fees, scholarships, and application deadlines.",
        mapped_folders=("admissions", "student_services"),
        keywords=(
            "admission", "admissions", "apply", "application", "intake", "eligibility", "cutoff",
            "cut-off", "jee", "gujcet", "gate", "cat", "nri", "fn", "acpc", "all india",
            "tuition", "fee", "fees", "fee structure", "scholarship", "scholarships", "fellowship",
            "financial aid", "fee waiver", "refund", "seat", "seats", "counseling", "counselling",
            "merit list", "brochure", "prospectus", "enrollment", "enrolment", "registration",
        ),
        multilingual_keywords=(
            "પ્રવેશ", "ફી", "શિષ્યવૃત્તિ", "pravesh", "shishyavritti",
            "प्रवेश", "फीस", "छात्रवृत्ति", "dakhila",
        ),
    ),
    DomainPolicy(
        domain_id="faculty",
        category="supported_institutional",
        description="DAU faculty directory, professors, instructors, office hours, emails, research areas, and teaching assignments.",
        mapped_folders=("faculty", "people"),
        keywords=(
            "faculty", "professor", "prof", "instructor", "teacher", "advisor", "mentor",
            "dean", "registrar", "director", "hod", "head of department", "chairperson",
            "office hours", "cabin", "office", "extension", "directory", "staff", "teaching",
            "teaches", "taught", "coordinator", "convenor",
        ),
        multilingual_keywords=(
            "પ્રોફેસર", "ફેકલ્ટી", "શિક્ષક", "આચાર્ય",
            "प्रोफेसर", "फैकल्टी", "शिक्षक", "प्राध्यापक",
        ),
    ),
    DomainPolicy(
        domain_id="alumni",
        category="supported_institutional",
        description="DAU alumni network, notable alumni, alumni association, and mentorship.",
        mapped_folders=("alumni", "people"),
        keywords=("alumni", "alumnus", "alumna", "alumni association", "graduates", "batch of"),
        multilingual_keywords=("ભૂતપૂર્વ વિદ્યાર્થી", "पूर्व छात्र"),
    ),
    DomainPolicy(
        domain_id="research",
        category="supported_institutional",
        description="DAU research labs, centers, seed grants, patents, publications, consultancy, and PhD research.",
        mapped_folders=("research", "policies"),
        keywords=(
            "research", "seed grant", "research grant", "patent", "patents", "publication",
            "publications", "consultancy", "lab", "labs", "laboratory", "center", "centre",
            "thesis", "dissertation", "phd", "doctoral", "sponsored project", "funding", "irb",
            "ethics committee", "plagiarism", "turnitin", "btp", "mtp", "capstone",
        ),
        multilingual_keywords=("સંશોધન", "शोध", "अनुसंधान"),
    ),
    DomainPolicy(
        domain_id="administration_policies",
        category="supported_institutional",
        description="DAU governance, ordinances, student policies, disciplinary rules, anti-ragging, leave, and administrative offices.",
        mapped_folders=("policies", "governance", "administration", "student_services"),
        keywords=(
            "policy", "policies", "rule", "rules", "regulation", "regulations", "ordinance",
            "disciplinary", "anti-ragging", "ragging", "code of conduct", "leave", "medical leave",
            "sick leave", "leave of absence", "grievance", "ombudsman", "senate", "board of governors",
            "administration", "admin", "registrar office", "academic office", "dean office",
            "id card", "bonafide", "certificate", "noc", "migration", "character certificate",
        ),
        multilingual_keywords=(
            "નિયમ", "નિયમો", "નીતિ", "રજા", "niyam", "raja",
            "नियम", "नीति", "छुट्टी", "आचार संहिता",
        ),
    ),
    DomainPolicy(
        domain_id="hostel_infrastructure",
        category="supported_institutional",
        description="DAU hostels, halls of residence, mess, canteen, library, resource centre, sports, medical, and campus infrastructure.",
        mapped_folders=("infrastructure", "student_services", "hostel"),
        keywords=(
            "hostel", "hostels", "hall of residence", "hor", "wing", "warden", "mess", "canteen",
            "cafeteria", "food court", "library", "resource centre", "resource center", "rc",
            "campus", "gandhinagar", "wifi", "wi-fi", "lan", "it helpdesk", "sports", "gym",
            "medical centre", "medical center", "infirmary", "bus", "shuttle", "parking", "auditorium",
            "cep", "lt", "lecture theatre", "lab building", "curfew", "guest house", "allotment",
        ),
        multilingual_keywords=(
            "હોસ્ટેલ", "મેસ", "લાઇબ્રેરી", "પુસ્તકાલય", "કેમ્પસ", "સ્પોર્ટ્સ", "રમતગમત", "hostel", "pustakalay",
            "हॉस्टल", "छात्रावास", "पुस्तकालय", "लाइब्रेरी", "कैंपस", "खेल परिसर", "खेलकूद",
        ),
    ),
    DomainPolicy(
        domain_id="placements",
        category="supported_institutional",
        description="DAU placements, SPC, internships, recruiters, packages, and career cell.",
        mapped_folders=("placements", "student_services"),
        keywords=(
            "placement", "placements", "spc", "student placement cell", "recruiter", "recruiters",
            "package", "ctc", "highest package", "average package", "median package", "internship",
            "internships", "summer internship", "ppo", "career", "hiring", "company", "companies",
        ),
        multilingual_keywords=("પ્લેસમેન્ટ", "प्लेसमेंट", "इंटर्नशिप"),
    ),
    DomainPolicy(
        domain_id="campus_events_clubs",
        category="supported_institutional",
        description="DAU clubs, committees, SBG, Synapse, Concours, workshops, seminars, and campus events.",
        mapped_folders=("events", "student_faculty", "student_services"),
        keywords=(
            "club", "clubs", "committee", "committees", "sbg", "student body government",
            "synapse", "concours", "ifest", "i.fest", "tedx", "hackathon", "workshop", "seminar",
            "symposium", "conference", "fest", "festival", "cultural", "technical", "annual",
            "event", "events", "society", "chapter", "ieee", "acm", "gdsc", "dadc", "pmmc",
        ),
        multilingual_keywords=("ક્લબ", "કાર્યક્રમ", "इवेंट", "कार्यक्रम", "क्लब"),
    ),
    DomainPolicy(
        domain_id="personal_timetable_calendar",
        category="supported_service",
        description="Authenticated student/faculty personal timetable, class schedule, free slots, Google Calendar sync, study plans, and faculty office-hour bookings.",
        mapped_folders=("timetable",),
        requires_authentication=True,
        keywords=(
            "timetable", "time table", "schedule", "my classes", "my lectures", "my labs",
            "my schedule", "next class", "free slot", "free slots", "google calendar", "calendar",
            "sync", "unsync", "study plan", "office hour", "office hours", "appointment", "booking",
            "batch", "cohort", "section", "lab group",
        ),
        multilingual_keywords=(
            "ટાઇમટેબલ", "સમયપત્રક", "ક્લાસ", "કેલેન્ડર", "samaypatrak",
            "टाइमटेबल", "समयसारणी", "कैलेंडर", "क्लास",
        ),
    ),
    DomainPolicy(
        domain_id="campus_pulse",
        category="supported_service",
        description="AURA Campus Pulse verified student feedback, course/professor ratings, and campus reviews.",
        mapped_folders=("campus_pulse", "student_services"),
        keywords=(
            "campus pulse", "course feedback", "professor feedback", "faculty feedback",
            "course review", "course rating", "professor review", "professor rating", "rankings",
        ),
        multilingual_keywords=("રિવ્યુ", "ફીડબેક", "रिव्यू", "फीडबैक"),
    ),
    DomainPolicy(
        domain_id="aura_capabilities_and_transform",
        category="supported_service",
        description="Questions about AURA itself or transformation operations (summarize, translate, shorten, format) over a prior in-scope answer.",
        mapped_folders=(),
        allowed_operations=("TRANSFORM", "META", "EXPLAIN"),
        keywords=(
            "aura", "what can you do", "your capabilities", "how can you help",
            "who are you", "summarize that", "translate that", "shorten that",
        ),
        multilingual_keywords=("સારાંશ", "ભાષાંતર", "संक्षेप", "अनुवाद"),
    ),
)

_UNSUPPORTED_POLICIES: tuple[DomainPolicy, ...] = (
    DomainPolicy(
        domain_id="general_programming",
        category="unsupported_external",
        description="General-purpose coding, writing algorithms, debugging arbitrary code, or software engineering tasks unrelated to DAU courses/policies.",
        capability_backed=False,
        keywords=(
            "quicksort", "mergesort", "merge sort", "bubblesort", "bubble sort", "binary search",
            "binary search tree", "linked list", "leetcode", "c++", "c++ code",
            "write a python", "write python", "python code", "javascript code",
            "java code", "react component", "sql query", "debug my code", "fix my code",
            "sorting algorithm", "implement a", "write a function", "write a script",
            "html page", "css flexbox", "docker compose", "kubernetes", "git rebase",
        ),
        multilingual_keywords=(
            "કોડ લખો", "પ્રોગ્રામ લખો", "पायथन कोड", "प्रोग्राम लिखो", "कोड लिखो",
        ),
    ),
    DomainPolicy(
        domain_id="external_financial_markets",
        category="unsupported_external",
        description="Live or general stock prices, cryptocurrency prices, forex, and personal investment advice.",
        capability_backed=False,
        keywords=(
            "bitcoin", "btc", "ethereum", "eth", "crypto", "cryptocurrency", "dogecoin",
            "stock price", "share price", "stock market", "share market", "stock to buy",
            "stocks to buy", "best stock", "nifty", "sensex", "nasdaq", "s&p 500", "dow jones",
            "tesla stock", "apple stock", "nvda", "mutual fund", "forex", "exchange rate",
            "gold price", "silver price", "invest in stocks", "trading strategy",
        ),
        multilingual_keywords=(
            "બિટકોઇન", "શેર બજાર", "સોનાનો ભાવ", "बिटकॉइन", "शेयर बाजार", "सोने का भाव",
        ),
    ),
    DomainPolicy(
        domain_id="general_news_weather_sports",
        category="unsupported_external",
        description="General world/national news, weather forecasts, cricket/football scores, and politics.",
        capability_backed=False,
        keywords=(
            "weather", "forecast", "temperature", "rain today", "will it rain", "rain in",
            "humidity", "aqi",
            "cricket score", "ipl", "world cup", "football score", "fifa", "premier league",
            "nba", "f1", "formula 1", "breaking news", "world news", "prime minister",
            "president of", "election results", "parliament", "geopolitics",
        ),
        multilingual_keywords=(
            "હવામાન", "વરસાદ", "ક્રિકેટ", "સમાચાર", "havaman", "varsad",
            "मौसम", "बारिश", "क्रिकेट", "समाचार", "ताजा खबर",
        ),
    ),
    DomainPolicy(
        domain_id="entertainment_lifestyle_recipes",
        category="unsupported_external",
        description="Movies, music recommendations, jokes, poems, travel itineraries, cooking recipes, and celebrity trivia.",
        capability_backed=False,
        keywords=(
            "recipe", "how to cook", "how to bake", "biryani", "pasta", "cake recipe", "pizza recipe",
            "brownies", "movie recommendation", "best movies", "sci-fi movie", "thriller movies",
            "netflix", "bollywood", "hollywood",
            "tell me a joke", "write a poem", "poem", "write a story", "song lyrics", "horoscope",
            "astrology", "zodiac", "travel itinerary", "best hotels in", "flights to",
            "video game", "minecraft", "valorant", "gta", "celebrity",
        ),
        multilingual_keywords=(
            "રેસીપી", "રસોઈ", "મૂવી", "જોક", "કવિતા", "વાર્તા",
            "रेसिपी", "खाना बनाना", "मूवी", "चुटकुला", "कविता", "कहानी",
        ),
    ),
    DomainPolicy(
        domain_id="general_knowledge_tutoring",
        category="unsupported_external",
        description="General world-knowledge trivia, historical facts, or generic textbook/homework tutoring unrelated to DAU.",
        capability_backed=False,
        keywords=(
            "capital of", "population of", "who invented", "who discovered", "tallest mountain",
            "speed of light", "photosynthesis", "newton's law", "pythagorean theorem",
            "solve this integral", "solve my homework", "world war", "french revolution",
            "solar system", "black hole", "periodic table", "translate to french",
            "write an essay on climate", "general trivia",
            "quantum chromodynamics", "string theory", "general relativity", "special relativity",
            "dark matter", "dark energy", "quantum mechanics", "quantum physics", "big bang",
            "roman empire", "emperor of", "ancient rome", "ancient greece", "einstein's",
        ),
        multilingual_keywords=(
            "રાજધાની", "ઇતિહાસ", "રાષ્ટ્રપતિ", "राजधानी", "इतिहास", "राष्ट्रपति",
        ),
    ),
)


class DomainScopeRegistry:
    """Server-controlled, immutable, versioned Domain Scope Registry (Stage 15.2)."""

    def __init__(
        self,
        *,
        supported_policies: Iterable[DomainPolicy] = _SUPPORTED_POLICIES,
        unsupported_policies: Iterable[DomainPolicy] = _UNSUPPORTED_POLICIES,
        version: str = SCOPE_POLICY_VERSION,
    ) -> None:
        self._version = version
        self._supported: dict[str, DomainPolicy] = {}
        self._unsupported: dict[str, DomainPolicy] = {}

        for p in supported_policies:
            if p.category == "unsupported_external":
                raise ValueError(f"Supported policy '{p.domain_id}' cannot have category unsupported_external")
            if p.domain_id in self._supported:
                raise ValueError(f"Duplicate supported domain_id: {p.domain_id}")
            self._supported[p.domain_id] = p

        for p in unsupported_policies:
            if p.category != "unsupported_external":
                raise ValueError(f"Unsupported policy '{p.domain_id}' must have category unsupported_external")
            if p.domain_id in self._unsupported or p.domain_id in self._supported:
                raise ValueError(f"Duplicate/conflicting domain_id: {p.domain_id}")
            self._unsupported[p.domain_id] = p

        self._digest = self._compute_digest()

    def _compute_digest(self) -> str:
        payload = {
            "version": self._version,
            "supported": [p.model_dump(mode="json") for p in self._supported.values()],
            "unsupported": [p.model_dump(mode="json") for p in self._unsupported.values()],
        }
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:16]

    @property
    def version(self) -> str:
        return self._version

    @property
    def digest(self) -> str:
        return self._digest

    @property
    def supported_policies(self) -> tuple[DomainPolicy, ...]:
        return tuple(self._supported.values())

    @property
    def unsupported_policies(self) -> tuple[DomainPolicy, ...]:
        return tuple(self._unsupported.values())

    def get_policy(self, domain_id: str) -> DomainPolicy | None:
        return self._supported.get(domain_id) or self._unsupported.get(domain_id)

    def is_supported_domain(self, domain_id: str) -> bool:
        return domain_id in self._supported

    def is_unsupported_domain(self, domain_id: str) -> bool:
        return domain_id in self._unsupported

    def snapshot(self) -> DomainScopeSnapshot:
        return DomainScopeSnapshot(
            policy_version=self._version,
            policy_digest=self._digest,
            supported_domains=tuple(sorted(self._supported.keys())),
            unsupported_domains=tuple(sorted(self._unsupported.keys())),
        )

    def validate_integrity(self, expected_digest: str | None = None) -> bool:
        current = self._compute_digest()
        if current != self._digest:
            return False
        if expected_digest is not None and current != expected_digest:
            return False
        return bool(self._supported) and bool(self._unsupported)


_DEFAULT_REGISTRY = DomainScopeRegistry()


def get_default_domain_registry() -> DomainScopeRegistry:
    return _DEFAULT_REGISTRY
