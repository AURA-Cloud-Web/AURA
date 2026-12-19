"""Stages 18.4 & 18.5: Context-Aware Fingerprinting, Authorization Isolation, and Canonical Key Builder."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import unicodedata
from typing import Any, Dict, Optional

from .schemas import (
    AuthorizationContext,
    CacheConfig,
    CacheIsolationScope,
    CacheLayer,
    CacheRequest,
    ContextFingerprint,
    ContextFingerprintInput,
)

_WHITESPACE_RE = re.compile(r"\s+")
_ACADEMIC_YEAR_NORM_RE = re.compile(r"\b(20\d{2})\s*[–—\-/]\s*(\d{2,4})\b")
_CONTEXT_FP_VERSION = "ctx-v1"


def canonical_json(obj: Any) -> str:
    """Deterministic, compact JSON serialization preserving ordered lists and sorting dict keys."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def safe_hash(material: str, *, hmac_secret: Optional[str] = None) -> str:
    data = material.encode("utf-8")
    if hmac_secret:
        return hmac.new(hmac_secret.encode("utf-8"), data, hashlib.sha256).hexdigest()
    return hashlib.sha256(data).hexdigest()


def normalize_semantic_input(text: str) -> str:
    """Meaning-preserving canonicalization.

    Normalizes ONLY:
      - Unicode NFC
      - Redundant whitespace
      - Equivalent academic-year dashes (e.g. '2025–26' -> '2025-26', '2025/2026' -> '2025-26')
    Strictly PRESERVES:
      - Negation, exclusions, quantifiers, course codes, academic years,
        admission batches, programme names, faculty identifiers, comparison targets,
        punctuation that alters meaning, language, and casing of identifiers.
    """
    if not text:
        return ""
    s = unicodedata.normalize("NFC", text).strip()
    s = _WHITESPACE_RE.sub(" ", s)

    def _norm_ay(m: re.Match[str]) -> str:
        y1 = m.group(1)
        y2 = m.group(2)
        end = m.end()
        # Do not mutate ISO/slash dates such as 2025/05/12 or 2025-05-12
        if end < len(s) and s[end] in ("-", "/"):
            return m.group(0)
        y1_int = int(y1)
        if len(y2) == 4:
            # Only collapse consecutive academic years (e.g. 2025-2026 -> 2025-26)
            if y2.startswith("20") and int(y2) == y1_int + 1:
                return f"{y1}-{y2[2:]}"
            return m.group(0)
        if len(y2) == 2 and int(y2) == (y1_int + 1) % 100:
            return f"{y1}-{y2}"
        return m.group(0)

    s = _ACADEMIC_YEAR_NORM_RE.sub(_norm_ay, s)
    return s


class ContextFingerprintBuilder:
    """Stage 18.4: Minimal, deterministic, provenance-aware context fingerprint.

    Hashes ONLY material dependencies from Nodes 7–10 so unrelated chat history
    does not prevent safe reuse of standalone public queries, while distinct
    follow-up contexts, academic years, batches, exclusions, negations,
    relative dates, and multi-hop bindings ALWAYS produce distinct fingerprints.
    """

    def __init__(self, hmac_secret: Optional[str] = None) -> None:
        self._hmac_secret = hmac_secret

    def build(self, ctx: ContextFingerprintInput, *, include_format: bool = True) -> ContextFingerprint:
        material: Dict[str, Any] = {
            "v": _CONTEXT_FP_VERSION,
            "standalone_query": normalize_semantic_input(ctx.standalone_query),
            "resolved_entities": list(ctx.resolved_entities),  # preserve order if semantically meaningful
            "referenced_turns": list(ctx.referenced_turn_digests),
            "inherited_constraints": sorted([list(kv) for kv in ctx.inherited_constraints]),
            "academic_year": normalize_semantic_input(ctx.academic_year) if ctx.academic_year else None,
            "semester": ctx.semester.strip().lower() if ctx.semester else None,
            "admission_batch": normalize_semantic_input(ctx.admission_batch) if ctx.admission_batch else None,
            "programme": ctx.programme.strip().lower() if ctx.programme else None,
            "course_offering": ctx.course_offering.strip().upper() if ctx.course_offering else None,
            "section": ctx.section.strip().upper() if ctx.section else None,
            "requested_attributes": list(ctx.requested_attributes),
            "exclusions": list(ctx.exclusions),
            "negations": list(ctx.negations),
            "quantifiers": list(ctx.quantifiers),
            "comparison_targets": list(ctx.comparison_targets),
            "output_language": ctx.output_language.strip().lower(),
            "completeness_required": bool(ctx.completeness_required),
            "profile_scope_digest": ctx.profile_scope_digest,
            "resolved_date": ctx.resolved_date,
            "timezone_name": ctx.timezone_name if ctx.resolved_date else None,
            "producer_bindings": sorted([list(kv) for kv in ctx.producer_bindings]),
            "producer_evidence_versions": sorted(ctx.producer_evidence_versions),
        }
        if include_format:
            material["output_format"] = ctx.output_format.strip().lower()

        is_dep = bool(
            ctx.referenced_turn_digests
            or ctx.inherited_constraints
            or ctx.profile_scope_digest
            or ctx.producer_bindings
        )
        digest = safe_hash(canonical_json(material), hmac_secret=self._hmac_secret)
        return ContextFingerprint(
            version=_CONTEXT_FP_VERSION,
            digest=digest,
            is_context_dependent=is_dep,
            material_fields=material,
        )


