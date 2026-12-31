"""Loopback-only Playwright fixture. Exercise the production JWT and SSE route."""
import os
from types import SimpleNamespace as NS
from unittest.mock import Mock

if os.environ.get("AURA_BROWSER_CHAT") != "1":
    raise RuntimeError("For isolated browser tests only")

from fastapi import FastAPI, Header, HTTPException
from api.routes import chat_routes
from pipeline.rate_limiter import reset_store_for_tests


def ask(*, question, on_delta, **kwargs):
    on_delta("Offline answer for ")
    on_delta(question)
    return {"answer": "Offline answer for " + question, "sources": []}


def resolve(body, identity, req):
    assert identity.role == "guest"
    return [], None, None, identity.erp_id, 3, None


reset_store_for_tests()
memory = NS(summary_max_tokens=400, prepare=lambda *args: NS(
    history=[], summary="", summary_changed=False, folded_turns=0, should_fork=False))
chat_routes._resolve_request = resolve
chat_routes.get_response_cache = lambda: NS(get=lambda *a, **kw: None, set=lambda *a, **kw: None)
chat_routes.get_conversation_memory = lambda: memory
chat_routes.get_user_memory_store = Mock
chat_routes.get_aura = lambda: NS(ask=ask)
chat_routes.record_query_trace_async = lambda **kwargs: None
app = FastAPI()
app.include_router(chat_routes.router)


@app.get("/internal/resolve-identity")
def resolve_test_identity(email: str, refresh: bool = False, x_internal_secret: str = Header("")):
    """Keep the signed-in Playwright fixture active during server-side session refresh."""
    if x_internal_secret != "e2e-internal-resolve-secret":
        raise HTTPException(status_code=403)
    if not refresh or email != "202401001@dau.ac.in":
        raise HTTPException(status_code=404)
    return {"erp_id": "202401001", "role": "student", "is_admin": False, "department": "ICT"}
