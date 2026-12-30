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


@pytest.mark.parametrize("labels,expected", [
    ("semesters 6, 7 and 8", [6, 7, 8]),
    ("sem VI, VII, and VIII", [6, 7, 8]),
    ("semester 6 and semester 8", [6, 8]),
    ("semesters 6 through 8", [6, 7, 8]),
    ("semesters 6, 7, 11", []),
    ("sem 6 or 7", []),
    ("sem 6 and 6", []),
])
def test_explicit_semester_selection(labels, expected):
    from pipeline.retrieval.semester_evidence import curriculum_range
    rows = [curriculum(str(i), h3=f"Semester {i}", relative_path="a.md") for i in (6, 7, 8)]
    hits = curriculum_range(pipeline(*rows), f"How many BTech ICT courses in {labels}?", None)
    assert [int(hit["id"]) for hit in hits] == expected
    assert all(hit["listed_slots"] == 2 for hit in hits)


@pytest.mark.parametrize("unified", ["false", "true"])
def test_multiple_semesters_reach_answer_without_ranked_search(monkeypatch, unified):
    from unittest.mock import Mock
    from pipeline.aura_chat_graph import AuraChatGraph
    from pipeline.guardrails.query_guardrail import Verdict

    monkeypatch.setenv("AURA_UNIFIED_PLANNER", unified)
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = pipeline(*(curriculum(str(i), h3=f"Semester {i}", relative_path="a.md")
                                for i in (6, 7, 8)))
    graph.pipeline.planner = NS(plan_turn=Mock(side_effect=ValueError("bad JSON")))
    graph.guardrail = NS(classify=lambda *a, **kw: Verdict.SAFE)
    graph.wellness = NS(check=lambda *a, **kw: False)
    graph.classifier = NS(classify=lambda *a, **kw: dict(type="PUBLIC", target=None, record_fields=[], intent="RAG"))
    graph.generator = NS(generate=Mock(return_value="Course counts [1]."))
    graph._graph = graph._build_graph()
    scope = NS(programme_id="btech-ict", branch_id="ICT", degree_level="UG", current_semester=6,
               admission_year=2024, document_is_eligible=lambda m: True)
    graph.chat("How many courses does an ICT student need to take in semesters 6, 7 and 8 to graduate?",
               request_context=NS(identity=NS(erp_id="202401001", role="student", dept=None, email=None),
                                  academic_scope=scope, effective_role="student", tracking_flags={}, pulse_write_only=False))
    kwargs = graph.generator.generate.call_args.kwargs
    assert "B.Tech. ICT" in kwargs["query"]
    assert kwargs["context"].count("2 listed slots") == 3


def test_cohort_policy_paired_columns_take_precedence_only_when_complete_and_eligible():
    from pipeline.retrieval.semester_evidence import semester_context

    text = ("Semester 2: **Total**. L-T-P-C: 20.\n\n"
            "Semester 3: Science. L-T-P-C: 3-0-0-3. Semester 4: Studio / Project. L-T-P-C: 3-0-2-4.\n"
            "Semester 3: Elective. L-T-P-C: 3-0-0-3. Semester 4: Honors-2. L-T-P-C: 3-0-0-3.\n"
            "Semester 3: (Overload slot). Semester 4: (Overload slot).\n"
            "Semester 3: **Total**. L-T-P-C: 6. Semester 4: **Total**. L-T-P-C: 4.")
    policy = curriculum("policy", h3="Course Structure by Semester", academic_year="2022-23", text=text)
    general = [curriculum(str(i), relative_path="general.md", h3=f"Semester {i}") for i in (3, 4)]
    query = "How many courses in BTech ICT semesters 3 and 4?"
    scope = NS(admission_year=2024, document_is_eligible=lambda m: True)
    rule = dict(policy, h3="Details", chunk_id="project", text="Project may be split across semester 3 and 4.")
    other = dict(rule, relative_path="other.md", chunk_id="other", text="Both parts in semester 4.")
    result = semester_context(pipeline(*general, policy, rule, other), query, "student", scope)
    assert "Project may be split" in result["context"] and "Both parts" not in result["context"]
    assert "Semester 3: 2 listed slots" in result["context"]
    assert "Semester 4: 1 listed slot" in result["context"]
    assert set(result["citation_map"]) == {1, 2}
    assert "Computed" not in policy["text"]
    for bad in (dict(policy, text=text.split("\n\n")[1]), dict(policy, text=text.rsplit("\n", 1)[0]),
                dict(policy, authorization=["faculty"]), dict(policy, is_latest=False)):
        assert semester_context(pipeline(bad), query, "student", scope) is None
    assert semester_context(pipeline(policy), query, "student", None) is None
    scope.document_is_eligible = lambda m: False
    assert semester_context(pipeline(policy), query, "student", scope) is None
