"""Tests for TokenBudget pre-flight, ContextBuilder accumulation, single-chunk cap, and 400 error detection."""

from __future__ import annotations

import re

import pytest

from pipeline.exceptions import ContextLengthExceeded, RAGPipelineError
from pipeline.retrieval import table_citations
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.token_budget import (
    TokenBudget,
    TokenBudgetConfig,
    is_context_length_error,
)


def _cfg(**overrides) -> TokenBudgetConfig:
    base = dict(
        max_model_len=4096,
        reserved_output_tokens=1024,
        max_system_prompt_tokens=1100,
        max_retrieved_context_tokens=1400,
        safety_margin_tokens=64,
        tokenize_enabled=False,
        tokenize_timeout_s=0.1,
    )
    base.update(overrides)
    return TokenBudgetConfig(**base)


def _budget(**overrides) -> TokenBudget:
    TokenBudget.reset_for_tests()
    return TokenBudget(_cfg(**overrides))


def _chunk(text: str, title: str = "doc") -> dict:
    return {"metadata": {"text": text, "title": title, "url": f"https://x/{title}"}}


def _render(idx: int, chunk: dict) -> str:
    meta = chunk["metadata"]
    return f'<doc id="{idx}" title="{meta["title"]}">{meta["text"]}</doc>'


def _wrap(docs: list[str]) -> str:
    return "<context>\n" + "\n".join(docs) + "\n</context>"


def _doc_ids(context: str) -> list[str]:
    return re.findall(r'id="(\d+)"', context)


# ── TokenBudget config & window math ─────────────────────────────────────────


def test_input_budget_at_4096_and_8192():
    assert _budget(max_model_len=4096, reserved_output_tokens=1024, safety_margin_tokens=64).config.max_input_tokens == 3008
    assert _budget(max_model_len=8192, reserved_output_tokens=1024, safety_margin_tokens=64).config.max_input_tokens == 7104


def test_from_env_respects_aura_max_model_len(monkeypatch):
    TokenBudget.reset_for_tests()
    monkeypatch.setenv("AURA_MAX_MODEL_LEN", "4096")
    monkeypatch.setenv("AURA_MAX_ANSWER_TOKENS", "1024")
    monkeypatch.setenv("AURA_RESERVED_SYSTEM_TOKENS", "1100")
    monkeypatch.setenv("AURA_MAX_CONTEXT_TOKENS", "1400")
    monkeypatch.setenv("AURA_TOKEN_SAFETY_MARGIN", "64")
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    b = TokenBudget.from_env(discover=False)
    assert (b.config.max_model_len, b.config.reserved_output_tokens,
            b.config.max_retrieved_context_tokens, b.config.max_input_tokens) == (4096, 1024, 1400, 3008)


def test_from_env_falls_back_to_hosted_provider_window(monkeypatch):
    TokenBudget.reset_for_tests()
    monkeypatch.delenv("AURA_MAX_MODEL_LEN", raising=False)
    monkeypatch.delenv("MAX_MODEL_LEN", raising=False)
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    b = TokenBudget.from_env(discover=False)
    assert b.config.max_model_len == 32768 and b.config.max_retrieved_context_tokens == 4600


def test_remote_tokenize_is_off_by_default_and_aura_len_wins(monkeypatch):
    TokenBudget.reset_for_tests()
    monkeypatch.delenv("AURA_TOKENIZE_ENABLED", raising=False)
    assert TokenBudget.from_env(discover=False).config.tokenize_enabled is False
    TokenBudget.reset_for_tests()
    monkeypatch.setenv("AURA_MAX_MODEL_LEN", "4096")
    monkeypatch.setenv("MAX_MODEL_LEN", "8192")
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    assert TokenBudget.from_env(discover=False).config.max_model_len == 4096


# ── TokenBudget accumulation & trimming ──────────────────────────────────────


def test_accumulate_stops_before_retrieved_cap():
    b = _budget(max_retrieved_context_tokens=40, max_system_prompt_tokens=50)
    chunks = [_chunk("alpha " * 5, "a"), _chunk("bravo " * 40, "b"), _chunk("charlie " * 40, "c")]
    result = b.fit_retrieved(
        system_prompt="You are AURA.", history=[], user_prefix="QUESTION: fees?\n",
        chunks=chunks, render_chunk=_render, wrap_context=_wrap,
    )
    assert result.stats.fit is True and result.stats.chunks_kept >= 1 and result.stats.chunks_trimmed >= 1
    kept_titles = [c["metadata"]["title"] for c in result.kept_chunks]
    assert kept_titles[0] == "a"
    assert "c" not in kept_titles or kept_titles.index("c") < len(kept_titles)


