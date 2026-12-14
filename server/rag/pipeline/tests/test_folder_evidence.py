"""Exercise equivalent notation and preserve distinguishing terms on the offline path."""
from pathlib import Path

import pytest

from pipeline.retrieval.planned_retrieval import fuse
from pipeline.retrieval.relevance import fallback_relevance


@pytest.mark.parametrize(('question', 'body'), [
    ("Who audited R.K. Verma’s XZ-987654 report?", "RK Verma's XZ987654 report was audited by the board."),
    ("When did Ana join the robotics lab?", "Ana joined the robotics lab in March."),
    ("What maximum reimbursement does the guide give for train travel?", "Train travel reimbursement is up to 500 rupees."),
    ("How many antenna kits are offered per workshop?", "Each workshop includes ten antenna kits."),
])
def test_equivalent_question_and_passage_forms(question, body):
    assert fallback_relevance(question, {'text': body}) > 0


@pytest.mark.parametrize(('question', 'metadata'), [
    ("Who audited XZ-987655 in 2024?", {'text': 'Audit of XZ987654 in 2024'}),
    ("When did Ana join the optics lab?", {'text': 'Ana joined the robotics lab in March.'}),
    ("What maximum reimbursement does the guide give for train travel?", {'text': 'Train travel has a minimum reimbursement.'}),
    ("How many antenna kits are offered per workshop?", {'text': 'Antenna kits come with the workshop.'}),
    ("How long does the parking guide say permits last?", {'text': 'Parking permits last until revoked.'}),
    ("What does the travel guide say about baggage?", {'title': 'Travel and baggage', 'text': 'H1: Travel and baggage\nPage unavailable.'}),
])
def test_missing_constraints_remain_ineligible(question, metadata):
    assert fallback_relevance(question, metadata) == 0


def test_legacy_folder_spelling_reaches_canonical_folder():
    def candidate(key, folder):
        return {'id': key, 'metadata': {'relative_path': f'data/{folder}/source.md'}}
    other = candidate('other', 'academics')
    for old, new in [('student&faculty', 'student_faculty'), ('student_faculty', 'student&faculty')]:
        assert fuse([[other, candidate('resource', old)]], [new])[0]['id'] == 'resource'


@pytest.mark.parametrize(('section', 'start', 'room'), [('A', '08:00', 'CEP-103'), ('C', '10:00', 'CEP-108')])
def test_autumn_workbook_answers_cohort_timetable_question(section, start, room):
    from pipeline.timetable.agent import is_cohort_timetable_query
    from pipeline.timetable.xlsx_parser import parse_timetable, student_view
    query = f'What room and time does the BTech semester 1 section {section} timetable list for IC101 on Monday?'
    assert is_cohort_timetable_query(query)
    root = Path(__file__).resolve().parents[4]
    records = parse_timetable(root / 'data/time_table/Lecture_TT_Autumn2026-27_v9.xlsx')
    monday_course = [r for r in student_view(records, 'BTech', 1, section=section)
                     if r.course_code == 'IC101' and r.day == 'Monday']
    assert [(r.start_time, r.room) for r in monday_course] == [(start, room)]


def test_field_lookup_keeps_named_owner_and_qualifiers():
    from pipeline.retrieval.topic_query import topic_query

    question = 'What are the research areas or specializations of Dr. Ana Verma?'
    assert topic_query(question) == 'specialization ana verma'
    record = {'h1': 'Ana Verma', 'h2': 'Specialization', 'text': 'Spatial statistics'}
    assert fallback_relevance(question, record) > 0
    assert fallback_relevance(question.replace('Verma', 'Patel'), record) == 0
    assert fallback_relevance(question.replace('research areas', 'research grants'), record) == 0


def test_default_soft_ranking_prioritizes_evidence_without_filtering(monkeypatch):
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline

    monkeypatch.delenv('AURA_RAG_QUALITY_GUARDS', raising=False)
    weak = {'id': 'unscored', 'fallback_relevance_score': 0.0}
    strong = {'id': 'exact', 'fallback_relevance_score': 1.0}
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


@pytest.mark.parametrize(('question', 'text'), [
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
    assert fallback_relevance("Who audited XZ-987655 in 2024?",
                              {"text": "Audit of XZ987654 in 2024."}) == 0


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
        "relative_path": "data/infrastructure/halls_of_residence_v2.md",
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

    # External/ungrounded or bare single-keyword inputs still fail closed.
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
        "relative_path": "data/faculty/faculty_amit_mankodi.md",
        "text": "Embedded Systems, Computer Networks, High Performance Computing, Machine Learning",
    }
    directory_card = {
        "title": "Faculty",
        "h1": "Faculty",
        "h3": "Amit Mankodi",
        "relative_path": "data/faculty/regular/faculty_list.md",
        "text": "amit_mankodi@dau.ac.in\nEmbedded Systems, Computer Networks, Machine Learning",
    }

    assert fallback_relevance(
        "I want to do research in Low Level System which professor i should contact ?",
        spec_doc,
    ) > 0
    assert fallback_relevance(
        "Which professor should I contact for research in machine learning?",
        directory_card,
    ) > 0
    assert fallback_relevance("Which professor works on low level systems?", directory_card) > 0
    assert fallback_relevance("Which professor does research in quidditch?", spec_doc) == 0
    assert fallback_relevance("Which professor does research in quidditch?", directory_card) == 0


def test_result_declaration_and_numeric_calendar_dates_pass_relevance():
    from pipeline.retrieval.relevance import answer_matcher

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

    for q in (
        "When will result be declared in autumn 2026-27?",
        "Result announcement date for autumn 2026-27",
    ):
        assert fallback_relevance(q, calendar_doc) > 0
        assert fallback_relevance(q, summary_doc) > 0
        matcher = answer_matcher(q)
        assert matcher is not None and matcher(calendar_doc)
    assert fallback_relevance("When will MBBS result be declared in autumn 2026-27?", calendar_doc) == 0
