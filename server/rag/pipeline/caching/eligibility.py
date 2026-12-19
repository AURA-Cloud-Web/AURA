"""Stages 18.2 & 18.3: Centralized Deterministic Cache Eligibility Engine & Cache Layer Selector."""

from __future__ import annotations

from typing import ClassVar

from .schemas import (
    CacheConfig,
    CacheEligibilityDecision,
    CacheIsolationScope,
    CacheLayer,
    CacheRequest,
)


class CacheLayerSelector:
    """Stage 18.3: Selects layer policy metadata and required dependency versions per layer."""

    _LAYER_REQUIRED_VERSIONS: ClassVar[dict[CacheLayer, tuple[str, ...]]] = {
        CacheLayer.L1_EMBEDDING: ("cache_schema", "embedding_model"),
        CacheLayer.L2_UNDERSTANDING: ("cache_schema", "understanding"),
        CacheLayer.L3_PLANNING: ("cache_schema", "planner", "folder_registry", "authorization_policy"),
        CacheLayer.L4_RETRIEVAL: ("cache_schema", "knowledge_base", "vector_index", "authorization_policy"),
        CacheLayer.L5_EVIDENCE: ("cache_schema", "knowledge_base", "authorization_policy"),
        CacheLayer.L6_FINAL_RESPONSE: ("cache_schema", "knowledge_base", "authorization_policy", "response_validator"),
        CacheLayer.L7_NEGATIVE_RETRIEVAL: ("cache_schema", "knowledge_base", "vector_index", "authorization_policy"),
    }

    _LAYER_REQUIRES_REVALIDATION: ClassVar[dict[CacheLayer, bool]] = {
        CacheLayer.L1_EMBEDDING: False,
        CacheLayer.L2_UNDERSTANDING: False,
        CacheLayer.L3_PLANNING: True,  # Cached plans MUST pass current Node 13 validation
        CacheLayer.L4_RETRIEVAL: True,  # Recheck document availability & RBAC
        CacheLayer.L5_EVIDENCE: True,  # Revalidate material dependencies
        CacheLayer.L6_FINAL_RESPONSE: True,  # Current authorization & version verification
        CacheLayer.L7_NEGATIVE_RETRIEVAL: True,
    }

    def required_versions_for(self, layer: CacheLayer) -> tuple[str, ...]:
        return self._LAYER_REQUIRED_VERSIONS.get(layer, ("cache_schema",))

    def requires_revalidation(self, layer: CacheLayer) -> bool:
        return self._LAYER_REQUIRES_REVALIDATION.get(layer, True)

    def ttl_policy_name(self, layer: CacheLayer, category: str, is_context_dependent: bool) -> str:
        if layer == CacheLayer.L1_EMBEDDING:
            return "embedding"
        if layer == CacheLayer.L2_UNDERSTANDING:
            return "contextual_understanding" if is_context_dependent else "understanding"
        if layer == CacheLayer.L3_PLANNING:
            return "planning"
        if layer == CacheLayer.L4_RETRIEVAL:
            return "retrieval"
        if layer == CacheLayer.L5_EVIDENCE:
            return "evidence"
        if layer == CacheLayer.L7_NEGATIVE_RETRIEVAL:
            return "negative"
        # L6 final response category-specific TTL policies
        if category in ("faculty_profile", "academic_calendar", "admission_deadline", "upcoming_event"):
            return category
        return "public_response"


