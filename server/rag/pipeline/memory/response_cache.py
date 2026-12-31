"""Shared answers to public questions, kept by how often each question is asked."""
import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pipeline.campus_pulse import unified_planning
from pipeline.performance.model_profiles import routing_revision
from pipeline.generation.grounding_notices import UNSUPPORTED_FIGURES_NOTICE
from pipeline.india_time import now_ist
from pipeline.memory.history_hygiene import is_failed_reply, is_unverified_reply
from pipeline.retrieval.lambda_reranker import gte_loose_score, gte_promotion_score
from pipeline.retrieval.relevance import gte_rescue_enabled, quality_guards_enabled, rescue_ranked_enabled
from pipeline.retrieval.reranker import reranker_mode
from pipeline.retrieval.artifacts import artifact_dir, require_bundle
from typing import Optional

from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

# After a failure, skip the cache this long. Otherwise every question during a
# Redis outage waits out the socket timeout twice.
_RETRY_INTERVAL_S = 15

_DAY_S = 86400
# How long an answer that does not depend on the date is kept.
_DURABLE_TTL_S = 7 * _DAY_S
# An entry is a few kilobytes, so the default is some tens of megabytes of Redis.
_DEFAULT_MAX_ENTRIES = 10_000
# Questions are counted before they earn a place, so more are counted than held.
_COUNTED_PER_ENTRY = 4
_ASKED_KEY = "aura:public-cache:asked"

# Words that make an answer depend on the day it was written. A date such as
# "1 October 2026" does not: it is as true tomorrow as today. A false match only
# means that the answer is written again tomorrow.
_RELATIVE = (
    r"to-?day|to-?night|tomorrow|yesterday|now|current(?:ly)?|presently|ongoing|upcoming|coming|next|soon|"
    r"already|yet|remaining|ago|passed|(?:this|last)\s+(?:week|month|year|sem\w*|term|time)|days?\s+left|"
    r"\d+\s+(?:more\s+)?(?:days?|weeks?|months?|hours?)\s+(?:until|till|to\s+go|away)|countdown|"
    r"in\s+progress|under\s*way|suspended|postponed|cancell?ed|rescheduled|temporar(?:y|ily)|"
    r"(?:will|is|are)\s+(?:be\s+)?(?:held|open(?:ed)?|closed|live|over|scheduled)|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)days?|"
    r"aaj|kal|abhi|parso|agl[aei]|pichl[aei]"
)
_DATED_ANSWER = re.compile(rf"\b(?:{_RELATIVE})\b", re.I)
_DATED_QUESTION = re.compile(
    rf"\b(?:{_RELATIVE}|when|kab|last|latest|recent(?:ly)?|newest|still|dates?|deadlines?|due|"
    r"until|till|how\s+many\s+days|open|closed|status|schedules?|timetables?|calendars?|holidays?|vacations?|expired?)\b", re.I,
)

# Folders whose documents hold for years. Anything else, such as news, events,
# notices or admissions, is only trusted for the day, whatever its wording.
_LASTING_FOLDERS = frozenset({
    "academics", "achievements", "administration", "alumni", "faculty", "governance", "infrastructure",
    "people", "placements", "policies", "research", "student_services",
})
_CHANGING_PATH = re.compile(r"calendar|time_?table|schedule|event|notice|circular|advisor|registration|orientation|admission", re.I)

# Both scripts are atomic, so several servers can share one cache.
#
# KEYS: asked, held, then the keys an answer may be under. ARGV: question id.
_LOOKUP = """
local asks = redis.call('ZINCRBY', KEYS[1], 1, ARGV[1])
for i = 3, #KEYS do
  local value = redis.call('GET', KEYS[i])
  if value then
    redis.call('ZADD', KEYS[2], 'XX', asks, KEYS[i])
    return value
  end
end
return false
"""

