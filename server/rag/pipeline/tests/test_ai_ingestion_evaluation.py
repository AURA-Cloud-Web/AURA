import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pipeline.ingestion.chunking.line_splitter import LineTextSplitter
from pipeline.ingestion.chunking.section_extracter import extract_sections


def test_heading_then_line_chunks_preserve_all_content():
    body = "# Fees\n" + "\n".join(f"Fee line {i}." for i in range(40)) + "\n## Rules\nRule text."
    sections = extract_sections(body, start_line_offset=8)
    splitter = LineTextSplitter(max_words=40, max_lines=8, overlap_lines=2)
    chunks = [chunk for section in sections for chunk in splitter.split_text(section["content"])]
    assert len(chunks) > 2
    for i in range(40):
        assert any(f"Fee line {i}." in chunk for chunk in chunks)
    assert all(len(chunk.splitlines()) <= 8 for chunk in chunks)
    assert sections[0]["h1"] == "Fees" and sections[0]["start_line"] == 8
    assert sections[1]["h2"] == "Rules"


def test_line_chunk_overlap_long_lines_and_blank_input():
    splitter = LineTextSplitter(max_words=12, max_lines=3, overlap_lines=1)
    chunks = splitter.split_text("one\ntwo\nthree\nfour\nfive\nsix\n")
    assert chunks[0].splitlines()[-1] == chunks[1].splitlines()[0]
    long = " ".join(f"Word{i}" for i in range(90))
    assert " ".join(splitter.split_text(long)).split() == long.split()
    assert max(len(c.split()) for c in splitter.split_text(long)) <= 12
    assert splitter.split_text("\n\n") == []


def test_ragas_input_validation_is_offline(tmp_path):
    pytest.importorskip("ragas")
    from eval.run_ragas import load_samples
    path = tmp_path / "input.jsonl"
    path.write_text(json.dumps(dict(user_input="question", response="answer", reference="expected",
                                    retrieved_contexts=["evidence"])) + "\n")
    assert len(load_samples(path)) == 1
    path.write_text('{"user_input":"only a question"}')
    with pytest.raises(ValueError, match="line 1"):
        load_samples(path)


def test_evaluation_uses_only_context_actually_given_to_generator():
    from eval.collect_ragas import collect
    pipeline = SimpleNamespace(get_context=Mock(return_value={
        "context": '<context><doc id="1">Included evidence.</doc></context>',
        "plan": {}, "chunks": [{"text": "extra unused evidence"}],
    }))
    generator = SimpleNamespace(generate=Mock(return_value="answer"))
    rows = [{"Question": "question", "Expected Answer": "expected"}]
    sample = list(collect(rows, pipeline, generator))[0]
    assert sample["retrieved_contexts"] == ["Included evidence."]
    assert sample["reference"] == "expected"
    assert "expected" not in str(generator.generate.call_args)
    assert pipeline.get_context.call_args.kwargs["user_role"] == "public"


def test_langsmith_content_hidden_by_default(monkeypatch):
    from pipeline.observability import configure_tracing, trace_request
    from langsmith.run_helpers import get_tracing_context
    monkeypatch.delenv("AURA_TRACE_CONTENT", raising=False)
    monkeypatch.setenv("LANGSMITH_HIDE_INPUTS", "false")
    monkeypatch.setenv("LANGSMITH_HIDE_OUTPUTS", "false")
    configure_tracing()
    import os
    assert os.environ["LANGSMITH_HIDE_INPUTS"] == "true"
    assert os.environ["LANGSMITH_HIDE_OUTPUTS"] == "true"
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    with trace_request():
        assert get_tracing_context()["enabled"] is False


def test_ragas_evaluator_runs_all_metrics_with_a_fake_judge(monkeypatch):
    pytest.importorskip("ragas")
    from ragas import SingleTurnSample
    from eval.run_ragas import evaluate_samples
    from pipeline.inference_router import InferenceRouter
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    statement = "The example course lasts four years."
    seen = set()
    def complete(**kwargs):
        prompt = "\n".join(message["content"] for message in kwargs["messages"])
        if '"title": "NLIStatementOutput"' in prompt:
            seen.add("nli")
            output = {"statements": [{"statement": statement, "reason": "test judge", "verdict": 1}]}
        elif '"title": "StatementGeneratorOutput"' in prompt:
            seen.add("statements")
            output = {"statements": [statement]}
        elif '"title": "ClaimDecompositionOutput"' in prompt:
            seen.add("claims")
            output = {"claims": [statement]}
        elif '"title": "ContextRecallClassifications"' in prompt:
            seen.add("recall")
            output = {"classifications": [{"statement": statement, "reason": "test judge", "attributed": 1}]}
        elif '"title": "Verification"' in prompt:
            seen.add("precision")
            output = {"reason": "test judge", "verdict": 1}
        else:
            raise AssertionError("Unexpected judge prompt")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(output)),
                                                        finish_reason="stop")])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))
    monkeypatch.setattr(InferenceRouter, "call_with_rotation", lambda fn, **kw: fn(client))
    report = evaluate_samples([SingleTurnSample(user_input="Course duration?", response=statement,
                                                reference=statement, retrieved_contexts=[statement])])
    assert report["sample_count"] == 1
    assert len(report["means"]) == 4
    assert all(value > .99 for value in report["means"].values())
    assert seen == {"nli", "statements", "claims", "recall", "precision"}
