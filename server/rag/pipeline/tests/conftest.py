# Configures env vars and sys.path for all test modules.
# Updated for SSO architecture: AURA_JWT_SECRET removed (FastAPI no longer
# issues its own JWTs). Added INTERNAL_JWT_SECRET and INTERNAL_RESOLVE_SECRET.

import os, sys, uuid
from pathlib import Path

RAG_DIR    = Path(__file__).resolve().parent.parent.parent   # server/rag
SERVER_DIR = RAG_DIR.parent                                    # server

for p in (str(RAG_DIR), str(SERVER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

_run = uuid.uuid4().hex[:8]

# ── Auth (SSO architecture) ───────────────────────────────────────────────
# Shared secret between Next.js (mints JWT) and FastAPI (verifies JWT)
os.environ.setdefault("INTERNAL_JWT_SECRET",     "test-internal-secret-for-auth-middleware")
# Secret for /internal/resolve-identity endpoint — Next.js sends this header
os.environ.setdefault("INTERNAL_RESOLVE_SECRET", "test-resolve-secret")

# ── Misc ──────────────────────────────────────────────────────────────────
os.environ.setdefault("AURA_AUDIT_LOG",  f"/tmp/aura_test_audit_{_run}.log")
os.environ.setdefault("PINECONE_API_KEY","test-pinecone-key-unused-in-unit-tests")
os.environ.setdefault("PINECONE_INDEX",  "test-pinecone-index-unused-in-unit-tests")
# Hosted LLM keys (InferenceRouter). Unit tests mock the actual client calls; these
# only need to be present so the router sees a configured platform provider.
os.environ.setdefault("GEMINI_API_KEY",  "test-gemini-key-unused-in-unit-tests")
os.environ.setdefault("GROQ_API_KEY",    "test-groq-key-unused-in-unit-tests")
# Leave ERP_DB_HOST unset → ERPConnector reports personal records unavailable

# Existing graph tests exercise the rollback path; unified-path tests opt in.
os.environ.setdefault("AURA_UNIFIED_PLANNER", "false")
