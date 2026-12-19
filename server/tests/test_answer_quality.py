import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

RAG_DIR = Path(__file__).resolve().parent.parent / "rag"
sys.path.insert(0, str(RAG_DIR / "eval"))
if str(RAG_DIR) not in sys.path:
    sys.path.insert(0, str(RAG_DIR))

from answer_quality import consistency, is_abstention, score_answer, token_f1  # noqa: E402
from pipeline.generation.answer_generator import SYSTEM_PROMPT, AnswerGenerator  # noqa: E402
from pipeline.token_budget import TokenBudget  # noqa: E402


class TestAnswerQuality(unittest.TestCase):

    def test_correct_answer_needs_expected_numbers(self):
        expected = "19+3 credits (with Honours elective)"
        good = score_answer(expected, "Semester IV has 19+3 credits, including the Honours elective.")
        bad = score_answer(expected, "Semester IV has 21 credits including the Honours elective.")
        self.assertTrue(good["correct"])
        self.assertFalse(bad["correct"])
        self.assertFalse(bad["numbers_ok"])

    def test_indian_digit_grouping_matches(self):
        result = score_answer("Tuition fee is Rs. 1,85,000", "The tuition fee is Rs. 185000 per semester.")
        self.assertTrue(result["numbers_ok"])

    def test_not_found_rows_require_abstention(self):
        self.assertTrue(score_answer("NOT_FOUND", "I could not find that information in the available university data.")["correct"])
        self.assertFalse(score_answer("NOT_FOUND", "The MBBS fee is Rs. 5,00,000.")["correct"])

    def test_abstention_is_not_a_correct_answer(self):
        result = score_answer("Library opens at 9 AM", "I could not find that information. 9")
        self.assertTrue(is_abstention("I could not find that information."))
        self.assertFalse(result["correct"])

    def test_rows_without_expected_answer_are_unscored(self):
        self.assertIsNone(score_answer("", "anything")["correct"])

    def test_token_f1_and_consistency(self):
        self.assertEqual(token_f1("hostel fee", ""), 0.0)
        self.assertGreater(token_f1("the hostel fee is high", "hostel fee is high"), 0.9)
        self.assertEqual(consistency(["same answer", "same answer"]), 1.0)
        self.assertLess(consistency(["fee is 100", "deadline is monday"]), 0.5)

    def test_system_prompt_enforces_indic_ascii_digits_and_category_counts(self):
        match = re.search(r"# Exactness\n(.*?)\n# ", SYSTEM_PROMPT, re.DOTALL)
        self.assertIsNotNone(match)
        exactness_section = match.group(1)
        self.assertIn("Hindi", exactness_section)
        self.assertIn("Gujarati", exactness_section)
        self.assertIn("0-9", exactness_section)
        self.assertIn("ASCII", exactness_section)
        self.assertIn("number words", exactness_section)
        for forbidden in ("૩", "ત્રણ", "३", "तीन"):
            self.assertIn(forbidden, exactness_section)
        self.assertIn('"3" and "6"', exactness_section)
        self.assertIn("multi-part question", exactness_section)
        self.assertIn("nested/contrasting counts", exactness_section)
        self.assertIn("exact count matching the asked category", exactness_section)

        TokenBudget.reset_for_tests()
        try:
            budget = TokenBudget.from_env(discover=False)
            self.assertLessEqual(
                budget.estimate_tokens(SYSTEM_PROMPT),
                budget.config.max_system_prompt_tokens * 1.2,
            )
        finally:
            TokenBudget.reset_for_tests()

    def test_answer_generator_prompt_carries_exactness_directives_and_indic_query(self):
        captured = {}
        client = MagicMock()
        client.base_url = "http://inference.test/v1"
        client.chat.completions.create.side_effect = lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content="તે ક્લસ્ટરમાં કુલ 4 compute nodes છે. [1]"
                        )
                    )
                ]
            )
        )
        gen = AnswerGenerator()
        gu_query = "અને તે ક્લસ્ટરમાં કુલ કેટલા compute nodes છે?"
        context = (
            '<context><doc id="1" title="HPC Cluster">'
            "HPC cluster has 1 master node, 4 compute nodes (2 GPU-enabled)."
            "</doc></context>"
        )
        with patch.object(gen, "_budget_max_tokens", return_value=256), patch(
            "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
            side_effect=lambda fn, max_retries=5: fn(client),
        ):
            answer = gen.generate(query=gu_query, context=context, plan=None)

        system_msg = captured["messages"][0]["content"]
        user_msg = captured["messages"][-1]["content"]
        self.assertEqual(captured["messages"][0]["role"], "system")
        self.assertIn("0-9", system_msg)
        self.assertIn("exact count matching the asked category", system_msg)
        self.assertLess(user_msg.index("<doc"), user_msg.index(f"QUESTION: {gu_query}"))
        self.assertIn("4", answer)
        self.assertIn("[Sources: 1]", answer)


if __name__ == "__main__":
    unittest.main()