# KEYS: asked, held, expiry, today's marker, the entry.
# ARGV: question id, payload, ttl, now, most entries held, most questions counted.
# Returns 1 when the answer was kept and 0 when every held answer is asked for
# at least as often.
_STORE = """
if redis.call('SET', KEYS[4], '1', 'NX', 'EX', 172800) then
  -- Once a day every count is halved, so last month's questions make room.
  for i = 1, 2 do
    if redis.call('EXISTS', KEYS[i]) == 1 then
      redis.call('ZUNIONSTORE', KEYS[i], 1, KEYS[i], 'WEIGHTS', 0.5)
    end
  end
  redis.call('EXPIRE', KEYS[2], 1209600)  -- ZUNIONSTORE clears it
  redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', '(0.5')
  redis.call('ZREMRANGEBYRANK', KEYS[1], 0, -(tonumber(ARGV[6]) + 1))
end
for _, old in ipairs(redis.call('ZRANGEBYSCORE', KEYS[3], '-inf', ARGV[4])) do
  redis.call('ZREM', KEYS[2], old)
  redis.call('ZREM', KEYS[3], old)
end
local asks = tonumber(redis.call('ZSCORE', KEYS[1], ARGV[1]) or 1)
local known = redis.call('ZSCORE', KEYS[2], KEYS[5])
local extra = redis.call('ZCARD', KEYS[2]) - tonumber(ARGV[5])
if not known then extra = extra + 1 end
if extra > 0 then
  local least = redis.call('ZRANGE', KEYS[2], 0, extra - 1, 'WITHSCORES')
  if not known and asks <= tonumber(least[#least]) then return 0 end
  for i = 1, #least, 2 do
    redis.call('DEL', least[i])
    redis.call('ZREM', KEYS[2], least[i])
    redis.call('ZREM', KEYS[3], least[i])
  end
end
redis.call('SET', KEYS[5], ARGV[2], 'EX', ARGV[3])
redis.call('ZADD', KEYS[2], asks, KEYS[5])
redis.call('ZADD', KEYS[3], tonumber(ARGV[4]) + tonumber(ARGV[3]), KEYS[5])
redis.call('EXPIRE', KEYS[2], 1209600)
redis.call('EXPIRE', KEYS[3], 1209600)
return 1
"""


def _max_entries() -> int:
    try:
        return max(1, int(os.getenv("AURA_RESPONSE_CACHE_MAX_ENTRIES") or _DEFAULT_MAX_ENTRIES))
    except ValueError:
        return _DEFAULT_MAX_ENTRIES


def _clean(query: str) -> str:
    # Collapse whitespace + casefold, then strip trailing sentence punctuation
    # so "hostel rules?" and "hostel rules" share a cache entry. Guests are
    # the highest-volume path; do not
    # strip leading question words here — that would conflate distinct asks
    # ("what is X" vs "why is X").
    return re.sub(r"[?!.]+$", "", " ".join(query.strip().lower().split())).strip()


def _is_valid(payload: dict) -> bool:
    """Only grounded answers are shared: one that cites no source is a refusal, a
    clarification or unverified text, and one with a warning may be wrong."""
    if not isinstance(payload, dict):
        return False
    answer = payload.get("answer")
    return bool(
        payload.get("sources")
        and isinstance(answer, str)
        and answer.strip()
        and not is_failed_reply(answer)
        and not is_unverified_reply(answer)
        and UNSUPPORTED_FIGURES_NOTICE not in answer
    )


def _from_lasting_documents(sources) -> bool:
    for source in sources:
        path = str(source.get("path") or "") if isinstance(source, dict) else str(source)
        parts = [part for part in path.split("/") if part and part != "data"]
        if len(parts) < 2 or parts[0] not in _LASTING_FOLDERS or _CHANGING_PATH.search(path):
            return False
    return True


def _seconds_left_today() -> int:
    now = now_ist()
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=now.tzinfo)
    return max(1, int((midnight - now).total_seconds()))


def _cache_version() -> str:
    """Namespace for cached answers.

    Ingestion emits AURA_CORPUS_VERSION; every key also fingerprints the
    validated deployed bundle. Prompt changes invalidate answers independently.
    """
    corpus = (os.getenv("AURA_CORPUS_VERSION") or "0").strip()
    unified = unified_planning()
    try:
        from pipeline.generation.answer_generator import (
            SYSTEM_PROMPT, ENTITY_SCOPE_ADDENDUM, GUIDANCE_ADDENDUM, prompt_layout_version,
            claim_local_grounding_enabled,
        )
        effective_prompt = prompt_layout_version() + SYSTEM_PROMPT + ENTITY_SCOPE_ADDENDUM + GUIDANCE_ADDENDUM
        effective_prompt += f"|local-grounding-{int(claim_local_grounding_enabled())}"
        if quality_guards_enabled():
            from pipeline.prompts.answer_context import CITATION_REMINDER, DATE_CONTEXT
            effective_prompt += CITATION_REMINDER + DATE_CONTEXT
        prompt = hashlib.sha256(effective_prompt.encode()).hexdigest()[:8]
    except Exception:
        prompt = "noprompt"
    from pipeline.retrieval import programme_match

    # Invalidate cached answers selected with the previous retrieval ranking.
    route = "folder-v2" if unified else "legacy"
    if programme_match.enabled():
        route += "-programmes-v1"
    quality = "quality-v1" if quality_guards_enabled() else "original"
    if quality_guards_enabled() and gte_rescue_enabled():
        quality += "-gte-rescue-v1"
    if quality_guards_enabled() and rescue_ranked_enabled():
        quality += "-rescue-ranked-v1"
    if quality_guards_enabled() and reranker_mode() == "lambda":
        quality += f"-gte-{gte_promotion_score():g}-{gte_loose_score():g}"
    packing = os.getenv("AURA_DEDUP_EVIDENCE", "true").lower() == "true"
    node17 = os.getenv("AURA_NODE17_PUBLIC_EXECUTION", "false").lower() == "true"
    return (
        f"context-free-v11-{route}-{quality}-{corpus}-{prompt}"
        f"-dedup{int(packing)}-node17{int(node17)}-{routing_revision()}"
    )


