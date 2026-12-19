import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

INGESTION_DIR = Path(__file__).resolve().parent.parent / "rag" / "pipeline" / "ingestion" / "chunking"
sys.path.insert(0, str(INGESTION_DIR))

from chunker import split_section
from process_corpus import (
    _adaptive_split_entity,
    _embed_token_len,
    _embed_token_limit,
    extract_faculty_from_text,
)


class _SubwordTokenizer:
    """Punctuation- and word-aware offline tokenizer with exact char offsets."""

    _TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[^\sA-Za-z0-9]")

    def __call__(self, text, add_special_tokens=False, truncation=False, return_offsets_mapping=False):
        offsets = [(m.start(), m.end()) for m in self._TOKEN_RE.finditer(text)]
        result = {"input_ids": list(range(len(offsets)))}
        if return_offsets_mapping:
            result["offset_mapping"] = offsets
        return result

    def decode(self, ids, skip_special_tokens=True):
        return ""


class TestChunkTextPreservation(unittest.TestCase):

    def setUp(self):
        tok = _SubwordTokenizer()
        patcher = patch("chunker._get_tokenizer", return_value=tok)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_token_split_keeps_original_case_and_numbers(self):
        text = "Tuition Fee for B.Tech. (ICT) is Rs. 1,85,000 per semester. " * 40
        chunks = split_section(text)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertIn(chunk, text)
        self.assertIn("B.Tech. (ICT) is Rs. 1,85,000", chunks[0])

    def test_adaptive_split_respects_embedding_limit(self):
        row = "| " + " | ".join(f"https://daiict.ac.in/page/{i}/x" for i in range(60)) + " |"
        self.assertGreater(_embed_token_len(row), _embed_token_limit())
        chunks = _adaptive_split_entity(row, max_tokens=256)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(_embed_token_len(c) <= _embed_token_limit() for c in chunks))

    def test_short_entity_over_line_limit_stays_one_chunk(self):
        table = "\n".join(f"| row {i} | value |" for i in range(40))
        self.assertEqual(_adaptive_split_entity(table, max_tokens=256), [table])

    def test_advisor_names_are_not_split_inside_words(self):
        names = extract_faculty_from_text("Advisors: Prof. Zzanandq Kumar and Dr. Qqchandranx")
        self.assertNotIn("Zz", names)
        self.assertNotIn("Qqch", names)
        self.assertTrue(any("Zzanandq" in n for n in names))


if __name__ == "__main__":
    unittest.main()
