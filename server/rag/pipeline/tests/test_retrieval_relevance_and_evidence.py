"""Tests for lexical relevance, abbreviation/programme matching, evidence recall, and folder evidence."""

from pathlib import Path

import pytest

from pipeline.retrieval import programme_match as pm
from pipeline.retrieval.abbreviations import definitions, requested_abbreviation
from pipeline.retrieval.context_evidence import select_context
from pipeline.retrieval.planned_retrieval import fuse
from pipeline.retrieval.relevance import answer_matcher, fallback_relevance, subject_supported
from pipeline.retrieval.topic_query import topic_query
from pipeline.tests.helpers_rag import build_bm25_corpus


def _ctx_hit(text, title="Solar electronics workshop", **fields):
    return {"metadata": {"title": title, "text": text}, **fields}


def _recall_hit(text, **meta):
    return {"metadata": {"text": text, **meta}, "relevance_score": .999}


# ── Abbreviations & acronyms ─────────────────────────────────────────────────


def test_both_definition_orders_and_unrelated_parentheses():
    text = "Radio Lab (RL) and ABC (Applied Biology Centre). ABC (closed for repairs)."
    assert list(definitions(text)) == ["RL", "ABC"]
    assert not list(definitions("The XZ laboratory (closed for repairs)."))
    assert fallback_relevance("What does rl stand for?", {"text": text}) == 1
    assert fallback_relevance("What does XZ stand for?", {"text": text}) == 0


def test_qualified_queries_keep_their_scope():
    assert requested_abbreviation("What does ABC stand for in the transport policy?") is None
    assert requested_abbreviation("What time does ABC open?") is None


def test_definition_in_prose_preserves_existing_lexical_match():
    assert fallback_relevance("What is the full form of RL?", {"text": "The full form of RL is Radio Lab."}) == 1


def test_bare_acronym_and_dotted_prefix_definitions():
    bmp_text = "B.Tech Mini Project (BMP) is a course offered to B.Tech (ICT) students."
    assert "BMP" in list(definitions(bmp_text))
    assert requested_abbreviation("what is BMP?") == "BMP"
    assert requested_abbreviation("What is the BTP at DAU?") == "BTP"
    assert requested_abbreviation("What is robotics?") is None
    assert fallback_relevance("what is BMP?", {"text": bmp_text}) == 1
    assert fallback_relevance("What is MBBS?", {"text": bmp_text}) == 0


# ── Context evidence selection ───────────────────────────────────────────────


def test_bounded_selection_prefers_value_to_header():
    first = _ctx_hit("Registration overview")
    second = _ctx_hit("Course fee details will follow.")
    answer = _ctx_hit("Course fee: ₹750")
    pool = [first, second, _ctx_hit("Fee: ₹900", "Music festival"), answer]
    assert select_context("Solar electronics workshop fee?", pool, 2) == [first, answer]
    assert pool[1] is second
    assert select_context("Solar electronics workshop fee?", pool, 1) == [first]


@pytest.mark.parametrize("flags", [{"entity_match": True}, {"cross_score": 0.0}])
def test_preserve_entity_or_model_ranking(flags):
    pool = [_ctx_hit("Opening"), _ctx_hit("Closing", **flags), _ctx_hit("Venue: Science building")]
    assert select_context("Solar electronics workshop venue?", pool, 2) == pool[:2]


def test_skip_label_only_and_unrelated_values():
    pool = [_ctx_hit("Opening"), _ctx_hit("Closing"), _ctx_hit("Course fee: ₹900", "Music festival")]
    assert select_context("Solar electronics workshop fee?", pool, 2) == pool[:2]


def test_degree_requires_named_owner_and_credential():
    query = "From which institution did Professor Maya Jones get her doctorate?"
    meta = dict(title="Maya Jones", h2="Education", text="PhD in Physics, Lakeside College")
    assert fallback_relevance(query, meta) == 1.0
    assert not fallback_relevance(query, {**meta, "text": "MSc, Lakeside College"})
    assert not fallback_relevance(query, {**meta, "title": "Maya Singh"})
    assert not fallback_relevance(query.replace("doctorate", "doctorate in 1997"), meta)


