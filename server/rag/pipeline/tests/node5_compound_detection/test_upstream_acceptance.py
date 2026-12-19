from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from pipeline.compound_detection import analyze_compound_query, validate_analysis
from pipeline.compound_detection.schemas import ClauseCandidate, ClauseRelationship, CompoundAnalysis


def pq(query, **kwargs):
    data = dict(raw_query=query, protected_spans=(), aliases=(), constraints=(),
                ambiguity_flags=(), degraded=False)
    data.update(kwargs)
    return NS(**data)


@pytest.mark.parametrize("case_id", [f"WB{i:02d}" for i in range(61, 81)])
def test_wb_upstream_and_boundary_cases(case_id):
    if case_id == "WB61":
        q = "Explain Data Structures and Algorithms."
        a, b = q.index("Data"), q.index("Algorithms") + len("Algorithms")
        result = analyze_compound_query(pq(q, protected_spans=(NS(start=a, end=b, text=q[a:b], kind="term"),)))
        assert len(result.clauses) == 1
    elif case_id == "WB62":
        result = analyze_compound_query(pq("Don't delete IT314.", degraded=True, ambiguity_flags=("unresolved_negation",)))
        assert result.degraded and result.requires_semantic_resolution
    elif case_id in {"WB63", "WB64"}:
        q = "Show its syllabus and summarize it."
        ctx = NS(unresolved_references=(NS(anchor="IT314", reason="withheld"),)) if case_id == "WB64" else NS(
            unresolved_references=(), degraded=False, academic_scope=(NS(key="course", value="IT314"),))
        result = analyze_compound_query(pq(q), selected_context=ctx)
        assert len(result.clauses) >= 2
        if case_id == "WB63":
            assert any("IT314" in c.target_refs for c in result.clauses)
        else:
            assert result.requires_semantic_resolution
    elif case_id == "WB65":
        result = analyze_compound_query(pq("What is PCA?"), selected_context=NS(selected_turns=()))
        assert len(result.clauses) == 1 and not result.prohibited_actions
    elif case_id in {"WB66", "WB67"}:
        pre = NS(status="blocked", reason_codes=("PRIVACY_DENIED",), degraded=False)
        result = analyze_compound_query(pq("Show timetable and Rahul's private number"), precheck_result=pre)
        assert result.terminal_status == "blocked" and not result.clauses
    elif case_id == "WB68":
        q = "Show my calendar but don't delete anything."
        c = NS(start=0, end=len(q), action="delete", target="calendar", polarity="prohibited", evidence=q)
        result = analyze_compound_query(pq(q, constraints=(c,)))
        assert result.constraints and any(x.polarity == "prohibited" for x in result.clauses)
    elif case_id == "WB69":
        pre = NS(status="ok", requires_semantic_resolution=True, action_candidates=(), prohibited_actions=(), degraded=False)
        assert analyze_compound_query(pq("Add a calendar event if class is cancelled."), precheck_result=pre).requires_semantic_resolution
    elif case_id == "WB70":
        result = analyze_compound_query(pq("What is the hostel fee?"),
                                        selected_context=NS(selected_turns=(NS(trust="untrusted_client_hint"),)))
        assert len(result.clauses) == 1 and not result.prohibited_actions
    elif case_id == "WB71":
        result = analyze_compound_query(pq(""))
        assert result.degraded and result.query_structure == "UNCERTAIN"
    elif case_id == "WB72":
        result = analyze_compound_query(pq("What is PCA?"))
        assert result.query_structure == "SINGLE" and len(result.clauses) == 1
    elif case_id in {"WB73", "WB74"}:
        count = 16 if case_id == "WB73" else 17
        q = "; ".join(["Show my timetable"] * count)
        result = analyze_compound_query(pq(q))
        if case_id == "WB73":
            assert not result.degraded and len(result.clauses) == count
        else:
            assert result.degraded and result.query_structure == "UNCERTAIN" and result.original_query == q
    elif case_id == "WB75":
        class Broken:
            raw_query = "Show timetable"
            @property
            def protected_spans(self): raise RuntimeError("injected detector fault")
        result = analyze_compound_query(Broken())
        assert result.degraded and result.query_structure == "UNCERTAIN"
    elif case_id == "WB76":
        invalid = CompoundAnalysis("SINGLE", False, "show", (ClauseCandidate("C1", -1, 4, "show"),))
        assert not validate_analysis(invalid)
    elif case_id == "WB77":
        invalid = CompoundAnalysis("PARALLEL", True, "show", (ClauseCandidate("C1", 0, 4, "show"),),
                                   (ClauseRelationship("C1", "C9", "PARALLEL"),))
        assert not validate_analysis(invalid)
    elif case_id == "WB78":
        cyclic = CompoundAnalysis("SEQUENTIAL", True, "a b",
            (ClauseCandidate("C1", 0, 1, "a"), ClauseCandidate("C2", 2, 3, "b")),
            (ClauseRelationship("C1", "C2", "DEPENDS_ON"), ClauseRelationship("C2", "C1", "SEQUENCE")))
        assert not validate_analysis(cyclic)
    elif case_id == "WB79":
        q = "Don't sync my calendar."
        c = NS(start=0, end=len(q), action="sync_calendar", target="calendar", polarity="prohibited", evidence=q)
        result = analyze_compound_query(pq(q, constraints=(c,)))
        assert result.constraints and result.clauses[0].polarity == "prohibited"
        assert result.clauses[0].constraint_ids == (result.constraints[0].constraint_id,)
        assert not validate_analysis(replace(result, constraints=()))
    elif case_id == "WB80":
        assert analyze_compound_query(pq("Show timetable and explain PCA.")).llm_calls == 0