class ResponseCache:
    """Answers in Redis, bounded by AURA_RESPONSE_CACHE_MAX_ENTRIES.

    While there is room every valid answer is kept. Once full, a new answer
    replaces the least asked one only if its own question is asked more often,
    so one-off questions cannot push popular ones out. Every eligible question
    is counted, whether or not its answer is held, and counts halve each day.
    """

    def __init__(self):
        self.redis_url = os.environ.get("REDIS_URL", "").strip()
        self._prefix = f"aura:public-cache:{_cache_version()}:"
        self._r = None
        self._retry_at = 0.0

        if self.redis_url:
            try:
                import redis
                self._r = redis.Redis.from_url(
                    self.redis_url,
                    decode_responses=True,
                    socket_timeout=2,
                    socket_connect_timeout=2,
                )
            except Exception as e:
                logger.warning("Failed to initialize Redis for response cache: %s", e)

    def _key(self, query: str, scope=None, *, durable: bool = False) -> str:
        cleaned = _clean(query)
        if quality_guards_enabled():
            # The prompt states the date, so an answer may only be right today.
            cleaned = ("any-day" if durable else now_ist().date().isoformat()) + ":" + cleaned
        manifest = require_bundle() if (artifact_dir() / "manifest.json").exists() else {}
        bundle = manifest.get("sha256", {})
        identity = {"query": cleaned, "scope": scope or {"roles": ["public"]}, "bundle": bundle}
        digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        return f"{self._prefix}{digest}"

    @staticmethod
    def _question_id(query: str) -> str:
        """Counts outlive answers and deploys, so they hold a hash and not the question."""
        return hashlib.sha256(_clean(query).encode()).hexdigest()[:32]

    def _unavailable(self, operation: str, exc: Exception) -> None:
        logger.warning("Response cache %s unavailable (%s)", operation, type(exc).__name__)
        if isinstance(exc, RedisError):
            self._retry_at = time.monotonic() + _RETRY_INTERVAL_S

    def get(self, query: str, *, scope=None) -> Optional[dict]:
        if not self._r or time.monotonic() < self._retry_at:
            return None
        try:
            keys = [self._key(query, scope)]
            if not _DATED_QUESTION.search(query):
                keys.append(self._key(query, scope, durable=True))
            val = self._r.eval(_LOOKUP, 2 + len(keys), _ASKED_KEY, f"{self._prefix}held", *keys,
                               self._question_id(query))
            payload = json.loads(val) if val else None
            return payload if _is_valid(payload) else None
        except Exception as e:
            self._unavailable("lookup", e)
            return None

    def set(self, query: str, payload: dict, *, scope=None, ttl_seconds=None, today_only=False) -> None:
        """Offer an answer. `today_only` is for one that a later run may improve on."""
        if not self._r or time.monotonic() < self._retry_at or not _is_valid(payload):
            return
        try:
            durable = not (
                today_only or ttl_seconds or _DATED_QUESTION.search(query) or _DATED_ANSWER.search(payload["answer"])
                or not _from_lasting_documents(payload["sources"])
            )
            if not ttl_seconds:
                ttl_seconds = _DURABLE_TTL_S if durable else _seconds_left_today()
            limit = _max_entries()
            self._r.eval(
                _STORE, 5, _ASKED_KEY, f"{self._prefix}held", f"{self._prefix}expiry",
                f"aura:public-cache:halved:{now_ist().date().isoformat()}", self._key(query, scope, durable=durable),
                self._question_id(query), json.dumps(payload), ttl_seconds, int(time.time()),
                limit, limit * _COUNTED_PER_ENTRY,
            )
        except Exception as e:
            self._unavailable("write", e)

_shared: Optional[ResponseCache] = None

def get_response_cache() -> ResponseCache:
    global _shared
    if _shared is None:
        _shared = ResponseCache()
    return _shared

def reset_response_cache_for_tests(cache: Optional[ResponseCache] = None) -> None:
    global _shared
    _shared = cache
