"""Shared fixtures and factories for Node 16 FAARE tests."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set
import pytest

from pipeline.fallback import (
    AdaptiveRecoveryEngine,
    DependencyKind,
    ExecutionRecord,
    FailureEvent,
    FailureType,
    OperationKind,
    RecoveryBudgetView,
    RecoveryCheckpoint,
    RecoveryConfig,
    RecoveryInput,
    RequirementSpec,
    SideEffectStatus,
    capture_failure,
)


class FakeInferenceRouter:
    """Minimal router stub matching InferenceRouter circuit-breaker introspection."""

    def __init__(
        self,
        providers: Optional[List[str]] = None,
        tripped: Optional[Set[str]] = None,
    ) -> None:
        self.providers = providers or ["groq", "gemini", "openrouter"]
        self._tripped = tripped or set()

    def is_provider_healthy(self, name: str) -> bool:
        return name not in self._tripped

    def get_available_providers(self) -> List[str]:
        return [p for p in self.providers if p not in self._tripped]


def make_req(
    req_id: str = "req_1",
    text: str = "What are the B.Tech CS graduation requirements?",
    *,
    parent_question_id: Optional[str] = None,
    depends_on: Optional[List[str]] = None,
    dependency_kind: DependencyKind = DependencyKind.MANDATORY,
    authorized: bool = True,
    in_scope: bool = True,
    requires_enumeration: bool = False,
    explicit_entities: Optional[List[str]] = None,
    has_unresolved_pronoun: bool = False,
) -> RequirementSpec:
    deps = depends_on or []
    return RequirementSpec(
        requirement_id=req_id,
        text=text,
        parent_question_id=parent_question_id,
        depends_on=deps,
        dependency_kinds={d: dependency_kind for d in deps},
        authorized=authorized,
        in_scope=in_scope,
        requires_complete_enumeration=requires_enumeration,
        explicit_entities=explicit_entities or [],
        has_unresolved_pronoun=has_unresolved_pronoun,
    )


def make_checkpoint(
    *,
    request_id: str = "req_100",
    thread_id: str = "thr_1",
    user_id: str = "202301001",
    auth_fingerprint: str = "auth_fp_1",
    plan_digest: str = "plan_v1",
    semantic_digest: str = "sem_v1",
    scope_policy_version: str = "v1",
    metadata_version: str = "v1",
    capability_version: str = "v1",
    completed_ids: Optional[List[str]] = None,
    completed_results: Optional[Dict[str, Any]] = None,
    stage: str = "retrieval",
) -> RecoveryCheckpoint:
    c_results = completed_results if completed_results is not None else {"req_1": {"answer": "ok"}}
    c_ids = completed_ids if completed_ids is not None else list(c_results.keys())
    return RecoveryCheckpoint(
        checkpoint_id="ckpt_1",
        stage=stage,
        request_id=request_id,
        thread_id=thread_id,
        user_id=user_id,
        auth_fingerprint=auth_fingerprint,
        plan_digest=plan_digest,
        semantic_digest=semantic_digest,
        scope_policy_version=scope_policy_version,
        metadata_version=metadata_version,
        capability_version=capability_version,
        completed_requirement_ids=c_ids,
        completed_results=c_results,
        retrieval_folders=["academics"],
    )


def make_input(
    *,
    failure_type: FailureType = FailureType.PROVIDER_RATE_LIMIT,
    stage: str = "generation",
    requirements: Optional[List[RequirementSpec]] = None,
    affected_ids: Optional[List[str]] = None,
    checkpoint: Optional[RecoveryCheckpoint] = None,
    execution_records: Optional[List[ExecutionRecord]] = None,
    operation_kind: OperationKind = OperationKind.READ_ONLY,
    side_effect_status: SideEffectStatus = SideEffectStatus.NO_SIDE_EFFECT,
    budget_view: Optional[RecoveryBudgetView] = None,
    raw_model_output: Optional[str] = None,
    expected_json_schema_keys: Optional[List[str]] = None,
    available_folders: Optional[List[str]] = None,
    selected_folders: Optional[List[str]] = None,
    authorized_folders: Optional[Set[str]] = None,
    requires_privacy_tier: bool = False,
    required_capabilities: Optional[Set[str]] = None,
    prior_providers: Optional[List[str]] = None,
    prior_recovery_signatures: Optional[List[str]] = None,
    recovery_transitions_used: int = 0,
    stream_started: bool = False,
    stream_tokens_emitted: int = 0,
    user_query: str = "What are the B.Tech CS graduation requirements?",
    request_id: str = "req_100",
    thread_id: str = "thr_1",
    user_id: str = "202301001",
    auth_fingerprint: str = "auth_fp_1",
    plan_digest: str = "plan_v1",
    semantic_digest: str = "sem_v1",
    scope_policy_version: str = "v1",
    metadata_version: str = "v1",
    capability_version: str = "v1",
) -> RecoveryInput:
    reqs = requirements if requirements is not None else [make_req("req_1")]
    aff = affected_ids if affected_ids is not None else [r.requirement_id for r in reqs]
    fe = capture_failure(
        stage=stage,
        explicit_type=failure_type,
        message=f"Simulated {failure_type.value}",
        affected_requirement_ids=aff,
        operation_kind=operation_kind,
        side_effect_status=side_effect_status,
        prior_providers=prior_providers,
    )
    return RecoveryInput(
        request_id=request_id,
        thread_id=thread_id,
        user_id=user_id,
        auth_fingerprint=auth_fingerprint,
        failure_event=fe,
        requirements=reqs,
        checkpoint=checkpoint,
        execution_records=execution_records or [],
        current_plan_digest=plan_digest,
        current_semantic_digest=semantic_digest,
        scope_policy_version=scope_policy_version,
        metadata_version=metadata_version,
        capability_version=capability_version,
        available_folders=available_folders or ["academics", "policies", "hostel", "admin_only"],
        selected_folders=selected_folders or ["academics"],
        authorized_folders=authorized_folders,
        requires_privacy_tier=requires_privacy_tier,
        required_capabilities=required_capabilities or set(),
        prior_recovery_signatures=prior_recovery_signatures or [],
        recovery_transitions_used=recovery_transitions_used,
        stream_started=stream_started,
        stream_tokens_emitted=stream_tokens_emitted,
        user_query=user_query,
        raw_model_output=raw_model_output,
        expected_json_schema_keys=expected_json_schema_keys or [],
        budget_view=budget_view or RecoveryBudgetView(),
    )


@pytest.fixture
def fake_router() -> FakeInferenceRouter:
    return FakeInferenceRouter()


@pytest.fixture
def default_engine(fake_router: FakeInferenceRouter) -> AdaptiveRecoveryEngine:
    return AdaptiveRecoveryEngine(
        config=RecoveryConfig(),
        inference_router=fake_router,
    )
