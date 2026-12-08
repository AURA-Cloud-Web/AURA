"""Server-verified namespaces for context-free public questions."""
from __future__ import annotations
from dataclasses import asdict
import os
import re
from typing import TYPE_CHECKING

from pipeline.retrieval.rbac import get_allowed_roles
from pipeline.retrieval.relevance import quality_guards_enabled

if TYPE_CHECKING:
    from api.auth import Identity
    from api.request_context import RequestContext
    from api.schemas import ChatRequest


def shared_cache_scope(body: ChatRequest, identity: Identity,
                       request_context: RequestContext | None = None) -> dict | None:
    if body.history or (body.summary or "").strip() or body.resolved_profile() is not None:
        return None
    if ((request_context is not None and request_context.tracking_flags)
            or os.getenv("AURA_INJECT_USER_MEMORY", "false").strip().lower() == "true"):
        return None
    from pipeline.campus_pulse import enabled
    freshness = {}
    if enabled():
        if request_context and (request_context.pulse_write_only or request_context.pulse_draft_id):
            return None
        from pipeline.campus_pulse.retriever import versions
        from pipeline.redis_client import _get_redis
        import json as _json
        try:
            rclient = _get_redis()
            cached_v = rclient.get("pulse:versions:v1") if rclient else None
            if cached_v:
                freshness["campus_pulse"] = _json.loads(cached_v)
            else:
                vmap = versions()
                freshness["campus_pulse"] = vmap
                if rclient:
                    try:
                        rclient.set("pulse:versions:v1", _json.dumps(vmap), ex=30)
                    except Exception:
                        pass
        except Exception:
            return None
    if identity.role == "guest":
        return freshness
    if not quality_guards_enabled() or request_context is None:
        return None
    if re.search(r"\b(my|me|mine|i|our|we|save|add|update|delete|remove|sync|schedule|create|change|set|remember)\b", body.question, re.I):
        return None
    scope = request_context.academic_scope
    if identity.role == "student" and scope is None:
        return None
    academic = asdict(scope) if scope is not None else None
    if academic is not None:
        academic.pop("erp_id", None)
    return {**freshness, "roles": sorted(get_allowed_roles(request_context.effective_role)),
            "department": identity.dept, "academic_scope": academic}
