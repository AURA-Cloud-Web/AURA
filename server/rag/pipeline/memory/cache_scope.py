"""Server-verified namespaces for context-free public questions."""
from __future__ import annotations
import json
import logging
import os
import re
from typing import TYPE_CHECKING

from redis.exceptions import RedisError

from pipeline.retrieval.rbac import get_allowed_roles
from pipeline.retrieval.relevance import quality_guards_enabled

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from api.auth import Identity
    from api.request_context import RequestContext
    from api.schemas import ChatRequest


# What decides which documents a student may see and which rules apply to them. Row numbers
# and versions stay out: they are different for every student and change at every sign-in.
_AUDIENCE = (
    "degree_level", "programme_id", "branch_id", "department_id", "admission_year", "current_semester",
    "academic_status", "expected_graduation_year", "curriculum_version", "regulation_version",
    "registered_course_codes", "elective_course_codes", "profile_stale", "enrollment_stale",
)


def _audience(scope) -> dict | None:
    if scope is None:
        return None
    values = {name: getattr(scope, name) for name in _AUDIENCE}
    return {name: sorted(value) if isinstance(value, tuple) else value for name, value in values.items()}


def shared_cache_scope(body: ChatRequest, identity: Identity,
                       request_context: RequestContext | None = None) -> dict | None:
    from pipeline.guardrails.animal_bites import reports_animal_bite
    from pipeline.retrieval.ict_scope import programme_question
    from pipeline.retrieval.fee_evidence import fee_request

    question = getattr(body, "question", "")
    if fee_request(question) or programme_question(question) or reports_animal_bite(question):
        return None
    if body.history or (body.summary or "").strip() or body.resolved_profile() is not None:
        return None
    if ((request_context is not None and request_context.tracking_flags)
            or os.getenv("AURA_INJECT_USER_MEMORY", "false").strip().lower() == "true"):
        return None
    from pipeline.campus_pulse import enabled
    freshness = {}
    if re.search(r"\bsem(?:ester)?(?:\b|\d)", question, re.I):
        from pipeline.retrieval.semester_evidence import semester_request
        if semester_request(question):
            freshness["curriculum"] = "semester-tables-v1"
    if enabled():
        if request_context and (request_context.pulse_write_only or request_context.pulse_draft_id):
            return None
        from pipeline.campus_pulse.retriever import versions
        from pipeline.campus_pulse.store import VERSIONS_CACHE_KEY
        from pipeline.redis_client import _get_redis
        rclient = None
        vmap = None
        try:
            rclient = _get_redis()
            cached_v = rclient.get(VERSIONS_CACHE_KEY) if rclient is not None else None
            if cached_v:
                vmap = json.loads(cached_v)
        except (RedisError, ValueError):
            logger.debug("Could not read the Campus Pulse versions cache", exc_info=True)
        if not isinstance(vmap, dict):
            try:
                vmap = versions()
            except Exception:
                return None
            if rclient is not None:
                try:
                    rclient.set(VERSIONS_CACHE_KEY, json.dumps(vmap), ex=30, nx=True)
                except RedisError:
                    logger.debug("Could not cache Campus Pulse versions", exc_info=True)
        freshness["campus_pulse"] = vmap
    if identity.role == "guest":
        return freshness
    if not quality_guards_enabled() or request_context is None:
        return None
    if re.search(r"\b(my|me|mine|i|our|we|save|add|update|delete|remove|sync|schedule|create|change|set|remember)\b", body.question, re.I):
        return None
    scope = request_context.academic_scope
    if identity.role == "student" and scope is None:
        return None
    return {**freshness, "roles": sorted(get_allowed_roles(request_context.effective_role)),
            "department": identity.dept, "academic_scope": _audience(scope)}
