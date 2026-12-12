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
