"""Reuse validated plans for repeated public questions, and keep planning
inside its share of the question's time.

The same standalone question ("What is the B.Tech fee?") is asked many times a
day and gets the same plan each time. Reusing that plan saves one model call
per repeat, which matters most when the provider is rate limited.

A plan is cached only when nothing outside the question shaped it:
  * no chat history and no conversation summary (a follow-up's plan depends
    on earlier turns);
  * not a personal question ("my", "me", "I"), and not a personal, timetable
    or other non-public intent;
  * the planner judged it safe and it names at least one search.

The key is built from the normalised question, the planner prompt's version,
AURA_CORPUS_VERSION and today's date in India, so a new prompt, a new corpus
or a new day starts afresh. AURA_PLAN_CACHE_TTL_SECONDS turns the cache on
(unset or 0 leaves it off).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re

from pipeline import redis_client
from pipeline.model_call_budget import planning_window

logger = logging.getLogger(__name__)

_PERSONAL_RE = re.compile(r"\b(?:i|i'm|im|i've|i'd|me|my|mine|myself)\b", re.IGNORECASE)


def _ttl_seconds() -> int:
    try:
        return max(0, int((os.getenv("AURA_PLAN_CACHE_TTL_SECONDS") or "0").strip()))
    except ValueError:
        return 0


def _normalise(query: str) -> str:
    cleaned = " ".join((query or "").strip().lower().split())
    return re.sub(r"[?!.]+$", "", cleaned).strip()


def _prompt_version() -> str:
    from pipeline.retrieval import folder_planner
    prompt = folder_planner.PROMPT + (folder_planner.PULSE_PROMPT if folder_planner.pulse_enabled() else "")
    return hashlib.sha256(prompt.encode()).hexdigest()[:12]


def plan_cache_key(query: str) -> str:
    from pipeline.india_time import now_ist
    identity = {
        "query": _normalise(query),
        "prompt": _prompt_version(),
        "corpus": (os.getenv("AURA_CORPUS_VERSION") or "0").strip(),
        "day": now_ist().date().isoformat(),
    }
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return f"aura:plan-cache:v1:{digest}"


def _cacheable_question(query, history, summary) -> bool:
    return bool(_normalise(query)) and not history and not str(summary or "").strip() \
        and not _PERSONAL_RE.search(query or "")


def _cacheable_plan(plan) -> bool:
    return (
        isinstance(plan, dict)
        and plan.get("intent") == "public_rag"
        and plan.get("safety") == "safe"
        and not plan.get("guidance")
        and bool(plan.get("sub_queries"))
    )


def _read(key: str):
    raw = redis_client.get_value(key)
    if not raw:
        return None
    try:
        from pipeline.retrieval.folder_planner import validate_plan
        plan = validate_plan(json.loads(raw))
    except Exception:
        return None
    return plan if _cacheable_plan(plan) else None


def cached_plan_turn(planner, query, history=None, summary=None):
    """planner.plan_turn() with the plan cache and the planning time limit."""
    ttl = _ttl_seconds()
    key = plan_cache_key(query) if ttl and _cacheable_question(query, history, summary) else None
    if key:
        cached = _read(key)
        if cached is not None:
            logger.debug("Reused a cached plan")
            return cached
    with planning_window():
        plan = planner.plan_turn(query, history, summary)
    if key and _cacheable_plan(plan):
        try:
            redis_client.set_value(key, json.dumps(plan), ttl)
        except (TypeError, ValueError):
            logger.debug("Plan was not cached: not JSON serialisable")
    return plan