def test_lowest_ranked_trimmed_first():
    b = _budget(max_model_len=4096, reserved_output_tokens=1024, max_system_prompt_tokens=200,
                max_retrieved_context_tokens=120, safety_margin_tokens=16)
    chunks = [_chunk(f"chunk-{i} " + ("word " * 25), f"rank{i}") for i in range(1, 4)]
    result = b.fit_retrieved(
        system_prompt="sys", history=[], user_prefix="Q?\n",
        chunks=chunks, render_chunk=_render, wrap_context=_wrap,
    )
    kept = [c["metadata"]["title"] for c in result.kept_chunks]
    assert kept == [f"rank{i}" for i in range(1, len(kept) + 1)]
    assert result.stats.chunks_trimmed == 3 - len(kept)
    assert result.stats.retrieved_tokens <= b.config.max_retrieved_context_tokens + 5


@pytest.mark.parametrize(("window", "chunk_chars", "n_chunks", "sys_chars", "hist"), [
    (4096, 500, 20, 200, [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]),
    (8192, 800, 30, 400, []),
])
def test_total_never_exceeds_window(window, chunk_chars, n_chunks, sys_chars, hist):
    b = _budget(max_model_len=window, reserved_output_tokens=1024, safety_margin_tokens=64)
    chunks = [_chunk("x" * chunk_chars, f"d{i}") for i in range(n_chunks)]
    result = b.fit_retrieved(
        system_prompt="S" * sys_chars, history=hist, user_prefix="QUESTION: q?\nRetrieved:\n",
        chunks=chunks, render_chunk=_render, wrap_context=_wrap,
    )
    assert result.stats.fit is True
    assert result.stats.total_input + result.stats.reserved_output <= result.stats.max_model_len == window
    assert result.max_tokens <= 1024 and result.max_tokens + result.stats.total_input <= window
    assert result.stats.retrieved_tokens <= b.config.max_retrieved_context_tokens + 5


def test_pathological_system_plus_user_raises_structured_error():
    b = _budget(max_model_len=4096, reserved_output_tokens=1024, max_system_prompt_tokens=3000,
                max_retrieved_context_tokens=1400, safety_margin_tokens=64)
    with pytest.raises(ContextLengthExceeded) as ei:
        b.fit_retrieved(
            system_prompt="X" * 20000, history=[], user_prefix="Q" * 5000,
            chunks=[], render_chunk=_render, wrap_context=_wrap,
        )
    assert ei.value.code == "AURA-CTX-001" and ei.value.stats["fit"] is False and ei.value.stats["system_tokens"] > 0


def test_empty_chunks_with_small_prompt_succeeds():
    result = _budget().fit_retrieved(
        system_prompt="You are AURA.", history=[], user_prefix="QUESTION: hi?\n",
        chunks=[], render_chunk=_render, wrap_context=_wrap,
    )
    assert result.stats.fit is True and result.stats.chunks_kept == 0 and result.context_text == _wrap([])


# ── Context-length error detection & estimate conservatism ───────────────────


def test_is_context_length_error_detection():
    class _Status(Exception):
        def __init__(self, status, msg):
            super().__init__(msg)
            self.status_code = status

    vllm = _Status(400, "This model's maximum context length is 8192 tokens. However, you requested 8193 tokens.")
    gemini = _Status(400, "The input token count (1200000) exceeds the maximum number of tokens allowed (1048576).")
    groq = _Status(413, "Request too large for model `llama-3.3-70b-versatile` on tokens per minute (TPM)")
    inner = Exception("maximum context length is 4096 tokens. Please reduce the length of the messages")
    wrapped_vllm = RAGPipelineError("Inference request failed with unretryable status 400: " + str(inner))
    wrapped_vllm.__cause__ = inner
    wrapped_groq = RAGPipelineError("All LLM providers exhausted after 5 attempts: " + str(groq))
    wrapped_groq.__cause__ = groq

    assert all(is_context_length_error(e) for e in (vllm, gemini, groq, wrapped_vllm, wrapped_groq, ContextLengthExceeded()))
    assert is_context_length_error(_Status(400, "invalid json schema")) is False
    assert is_context_length_error(None) is False