class AuthorizationScopeBuilder:
    """Builds privacy-preserving, server-verified authorization cohort fingerprints.

    Never relies on role name alone; incorporates tenant, effective permissions,
    authorized folders, programme restrictions, and entitlement version.
    Raw user_id / email never appears in shared keys.
    """

    def __init__(self, hmac_secret: Optional[str] = None) -> None:
        self._hmac_secret = hmac_secret

    def build_fingerprint(
        self,
        auth: AuthorizationContext,
        isolation_scope: CacheIsolationScope,
    ) -> str:
        if isolation_scope == CacheIsolationScope.PUBLIC_SHARED:
            material = {
                "scope": "public_shared",
                "tenant": auth.tenant_id,
                "entitlement_version": auth.entitlement_version,
            }
        elif isolation_scope == CacheIsolationScope.AUTHORIZATION_COHORT:
            material = {
                "scope": "authorization_cohort",
                "tenant": auth.tenant_id,
                "role": auth.role,
                "effective_permissions": sorted(auth.effective_permissions),
                "authorized_folders": sorted(auth.authorized_folders),
                "programme_restrictions": sorted(auth.programme_restrictions),
                "entitlement_version": auth.entitlement_version,
            }
        elif isolation_scope in (CacheIsolationScope.USER_PRIVATE, CacheIsolationScope.SESSION_PRIVATE):
            # Hashed user_id (never raw in key)
            material = {
                "scope": isolation_scope.value,
                "tenant": auth.tenant_id,
                "user_hash": safe_hash(auth.user_id, hmac_secret=self._hmac_secret),
                "entitlement_version": auth.entitlement_version,
            }
        else:
            material = {"scope": "no_cache"}
        return safe_hash(canonical_json(material), hmac_secret=self._hmac_secret)


class CanonicalKeyBuilder:
    """Stage 18.5: Deterministic, collision-resistant, privacy-safe Redis key builder.

    Format:
      aura:cache:{environment}:{layer}:{schema_version}:{namespace_version}:{digest}
    """

    def __init__(self, config: CacheConfig) -> None:
        self._config = config

    def build(
        self,
        *,
        request: CacheRequest,
        context_fp: ContextFingerprint,
        auth_fp: str,
        dependency_versions: Dict[str, str],
        namespace_override: Optional[str] = None,
    ) -> tuple[str, str]:
        """Return (full_redis_key, key_fingerprint)."""
        # Intermediate retrieval/evidence layers can ignore output_format; L6 includes it.
        key_material = {
            "layer": request.cache_layer.value,
            "operation": request.operation,
            "semantic_input": normalize_semantic_input(request.normalized_input),
            "context": context_fp.digest,
            "authorization": auth_fp,
            "dependencies": dict(sorted(dependency_versions.items())),
            "configuration": request.configuration_fingerprint,
        }
        digest = safe_hash(canonical_json(key_material), hmac_secret=self._config.hmac_secret)
        ns = namespace_override or self._config.namespace_version
        key = (
            f"aura:cache:{self._config.environment}:{request.cache_layer.value}:"
            f"{request.schema_version}:{ns}:{digest}"
        )
        return key, digest
