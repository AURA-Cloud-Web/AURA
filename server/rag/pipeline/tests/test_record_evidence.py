"""Single-row evidence for ordinary and Hinglish lookups."""
import pytest

from pipeline.retrieval.record_evidence import record_lookup

JOB = {
    "title": "UG campus placement",
    "text": "Academic Year: 2017-18. Name of the Company: Cedar Labs. No of students recruited: 3. "
            "Average salary offered: 850000. Maximum salary offered: 900000",
}
STUDY = {
    "title": "PG Higher Studies",
    "text": "Name of the  University/Institutions: University of York. Number of Students admitted: 1. "
            "Year of admission: 2016",
}
COORDINATOR = {
    "text": "Program: M.Sc. (IT). Coordinator: Prof. A Rao. Contact: it@example.org",
}
ROLE = {"h2": "Committee / Club: Sports Committee", "text": "Name: A Rao. Role: Chess"}
ALUMNI = {"title": "Alumni Batch 2019", "text": "Name: Asha Rao. Programme: MSc. Role: Analyst. Company: Cedar"}
MENU = {"text": "Item: Milk Shake (250 ml) — Apple, Kesar. Price (₹): ₹50"}


@pytest.mark.parametrize("question,record", [
    ("Cedar Labs ne kitne students liye aur package", JOB),
    ("B.Tech. Cedar Labs max package 2017-18", JOB),
    ("Cedar Labs average salary", JOB),
    ("how many did Cedar Labs recruit", JOB),
    ("did any pg student go to University of York in 2016", STUDY),
    ("MSc Information Technology coordinator email", COORDINATOR),
    ("I'm in MSc IT and stuck with course registration, who should I mail?", COORDINATOR),
    ("who looks after chess in sports committee?", ROLE),
    ("Asha Rao graduated when", ALUMNI),
    ("Asha Rao kaha kaam karti hai", ALUMNI),
    ("apple milkshake price campus", MENU),
    ("kesar milk shake 250 ml kitne ka hai", MENU),
])
def test_field_and_subject_share_a_record(question, record):
    assert record_lookup(question).matches(record)


@pytest.mark.parametrize("question,record", [
    ("Cedar Labs PG package", JOB),
    ("Cedar Labs 2016-17 package", JOB),
    ("Cedar Labs 2017-18 median salary", JOB),
    ("Cedar Labs btech ICT package", JOB),
    ("other labs package", JOB),
    ("latest Cedar Labs salary", JOB),
    ("Cedar Labs package", {"text": "Name of the Company: Cedar Labs. No of students recruited: 2.\n"
                                     "Name of the Company: Other. No of students recruited: 4. Average salary offered: 1"}),
    ("did any UG student go to York", STUDY),
    ("did any PG student go to York in 2017", STUDY),
    ("MSc DS coordinator email", COORDINATOR),
    ("MSc IT or MSc DS coordinator email", COORDINATOR),
    ("MSc IT coordinator phone", COORDINATOR),
    ("MSc IT IT321 course coordinator email", COORDINATOR),
    ("MSc IT hostel coordinator email", COORDINATOR),
    ("who handles chess in cultural committee", ROLE),
    ("who handles tennis in sports committee", ROLE),
    ("Asha Rao kaha job karti hai", {**ALUMNI, "text": ALUMNI["text"].replace("Cedar", "-")}),
    ("Asha Roy graduated when", ALUMNI),
    ("apple milkshake 200 ml price", MENU),
    ("apple price under 20", MENU),
    ("apple price", {"text": "Item: Apple.\nItem: Melon. Price (₹): ₹30"}),
    ("veg curry price", {"text": "Item: Non-Veg Curry. Price (₹): ₹90"}),
    ("what is the price", MENU),
])
def test_record_match_cannot_supply_missing_constraints(question, record):
    lookup = record_lookup(question)
    assert not lookup or not lookup.matches(record)


@pytest.mark.parametrize("score", [.001, .37])
def test_record_lookup_preserves_real_gte_scores(score):
    from pipeline.retrieval.planned_retrieval import _reworded_matches

    row = {"id": "row", "metadata": JOB, "cross_score": -1.0, "gte_bonus": 0.0, "relevance_score": score}
    hits = _reworded_matches("Cedar Labs BTech package", [row], [], floor=.02)
    if score < .02:
        assert hits == []
    else:
        assert hits[0]["record_evidence"] == "pay"
        assert hits[0]["relevance_score"] == score and hits[0]["cross_score"] == -1.0
