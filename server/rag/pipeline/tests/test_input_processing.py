from pipeline.input_processing import InputProcessor
from pipeline.input_processing.processor import ProcessingMetrics
from pipeline.input_processing.schemas import InputValidationError


def test_three_views_preserve_raw_query_and_use_zero_llm_calls():
    metrics = ProcessingMetrics()
    query = "  Don’t cancel my IT-314 class for 2026-27 at 3:30 PM.  "
    result = InputProcessor(metrics=metrics).process({"query": query})
    assert result.raw_query == query
    assert result.model_text == query
    assert result.match_text == "don’t cancel my it-314 class for 2026-27 at 3:30 pm."
    assert result.llm_calls == 0
    assert result.version == "2.2"
    assert result.processing_latency_ms >= 0
    assert metrics.snapshot()["requests"] == 1


def test_protected_spans_have_original_query_offsets():
    query = "Cafe\u0301: keep CS-314, 2026-27, 3:30 PM, and 18 credits."
    result = InputProcessor().process({"query": query})
    assert result.model_text.startswith("Café:")
    spans = {span.kind: span for span in result.protected_spans}
    assert query[spans["course_code"].start:spans["course_code"].end] == "CS-314"
    assert query[spans["academic_year"].start:spans["academic_year"].end] == "2026-27"
    assert query[spans["time"].start:spans["time"].end] == "3:30 PM"
    assert query[spans["number_unit"].start:spans["number_unit"].end] == "18 credits"


def test_blank_and_oversized_query_rejected_and_counted():
    metrics = ProcessingMetrics()
    processor = InputProcessor(metrics=metrics)
    for query in (" \n ", "x" * 2001):
        try:
            processor.process({"query": query})
            assert False, "expected validation error"
        except InputValidationError:
            pass
    assert metrics.snapshot()["validation_errors"] == 2


def test_preservation_failure_uses_untouched_safe_fallback(monkeypatch):
    import pipeline.input_processing.processor as module
    monkeypatch.setattr(module, "validate_preservation", lambda *_: (False, ("forced_test_failure",)))
    query = "Do not cancel CS-101."
    result = InputProcessor().process({"query": query})
    assert result.model_text == query
    assert result.degraded
    assert "safe_fallback_raw_model_text" in result.normalization_log
    assert "forced_test_failure" in result.diagnostics