def test_event_date_needs_subject_and_actual_date():
    query = "What dates did the QDL 2027 workshop run?"
    meta = dict(title="Workshop", text="QDL 2027 was held from 4-6 July 2027.")
    assert fallback_relevance(query, meta) == 1.0
    assert not fallback_relevance(query, {**meta, "text": "QDL 2027 is planned."})
    assert not fallback_relevance(query, {**meta, "text": "QDL 2025 was held on 5 July 2025."})


def test_numbered_list_is_not_a_rupee_amount():
    pool = [_ctx_hit("Summary"), _ctx_hit("Course fee: ₹200"), _ctx_hit("Sensors and microcontrollers\n2. Design")]
    assert select_context("Solar electronics workshop fees?", pool, 2) == pool[:2]


def test_compact_title_requires_an_attribute_in_the_body():
    query = "Which optics electives are available in EECS?"
    meta = dict(title="Degree in EE and CS", text="Elective basket: Optics")
    assert fallback_relevance(query, meta) == 1.0
    assert not fallback_relevance(query, {**meta, "text": "Elective basket: Robotics"})
    assert not fallback_relevance(query, {**meta, "title": "Degree in ML and AI"})


# ── Evidence recall & subject confidence ─────────────────────────────────────


@pytest.mark.parametrize("question", [
    "When does the astronomy club meet?",
    "Is the robotics laboratory open?",
    "How much is the MScX program?",
    "Is the Nimbus scholarship available?",
    "What is the scooter parking fee?",
])
def test_generic_high_score_cannot_establish_subject(question):
    generic = _recall_hit("All club meetings and laboratory hours. Programme and scholarship fees. Parking.")
    assert not subject_supported(question, [generic])


def test_accept_explicit_correction_and_sibling_evidence():
    q = "When does the astronomy club meet?"
    assert subject_supported(q, [_recall_hit("There is no astronomy club on campus.")])
    assert subject_supported(q, [_recall_hit("Schedule", title="Astronomy Club"), _recall_hit("Meetings at noon")])
    assert subject_supported("When does the general club meet?", [_recall_hit("Friday")])
    assert subject_supported("Compare the chess club and robotics club", [_recall_hit("Robotics")])


def test_department_mention_is_not_leadership_evidence():
    q = "Who leads the Materials Science department?"
    award = _recall_hit("Graduate prize from the Materials Science Department")
    assert not subject_supported(q, [award, _recall_hit("Head of Literature")])
    assert subject_supported(q, [_recall_hit("Head of Department", title="Materials Science")])


@pytest.mark.parametrize(("question", "term"), [
    ("Is the university postdoc paid?", "post-doctoral"),
    ("Which PhD disciplines are offered?", "doctoral"),
    ("Hostel wapas kab aana hai?", "return"),
    ("Can I use a kettle in my room?", "kettle allowed"),
    ("How are recruiters grouped?", "company"),
])
def test_secondary_terms(question, term):
    assert term in topic_query(question)


@pytest.mark.parametrize(("query", "meta"), [
    ("For Optical Engineering, why this programme?", {"h3": "2. Why This Programme?"}),
    ("Optical Engineering duration", {"h1": "Overview"}),
    ("optical engineering catalogue", {"text": "Items\n- Optical Engineering — annual report"}),
])
def test_field_evidence_in_filtered_search(tmp_path, query, meta):
    rows = [
        {"chunk_id": "other", "title": "Optical Engineering", "text": "Optical Engineering", "authorization": ["public"]},
        {"chunk_id": "target", "title": "Optical Engineering", "text": "Optical Engineering", "authorization": ["public"], **meta},
        {"chunk_id": "restricted", "title": "Optical Engineering", "text": "Optical Engineering", "authorization": ["staff"], **meta},
    ]
    retriever = build_bm25_corpus(tmp_path, rows, pad_count=12, pad_role="public", pad_text="Background")
    hits = retriever.retrieve(query, metadata_filter={"authorization": {"$in": ["public"]}})
    assert [h["id"] for h in hits] == ["target", "other"]


