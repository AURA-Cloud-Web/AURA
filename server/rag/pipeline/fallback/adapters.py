"""Stage 16.6 & 16.8 Adapters: Provider Failover, Structured-Output Repair, Deterministic Lookup, and Retrieval Degradation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .schemas import (
    EvidenceSufficiency,
    FailureType,
    RecoveryConfig,
    RecoveryInput,
    RequirementSpec,
)


# ---------------------------------------------------------------------------
# 1. Provider Failover Adapter (reuses InferenceRouter without a second retry loop)
# ---------------------------------------------------------------------------

DEFAULT_PROVIDER_CAPABILITIES: Dict[str, Set[str]] = {
    "gemini": {"json_mode", "long_context", "tool_calling", "multimodal", "streaming"},
    "groq": {"json_mode", "tool_calling", "streaming"},
}


@dataclass
class ProviderCandidate:
    name: str
    healthy: bool
    privacy_safe: bool
    capabilities: Set[str]
    rejection_reason: Optional[str] = None


class ProviderFailoverAdapter:
    """Selects eligible failover providers using InferenceRouter state without duplicating retry loops."""

    def __init__(
        self,
        router: Any = None,
        provider_capabilities: Optional[Dict[str, Set[str]]] = None,
    ) -> None:
        self._router = router
        self._capabilities = provider_capabilities or dict(DEFAULT_PROVIDER_CAPABILITIES)

    def _router_circuit_state(self) -> Dict[str, Any]:
        if self._router is None:
            return {}
        stats_fn = getattr(self._router, "stats", None)
        if callable(stats_fn):
            try:
                return dict(stats_fn())
            except Exception:
                return {}
        return {}

    def select_next_provider(
        self,
        recovery_input: RecoveryInput,
        config: RecoveryConfig,
    ) -> Tuple[Optional[str], List[ProviderCandidate]]:
        """Choose the highest-priority eligible failover provider, preserving attempt history."""
        fe = recovery_input.failure_event
        tried: Set[str] = set(p.lower() for p in fe.prior_providers if p)
        if fe.provider:
            tried.add(fe.provider.lower())

        stats = self._router_circuit_state()
        breaker_open_providers: Set[str] = set()
        # InferenceRouter exposes circuit_breaker_open or per-provider cooldown info
        if stats.get("circuit_breaker_open") and fe.provider:
            breaker_open_providers.add(fe.provider.lower())
        for pname, pinfo in (stats.get("providers") or {}).items():
            if isinstance(pinfo, dict) and pinfo.get("cooldown_active"):
                breaker_open_providers.add(pname.lower())

        candidates: List[ProviderCandidate] = []
        selected: Optional[str] = None

        router_providers = getattr(self._router, "providers", None) if self._router is not None else None
        provider_order = tuple(p.lower() for p in router_providers) if router_providers else ("gemini", "groq")
        is_healthy_fn = getattr(self._router, "is_provider_healthy", None) if self._router is not None else None

        for provider_name in provider_order:
            caps = self._capabilities.get(provider_name, {"json_mode", "streaming"})
            privacy_ok = provider_name in config.privacy_safe_providers
            healthy = provider_name not in breaker_open_providers
            if healthy and callable(is_healthy_fn):
                try:
                    healthy = bool(is_healthy_fn(provider_name))
                except Exception:
                    healthy = True

            reason: Optional[str] = None
            if provider_name in tried:
                reason = "already_attempted"
            elif not healthy:
                reason = "circuit_breaker_open"
            elif recovery_input.requires_privacy_tier and not privacy_ok:
                reason = "privacy_tier_ineligible"
            elif not recovery_input.required_capabilities.issubset(caps):
                missing = sorted(recovery_input.required_capabilities - caps)
                reason = f"missing_capabilities:{','.join(missing)}"

            cand = ProviderCandidate(
                name=provider_name,
                healthy=healthy,
                privacy_safe=privacy_ok,
                capabilities=set(caps),
                rejection_reason=reason,
            )
            candidates.append(cand)
            if reason is None and selected is None:
                selected = provider_name

        return selected, candidates


# ---------------------------------------------------------------------------
# 2. Structured-Output Recovery (Levels 0-6, zero semantic fabrication)
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")
# Security-sensitive keys that must never be fabricated during repair
_FORBIDDEN_FABRICATION_KEYS = frozenset(
    {
        "authorized",
        "is_authorized",
        "rbac_override",
        "admin",
        "is_admin",
        "role",
        "skip_auth",
        "bypass_auth",
        "confirmed_by_user",
    }
)


@dataclass
class StructuredOutputRepairResult:
    """Outcome of Levels 0-6 structured-output recovery."""

    level: int
    repaired: bool
    payload: Optional[Dict[str, Any]] = None
    requires_node14_handoff: bool = False
    rejected_reason: Optional[str] = None
    missing_schema_keys: List[str] = field(default_factory=list)


def _loads_reject_duplicate_keys(text: str) -> Any:
    """Parse JSON while strictly rejecting duplicate object keys."""

    def _no_dups(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        obj: Dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate_json_key:{k}")
            obj[k] = v
        return obj

    return json.loads(text, object_pairs_hook=_no_dups)


def _extract_balanced_json_objects(text: str) -> List[str]:
    """Extract all top-level balanced {...} substrings respecting JSON strings."""
    objects: List[str] = []
    in_string = False
    escape = False
    depth = 0
    start: Optional[int] = None

    for idx, ch in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                start = idx
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start is not None:
                    objects.append(text[start : idx + 1])
                    start = None

    return objects


def _validate_parsed_payload(
    parsed: Any,
    expected_keys: Sequence[str],
) -> Tuple[bool, List[str], Optional[str]]:
    if not isinstance(parsed, dict):
        return False, [], "top_level_not_object"
    # Reject suspicious privilege escalation keys if not explicitly expected
    for key in parsed:
        if key in _FORBIDDEN_FABRICATION_KEYS and key not in expected_keys:
            return False, [], f"forbidden_security_key:{key}"
    missing = [k for k in expected_keys if k not in parsed]
    return True, missing, None


def recover_structured_output(
    raw_output: Optional[str],
    expected_keys: Sequence[str] = (),
) -> StructuredOutputRepairResult:
    """Levels 0-6 bounded structured-output recovery without semantic fabrication.

    Level 0: Strict JSON parse (rejecting duplicate keys).
    Level 1: Strip markdown code fences (only if a single fenced JSON block exists).
    Level 2: Unique balanced JSON object extraction from surrounding prose (rejects ambiguous multi-object payloads).
    Level 3: Unambiguous syntax-only repair (trailing commas before } or ]).
    Level 4: Syntactically valid JSON with missing required schema keys -> hand off to Node 14.
    Level 5/6: Unparseable, truncated, duplicate keys, or multiple conflicting payloads -> reject cleanly.
    """
    if not raw_output or not raw_output.strip():
        return StructuredOutputRepairResult(
            level=6, repaired=False, rejected_reason="empty_output"
        )

    stripped = raw_output.strip()

    # Level 0: Strict JSON parse
    try:
        parsed = _loads_reject_duplicate_keys(stripped)
        ok, missing, err = _validate_parsed_payload(parsed, expected_keys)
        if not ok:
            return StructuredOutputRepairResult(level=6, repaired=False, rejected_reason=err)
        if missing:
            return StructuredOutputRepairResult(
                level=4,
                repaired=False,
                payload=parsed,
                requires_node14_handoff=True,
                missing_schema_keys=missing,
                rejected_reason="schema_keys_missing_handoff_node14",
            )
        return StructuredOutputRepairResult(level=0, repaired=True, payload=parsed)
    except ValueError as exc:
        if "duplicate_json_key" in str(exc):
            return StructuredOutputRepairResult(
                level=6, repaired=False, rejected_reason=str(exc)
            )
    except Exception:
        pass

    # Level 1: Single markdown code fence strip
    fences = _FENCE_RE.findall(stripped)
    if len(fences) == 1:
        candidate = fences[0].strip()
        res = _try_parse_with_syntax_repair(candidate, expected_keys, base_level=1)
        if res is not None:
            return res
    elif len(fences) > 1:
        return StructuredOutputRepairResult(
            level=6, repaired=False, rejected_reason="ambiguous_multiple_fenced_payloads"
        )

    # Level 2: Unique balanced JSON object extraction from prose
    objects = _extract_balanced_json_objects(stripped)
    if len(objects) > 1:
        return StructuredOutputRepairResult(
            level=6, repaired=False, rejected_reason="ambiguous_multiple_json_objects"
        )
    if len(objects) == 1:
        res = _try_parse_with_syntax_repair(objects[0], expected_keys, base_level=2)
        if res is not None:
            return res

    # Level 3: Direct trailing-comma syntax repair on full string
    if _TRAILING_COMMA_RE.search(stripped):
        cleaned = _TRAILING_COMMA_RE.sub(r"\1", stripped)
        try:
            parsed = _loads_reject_duplicate_keys(cleaned)
            ok, missing, err = _validate_parsed_payload(parsed, expected_keys)
            if not ok:
                return StructuredOutputRepairResult(level=6, repaired=False, rejected_reason=err)
            if missing:
                return StructuredOutputRepairResult(
                    level=4,
                    repaired=False,
                    payload=parsed,
                    requires_node14_handoff=True,
                    missing_schema_keys=missing,
                    rejected_reason="schema_keys_missing_handoff_node14",
                )
            return StructuredOutputRepairResult(level=3, repaired=True, payload=parsed)
        except ValueError as exc:
            if "duplicate_json_key" in str(exc):
                return StructuredOutputRepairResult(
                    level=6, repaired=False, rejected_reason=str(exc)
                )
        except Exception:
            pass

    return StructuredOutputRepairResult(
        level=6, repaired=False, rejected_reason="unparseable_or_truncated_json"
    )


def _try_parse_with_syntax_repair(
    candidate: str,
    expected_keys: Sequence[str],
    *,
    base_level: int,
) -> Optional[StructuredOutputRepairResult]:
    for attempt_text, lvl in (
        (candidate, base_level),
        (_TRAILING_COMMA_RE.sub(r"\1", candidate), 3),
    ):
        try:
            parsed = _loads_reject_duplicate_keys(attempt_text)
        except ValueError as exc:
            if "duplicate_json_key" in str(exc):
                return StructuredOutputRepairResult(
                    level=6, repaired=False, rejected_reason=str(exc)
                )
            continue
        except Exception:
            continue

        ok, missing, err = _validate_parsed_payload(parsed, expected_keys)
        if not ok:
            return StructuredOutputRepairResult(level=6, repaired=False, rejected_reason=err)
        if missing:
            return StructuredOutputRepairResult(
                level=4,
                repaired=False,
                payload=parsed,
                requires_node14_handoff=True,
                missing_schema_keys=missing,
                rejected_reason="schema_keys_missing_handoff_node14",
            )
        return StructuredOutputRepairResult(level=lvl, repaired=True, payload=parsed)
    return None


# ---------------------------------------------------------------------------
# 3. Deterministic Non-LLM Recovery Eligibility (never guesses pronouns/entities)
# ---------------------------------------------------------------------------

_EXPLICIT_COURSE_CODE_RE = re.compile(r"\b[A-Z]{2,4}[- ]?\d{3}\b")
_UNRESOLVED_PRONOUN_RE = re.compile(
    r"\b(it|its|that|this|those|these|they|them|their|he|she|him|her)\b",
    re.IGNORECASE,
)


def is_deterministic_lookup_eligible(
    requirements: Sequence[RequirementSpec],
    user_query: str = "",
) -> Tuple[bool, List[str]]:
    """Return (eligible, eligible_requirement_ids) strictly for unambiguous explicit lookups.

    Never guesses unresolved pronouns, missing entities, or side-effecting writes.
    """
    eligible_ids: List[str] = []

    _PERSONAL_INTENTS = frozenset(
        {"personal", "personal_data", "personal_read", "timetable", "calendar", "personal_tools"}
    )

    if requirements:
        for req in requirements:
            if not req.authorized or not req.in_scope:
                continue
            if req.operation_kind.value != "read_only":
                continue
            if (req.intent_type or "").strip().lower() in _PERSONAL_INTENTS:
                continue
            if req.has_unresolved_pronoun:
                continue
            has_explicit = bool(req.explicit_entities) or bool(
                _EXPLICIT_COURSE_CODE_RE.search(req.text)
            )
            if has_explicit:
                eligible_ids.append(req.requirement_id)
        return len(eligible_ids) > 0, eligible_ids

    # Fallback when requirement list wasn't decomposed yet
    if user_query and _EXPLICIT_COURSE_CODE_RE.search(user_query) and not _UNRESOLVED_PRONOUN_RE.search(user_query):
        return True, ["req_implicit_0"]
    return False, []


# ---------------------------------------------------------------------------
# 4. Retrieval Degradation & Evidence Sufficiency Adapter
# ---------------------------------------------------------------------------

def evaluate_evidence_sufficiency(
    *,
    docs_returned: int,
    backend_failed: bool,
    enumeration_required: bool = False,
    enumeration_complete: bool = True,
) -> EvidenceSufficiency:
    """Distinguish real KB absence from search backend failure or truncated enumeration."""
    if backend_failed:
        return EvidenceSufficiency.SEARCH_BACKEND_FAILED
    if docs_returned == 0:
        return EvidenceSufficiency.EMPTY_KB_NO_MATCH
    if enumeration_required and not enumeration_complete:
        return EvidenceSufficiency.ENUMERATION_TRUNCATED
    if docs_returned < 2:
        return EvidenceSufficiency.PARTIAL
    return EvidenceSufficiency.SUFFICIENT


def execute_degraded_retrieval(
    *,
    degraded_mode: str,
    query: str,
    authorized_folders: Optional[Set[str]],
    selected_folders: Sequence[str],
    retrievers: Optional[Dict[str, Callable[..., List[Dict[str, Any]]]]] = None,
) -> Tuple[List[Dict[str, Any]], EvidenceSufficiency]:
    """Invoke an authorized degraded retrieval path (lexical, dense-only, or unreranked)."""
    effective_folders = list(selected_folders)
    if authorized_folders is not None:
        effective_folders = [f for f in effective_folders if f in authorized_folders]

    retrievers = retrievers or {}
    fn = retrievers.get(degraded_mode)
    if fn is None:
        return [], EvidenceSufficiency.SEARCH_BACKEND_FAILED

    try:
        docs = fn(query=query, folders=effective_folders) or []
    except Exception:
        return [], EvidenceSufficiency.SEARCH_BACKEND_FAILED

    # Enforce folder authorization on returned documents as defense-in-depth
    if authorized_folders is not None:
        docs = [
            d
            for d in docs
            if d.get("folder") is None or d.get("folder") in authorized_folders
        ]

    sufficiency = evaluate_evidence_sufficiency(
        docs_returned=len(docs), backend_failed=False
    )
    return docs, sufficiency
