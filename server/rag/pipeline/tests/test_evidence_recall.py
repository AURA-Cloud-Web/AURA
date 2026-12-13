"""Subject confidence and field retrieval with unseen names and documents."""
import json

import pytest

from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.relevance import subject_supported
from pipeline.retrieval.topic_query import topic_query


def hit(text, **meta):
    return {"metadata": {"text": text, **meta}, "relevance_score": .999}


@pytest.mark.parametrize("question", [
    "When does the astronomy club meet?",
    "Is the robotics laboratory open?",
    "How much is the MScX program?",
    "Is the Nimbus scholarship available?",
    "What is the scooter parking fee?",
])
def test_generic_high_score_cannot_establish_subject(question):
    generic = hit("All club meetings and laboratory hours. Programme and scholarship fees. Parking.")
    assert not subject_supported(question, [generic])


def test_accept_explicit_correction_and_sibling_evidence():
    q = "When does the astronomy club meet?"
    assert subject_supported(q, [hit("There is no astronomy club on campus.")])
    assert subject_supported(q, [hit("Schedule", title="Astronomy Club"), hit("Meetings at noon")])
    assert subject_supported("When does the general club meet?", [hit("Friday")])
    assert subject_supported("Compare the chess club and robotics club", [hit("Robotics")])


def test_department_mention_is_not_leadership_evidence():
    q = "Who leads the Materials Science department?"
    award = hit("Graduate prize from the Materials Science Department")
    assert not subject_supported(q, [award, hit("Head of Literature")])
    assert subject_supported(q, [hit("Head of Department", title="Materials Science")])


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
        {"chunk_id": "other", "title": "Optical Engineering", "text": "Optical Engineering"},
        {"chunk_id": "target", "title": "Optical Engineering", "text": "Optical Engineering", **meta},
    ]
    rows.append({**rows[-1], "chunk_id": "restricted", "authorization": ["staff"]})
    rows.extend({"chunk_id": str(i), "text": "Background"} for i in range(12))
    for row in rows:
        row.setdefault("authorization", ["public"])
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(rows))
    hits = BM25Retriever(path).retrieve(query, metadata_filter={"authorization": {"$in": ["public"]}})
    assert [h["id"] for h in hits] == ["target", "other"]


def test_publication_date_and_catalogue_questions_keep_distinct_terms():
    assert "published" in topic_query("When was the DAU bulletin published?")
    assert topic_query("Which bulletins were published?") == "bulletins"


def test_department_mention_far_from_an_unrelated_role_is_insufficient():
    bio = "Director of Public Affairs. " + "Career highlights. " * 10 + "Award from the Geology department."
    assert not subject_supported("Who heads the geology department?", [hit(bio)])
