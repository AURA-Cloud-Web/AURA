import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

EVAL_DIR = Path(__file__).resolve().parent.parent / "rag" / "eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from answer_quality import consistency, is_abstention, score_answer, token_f1  # noqa: E402
from pipeline.generation.answer_generator import SYSTEM_PROMPT, AnswerGenerator  # noqa: E402
from pipeline.token_budget import TokenBudget  # noqa: E402


class TestAnswerQuality:
    def test_correct_answer_needs_expected_numbers(self):
        expected = "19+3 credits (with Honours elective)"
        good = score_answer(expected, "Semester IV has 19+3 credits, including the Honours elective.")
        bad = score_answer(expected, "Semester IV has 21 credits including the Honours elective.")
        assert good["correct"]
        assert not bad["correct"]
        assert not bad["numbers_ok"]

    def test_indian_digit_grouping_matches(self):
        assert score_answer("Tuition fee is Rs. 1,85,000", "The tuition fee is Rs. 185000 per semester.")["numbers_ok"]

    def test_not_found_rows_require_abstention(self):
        assert score_answer("NOT_FOUND", "I could not find that information in the available university data.")["correct"]
        assert not score_answer("NOT_FOUND", "The MBBS fee is Rs. 5,00,000.")["correct"]

    def test_abstention_is_not_a_correct_answer(self):
        result = score_answer("Library opens at 9 AM", "I could not find that information. 9")
        assert is_abstention("I could not find that information.")
        assert not result["correct"]

    def test_rows_without_expected_answer_are_unscored(self):
        assert score_answer("", "anything")["correct"] is None

    def test_token_f1_and_consistency(self):
        assert token_f1("hostel fee", "") == 0.0
        assert token_f1("the hostel fee is high", "hostel fee is high") > 0.9
        assert consistency(["same answer", "same answer"]) == 1.0
        assert consistency(["fee is 100", "deadline is monday"]) < 0.5

    def test_system_prompt_enforces_indic_ascii_digits_and_category_counts(self):
        match = re.search(r"# Exactness\n(.*?)\n# ", SYSTEM_PROMPT, re.DOTALL)
        assert match is not None
        exactness_section = match.group(1)
        for token in ("Hindi", "Gujarati", "0-9", "ASCII", "number words", "૩", "ત્રણ", "३", "तीन",
                      '"3" and "6"', "multi-part question", "nested/contrasting counts",
                      "exact count matching the asked category"):
            assert token in exactness_section

        TokenBudget.reset_for_tests()
        try:
            budget = TokenBudget.from_env(discover=False)
            assert budget.estimate_tokens(SYSTEM_PROMPT) <= budget.config.max_system_prompt_tokens * 1.2
        finally:
            TokenBudget.reset_for_tests()

    def test_answer_generator_prompt_carries_exactness_directives_and_indic_query(self, monkeypatch):
        captured = {}
        client = MagicMock()
        client.base_url = "http://inference.test/v1"
        client.chat.completions.create.side_effect = lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="તે ક્લસ્ટરમાં કુલ 4 compute nodes છે. [1]"))]
            )
        )
        gen = AnswerGenerator()
        gu_query = "અને તે ક્લસ્ટરમાં કુલ કેટલા compute nodes છે?"
        context = (
            '<context><doc id="1" title="HPC Cluster">'
            "HPC cluster has 1 master node, 4 compute nodes (2 GPU-enabled)."
            "</doc></context>"
        )
        monkeypatch.setattr(gen, "_budget_max_tokens", lambda *_a, **_kw: 256)
        monkeypatch.setattr(
            "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
            lambda fn, max_retries=5, **kwargs: fn(client),
        )
        answer = gen.generate(query=gu_query, context=context, plan=None)

        system_msg = captured["messages"][0]["content"]
        user_msg = captured["messages"][-1]["content"]
        assert captured["messages"][0]["role"] == "system"
        assert "0-9" in system_msg
        assert "exact count matching the asked category" in system_msg
        assert user_msg.index("<doc") < user_msg.index(f"QUESTION: {gu_query}")
        assert "4" in answer
        assert "[Sources: 1]" in answer
