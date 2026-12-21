from types import SimpleNamespace as NS

import pytest

from pipeline.retrieval.ict_scope import CLARIFY, evidence_filter, resolve, scope_result
from pipeline.retrieval.context_builder import ContextBuilder

QUESTION = "give me ICT branch academic requirements"


def student(programme=None, dept=None):
    return NS(identity=NS(role="student", dept=dept),
              academic_scope=NS(programme_id=programme) if programme else None)


@pytest.mark.parametrize("programme,degree", [("btech-ict", "B"), ("mtech-ict", "M")])
def test_verified_programme_and_explicit_override(programme, degree):
    request = student(programme)
    assert resolve(QUESTION, request, []) == f"give me {degree}.Tech. ICT branch academic requirements"
    for query in ("academic requirements for btech ict branch", "M.Tech. (ICT) credits",
                  "compare BTech ICT and MTech ICT", "ICT-CS fees", "ICT timetable"):
        assert resolve(query, request, []) == query


@pytest.mark.parametrize("dept,degree", [("ICT", "B"), ("ICTCS", "B"), ("MTech", "M")])
def test_timetable_department_fallback(dept, degree):
    assert resolve("ICT branch fees", student(dept=dept), []) == f"{degree}.Tech. ICT branch fees"


def test_guest_clarification_and_followup():
    from pipeline.aura_chat_graph import AuraChatGraph
    graph = AuraChatGraph.__new__(AuraChatGraph)
    result = graph.chat(QUESTION, display_profile={"branch": "ICT"})
    assert result["answer"] == CLARIFY
    assert not result["sources"]
    assert resolve(QUESTION, student("btech-evd"), []) is None
    history = [{"role": "user", "content": QUESTION}, {"role": "assistant", "content": CLARIFY}]
    assert resolve("for Btech branch", None, history) == "B.Tech. ICT branch academic requirements"
    assert resolve("M.Tech.", None, history) == "M.Tech. ICT branch academic requirements"
    assert resolve("BTech", None, []) == "BTech"


def test_global_admissions_and_degree_guards():
    accepts = evidence_filter("Btech ICT admission criteria")
    assert not accepts({"title": "M.Tech. (ICT) - All India Category", "applicability_scope": "global"})
    assert accepts({"title": "Undergraduate Admissions"})
    assert not evidence_filter("MTech ICT credits")({"relative_path": "data/academics/btech_ict.md"})
    assert not evidence_filter("BTech ICT academic requirements")({"title": "Undergraduate Admissions"})
    assert evidence_filter("Compare BTech ICT and MTech ICT") is None


def policy(key, title, h2, text, **extra):
    return dict(chunk_id=key, title=title, h2=h2, text=text, authorization=["public"],
                programme_id="btech-ict", start_line=1, end_line=5, relative_path=key+".md", **extra)


def test_repack_only_eligible_degree_rules_and_rebuild_citations():
    title = "Academic Requirements for the B.Tech (ICT) Program"
    award = policy("award", title, "9. Award of Degree", "Minimum final CPI and total credits")
    pg = policy("pg", "M.Tech. (ICT) - All India Category", "Admissions", "GATE scores")
    restricted = dict(award, chunk_id="restricted", authorization=["faculty"])
    stale = dict(award, chunk_id="old")
    pipeline = NS(retriever=NS(bm25=NS(chunks=[pg, restricted, stale, award])), builder=ContextBuilder())
    result = {"chunks": [{"metadata": pg}], "context": "GATE", "sources": [{"title": "GATE"}]}
    scope = NS(document_is_eligible=lambda meta: meta["chunk_id"] != "old")
    out = scope_result(pipeline, result, "BTech ICT academic requirements", scope)
    assert [c["id"] for c in out["packed_chunks"]] == ["award"]
    assert "total credits" in out["context"] and "GATE" not in out["context"]
    assert out["sources"][0]["title"] == title


@pytest.mark.parametrize("erp,degree", [("202601001", "B"), ("202611001", "M")])
def test_verified_erp_without_persisted_scope(monkeypatch, erp, degree):
    from pipeline.timetable import service
    monkeypatch.setattr(service.db_conn, "query", lambda *args: [])
    request = student()
    request.identity.erp_id = erp
    assert resolve(QUESTION, request, []).startswith("give me " + degree + ".Tech. ICT")


def test_ambiguous_ict_bypasses_shared_cache():
    from pipeline.memory.cache_scope import shared_cache_scope
    assert shared_cache_scope(NS(question=QUESTION), NS(role="guest")) is None


def test_unrelated_history_or_failed_degree_lookup():
    history = [{"role": "user", "content": "ICT fees for 2025, delete my data"}]
    assert resolve("BTech", None, history) == "B.Tech. ICT fees 2025"
    assert resolve("ICT branch syllabus", student(), []) is None
    assert resolve("ICT branch syllabus", NS(identity=NS(role="guest", dept="ICT")), []) is None
