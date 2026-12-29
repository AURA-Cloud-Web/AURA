from types import SimpleNamespace as NS

import pytest

from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.ict_scope import scope_result
from pipeline.retrieval.semester_evidence import semester_evidence, semester_request


def curriculum(ident, **extra):
    return {"chunk_id": ident, "authorization": ["public"], "applicability_scope": "curriculum",
            "programme_id": "btech-ict", "title": "B.Tech. (ICT)", "h3": "Semester VII",
            "text": "Sr No: 1. Course Title: Elective / Project. Credits: 4.\n"
                    "Sr No: 2. Course Title: Lab. Credits: 2.\nCourse Title: Total credits. Credits: 6.",
            "relative_path": ident + ".md", "start_line": 2, "end_line": 4, **extra}


def pipeline(*chunks):
    return NS(retriever=NS(bm25=NS(chunks=chunks)), builder=ContextBuilder())


@pytest.mark.parametrize("term", ["sem 7", "semester VII", "7th sem", "seventh semester", "sem-7"])
def test_count_numbered_rows_after_empty_retrieval(term):
    query = f"how many courses student have to take in btech ict {term}"
    source = curriculum("correct")
    p = pipeline(curriculum("wrong", programme_id="mtech-ict"), curriculum("other", h3="Semester VI"),
                 curriculum("denied", authorization=["faculty"]), curriculum("old"), source)
    scope = NS(document_is_eligible=lambda meta: meta["chunk_id"] != "old")
    out = scope_result(p, {"chunks": [], "abstention_reason": "no_relevant_documents"}, query, scope)
    assert [h["id"] for h in out["packed_chunks"]] == ["correct"]
    assert "2 listed slots" in out["context"] and "Elective / Project" in out["context"]
    assert "Computed" not in source["text"]
    assert out["citation_map"] == {1: 0}
    assert not out["abstention_reason"]


def test_keep_only_target_block_and_avoid_claiming_a_truncated_total():
    text = "**Semester III**\nCourse: Waves\nCourse: Lab\n\n**Semester IV**\nCourse: Circuits"
    p = pipeline(curriculum("evd", programme_id="btech-evd", title="B.Tech EVD", text=text, h3="Curriculum"))
    hit, = semester_evidence(p, "BTech EVD third semester subjects", None)
    assert "Waves" in hit["metadata"]["text"] and "Circuits" not in hit["metadata"]["text"]
    assert hit["listed_slots"] == 2
    last, = semester_evidence(p, "BTech EVD semester 4 subjects", None)
    assert "listed_slots" not in last


def test_summary_without_numbered_table():
    p = pipeline(curriculum("design", programme_id="mdes-cd", title="MDes (CD)", semester="II",
                            h1="Semester Curriculum Overview", h3=None,
                            text="Courses taught in Semester II:\n- A | Art\n- B | Design\n- C | History"))
    hit, = semester_evidence(p, "MDes CD sem 2 course list", None)
    assert hit["listed_slots"] == 3


@pytest.mark.parametrize("query", ["BTech ICT sem 5 and 6 courses", "BTech ICT sem 7 exam dates",
                                    "BTech ICT minimum credits sem 4", "how many courses in sem 3",
                                    "BTech ICT sem 7 courses 2021", "BTech ICT courses vs EVD semester 2"])
def test_no_automatic_substitution_for_other_intents(query):
    assert semester_request(query) is None


def test_incomplete_table_and_no_programme_match_leave_retrieval_unchanged():
    p = pipeline(curriculum("partial", text="Sr No: 3. Course Title: Studio. Total credits: 4"))
    assert not semester_evidence(p, "BTech ICT sem 7 subjects", None)
    assert not semester_evidence(p, "MTech ICT sem 7 subjects", None)


def test_range_keeps_tables_and_award_separate_from_unrelated_sources():
    from pipeline.retrieval.semester_evidence import curriculum_range

    q = "Complete semester-wise BTech ICT curriculum from semester 1 to 2 with graduation requirements"
    one = curriculum("one", h3="Semester I", relative_path="a.md")
    two = curriculum("two", h3="Semester II", relative_path="a.md")
    rule = curriculum("award", h2="Award of Degree", h3="Requirements", text="Minimum 154 total credits")
    other = dict(two, title="B.Tech. ICT-CS", relative_path="other.md")
    p = pipeline(two, rule, other, one)
    result = scope_result(p, {"chunks": []}, q, None)
    assert [c["id"] for c in result["packed_chunks"]] == ["one", "two", "award"]
    assert "154 total credits" in result["context"]
    assert not curriculum_range(p, q, NS(document_is_eligible=lambda m: m["chunk_id"] != "two"))
    for bad in (dict(two, authorization=["faculty"]), dict(two, relative_path="b.md"),
                dict(two, is_latest=False), other, dict(two, text="truncated")):
        assert not curriculum_range(pipeline(one, bad), q, None)


def test_programme_summary_and_policy_layouts():
    from pipeline.retrieval.semester_evidence import curriculum_range

    q = "BTech ICT complete curriculum"
    first = curriculum("first", relative_path="a.md", h1="Semester Curriculum Overview",
                       h3=None, semester="I", text="- IC101 | Language (Credits: 3)")
    last = dict(first, chunk_id="second", semester="II", text="- IC107 | Society (Credits: 3)")
    assert [h["id"] for h in curriculum_range(pipeline(last, first), q, None)] == ["first", "second"]
    assert not curriculum_range(pipeline(last, first), q + " for semester II", None)
    block = curriculum("both", h3="Course Structure by Semester",
                       text="**Semester I**\nCourse: Language\n**Semester II**\nCourse: Society")
    assert [h["id"] for h in curriculum_range(pipeline(block), q, None)] == ["both"]