def test_publication_date_and_catalogue_questions_keep_distinct_terms():
    assert "published" in topic_query("When was the DAU bulletin published?")
    assert topic_query("Which bulletins were published?") == "bulletins"


def test_department_mention_far_from_an_unrelated_role_is_insufficient():
    bio = "Director of Public Affairs. " + "Career highlights. " * 10 + "Award from the Geology department."
    assert not subject_supported("Who heads the geology department?", [_recall_hit(bio)])


# ── Question-frame verb relaxation ───────────────────────────────────────────

_PUBLICATIONS = {
    "title": "Arpit Rana", "h2": "Publications", "relative_path": "data/faculty/arpit_rana.md",
    "text": "Faculty Name: Arpit Rana\n* Arpit Rana and Derek Bridge. 2018. Explanations that are "
            "Intrinsic to Recommendations. 26th ACM Conference on User Modeling.",
}
_GROUP_PAPER = {
    "title": "Research Paper by Mayank Patel, Nitish Yadav, Minal Bhise",
    "relative_path": "data/research/paper.md",
    "text": "A Distributed Databases Research Group's work by Mayank Patel, Nitish Yadav, Minal Bhise "
            'on "Workload aware Cost-based Partial Loading of Raw Data" was accepted.',
}
_TOOL = {
    "title": "Saurabh Tiwari", "h2": "Publications", "relative_path": "data/faculty/saurabh_tiwari.md",
    "text": "Kushagra Pathak, Parita Patel, Mital Kamani and Saurabh Tiwari. Inclusivity Checker: "
            "A Testing Tool to Detect Inclusivity Bugs in Websites.",
}


