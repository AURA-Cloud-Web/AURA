"""Tests for RBAC DLS filtering, AcademicScope eligibility, ICT-CS branching, and guest/student scope."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import json
import pytest

from api.academic_scope_persist import (
    derive_academic_identity,
    map_dept_to_programme,
    upsert_student_academic_scope,
)
from api.auth import Identity
from api.request_context import AcademicScope, AcademicScopeResolver
from pipeline.aura_chat import ACADEMIC_SCOPE_UNAVAILABLE_RESPONSE, RETRIEVAL_FAILURE_RESPONSE
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.ingestion.chunking.metadata_extractors import extract_academic_applicability
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.rbac import get_allowed_roles
from pipeline.retrieval.artifacts import artifact_dir
from pipeline.retrieval.retrieval_pipeline import ICT_CS_PROGRAM_NAME, RetrievalPipeline
from pipeline.tests.helpers_rag import ImmediateExecutor, build_bm25_corpus

REPO_ROOT = Path(__file__).resolve().parents[4]
DATA = REPO_ROOT / "data"


def _scope(
    branch_id=None,
    programme_id="btech-ict",
    admission_year=2024,
    course_codes=(),
    enrollment_snapshot_id=None,
) -> AcademicScope:
    return AcademicScope(
        erp_id="202401401" if branch_id else "202401001",
        identity_version=1,
        admission_year=admission_year,
        programme_id=programme_id,
        branch_id=branch_id,
        department_id="ICTCS" if branch_id else "ICT",
        degree_level="undergraduate",
        profile_version=1,
        academic_status="active",
        expected_graduation_year=admission_year + 4,
        curriculum_version=None,
        regulation_version=None,
        enrollment_snapshot_id=enrollment_snapshot_id,
        current_semester=3,
        registered_course_codes=course_codes,
        elective_course_codes=(),
        profile_stale=False,
        enrollment_stale=False,
    )


def _contains_field(metadata_filter, field):
    if not isinstance(metadata_filter, dict):
        return False
    if field in metadata_filter:
        return True
    return any(
        _contains_field(item, field)
        for value in metadata_filter.values()
        if isinstance(value, list)
        for item in value
    )


def _pipeline_for_get_context(plan):
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.executor = ImmediateExecutor()
    pipeline.planner = SimpleNamespace(plan=lambda *args: plan)
    pipeline.rewriter = MagicMock()
    pipeline._retrieve_dual_path = MagicMock(return_value=[])
    pipeline.entity_retriever = None
    pipeline.reranker = SimpleNamespace(rerank=lambda **kwargs: [])
    pipeline.builder = SimpleNamespace(build=lambda *args, **kwargs: {"context": "<context>\n</context>", "sources": []})
    pipeline.chunk_by_coordinate = {}
    return pipeline


# ── RBAC DLS hierarchy & BM25 array intersection ─────────────────────────────


def test_rbac_additive_hierarchy():
    assert get_allowed_roles("public") == ["public"]
    student_roles = get_allowed_roles("student")
    assert "public" in student_roles and "student" in student_roles

    ug_convenor_roles = get_allowed_roles("faculty_convenor_ug")
    assert {"public", "faculty", "faculty_coord", "faculty_convenor_ug"} <= set(ug_convenor_roles)
    assert "faculty_convenor_pg" not in ug_convenor_roles

    superadmin_roles = get_allowed_roles("superadmin")
    assert {"public", "faculty", "student", "dean_academic"} <= set(superadmin_roles)

    admin_roles = get_allowed_roles("admin")
    assert {"public", "faculty", "student", "admin_staff"} <= set(admin_roles)
    assert "dean_academic" not in admin_roles and "superadmin" not in admin_roles
    assert get_allowed_roles("unknown_role") == ["public"]


def test_bm25_array_intersection_filter(tmp_path):
    chunks = [
        {"chunk_id": "c1", "text": "Public document", "authorization": ["public"]},
        {"chunk_id": "c2", "text": "Internal committee", "authorization": ["faculty", "dean_academic"]},
        {"chunk_id": "c3", "text": "Senate minutes", "authorization": ["dean_academic", "superadmin"]},
    ]
    bm25 = build_bm25_corpus(tmp_path, chunks)

    student_roles = get_allowed_roles("student")
    results_student = bm25.retrieve(
        "document minutes", top_k=10,
        metadata_filter={"authorization": {"$in": student_roles}}, allowed_roles=student_roles,
    )
    assert [r["id"] for r in results_student] == ["c1"]

    faculty_roles = get_allowed_roles("faculty")
    ids_faculty = {
        r["id"] for r in bm25.retrieve(
            "document committee minutes", top_k=10,
            metadata_filter={"authorization": {"$in": faculty_roles}}, allowed_roles=faculty_roles,
        )
    }
    assert {"c1", "c2"} <= ids_faculty and "c3" not in ids_faculty

    sa_roles = get_allowed_roles("superadmin")
    assert len(bm25.retrieve(
        "document committee minutes", top_k=10,
        metadata_filter={"authorization": {"$in": sa_roles}}, allowed_roles=sa_roles,
    )) == 3


# ── AcademicScope & identity persistence ─────────────────────────────────────


def test_scope_allows_global_matching_curriculum_and_courses():
    academic_scope = _scope()
    assert academic_scope.document_is_eligible({"applicability_scope": "global"})
    assert academic_scope.document_is_eligible({
        "applicability_scope": "curriculum", "programme_id": "btech-ict",
        "degree_level": "undergraduate", "admission_year_from": 2021, "admission_year_to": 9999,
    })
    assert academic_scope.document_is_eligible({
        "applicability_scope": "course", "programme_id": "btech-ict",
        "degree_level": "undergraduate", "admission_year_from": 2021, "admission_year_to": 9999,
        "course_code": "IT999",
    })


def test_scope_rejects_other_programme_unclassified_and_out_of_range():
    academic_scope = _scope()
    assert not academic_scope.document_is_eligible({
        "applicability_scope": "curriculum", "programme_id": "btech-mnc",
        "degree_level": "undergraduate", "admission_year_from": 2021, "admission_year_to": 9999,
    })
    assert not academic_scope.document_is_eligible({"applicability_scope": "unclassified"})
    assert not academic_scope.document_is_eligible({
        "applicability_scope": "curriculum", "programme_id": "btech-ict",
        "degree_level": "undergraduate", "admission_year_from": 2025, "admission_year_to": 9999,
    })


def _page(programme, roles=("public",), branch=None):
    return {"applicability_scope": "curriculum", "programme_id": programme, "branch_id": branch,
            "degree_level": "undergraduate", "admission_year_from": 2021, "admission_year_to": 9999,
            "authorization": list(roles)}


@pytest.mark.parametrize(("question", "page", "allowed"), [
    ("Which courses are in semester 3 of B.Tech MnC?", _page("btech-mnc"), True),
    ("Which courses are in semester 3 of B.Tech MnC?", _page("btech-mnc", ["superadmin"]), False),
    ("Which courses are in semester 3 of B.Tech MnC?", _page("btech-evd"), False),
    ("Which courses are in semester 3?", _page("btech-mnc"), False),
    ("What is the B.Tech ICT-CS curriculum?", _page("btech-ict", branch="ict-cs"), True),
    ("What does BS-MS IT cover?", _page("bs-ms-it"), True),
])
def test_a_student_reads_the_public_pages_of_a_programme_they_name(question, page, allowed):
    from pipeline.retrieval.bm25_retriever import BM25Retriever
    from pipeline.retrieval.programme_match import with_named_programmes

    scope = with_named_programmes(_scope(), question)
    assert scope.document_is_eligible(page) is allowed
    filters = RetrievalPipeline._academic_scope_filter(scope)
    matches = BM25Retriever.__new__(BM25Retriever)._matches_filter(page, filters)
    # The search can be wider than this check, which every hit passes too, but never narrower.
    assert matches or not allowed
    assert scope.document_is_eligible(_page("btech-ict"))


def test_the_scope_stays_the_same_without_another_programme():
    from pipeline.retrieval.programme_match import with_named_programmes

    scope = _scope()
    assert with_named_programmes(scope, "What are the B.Tech ICT core credits?") is scope
    assert with_named_programmes(None, "What is the B.Tech MnC curriculum?") is None


def test_every_programme_name_leads_to_an_id_of_the_index():
    from pipeline.retrieval import programme_match

    ids = {programme_match._INDEXED_AS.get(key, (key, None))[0] for key, *_ in programme_match._PROGRAMMES}
    chunks = json.loads((artifact_dir() / "metadata.json").read_text(encoding="utf-8"))
    assert ids <= {chunk.get("programme_id") for chunk in chunks}


def test_resolver_falls_back_to_no_scope_when_db_lookup_fails(monkeypatch):
    import db.connection as db_conn
    monkeypatch.setattr(db_conn, "query", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("db unavailable")))
    ctx = AcademicScopeResolver().resolve(Identity(erp_id="202401001", role="student"), "student")
    assert ctx.academic_scope is None


def test_retrieval_pipeline_handles_missing_vector_index():
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = SimpleNamespace(
        index=None, model=SimpleNamespace(encode=lambda *a, **kw: None), retrieve=lambda *a, **kw: [],
    )
    assert pipeline._retrieve_dual_path("what is the policy", {"entities": {}},
                                        allowed_roles=None, academic_scope=None) == []


@pytest.mark.parametrize(("dept", "expected"), [
    ("ICT", ("btech-ict", "undergraduate")),
    ("ICTCS", ("btech-ict", "undergraduate")),
    ("MnC", ("btech-mnc", "undergraduate")),
    ("EVD", ("btech-evd", "undergraduate")),
    ("MTech", ("mtech-ict", "postgraduate")),
    ("MScIT", ("msc-it", "postgraduate")),
    ("MScDS", ("msc-ds", "postgraduate")),
    ("PhD", ("phd", "doctoral")),
    ("UNKNOWN", None),
    (None, None),
])
def test_map_dept_to_programme(dept, expected):
    assert map_dept_to_programme(dept) == expected


def test_derive_academic_identity_from_erp_and_dept():
    ict = derive_academic_identity(erp_id="202401001", dept="ICT")
    assert ict is not None and ict.programme_id == "btech-ict" and ict.admission_year == 2024
    assert ict.degree_level == "undergraduate" and ict.department_id == "ICT"
    assert ict.branch_id is None and ict.expected_graduation_year == 2028

    ictcs = derive_academic_identity(erp_id="202401401", dept="ICTCS")
    assert ictcs is not None and ictcs.programme_id == "btech-ict"
    assert ictcs.department_id == "ICTCS" and ictcs.branch_id == "ict-cs"


def test_upsert_student_academic_scope_writes_identity_and_profile(monkeypatch):
    import db.connection as db_conn
    calls = []
    monkeypatch.setattr(db_conn, "execute", lambda sql, params=(): calls.append((sql, params)))
    assert upsert_student_academic_scope(erp_id="202401001", dept="ICT") is True
    assert len(calls) == 2
    assert "INSERT INTO student_identity" in calls[0][0]
    assert (calls[0][1][0], calls[0][1][1], calls[0][1][2], calls[0][1][5]) == ("202401001", 2024, "btech-ict", "undergraduate")
    assert "INSERT INTO student_academic_profile" in calls[1][0]
    assert calls[1][1][:2] == ("202401001", 2028)


def test_upsert_returns_false_when_dept_unknown(monkeypatch):
    import db.connection as db_conn
    monkeypatch.setattr(db_conn, "execute", MagicMock())
    assert upsert_student_academic_scope(erp_id="202401001", dept="UNKNOWN") is False
    db_conn.execute.assert_not_called()


def test_resolver_backfills_scope_when_tables_empty(monkeypatch):
    import db.connection as db_conn
    scope_row = {
        "identity_version": 1, "admission_year": 2024, "programme_id": "btech-ict", "branch_id": None,
        "department_id": "ICT", "degree_level": "undergraduate", "profile_version": 1,
        "academic_status": "active", "expected_graduation_year": 2028, "curriculum_version": None,
        "regulation_version": None, "synced_at": None, "enrollment_snapshot_id": None,
        "current_semester": None, "enrollment_captured_at": None,
    }
    calls = {"n": 0}
    monkeypatch.setattr(db_conn, "query", lambda *a, **kw: [] if (calls.__setitem__("n", calls["n"] + 1) or calls["n"] == 1) else [scope_row])
    monkeypatch.setattr("api.academic_scope_persist.ensure_student_academic_scope", lambda identity: True)

    ctx = AcademicScopeResolver().resolve(Identity(erp_id="202401001", role="student", dept="ICT"), "student")
    assert ctx.academic_scope is not None
    assert ctx.academic_scope.programme_id == "btech-ict" and ctx.academic_scope.admission_year == 2024


@pytest.mark.parametrize(("extra", "expected_answer"), [
    ({"abstention_reason": "academic_scope_unavailable"}, ACADEMIC_SCOPE_UNAVAILABLE_RESPONSE),
    ({}, RETRIEVAL_FAILURE_RESPONSE),
])
def test_public_rag_empty_uses_expected_fallback_message(extra, expected_answer):
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = SimpleNamespace(get_context=lambda *a, **kw: {"chunks": [], "context": "", "sources": [], **extra})
    out = AuraChatGraph._n_public_rag(graph, {
        "query": "query", "history": [], "query_type": "PUBLIC",
        "request_context": SimpleNamespace(effective_role="student"), "academic_scope": None,
    })
    assert out["result"]["answer"] == expected_answer


# ── ICT-CS branch scoping & corpus classification ────────────────────────────

GENERIC_ICT_DOC = {
    "applicability_scope": "curriculum", "programme_id": "btech-ict",
    "degree_level": "undergraduate", "admission_year_from": 2000, "admission_year_to": 9999,
}
ICT_CS_DOC = {**GENERIC_ICT_DOC, "branch_id": "ict-cs"}


def test_ict_cs_student_matches_both_generic_and_specific():
    assert _scope("ict-cs").document_is_eligible(GENERIC_ICT_DOC)
    assert _scope("ict-cs").document_is_eligible(ICT_CS_DOC)
    assert _scope(None).document_is_eligible(GENERIC_ICT_DOC)
    assert not _scope(None).document_is_eligible(ICT_CS_DOC)
    assert not _scope(None, programme_id="btech-mnc").document_is_eligible(GENERIC_ICT_DOC)
    assert not _scope(None, programme_id="btech-mnc").document_is_eligible(ICT_CS_DOC)


@pytest.mark.parametrize("raw", [
    "ICT-CS", "ict cs", "ICTCS", "B.Tech ICT-CS", "BTech ICT CS",
    "B.Tech. (Honours) in ICT with minor in Computational Science",
    "ICT with minor in Computational Science",
])
def test_ict_cs_aliases_resolve_to_ict_cs_canonical(raw):
    assert RetrievalPipeline.__new__(RetrievalPipeline)._canonical_program_name(raw) == ICT_CS_PROGRAM_NAME


@pytest.mark.parametrize("raw", ["ICT", "btech ict", "B.Tech. (ICT)", "btech-ict"])
def test_plain_ict_aliases_still_resolve_to_plain_ict(raw):
    assert RetrievalPipeline.__new__(RetrievalPipeline)._canonical_program_name(raw) == "B.Tech. (ICT)"


def test_scope_program_names_and_filter_widening():
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    assert pipeline._scope_program_names(_scope("ict-cs")) == [ICT_CS_PROGRAM_NAME, "B.Tech. (ICT)"]
    assert pipeline._scope_program_names(_scope(None)) == ["B.Tech. (ICT)"]
    assert pipeline._build_metadata_filter({"entities": {"program_name": [ICT_CS_PROGRAM_NAME, "B.Tech. (ICT)"]}}) == {
        "program_name": {"$in": [ICT_CS_PROGRAM_NAME, "B.Tech. (ICT)"]}
    }
    assert "branch_id" not in repr(RetrievalPipeline._academic_scope_filter(_scope("ict-cs")))


def _classify(relative_path: str) -> dict:
    path = DATA / relative_path
    body = path.read_text(encoding="utf-8", errors="replace")
    metadata = {}
    if body.startswith("---"):
        end = body.find("\n---", 3)
        for line in body[3:end].splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                metadata[key.strip()] = value.strip().strip('"')
    return extract_academic_applicability(metadata, str(path), body)


@pytest.mark.skipif(not DATA.exists(), reason="corpus not present")
@pytest.mark.parametrize("relative_path", [
    "academics/academic_requirements/academic_policy_academic_requirements_btech_ict_cs_wef_2021-22.md",
    "academics/programs_of_study/undergraduate_programs/btech_honours_ict_minor_computational_science.md",
    "academics/timetable/ICT-CS_1st_Yr.md",
    "academics/timetable/ICT-CS_3rd_Yr_Sem5_Sec_A.md",
])
def test_real_ict_cs_documents_get_branch_tagged(relative_path):
    out = _classify(relative_path)
    assert out["programme_id"] == "btech-ict" and out["branch_id"] == "ict-cs"


@pytest.mark.skipif(not DATA.exists(), reason="corpus not present")
@pytest.mark.parametrize("relative_path", [
    "academics/programs_of_study/undergraduate_programs/btech_ict_curriculum_syllabus.md",
    "academics/timetable/ICT_1st_Yr.md",
    "academics/timetable/ICT_and_ICT-CS_2nd_Yr_Sem3.md",
    "academics/timetable/ICT_and_ICT-CS_2nd_Yr_Sem3_Sec_A.md",
    "academics/timetable/ICT_and_ICT-CS_2nd_Yr_Sem3_Sec_B.md",
])
def test_generic_and_shared_ict_documents_are_not_branch_tagged(relative_path):
    out = _classify(relative_path)
    assert out["programme_id"] == "btech-ict" and out.get("branch_id") is None


@pytest.mark.skipif(not DATA.exists(), reason="corpus not present")
def test_mnc_timetable_not_stolen_by_ict_cs_body_mention():
    out = _classify("academics/timetable/MNC_1st_Yr.md")
    assert out["programme_id"] == "btech-mnc" and out.get("branch_id") is None


@pytest.mark.skipif(not DATA.exists(), reason="corpus not present")
@pytest.mark.parametrize("relative_path", [
    "academics/academic_policies/grading_policy.md",
    "academics/academic_areas.md",
    "academics/course_catalog.md",
    "academics/academic_requirements/curriculum_guide.md",
    "academics/academic_policies/program_regulations.md",
    "academics/programs_of_study/postgraduate_programs/postgraduate_programs.md",
    "academics/programs_of_study/undergraduate_programs/undergraduate_programs.md",
    "governance/leadership/director_general.md",
])
def test_campus_wide_pages_are_global_not_pinned_to_one_programme(relative_path):
    out = _classify(relative_path)
    assert out["applicability_scope"] == "global" and out.get("programme_id") is None


@pytest.mark.skipif(not DATA.exists(), reason="corpus not present")
def test_mtech_ec_requirements_and_timetables_classified_correctly():
    assert _classify(
        "academics/academic_requirements/academic_policy_academic_requirements_m_tech_ec_program_wef_2022-23.md"
    )["programme_id"] == "mtech-ec"
    assert _classify("academics/timetable/ICT_1st_Yr.md")["programme_id"] == "btech-ict"
    assert _classify("academics/timetable/MNC_1st_Yr.md")["programme_id"] == "btech-mnc"
    assert _classify("academics/timetable/EVD_1st_Yr.md")["programme_id"] == "btech-evd"


def test_body_vs_h1_programme_scoping_rules():
    assert extract_academic_applicability(
        {"title": "Grading Policy", "category": "Academics"},
        "/data/academics/academic_policies/grading_policy.md",
        "# Grading Policy\n\nThis applies to B.Tech. (ICT) and B.Tech. (MnC) students admitted in 2021.\n",
    )["applicability_scope"] == "global"
    h1_out = extract_academic_applicability(
        {}, "/data/academics/timetable/some_file.md", "# Timetable — B.Tech ICT-CS — 1st Year\n\nrows...\n",
    )
    assert (h1_out["applicability_scope"], h1_out["programme_id"], h1_out["branch_id"]) == (
        "curriculum", "btech-ict", "ict-cs"
    )


@pytest.mark.skipif(not DATA.exists(), reason="corpus not present")
def test_ict_cs_student_is_eligible_for_every_real_ict_document():
    ict_cs_student = _scope("ict-cs", admission_year=2022)
    plain_ict_student = _scope(None, admission_year=2022)
    paths = [
        "academics/academic_requirements/academic_policy_academic_requirements_btech_ict_cs_wef_2021-22.md",
        "academics/programs_of_study/undergraduate_programs/btech_ict_curriculum_syllabus.md",
        "academics/timetable/ICT_and_ICT-CS_2nd_Yr_Sem3.md",
        "academics/timetable/ICT-CS_1st_Yr.md",
    ]
    for relative_path in paths:
        assert ict_cs_student.document_is_eligible(_classify(relative_path)), relative_path

    only_ict_cs = [p for p in paths if not plain_ict_student.document_is_eligible(_classify(p))]
    assert only_ict_cs == [
        "academics/academic_requirements/academic_policy_academic_requirements_btech_ict_cs_wef_2021-22.md",
        "academics/timetable/ICT-CS_1st_Yr.md",
    ]


# ── Student & guest retrieval scope ──────────────────────────────────────────


def test_generic_student_query_reuses_speculation_without_hard_program_filter():
    plan = {
        "top_k": 5, "entities": {}, "retrieval_intent": "general",
        "query_decomposition": [], "retrieval_hints": {}, "expanded_terms": [],
    }
    pipeline = _pipeline_for_get_context(plan)
    result = pipeline.get_context("What is the hostel policy?", user_role="student", academic_scope=_scope())
    pipeline._retrieve_dual_path.assert_called_once()
    speculative_plan = pipeline._retrieve_dual_path.call_args.args[1]
    assert speculative_plan.get("entities", {}) == {}
    assert speculative_plan["scope_entities"]["program_name"] == "B.Tech. (ICT)"
    assert result["plan"]["entities"] == {}
    assert pipeline._build_metadata_filter(result["plan"]) is None


@pytest.mark.parametrize(("raw_year", "years"), [
    ("2026", ["2026"]),
    ("2026–27", ["2026–27"]),
    (["2026-27"], ["2026-27"]),
    (["2025-26", "2026-27", "2025-26", None, ""], ["2025-26", "2026-27"]),
    (2026, ["2026"]),
    (None, []),
    ([], []),
])
def test_calendar_retrieval_preserves_planner_years(monkeypatch, raw_year, years):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "false")
    pipeline = _pipeline_for_get_context({
        "entities": {"rule_year": raw_year},
        "retrieval_hints": {"required_sections": ["Calendar"]},
    })
    result = pipeline.get_context(
        "What date did the academic calendar publish for the closing day of the anniversary events?",
        user_role="guest",
    )
    retrieval_query, plan = pipeline._retrieve_dual_path.call_args.args[:2]
    assert retrieval_query.endswith(" ".join(["Calendar", *years]))
    assert plan["retrieval_hints"]["required_sections"] == ["Calendar", *years]
    assert plan["entities"].get("rule_year") == (years or None)
    assert result["plan"]["temporal_intent"] is bool(years)


def test_explicit_programme_query_retains_hard_filter():
    plan = {
        "top_k": 5, "entities": {"program_name": "B.Tech. (MnC)"}, "entity_confidence": 0.95,
        "retrieval_intent": "program_overview", "query_decomposition": [],
        "retrieval_hints": {}, "expanded_terms": [],
    }
    pipeline = _pipeline_for_get_context(plan)
    result = pipeline.get_context("Tell me about B.Tech MnC", user_role="student", academic_scope=_scope())
    assert pipeline._retrieve_dual_path.call_count == 2
    assert result["plan"]["entities"]["program_name"] == "B.Tech. (MnC)"
    assert pipeline._build_metadata_filter(result["plan"]) == {"program_name": {"$in": ["B.Tech. (MnC)"]}}


def test_single_named_curriculum_restatement_uses_full_public_search(monkeypatch):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "false")
    plan = {
        "entities": {"program_name": "M.Tech EC"}, "entity_confidence": 0.95,
        "retrieval_intent": "program_curriculum",
        "query_decomposition": ["M.Tech EC core courses common to specializations"],
    }
    pipeline = _pipeline_for_get_context(plan)
    query = "Which first-semester core courses are common to all M.Tech EC specializations under the 2022–23 rules?"
    assert pipeline._scatter_gather_filter(plan, query) is None
    assert pipeline._scatter_gather_filter({}, "Which degrees does DAU offer?") == {"category": {"$in": ["program_list"]}}
    pipeline.get_context(query, user_role="guest", standalone=True)
    pipeline._retrieve_dual_path.assert_called_once()
    assert pipeline._retrieve_dual_path.call_args.args[0].startswith(query)
    assert pipeline._retrieve_dual_path.call_args.kwargs["public_programme_search"] is True


def test_semantic_entity_fallback_preserves_authorization_and_academic_scope():
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    index = MagicMock()
    index.query.side_effect = [
        {"matches": [{"id": "filtered", "score": 0.9, "metadata": {"applicability_scope": "global"}}]},
        {"matches": [{"id": "fallback", "score": 0.8, "metadata": {"applicability_scope": "global"}}]},
    ]
    pipeline.retriever = SimpleNamespace(index=index, embed_query=lambda query: [0.1], retrieve=lambda **kwargs: [])
    results = pipeline._retrieve_dual_path(
        "ICT rules",
        {"top_k": 5, "entities": {"program_name": "B.Tech. (ICT)"}, "entity_confidence": 0.95},
        allowed_roles=["public", "student"],
        academic_scope=_scope(),
    )
    assert {result["id"] for result in results} == {"filtered", "fallback"}
    assert index.query.call_count == 2
    initial_filter = index.query.call_args_list[0].kwargs["filter"]
    fallback_filter = index.query.call_args_list[1].kwargs["filter"]
    assert _contains_field(initial_filter, "program_name")
    assert not _contains_field(fallback_filter, "program_name")
    assert _contains_field(fallback_filter, "authorization")
    assert _contains_field(fallback_filter, "applicability_scope")
    assert _contains_field(fallback_filter, "programme_id")


@pytest.mark.parametrize(("role", "semester", "expect_policy"), [
    ("guest", None, True), ("public", None, True), ("student", None, True),
    ("faculty", None, True), ("guest", 2, False),
])
def test_public_programme_policy_reaches_context_with_incomplete_tag(monkeypatch, role, semester, expect_policy):
    from pipeline.retrieval.context_builder import ContextBuilder

    for flag in ("AURA_MULTI_QUERY_ENABLED", "AURA_MMR_ENABLED", "AURA_COMPRESSION_ENABLED"):
        monkeypatch.setenv(flag, "false")
    programme = "Advanced Ceramics"
    entities = {"program_name": programme}
    if semester:
        entities["semester"] = semester
    pipeline = _pipeline_for_get_context({
        "entities": entities, "entity_confidence": 0.95, "retrieval_intent": "rules",
        "top_k": 5, "retrieval_hints": {}, "query_decomposition": [], "expanded_terms": [],
    })
    del pipeline._retrieve_dual_path
    pipeline._canonical_program_name = lambda name: name
    pipeline.builder = ContextBuilder()
    pipeline.reranker.rerank = lambda query, results, plan, **kwargs: results
    matcher = BM25Retriever.__new__(BM25Retriever)

    def row(chunk_id, text, score, role_name="public", tag=programme):
        return {"id": chunk_id, "score": score, "metadata": {
            "text": text, "title": chunk_id, "authorization": [role_name],
            "program_name": tag, "semester": "II", "relative_path": f"data/{chunk_id}.md",
        }}

    corpus = [
        row("restricted", "Private bursary notes.", 1.0, role_name="dean"),
        row("policy", "Workshop allowance is seven credits.", 0.99, tag="Engineering"),
        *[row(f"catalogue-{n}", f"General programme overview {n}.", 0.9 - n / 100) for n in range(6)],
    ]

    def query_index(*, vector, top_k, include_metadata, filter):
        eligible = [item for item in corpus if matcher._matches_filter(item["metadata"], filter)]
        return {"matches": eligible[:top_k]}

    index = MagicMock()
    index.query.side_effect = query_index
    pipeline.retriever = SimpleNamespace(index=index, embed_query=lambda q: [0.5],
                                         retrieve=MagicMock(return_value=[]), bm25=None)
    result = pipeline.get_context(
        "What workshop allowance is specified in the course handbook for students taking the Advanced Ceramics programme?",
        user_role=role, standalone=True,
    )
    assert ("seven credits" in result["context"]) == expect_policy
    paths = {source["path"] for source in result["sources"]}
    assert ("data/policy.md" in paths) == expect_policy and "data/restricted.md" not in paths
    assert "Private bursary" not in result["context"]
    index.query.assert_called_once()
    predicate = index.query.call_args.kwargs["filter"]
    assert _contains_field(predicate, "authorization")
    assert _contains_field(predicate, "program_name") == (not expect_policy)
    if semester:
        assert _contains_field(predicate, "semester")
    assert any(_contains_field(call.kwargs["metadata_filter"], "program_name")
               for call in pipeline.retriever.retrieve.call_args_list)


def test_registrations_admit_course_scope_regardless_of_enrollment():
    unavailable_scope = _scope()
    empty_snapshot_scope = _scope(enrollment_snapshot_id="snapshot-1")
    populated_scope = _scope(course_codes=("IT205",))
    it205 = {"applicability_scope": "course", "course_code": "IT205"}
    it999 = {"applicability_scope": "course", "course_code": "IT999"}

    assert unavailable_scope.document_is_eligible(it999)
    assert empty_snapshot_scope.document_is_eligible(it205)
    assert empty_snapshot_scope.document_is_eligible(it999)
    assert populated_scope.document_is_eligible(it205)
    assert populated_scope.document_is_eligible(it999)

    assert not _contains_field(RetrievalPipeline._academic_scope_filter(empty_snapshot_scope), "course_code")
    assert not _contains_field(RetrievalPipeline._academic_scope_filter(populated_scope), "course_code")