class CacheEligibilityEngine:
    """Stage 18.2: Deterministic, security-first cache eligibility policy.

    Evaluates read_allowed and write_allowed separately.
    Priority: Security > Correctness > Freshness > Cache Hit Rate > Latency.
    """

    def __init__(self, config: CacheConfig, layer_selector: CacheLayerSelector | None = None) -> None:
        self._config = config
        self._layer_selector = layer_selector or CacheLayerSelector()

    def evaluate(self, request: CacheRequest) -> CacheEligibilityDecision:
        layer = request.cache_layer
        ctx = request.eligibility_context
        auth = request.authorization
        reasons: list[str] = []

        # 1. Global / layer enablement
        if not self._config.enabled:
            return self._deny_both(layer, ("cache_globally_disabled",))
        if layer not in self._config.enabled_layers:
            return self._deny_both(layer, (f"layer_disabled:{layer.value}",))

        # 2. Server-verified authorization mandatory
        if not auth.server_verified or ctx.client_supplied_auth_fingerprint:
            return self._deny_both(layer, ("unverified_authorization_context",))

        # 3. Context reliability mandatory
        if not request.context_input.context_reliable:
            return self._deny_both(layer, ("unreliable_context_fingerprint",))

        # 4. Hard security & workflow-state exclusions (never eligible for shared caching)
        hard_blocks: list[str] = []
        if ctx.is_unsafe_request:
            hard_blocks.append("unsafe_request")
        if ctx.contains_secrets:
            hard_blocks.append("contains_secrets")
        if ctx.is_side_effecting_action or ctx.has_side_effect_result:
            hard_blocks.append("side_effecting_action")
        if ctx.is_pending_confirmation:
            hard_blocks.append("pending_confirmation_workflow_state")
        if ctx.is_pending_clarification:
            hard_blocks.append("pending_clarification_workflow_state")
        if ctx.is_uncertain_outcome:
            hard_blocks.append("uncertain_execution_outcome")
        if ctx.is_auth_failure:
            hard_blocks.append("authorization_failure")
        if ctx.is_personal_data or ctx.is_private_record:
            if not self._config.private_cache_enabled:
                hard_blocks.append("private_data_caching_disabled")
            else:
                # Even if explicitly enabled in future, never allow shared isolation
                hard_blocks.append("private_cache_requires_dedicated_policy")

        if hard_blocks:
            return self._deny_both(layer, tuple(hard_blocks))

        # 5. Determine isolation scope
        if ctx.is_restricted_cohort or not auth.is_public_only:
            scope = CacheIsolationScope.AUTHORIZATION_COHORT
        elif ctx.is_public_information:
            scope = CacheIsolationScope.PUBLIC_SHARED
        else:
            return self._deny_both(layer, ("indeterminate_isolation_scope",))

        # 6. Evaluate read_allowed vs write_allowed separately
        read_allowed = True
        write_allowed = True

        # Node 17 explicit veto for final response writes
        if layer == CacheLayer.L6_FINAL_RESPONSE and ctx.node17_eligible is False:
            write_allowed = False
            reasons.append("node17_ineligible")
            reasons.extend(ctx.node17_reason_codes)

        # Unvalidated / incomplete / provider failure: cannot WRITE, though a prior valid entry may still be read
        if ctx.is_provider_failure:
            write_allowed = False
            reasons.append("provider_failure_not_cacheable")
        if ctx.is_incomplete_stream:
            write_allowed = False
            reasons.append("incomplete_stream_not_cacheable")
        if layer == CacheLayer.L6_FINAL_RESPONSE and not ctx.response_validated and not self._config.allow_unvalidated_response_cache:
            write_allowed = False
            reasons.append("unvalidated_response_not_cacheable")

        # L7 Negative retrieval: only confirmed absence (never infrastructure/auth failures)
        if layer == CacheLayer.L7_NEGATIVE_RETRIEVAL and not ctx.is_negative_confirmed_absence:
            write_allowed = False
            reasons.append("unconfirmed_negative_outcome")

        # L1 Embedding: never cache sensitive private content in shared namespaces
        if layer == CacheLayer.L1_EMBEDDING and scope != CacheIsolationScope.PUBLIC_SHARED:
            return self._deny_both(layer, ("embedding_cache_public_only",))

        if not reasons:
            reasons.append("eligible")

        ttl_policy = self._layer_selector.ttl_policy_name(
            layer,
            ctx.information_category,
            ctx.is_context_dependent or bool(request.context_input.referenced_turn_digests),
        )
        return CacheEligibilityDecision(
            read_allowed=read_allowed,
            write_allowed=write_allowed,
            cache_layer=layer,
            isolation_scope=scope,
            reason_codes=tuple(reasons),
            ttl_policy=ttl_policy,
            required_versions=self._layer_selector.required_versions_for(layer),
            requires_revalidation=self._layer_selector.requires_revalidation(layer),
        )

    @staticmethod
    def _deny_both(layer: CacheLayer, reasons: tuple[str, ...]) -> CacheEligibilityDecision:
        return CacheEligibilityDecision(
            read_allowed=False,
            write_allowed=False,
            cache_layer=layer,
            isolation_scope=CacheIsolationScope.NO_CACHE,
            reason_codes=reasons,
            ttl_policy=None,
            required_versions=(),
            requires_revalidation=False,
        )
