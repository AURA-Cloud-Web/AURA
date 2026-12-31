# Configures env vars and sys.path for all test modules.
# Updated for SSO architecture: AURA_JWT_SECRET removed (FastAPI no longer
# issues its own JWTs). Added INTERNAL_JWT_SECRET and INTERNAL_RESOLVE_SECRET.

import datetime, os, re, sys

import pytest
from pathlib import Path

RAG_DIR    = Path(__file__).resolve().parent.parent.parent   # server/rag
SERVER_DIR = RAG_DIR.parent                                    # server

for p in (str(RAG_DIR), str(SERVER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

# ── Auth (SSO architecture) ───────────────────────────────────────────────
# Shared secret between Next.js (mints JWT) and FastAPI (verifies JWT)
os.environ.setdefault("INTERNAL_JWT_SECRET",     "test-internal-secret-for-auth-middleware")
# Secret for /internal/resolve-identity endpoint — Next.js sends this header
os.environ.setdefault("INTERNAL_RESOLVE_SECRET", "test-resolve-secret")

# ── Misc ──────────────────────────────────────────────────────────────────
os.environ.setdefault("PINECONE_API_KEY","test-pinecone-key-unused-in-unit-tests")
os.environ.setdefault("PINECONE_INDEX",  "test-pinecone-index-unused-in-unit-tests")
# Hosted LLM keys (InferenceRouter). Unit tests mock the actual client calls; these
# only need to be present so the router sees a configured platform provider.
os.environ.setdefault("GEMINI_API_KEY",  "test-gemini-key-unused-in-unit-tests")
os.environ.setdefault("GROQ_API_KEY",    "test-groq-key-unused-in-unit-tests")

# Existing graph tests exercise the rollback path; unified-path tests opt in.
os.environ.setdefault("AURA_UNIFIED_PLANNER", "false")


@pytest.fixture(autouse=True)
def _closed_breakers():
    """Breakers are process-wide; one test's outage must not pause the next one's calls."""
    from pipeline.google_calendar.retry import google_breaker
    from pipeline.retrieval.pinecone_client import embedding_breaker, search_breaker

    for breaker in (google_breaker, search_breaker, embedding_breaker):
        breaker.reset()
    yield


@pytest.fixture(autouse=True)
def _ordinary_weeks(request, monkeypatch):
    """Tests that book "next Wednesday" get the same week whatever today is: no holiday, exam or break in it."""
    if not request.path.name.startswith(("test_calendar_", "test_timetable_agent")):
        return
    from pipeline.timetable import academic_calendar

    long_ago = datetime.date(2000, 1, 1)
    for name, value in {"HOLIDAYS": frozenset(), "EXAMS": (), "BREAKS": (), "TREATED_AS": {}, "COVERAGE": (long_ago, long_ago)}.items():
        monkeypatch.setattr(academic_calendar, name, value)


class WhitespaceTokenizer:
    """Splits on runs of non-whitespace, tracking exact character offsets.

    Stands in for the real fast tokenizer's ``__call__``/``decode`` subset
    that ``chunker.py`` uses, without needing model files.
    """

    _TOKEN_RE = re.compile(r"\S+")

    def __call__(self, text, add_special_tokens=False, truncation=False, return_offsets_mapping=False):
        offsets = [(m.start(), m.end()) for m in self._TOKEN_RE.finditer(text)]
        result = {"input_ids": list(range(len(offsets)))}
        if return_offsets_mapping:
            result["offset_mapping"] = offsets
        return result

    def decode(self, ids, skip_special_tokens=True):
        return ""  # unused: snapping now reads raw text, not decoded tokens


@pytest.fixture
def whitespace_tokenizer():
    return WhitespaceTokenizer()