def test_estimate_overcounts_relative_to_chars_div_4():
    text = "The quick brown fox jumps over the lazy dog. " * 50
    assert _budget().estimate_tokens(text) >= len(text) // 4


# ── ContextBuilder budget & single-chunk cap ─────────────────────────────────


@pytest.fixture
def builder_env(monkeypatch):
    TokenBudget.reset_for_tests()
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    monkeypatch.setenv("AURA_MAX_MODEL_LEN", "4096")
    monkeypatch.setenv("AURA_MAX_ANSWER_TOKENS", "1024")
    monkeypatch.setenv("AURA_MAX_CONTEXT_TOKENS", "1400")
    monkeypatch.setenv("AURA_TOKEN_SAFETY_MARGIN", "64")
    yield
    TokenBudget.reset_for_tests()


def _builder_chunks(n: int, words_each: int = 120):
    return [
        {
            "metadata": {
                "text": f"rank{i} " + ("policy text " * words_each),
                "title": f"Doc {i}",
                "url": f"https://daiict.ac.in/d{i}",
                "relative_path": f"d{i}.md",
                "start_line": 1,
                "end_line": 10,
            }
        }
        for i in range(1, n + 1)
    ]


def _chunks_with_huge_first(n: int, huge_words: int = 5000, rest_words: int = 20):
    chunks = [{
        "metadata": {
            "text": "HUGE " + ("filler word " * huge_words),
            "title": "Doc 1 (oversized)",
            "url": "https://daiict.ac.in/d1",
            "relative_path": "d1.md",
            "start_line": 1,
            "end_line": 999,
        }
    }]
    chunks.extend(_builder_chunks(n, words_each=rest_words)[1:])
    return chunks


def test_builder_accumulation_prefix_and_cap(builder_env):
    builder = ContextBuilder()
    built = builder.build(_builder_chunks(20))
    ids = _doc_ids(built["context"])
    assert 0 < len(ids) < 20 and ids == [str(i) for i in range(1, len(ids) + 1)]
    cap = TokenBudget.from_env(discover=False).config.max_retrieved_context_tokens
    assert builder._estimate_tokens(built["context"]) <= cap * 2
    for doc_id in ids:
        assert int(doc_id) in built["citation_map"]
        assert built["citation_map"][int(doc_id)] < len(built["sources"])


def test_small_retrieval_and_complete_list_budget(builder_env):
    builder = ContextBuilder()
    assert _doc_ids(builder.build(_builder_chunks(2, words_each=10))["context"]) == ["1", "2"]
    narrow = builder.build(_builder_chunks(20))
    wide = builder.build(_builder_chunks(20), requires_complete_list=True)
    assert len(_doc_ids(wide["context"])) >= len(_doc_ids(narrow["context"]))
    cap = TokenBudget.from_env(discover=False).config.max_input_tokens
    assert builder._estimate_tokens(wide["context"]) <= cap


def test_citation_contains_verified_flattened_table_row(builder_env, tmp_path, monkeypatch):
    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setattr(table_citations, "_DATA_ROOT", root)
    (root / "policy.md").write_text(
        "## Research\n\n| Rule | Requirement |\n|---|---|\n"
        "| Credits | Minimum 25 credits |\n\n## Degree\n",
        encoding="utf-8",
    )
    metadata = {
        "text": "Rule: Credits. Requirement: Minimum 25 credits.",
        "authorization": ["public"],
        "relative_path": "data/policy.md",
        "start_line": 7.0,
        "end_line": 7.0,
    }
    source, = ContextBuilder().build([{"metadata": metadata}])["sources"]
    assert (source["start_line"], source["end_line"]) == (5, 7)


def test_oversized_first_chunk_is_trimmed_and_does_not_starve_the_rest(builder_env):
    builder = ContextBuilder()
    built = builder.build(_chunks_with_huge_first(20))
    ids = _doc_ids(built["context"])
    assert "1" in ids and len(ids) > 1
    cap = TokenBudget.from_env(discover=False).config.max_retrieved_context_tokens
    assert builder._estimate_tokens(built["context"]) <= cap * 2