@pytest.fixture
def relaxed_question_words(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("AURA_RAG_RELAX_QUESTION_WORDS", "true")


@pytest.mark.parametrize(("question", "metadata"), [
    ("What did Arpit Rana publish with Derek Bridge?", _PUBLICATIONS),
    ("Which paper did Mayank Patel and Minal Bhise write?", _GROUP_PAPER),
    ("What testing tool did Saurabh Tiwari build for inclusivity bugs?", _TOOL),
])
def test_question_verbs_do_not_hide_the_passage(relaxed_question_words, question, metadata):
    assert fallback_relevance(question, metadata) > 0


@pytest.mark.parametrize(("question", "metadata"), [
    ("What did Arpit Rana publish with Geoffrey Hinton?", _PUBLICATIONS),
    ("Which paper did Mayank Patel and Anil Roy write?", _GROUP_PAPER),
    ("What did Rana publish?", _PUBLICATIONS),
    ("When did Ana join the optics lab?", {"text": "Ana joined the robotics lab in March."}),
])
def test_names_and_subjects_are_still_required(relaxed_question_words, question, metadata):
    assert fallback_relevance(question, metadata) == 0


@pytest.mark.parametrize("flags", [{}, {"AURA_RAG_QUALITY_GUARDS": "true"}])
def test_question_frame_relaxation_off_by_default(monkeypatch, flags):
    monkeypatch.delenv("AURA_RAG_RELAX_QUESTION_WORDS", raising=False)
    for key, value in flags.items():
        monkeypatch.setenv(key, value)
    assert fallback_relevance("What did Arpit Rana publish with Derek Bridge?", _PUBLICATIONS) == 0


# ── Programme matching ───────────────────────────────────────────────────────

_PROG_TITLES = {
    "mnc": "B.Tech. (MnC)",
    "ict": "B.Tech. (ICT)",
    "ict-cs": "B.Tech. (Honours) in ICT with minor in Computational Science",
    "csai": "B.Tech. (CS and AI)",
    "mtech-ict": "M.Tech. (ICT) - All India Category",
    "msc-it": "Admissions - M.Sc. (IT)",
    "msc-ds": "M.Sc. (Data Science)",
    "fees": "Undergraduate Admissions – All India Category",
}
_PROG_PAGES = [{"id": key, "metadata": {"title": title}} for key, title in _PROG_TITLES.items()]


def _kept_pages(query, pages=_PROG_PAGES):
    return {c["id"] for c in pm.without_other_programmes(query, pages)}


@pytest.mark.parametrize("title, programme", [
    ("B.Tech. (MnC)", "btech-mnc"),
    ("Academic Requirements for the B.Tech (ICT) Program", "btech-ict"),
    ("Academic Requirements BTech ICT-CS 2021 wef Autumn 2021-22", "btech-ict-cs"),
    ("B.Tech. (Honours) in ICT with Minor in Robotics and Autonomous Systems", "btech-ict-ras"),
    ("B.Tech. (ECE-AI)", "btech-ece-ai"),
    ("Academic Requirements MTech(CS&ML) Program wef 2021 22", "mtech-csml"),
    ("Academic Requirements for the MDes Program in Communication Design — MDes (CD)", "mdes-cd"),
    ("BS–MS (Information Technology) Admissions", "bsms-it"),
])
def test_page_titles_name_one_programme(title, programme):
    assert pm.programmes_in(title) == {programme}


@pytest.mark.parametrize("text", [
    "Top MNC companies that hired from DAU",
    "Is the library open? It is late.",
    "Who teaches data science?",
    "Hostel rules",
])
def test_ordinary_text_names_no_programme(text):
    assert pm.programmes_in(text) == set()
    assert pm.with_page_names(text) == text


def test_the_name_used_by_the_pages_is_added_once():
    assert pm.with_page_names("What is the curriculum of the Mathematics and Computing programme at DAU?") == (
        "What is the curriculum of the Mathematics and Computing (MnC) programme at DAU?"
    )
    assert pm.with_page_names("B.Tech (Maths and Computing) fees") == "B.Tech (Maths and Computing) (MnC) fees"
    already = "Is Mathematics and Computing (MnC) a good branch?"
    assert pm.with_page_names(already) == already


def test_pages_about_other_programmes_are_dropped():
    assert _kept_pages("Core subjects of Mathematics and Computing?") == {"mnc", "fees"}
    assert _kept_pages("Core subjects of B.Tech ICT?") == {"ict", "fees"}
    assert _kept_pages("Compare B.Tech ICT and MnC") == {"ict", "mnc", "fees"}


@pytest.mark.parametrize("query, needed", [
    ("Should I choose MSc IT or DS?", {"msc-it", "msc-ds"}),
    ("Is MnC better than ICT?", {"mnc", "ict", "mtech-ict"}),
    ("What minors can B.Tech ICT students take?", {"ict", "ict-cs"}),
])
def test_subjects_named_without_a_degree_are_kept(query, needed):
    assert needed <= _kept_pages(query)


@pytest.mark.parametrize("query", [
    "Can an MnC student change to another branch?",
    "How does MnC compare with other programmes?",
    "What programmes does DAU offer?",
])
def test_open_questions_keep_every_page(query):
    assert _kept_pages(query) == set(_PROG_TITLES)


def test_nothing_is_dropped_without_a_page_about_the_named_programme():
    pages = [c for c in _PROG_PAGES if c["id"] != "mnc"]
    assert _kept_pages("Core subjects of Mathematics and Computing?", pages) == set(_PROG_TITLES) - {"mnc"}


def test_programme_match_off_by_default(monkeypatch):
    monkeypatch.delenv("AURA_RAG_PROGRAMME_NAMES", raising=False)
    assert not pm.enabled()


# ── Folder evidence, typos, cohort workbook & topic domains ──────────────────


@pytest.mark.parametrize(("question", "body"), [
    ("Who audited R.K. Verma’s XZ-987654 report?", "RK Verma's XZ987654 report was audited by the board."),
    ("When did Ana join the robotics lab?", "Ana joined the robotics lab in March."),
    ("What maximum reimbursement does the guide give for train travel?", "Train travel reimbursement is up to 500 rupees."),
    ("How many antenna kits are offered per workshop?", "Each workshop includes ten antenna kits."),
])
def test_equivalent_question_and_passage_forms(question, body):
    assert fallback_relevance(question, {"text": body}) > 0


@pytest.mark.parametrize(("question", "metadata"), [
    ("Who audited XZ-987655 in 2024?", {"text": "Audit of XZ987654 in 2024"}),
    ("When did Ana join the optics lab?", {"text": "Ana joined the robotics lab in March."}),
    ("What maximum reimbursement does the guide give for train travel?", {"text": "Train travel has a minimum reimbursement."}),
    ("How many antenna kits are offered per workshop?", {"text": "Antenna kits come with the workshop."}),
    ("How long does the parking guide say permits last?", {"text": "Parking permits last until revoked."}),
    ("What does the travel guide say about baggage?", {"title": "Travel and baggage", "text": "H1: Travel and baggage\nPage unavailable."}),
])
def test_missing_constraints_remain_ineligible(question, metadata):
    assert fallback_relevance(question, metadata) == 0


def test_legacy_folder_spelling_reaches_canonical_folder():
    def candidate(key, folder):
        return {"id": key, "metadata": {"relative_path": f"data/{folder}/source.md"}}
    other = candidate("other", "academics")
    for old, new in [("student&faculty", "student_faculty"), ("student_faculty", "student&faculty")]:
        assert fuse([[other, candidate("resource", old)]], [new])[0]["id"] == "resource"


@pytest.mark.parametrize(("section", "start", "room"), [("A", "08:00", "CEP-103"), ("C", "10:00", "CEP-108")])
def test_autumn_workbook_answers_cohort_timetable_question(section, start, room):
    from pipeline.timetable.agent import is_cohort_timetable_query
    from pipeline.timetable.xlsx_parser import parse_timetable, student_view
    query = f"What room and time does the BTech semester 1 section {section} timetable list for IC101 on Monday?"
    assert is_cohort_timetable_query(query)
    root = Path(__file__).resolve().parents[4]
    records = parse_timetable(root / "data/time_table/Lecture_TT_Autumn2026-27_v9.xlsx")
    monday_course = [r for r in student_view(records, "BTech", 1, section=section)
                     if r.course_code == "IC101" and r.day == "Monday"]
    assert [(r.start_time, r.room) for r in monday_course] == [(start, room)]


def test_field_lookup_keeps_named_owner_and_qualifiers():
    question = "What are the research areas or specializations of Dr. Ana Verma?"
    assert topic_query(question) == "specialization ana verma"
    record = {"h1": "Ana Verma", "h2": "Specialization", "text": "Spatial statistics"}
    assert fallback_relevance(question, record) > 0
    assert fallback_relevance(question.replace("Verma", "Patel"), record) == 0
    assert fallback_relevance(question.replace("research areas", "research grants"), record) == 0


def test_default_soft_ranking_prioritizes_evidence_without_filtering(monkeypatch):
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline

    monkeypatch.delenv("AURA_RAG_QUALITY_GUARDS", raising=False)
    weak = {"id": "unscored", "fallback_relevance_score": 0.0}
    strong = {"id": "exact", "fallback_relevance_score": 1.0}
    assert RetrievalPipeline._drop_irrelevant([weak, strong]) == [strong, weak]


@pytest.mark.parametrize("degree", ["M.Sc.", "M Sc", "MSc"])
def test_degree_punctuation_preserves_level(degree):
    question = "What is the MSc optics duration?"
    assert fallback_relevance(question, {"text": f"{degree} optics is a two-year programme."})
    assert not fallback_relevance(question, {"text": "B.Sc. optics is a three-year programme."})


def test_directory_topics_require_named_card_and_content():
    question = "What are Tina Shah's research areas?"
    card = {"relative_path": "data/faculty/sample.md", "h3": "Tina Shah",
            "text": "tina@example.org\n\nOptics, Imaging, Signal Processing"}
    assert fallback_relevance(question, card)
    assert not fallback_relevance(question, {**card, "h3": "Tina Roy"})
    assert not fallback_relevance(question, {**card, "text": "tina@example.org"})


def test_reading_list_requires_content_and_correct_course():
    section = {"h2": "Reference Books", "title": "CS410 Systems",
               "text": "1. A. Author, Systems and Design, 2024."}
    question = "Which books are recommended for CS410?"
    assert fallback_relevance(question, section)
    assert not fallback_relevance(question, {**section, "text": "Coming soon"})
    assert not fallback_relevance(question, {**section, "title": "CS411 Systems"})


@pytest.mark.parametrize(("question", "text"), [
    ("what is BMP project that stundets do B tech students ?",
     "B.Tech Mini Project (BMP) is a course offered to B.Tech (ICT) students."),
    ("What is the curiculum for B.Tech ICT?",
     "Curriculum for B.Tech ICT covers core courses."),
    ("Who can apply for the scolarship?",
     "Merit scholarship invites applications from eligible students."),
])
def test_typo_tolerance_recovers_long_word_typos_only(question, text):
    assert fallback_relevance(question, {"text": text}) > 0


def test_typo_tolerance_keeps_unrelated_terms_and_identifiers_blocked():
    assert fallback_relevance("What is the tuition fee for the MBBS program at DAU?",
                              {"text": "B.Tech tuition fee at DAU is listed here."}) == 0
    assert fallback_relevance("Who heads the aerospace engineering department?",
                              {"text": "Dr. X heads the mechanical engineering department."}) == 0


def test_broad_starter_and_campus_questions_pass_with_external_claims_blocked():
    scholarship_doc = {
        "title": "B.Tech. Scholarships at DAU",
        "relative_path": "data/admissions/scholarships/b_tech_scholarships_at_dau.md",
        "text": "Merit and Means scholarships provide tuition fee waivers for eligible B.Tech students.",
    }
    fellowship_doc = {
        "title": "UG Institute Fellowships at DAU",
        "relative_path": "data/admissions/scholarships/ug_institute_fellowships_at_dau.md",
        "text": "Institute fellowships support undergraduate students with monthly stipends.",
    }
    admissions_doc = {
        "title": "UG Admissions 2026-27: Comprehensive Guide",
        "h2": "3. Step-by-Step UG Admissions Procedure (2026-27)",
        "relative_path": "data/admissions/ug_admissions/ug_admissions_2026_27_comprehensive_guide.md",
        "text": "Candidates apply online through the official DAU admissions portal.",
    }
    hostel_doc = {
        "title": "Halls of Residence – Comprehensive Guide (v2)",
        "h1": "Halls of Residence – Dhirubhai Ambani University (DAU)",
        "h2": "2. Room Facilities & Furnishings",
        "relative_path": "data/infrastructure/halls_of_residence.md",
        "text": "Each hostel room is furnished with a bed, study table, chair, and cupboard.",
    }
    programs_doc = {
        "title": "Programs of Study",
        "h1": "Overview",
        "relative_path": "data/student_services/programs_of_study.md",
        "text": "Full academic program listing for DAU across undergraduate, postgraduate, and doctoral levels.",
    }
    library_doc = {
        "title": "Resource Centre",
        "h1": "Overview",
        "relative_path": "data/infrastructure/resource_centre.md",
        "text": "Resource Centre is the Library of Dhirubhai Ambani University across two Wi-Fi buildings.",
    }

    assert fallback_relevance("What scholarships are available?", scholarship_doc) >= 0.8
    assert fallback_relevance("What scholarships are available?", fellowship_doc) >= 0.8
    assert fallback_relevance("How do I apply for the next intake?", admissions_doc) > 0
    assert fallback_relevance("Tell me about campus hostel facilities.", hostel_doc) > 0
    assert fallback_relevance("What programs does DAU offer?", programs_doc) > 0
    assert fallback_relevance("What programs are available?", programs_doc) > 0
    assert fallback_relevance("Where is the library?", library_doc) > 0

    assert fallback_relevance("What scholarships are available in Harvard?", scholarship_doc) == 0
    assert fallback_relevance("How do I apply for the next aerospace intake?", admissions_doc) == 0
    assert fallback_relevance("What about quidditch?", scholarship_doc) == 0
    assert fallback_relevance("library", {"text": "library"}) == 0


def test_medical_leave_queries_match_leave_and_attendance_policies():
    leave_exam_doc = {
        "title": "Student Leave Policy",
        "h1": "Main Content",
        "h2": "In-Semester and End-Semester Examinations",
        "relative_path": "data/student_services/rules/student_leave_policy.md",
        "text": (
            "Students unable to appear (in part or whole) for an in-semester or end-semester exam "
            "due to illness, accident, or death in the family should apply to the Dean (Academics) "
            "office within 3 days of the missed exam date(s), supported by a medical certificate."
        ),
    }
    attendance_doc = {
        "title": "Attendance Policy — BTech and PG Students",
        "h2": "Important Information",
        "relative_path": "data/policies/attendance_policy.md",
        "text": (
            "Attendance records are maintained by each course instructor. "
            "Medical absences: Consult the Academic Office for medical leave provisions."
        ),
    }

    assert fallback_relevance("What happens if I miss an exam due to medical leave?", leave_exam_doc) > 0
    assert fallback_relevance("What is the medical leave procedure for students?", leave_exam_doc) > 0
    assert fallback_relevance("Do I get attendance relaxation for medical leave?", attendance_doc) > 0
    assert fallback_relevance("Is medical leave allowed at DAU?", attendance_doc) > 0
    assert fallback_relevance("What is the medical leave policy for Hogwarts?", leave_exam_doc) == 0


def test_faculty_research_recommendation_queries_match_specialization_and_directory():
    spec_doc = {
        "faculty_name": "Amit Mankodi",
        "title": "Amit Mankodi",
        "h1": "Amit Mankodi",
        "h2": "Specialization",
        "relative_path": "data/faculty/regular/faculty_amit_mankodi.md",
        "text": "Embedded Systems, Computer Networks, High Performance Computing, Machine Learning",
    }
    directory_card = {
        "title": "Faculty",
        "h1": "Faculty",
        "h3": "Amit Mankodi",
        "relative_path": "data/faculty/regular/faculty_list.md",
        "text": "amit_mankodi@dau.ac.in\nEmbedded Systems, Computer Networks, Machine Learning",
    }

    assert fallback_relevance("I want to do research in Low Level System which professor i should contact ?", spec_doc) > 0
    assert fallback_relevance("Which professor should I contact for research in machine learning?", directory_card) > 0
    assert fallback_relevance("Which professor works on low level systems?", directory_card) > 0
    assert fallback_relevance("Which professor does research in quidditch?", spec_doc) == 0
    assert fallback_relevance("Which professor does research in quidditch?", directory_card) == 0


def test_result_declaration_and_numeric_calendar_dates_pass_relevance():
    calendar_doc = {
        "title": "Academic Calendar 2026-27",
        "h1": "Academic Calendar 2026-27",
        "h2": "Key Dates — Autumn 2026–27",
        "relative_path": "data/student_services/academic_calendar_2026_27_detailed.md",
        "text": "Sr.: 29. Event: Announcement of Results. Date(s): 14-12-2026. Day(s): Monday.",
    }
    summary_doc = {
        "title": "Academic Calendar",
        "h1": "Main Content",
        "h2": "Autumn 2026-27 (key dates)",
        "relative_path": "data/student_services/academic_calendar.md",
        "text": "- Results announced: 14-12-2026",
    }

    for q in ("When will result be declared in autumn 2026-27?", "Result announcement date for autumn 2026-27"):
        assert fallback_relevance(q, calendar_doc) > 0
        assert fallback_relevance(q, summary_doc) > 0
        matcher = answer_matcher(q)
        assert matcher is not None and matcher(calendar_doc)
    assert fallback_relevance("When will MBBS result be declared in autumn 2026-27?", calendar_doc) == 0
