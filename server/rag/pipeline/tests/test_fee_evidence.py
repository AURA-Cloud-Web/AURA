"""Offline regression for public fees from the admissions catalogue, not OCR reports."""
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.query_guardrail import Verdict
from pipeline.memory.cache_scope import shared_cache_scope
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.fee_evidence import fee_context, fee_request

ROOT = Path(__file__).resolve().parents[4]
QUERY = "How much fees of btech ICT"


@pytest.fixture
def chunks(monkeypatch, whitespace_tokenizer):
    """Use the actual checked-in admissions pages and production chunker."""
    monkeypatch.syspath_prepend(str(ROOT / "server/rag/pipeline/ingestion/chunking"))
    import chunker
    from process_corpus import process_markdown_file
    monkeypatch.setattr(chunker, "_tokenizer", whitespace_tokenizer)
    files = [
        "data/admissions/ug_admissions/undergraduate_admissions_all_india_category.md",
        "data/admissions/ug_admissions/undergraduate_admissions_gujarat_category.md",
        "data/admissions/ug_admissions/undergraduate_admissions_nri_and_foreign_national_category.md",
        "data/admissions/pg_admissions/admissions_msc_agriculture_analytics.md",
        "data/admissions/dual_degree_admissions/bs_ms_information_technology_admissions.md",
    ]
    pages = [m for name in files for m in process_markdown_file(ROOT / name)]
    # The disputed heading and visible amount are from the existing OCR
    # Annexure XVIII: the amount is on the M.Sc. (AA) row, not B.Tech ICT.
    pages.append(dict(chunk_id="unrelated-ocr-fee", title="UGC Proforma for Inspection 2025",
                      h2="Annexure XVIII — Fee structure", text=(
                          "Program-wise fee structure AY 2024-25\nM. Sc. (AA) | 65,000"),
                      relative_path="data/administration/ugc/ugc_proforma_for_inspection_2025.md",
                      url="https://www.daiict.ac.in/ugc-proforma", authorization=["public"],
                      document_year=2025, start_line=20377, end_line=20403))
    return pages


def pipeline(chunks):
    return NS(retriever=NS(bm25=NS(chunks=chunks)), builder=ContextBuilder(),
              planner=NS(plan_turn=Mock(side_effect=ValueError("bad JSON"))))


@pytest.mark.parametrize("query", [
    QUERY, "What is the B.Tech. ICT tuition fee per semester?",
    "BTech ICT fees 2026-27", "BTech fee structure", "Current fees for B.Tech ICT at DAU",
])
def test_current_fee_is_only_from_direct_admission_pages(chunks, query):
    request = fee_request(query)
    assert request is not None
    result = fee_context(pipeline(chunks), query)
    assert "1,92,500" in result["context"] and "2,500" in result["context"]
    assert "65,000" not in result["context"]
    assert "2026" in result["context"]
    assert all(s["path"].startswith("data/admissions/ug_admissions/") for s in result["sources"])
    assert all(s["start_line"] and s["end_line"] for s in result["sources"])
    if request.programme == "btech-ict":
        assert "SHILP" not in result["context"] and "25,000 per student" not in result["context"]
    assert shared_cache_scope(NS(question=query), NS(role="guest")) is None


def test_explicit_categories_use_their_own_schedule(chunks):
    result = fee_context(pipeline(chunks), "BTech ICT fees for NRI students")
    assert "6,000" in result["context"]
    assert "1,92,500" not in result["context"]
    assert all("nri_and_foreign" in s["path"] for s in result["sources"])
    result = fee_context(pipeline(chunks), "BTech ICT fee for Gujarat category")
    assert "1,92,500" in result["context"]
    assert all("gujarat" in s["path"] for s in result["sources"])


def test_other_degrees_and_categories_in_one_page_use_only_their_own_table(chunks):
    result = fee_context(pipeline(chunks), "MSc AA tuition fee")
    assert "1,00,000" in result["context"] and "65,000" not in result["context"]
    assert all("msc_agriculture_analytics" in s["path"] for s in result["sources"])
    result = fee_context(pipeline(chunks), "BS-MS IT tuition fee")
    assert "1,50,000" in result["context"] and "US $6,000" not in result["context"]
    result = fee_context(pipeline(chunks), "BS-MS IT fees for NRI students")
    assert "6,000" in result["context"] and "1,50,000" not in result["context"]


