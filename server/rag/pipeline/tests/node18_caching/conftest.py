"""Shared factories and helpers for Node 18 caching tests."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional, Sequence, Tuple

from pipeline.caching import (
    AuthorizationContext,
    CacheConfig,
    CacheDependencyVersions,
    CacheEligibilityContext,
    CacheEngine,
    CacheLayer,
    CacheRequest,
    ContextFingerprintInput,
    InMemoryCacheBackend,
    VersionManager,
)


def make_auth(
    *,
    user_id: str = "guest",
    tenant_id: str = "dau",
    role: str = "guest",
    effective_permissions: Sequence[str] = ("public_read",),
    authorized_folders: Sequence[str] = ("academics", "policies"),
    programme_restrictions: Sequence[str] = (),
    entitlement_version: str = "v1",
    server_verified: bool = True,
    is_public_only: bool = True,
) -> AuthorizationContext:
    return AuthorizationContext(
        user_id=user_id,
        tenant_id=tenant_id,
        role=role,
        effective_permissions=frozenset(effective_permissions),
        authorized_folders=frozenset(authorized_folders),
        programme_restrictions=frozenset(programme_restrictions),
        entitlement_version=entitlement_version,
        server_verified=server_verified,
        is_public_only=is_public_only,
    )


def make_ctx(
    standalone_query: str = "What is IE406 grading policy?",
    *,
    resolved_entities: Sequence[str] = ("IE406",),
    referenced_turn_digests: Sequence[str] = (),
    inherited_constraints: Sequence[Tuple[str, str]] = (),
    academic_year: Optional[str] = "2026-27",
    semester: Optional[str] = "Autumn",
    admission_batch: Optional[str] = None,
    programme: Optional[str] = "B.Tech",
    course_offering: Optional[str] = None,
    section: Optional[str] = None,
    requested_attributes: Sequence[str] = ("grading",),
    exclusions: Sequence[str] = (),
    negations: Sequence[str] = (),
    quantifiers: Sequence[str] = (),
    comparison_targets: Sequence[str] = (),
    output_language: str = "en",
    output_format: str = "prose",
    completeness_required: bool = False,
    profile_scope_digest: Optional[str] = None,
    resolved_date: Optional[str] = None,
    timezone_name: str = "Asia/Kolkata",
    producer_bindings: Sequence[Tuple[str, str]] = (),
    producer_evidence_versions: Sequence[str] = (),
    context_reliable: bool = True,
) -> ContextFingerprintInput:
    return ContextFingerprintInput(
        standalone_query=standalone_query,
        resolved_entities=tuple(resolved_entities),
        referenced_turn_digests=tuple(referenced_turn_digests),
        inherited_constraints=tuple(inherited_constraints),
        academic_year=academic_year,
        semester=semester,
        admission_batch=admission_batch,
        programme=programme,
        course_offering=course_offering,
        section=section,
        requested_attributes=tuple(requested_attributes),
        exclusions=tuple(exclusions),
        negations=tuple(negations),
        quantifiers=tuple(quantifiers),
        comparison_targets=tuple(comparison_targets),
        output_language=output_language,
        output_format=output_format,
        completeness_required=completeness_required,
        profile_scope_digest=profile_scope_digest,
        resolved_date=resolved_date,
        timezone_name=timezone_name,
        producer_bindings=tuple(producer_bindings),
        producer_evidence_versions=tuple(producer_evidence_versions),
        context_reliable=context_reliable,
    )


def make_req(
    query: str = "What is IE406 grading policy?",
    *,
    request_id: str = "req_18",
    cache_layer: CacheLayer = CacheLayer.L6_FINAL_RESPONSE,
    operation: str = "answer",
    auth: Optional[AuthorizationContext] = None,
    ctx: Optional[ContextFingerprintInput] = None,
    elig: Optional[CacheEligibilityContext] = None,
    requirement_id: Optional[str] = None,
    allow_stale_fallback: bool = False,
    estimated_llm_calls_saved: int = 1,
    estimated_retrievals_saved: int = 1,
    estimated_tokens_saved: int = 500,
) -> CacheRequest:
    return CacheRequest(
        request_id=request_id,
        cache_layer=cache_layer,
        operation=operation,
        normalized_input=query,
        authorization=auth or make_auth(),
        context_input=ctx or make_ctx(query),
        eligibility_context=elig or CacheEligibilityContext(),
        requirement_id=requirement_id,
        allow_stale_fallback=allow_stale_fallback,
        estimated_llm_calls_saved=estimated_llm_calls_saved,
        estimated_retrievals_saved=estimated_retrievals_saved,
        estimated_tokens_saved=estimated_tokens_saved,
    )


def make_engine(
    *,
    config: Optional[CacheConfig] = None,
    backend: Optional[InMemoryCacheBackend] = None,
    version_manager: Optional[VersionManager] = None,
    live_auth_check=None,
    plan_revalidator=None,
) -> Tuple[CacheEngine, InMemoryCacheBackend, VersionManager]:
    be = backend or InMemoryCacheBackend()
    vm = version_manager or VersionManager()
    eng = CacheEngine(
        config=config or CacheConfig(),
        backend=be,
        version_manager=vm,
        live_auth_check=live_auth_check,
        plan_revalidator=plan_revalidator,
    )
    return eng, be, vm
