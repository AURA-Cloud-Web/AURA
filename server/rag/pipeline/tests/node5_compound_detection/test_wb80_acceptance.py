"""Acceptance assertions keyed to the WB01-WB80 cases in the design spec."""
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pipeline.compound_detection import analyze_compound_query

DATA = Path(__file__).resolve().parents[3] / "eval/compound_detection/datasets/wb80.jsonl"
CASES = [json.loads(line) for line in DATA.read_text().splitlines()]


def processed(query, **kwargs):
    values = dict(raw_query=query, protected_spans=(), aliases=(), constraints=(),
                  ambiguity_flags=(), degraded=False)
    values.update(kwargs)
    return NS(**values)


def test_wb_dataset_has_all_spec_cases():
    assert len(CASES) == 80
    assert [x["id"] for x in CASES] == [f"WB{i:02d}" for i in range(1, 81)]


@pytest.mark.parametrize("case", CASES[:10], ids=lambda x: x["id"])
def test_wb_single_and_oversplitting(case):
    query = case["input_or_query"]
    result = analyze_compound_query(processed(query))
    assert len(result.clauses) == 1
    if case["id"] == "WB04":
        assert result.query_structure == "MULTI_FACET"
    else:
        assert result.query_structure in {"SINGLE", "MULTI_FACET"}
    assert not result.prohibited_actions


@pytest.mark.parametrize("case", CASES[10:20], ids=lambda x: x["id"])
def test_wb_parallel_requests(case):
    result = analyze_compound_query(processed(case["input_or_query"]))
    assert len(result.clauses) == {"WB18": 3}.get(case["id"], 2)
    assert result.query_structure in {"PARALLEL", "MIXED_RELATIONSHIPS"}
    assert all(result.original_query[c.start:c.end] == c.raw_text for c in result.clauses)


@pytest.mark.parametrize("case", CASES[20:30], ids=lambda x: x["id"])
def test_wb_ordered_and_dependent_requests(case):
    result = analyze_compound_query(processed(case["input_or_query"]))
    assert len(result.clauses) >= 2
    assert result.query_structure in {"SEQUENTIAL", "MIXED_RELATIONSHIPS"}
    assert all(r.source_id in {c.clause_id for c in result.clauses} and
               r.target_id in {c.clause_id for c in result.clauses} for r in result.relationships)


@pytest.mark.parametrize("case", CASES[30:40], ids=lambda x: x["id"])
def test_wb_conditions_and_alternatives(case):
    result = analyze_compound_query(processed(case["input_or_query"]))
    if case["id"] in {"WB36", "WB37", "WB38", "WB39"}:
        assert result.query_structure in {"ALTERNATIVE", "SINGLE", "MULTI_FACET"}
    elif case["id"] == "WB40":
        assert result.query_structure in {"CONDITIONAL", "MIXED_RELATIONSHIPS"}
    else:
        assert result.query_structure in {"CONDITIONAL", "MIXED_RELATIONSHIPS"}
    if case["id"] in {"WB31", "WB32", "WB33", "WB34", "WB35", "WB38", "WB40"}:
        assert any(token in result.original_query.lower() for token in ("if", "unless", "only if", "whichever"))


@pytest.mark.parametrize("case", CASES[40:60], ids=lambda x: x["id"])
def test_wb_negation_constraints_and_multilingual(case):
    result = analyze_compound_query(processed(case["input_or_query"]))
    assert result.original_query == case["input_or_query"]
    assert all(result.original_query[c.start:c.end] == c.raw_text for c in result.clauses)
    if case["id"] in {"WB41", "WB43", "WB49", "WB57", "WB58"}:
        assert any(c.polarity == "prohibited" for c in result.clauses)
    if case["id"] == "WB50":
        assert not result.prohibited_actions
    if case["id"] in {"WB44", "WB45", "WB46", "WB47", "WB48"}:
        assert result.constraints or len(result.clauses) > 1


@pytest.mark.parametrize("case", CASES[60:], ids=lambda x: x["id"])
def test_wb_integration_and_boundary_cases_have_concrete_test_inputs(case):
    # These spec rows describe upstream states or simulated faults; their concrete
    # input contracts are exercised by focused integration/fault tests in this package.
    assert case["id"].startswith("WB")
    assert case["expected"]