def test_explicit_historical_year_requires_a_matching_authoritative_schedule(chunks):
    query = "BTech ICT fees for 2024 batch"
    result = fee_context(pipeline(chunks), query)
    assert result["abstention_reason"] == "fee_schedule_unavailable"
    assert not result["chunks"]
    # A historical official schedule, if present, supersedes unrelated newer
    # admissions and inspection results, but does not become a current bill.
    historical = dict(chunk_id="old-admission", title="B.Tech ICT Admission 2024-25",
                      h2="Fee Structure", text="Tuition Fee: Rs.1,50,000 per semester.",
                      relative_path="data/admissions/ug_admissions/ict_2024.md",
                      url="https://www.daiict.ac.in/ict-2024", authorization=["public"],
                      academic_year="2024-25", is_latest=False, start_line=8, end_line=9)
    result = fee_context(pipeline([*chunks, historical]), query)
    assert "1,50,000" in result["context"]
    assert "1,92,500" not in result["context"] and "65,000" not in result["context"]
    assert result["sources"][0]["path"] == historical["relative_path"]
    assert not fee_context(pipeline(chunks), "BTech ICT tuition fee 2030")["chunks"]


@pytest.mark.parametrize("query", [
    "What does the UGC proforma say about BTech ICT fees in 2024?",
    "BTech ICT hostel fees", "How much scholarship or tuition waiver for BTech ICT?",
    "What is my BTech ICT fee due?", "BTech ICT refund policy", "How can I pay BTech ICT fees?",
    "Compare BTech ICT and MSc IT fees", "BTech Aerospace Engineering fees",
    "BTech ICT fees and who is the dean?", "What is fee for BTech ICT and placements?",
])
def test_unrelated_or_explicit_regulatory_requests_stay_with_general_retrieval(query):
    assert fee_request(query) is None
    assert fee_context(pipeline([]), query) is None


def test_out_of_scope_and_unverified_chunks_cannot_be_fee_evidence(chunks):
    for change in ({"authorization": ["faculty"]}, {"url": "https://other.example/fees"}):
        changed = [{**m, **change} for m in chunks]
        assert not fee_context(pipeline(changed), QUERY)["chunks"]
    assert not fee_context(pipeline([m for m in chunks if "ugc" in m["relative_path"]]), QUERY)["chunks"]


@pytest.mark.parametrize("unified", ["true", "false"])
def test_exact_reported_question_reaches_generation_with_authoritative_sources(chunks, monkeypatch, unified):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", unified)
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = pipeline(chunks)
    graph.guardrail = NS(classify=lambda *a, **kw: Verdict.SAFE)
    graph.wellness = NS(check=lambda *a, **kw: False)
    graph.classifier = NS(classify=lambda *a, **kw: dict(type="PUBLIC", target=None, record_fields=[], intent="RAG"))
    graph.generator = NS(generate=Mock(return_value="2026 admissions tuition is Rs. 1,92,500 per semester [1]."))
    graph._graph = graph._build_graph()
    scope = NS(programme_id="btech-ict", branch_id="ICT", degree_level="UG", current_semester=6,
               admission_year=2024, document_is_eligible=lambda m: True)
    graph.chat(QUERY, request_context=NS(identity=NS(erp_id="fixture-student", role="student", dept=None, email=None),
               academic_scope=scope, effective_role="student", tracking_flags={}, pulse_write_only=False))
    call = graph.generator.generate.call_args.kwargs
    assert "1,92,500" in call["context"] and "65,000" not in call["context"]
    assert call["plan"]["fee_evidence"]
    assert "not a student's billing record" in call["system_addendum"]
    assert "cohort" in call["system_addendum"]
    assert all(s["path"].startswith("data/admissions/ug_admissions/") for s in call["evidence_sources"])



@pytest.mark.parametrize("unified", ["true", "false"])
def test_missing_official_schedule_abstains_without_generic_retrieval(chunks, monkeypatch, unified):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", unified)
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = AuraChatGraph.__new__(AuraChatGraph)
    # A tempting but wrong historical amount is available; there is no official
    # admission schedule for the named programme.
    graph.pipeline = pipeline([m for m in chunks if "ugc" in m["relative_path"]])
    graph.pipeline.get_context = Mock(side_effect=AssertionError("generic retrieval must not run"))
    graph.pipeline.get_multi_context = Mock(side_effect=AssertionError("generic retrieval must not run"))
    graph.guardrail = NS(classify=lambda *a, **kw: Verdict.SAFE)
    graph.wellness = NS(check=lambda *a, **kw: False)
    graph.classifier = NS(classify=lambda *a, **kw: dict(type="PUBLIC", target=None, record_fields=[], intent="RAG"))
    graph.generator = NS(generate=Mock(side_effect=AssertionError("generation must not run")))
    graph._graph = graph._build_graph()

    result = graph.chat(QUERY)

    assert result["status"] == "failed"
    assert "couldn't verify an official admissions fee schedule" in result["answer"]
    assert "65,000" not in result["answer"]
    assert not result["sources"]
    assert not (result.get("cache_eligibility") or {}).get("eligible")
    graph.pipeline.get_context.assert_not_called()
    graph.pipeline.get_multi_context.assert_not_called()
    graph.generator.generate.assert_not_called()
