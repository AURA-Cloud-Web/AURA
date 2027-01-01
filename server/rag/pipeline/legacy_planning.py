"""Compatibility path for non-unified planning. Keep unified validation in execution_handoff."""
import threading

from pipeline.generation.answer_generator import log_soft_failure
from pipeline.guardrails.query_guardrail import OFF_TOPIC_RESPONSE, SAFETY_DENIAL_RESPONSE, Verdict


class _UnderstandingEngines:
    """Nodes 7-15, built on first use.

    Two of them read the whole corpus again, which doubles startup memory past
    a 512 MB server. Only the separate (non-unified) planning route runs them.
    """

    NAMES = frozenset({
        "semantic_engine", "ambiguity_engine", "folder_selection_engine",
        "plan_validation_engine", "plan_correction_engine", "scope_recheck_engine",
    })

    def __init__(self):
        self._lock, self._built = threading.Lock(), None

    def get(self, name):
        with self._lock:
            if self._built is None:
                self._built = self._build()
            return self._built[name]

    @staticmethod
    def _build():
        from pipeline.ambiguity import AmbiguityResolutionEngine
        from pipeline.correction import PlanCorrectionEngine
        from pipeline.folder_selection import FolderSelectionEngine
        from pipeline.plan_validation import PlanValidationEngine
        from pipeline.scope_recheck import ScopeRecheckEngine
        from pipeline.understanding import QueryUnderstandingEngine

        semantic = QueryUnderstandingEngine()
        index = getattr(getattr(semantic, "node10", None), "index", None)
        folders, validation = FolderSelectionEngine(entity_index=index), PlanValidationEngine()
        return {
            "semantic_engine": semantic,
            "ambiguity_engine": AmbiguityResolutionEngine(entity_index=index),
            "folder_selection_engine": folders,
            "plan_validation_engine": validation,
            "plan_correction_engine": PlanCorrectionEngine(
                validation_engine=validation, folder_selection_engine=folders),
            "scope_recheck_engine": ScopeRecheckEngine(validation_engine=validation),
        }


def finish_legacy_plan(self, state, query, sem_result, u_input):
    """Run legacy folder selection through recovery. Return state only on an early exit."""
    fs_input = None
    pv_input = None
    auth_view = None
    folder_engine = getattr(self, "folder_selection_engine", None)
    if folder_engine is not None:
        try:
            from pipeline.folder_selection import build_folder_selection_input

            fs_input = build_folder_selection_input(
                request_id=str(getattr(sem_result, "request_id", None) or state.get("handoff_turn_id") or "req"),
                turn_id=str(state.get("handoff_turn_id") or ""),
                original_query=query,
                ambiguity_result=state.get("ambiguity_resolution"),
                understanding_result=sem_result,
                request_context=state.get("request_context"),
                identity=state.get("identity"),
                academic_scope=state.get("academic_scope"),
                domain_route_hint=str((state.get("folder_plan") or {}).get("intent") or "public_rag"),
            )
            state["folder_selection_input"] = fs_input
            state["folder_selection"] = folder_engine.plan(fs_input)
            plan_validator = getattr(self, "plan_validation_engine", None)
            if plan_validator is not None:
                try:
                    from pipeline.plan_validation import (
                        ValidationStatus,
                        build_plan_validation_input,
                    )

                    auth_view = folder_engine.registry.get_authorized_view(
                        effective_role=fs_input.authorization_scope.effective_role,
                        allowed_roles=fs_input.authorization_scope.allowed_roles,
                    )
                    pv_input = build_plan_validation_input(
                        request_id=fs_input.request_id,
                        turn_id=fs_input.turn_id,
                        original_query=query,
                        folder_selection=state["folder_selection"],
                        authorization_scope=fs_input.authorization_scope,
                        understanding_result=sem_result,
                        ambiguity_result=state.get("ambiguity_resolution"),
                        authorized_folder_view=auth_view,
                        current_registry_version=folder_engine.registry.version,
                        academic_scope=fs_input.academic_scope,
                        compound_result=u_input.compound_result,
                        intent_result=u_input.intent_result,
                        precheck_result=u_input.precheck_result,
                        protected_spans=u_input.protected_spans,
                        selected_history=u_input.selected_history,
                        language_hint=getattr(u_input, "language_hint", "en"),
                        detected_scripts=getattr(
                            u_input, "detected_scripts", frozenset({"latin"})
                        ),
                    )
                    pv_result = plan_validator.validate(pv_input)
                    state["plan_validation"] = pv_result
                    plan_corrector = getattr(self, "plan_correction_engine", None)
                    if (
                        plan_corrector is not None
                        and pv_result.status
                        not in (
                            ValidationStatus.VALID,
                            ValidationStatus.VALID_WITH_WARNINGS,
                        )
                    ):
                        try:
                            from pipeline.correction import (
                                CorrectionStatus,
                                build_correction_input,
                            )

                            corr_input = build_correction_input(
                                request_id=fs_input.request_id,
                                original_query=query,
                                current_plan=state["folder_selection"],
                                validation_result=pv_result,
                                validation_input=pv_input,
                                folder_selection_input=fs_input,
                                authorization_scope=fs_input.authorization_scope,
                                academic_scope=fs_input.academic_scope,
                                current_registry_version=folder_engine.registry.version,
                            )
                            corr_res = plan_corrector.correct(corr_input)
                            state["plan_correction"] = corr_res
                            if corr_res.node16_handoff is not None:
                                state["node16_handoff"] = corr_res.node16_handoff
                            if (
                                corr_res.status
                                in (
                                    CorrectionStatus.CORRECTED,
                                    CorrectionStatus.PARTIAL,
                                )
                                and corr_res.corrected_plan is not None
                            ):
                                state["folder_selection"] = corr_res.corrected_plan
                                state["plan_validation"] = corr_res.final_validation
                                pv_result = corr_res.final_validation
                            elif corr_res.status == CorrectionStatus.CLARIFICATION_REQUIRED:
                                state["result"] = {
                                    "answer": (
                                        corr_res.clarification_questions[0]
                                        if corr_res.clarification_questions
                                        else "Could you clarify your question so I can build a valid retrieval plan?"
                                    ),
                                    "sources": [],
                                    "status": "needs_clarification",
                                    "needs_clarification": True,
                                    "failure_stage": "plan_correction",
                                    "failure_reason": (
                                        corr_res.reason_codes[0]
                                        if corr_res.reason_codes
                                        else "PLAN_CORRECTION_CLARIFICATION"
                                    ),
                                }
                                return state
                        except Exception as corr_exc:
                            log_soft_failure(
                                "AURA-NODE14-001",
                                "plan_correction",
                                exc=corr_exc,
                                degraded_to="fallback_retrieval",
                            )
                    if pv_result.status == ValidationStatus.SECURITY_BLOCKED:
                        state["result"] = {
                            "answer": "I cannot execute that retrieval plan because it violates access or privacy boundaries.",
                            "sources": [],
                            "is_personal_data": False,
                            "is_guardrail": True,
                            "is_refusal": True,
                            "status": "flagged",
                            "failure_stage": "plan_validation",
                            "failure_reason": (
                                pv_result.reason_codes[0]
                                if pv_result.reason_codes
                                else "SECURITY_BLOCKED"
                            ),
                        }
                        state["is_guardrail"] = True
                        return state
                except Exception as pv_exc:
                    log_soft_failure(
                        "AURA-NODE13-001",
                        "plan_validation",
                        exc=pv_exc,
                        degraded_to="fallback_retrieval",
                    )
        except Exception as fs_exc:
            log_soft_failure(
                "AURA-NODE12-001",
                "folder_selection",
                exc=fs_exc,
                degraded_to="broad_authorized",
            )
    scope_engine = getattr(self, "scope_recheck_engine", None)
    if scope_engine is not None:
        try:
            from pipeline.scope_recheck import (
                OverallScopeStatus,
                build_scope_recheck_input,
            )

            sr_input = build_scope_recheck_input(
                request_id=str(
                    getattr(sem_result, "request_id", None)
                    or state.get("handoff_turn_id")
                    or "req"
                ),
                turn_id=str(state.get("handoff_turn_id") or ""),
                original_query=query,
                initial_guardrail_verdict=state.get("safety_verdict"),
                understanding_result=sem_result,
                ambiguity_result=state.get("ambiguity_resolution"),
                folder_selection=state.get("folder_selection"),
                plan_validation=state.get("plan_validation"),
                plan_validation_input=pv_input,
                plan_correction=state.get("plan_correction"),
                precheck_result=u_input.precheck_result,
                authorization_scope=getattr(fs_input, "authorization_scope", None),
                academic_scope=(
                    getattr(fs_input, "academic_scope", None)
                    or state.get("academic_scope")
                ),
                authorized_folder_view=auth_view,
                selected_history=u_input.selected_history,
                followup_type=str(state.get("followup_type") or "new"),
                language_hint=getattr(u_input, "language_hint", "en"),
                detected_scripts=getattr(
                    u_input, "detected_scripts", frozenset({"latin"})
                ),
                protected_spans=u_input.protected_spans,
            )
            sr_result = scope_engine.recheck(sr_input)
            state["scope_recheck_result"] = sr_result
            state["response_directives"] = list(sr_result.response_directives)
            if sr_result.node16_handoff is not None and state.get("node16_handoff") is None:
                state["node16_handoff"] = sr_result.node16_handoff
            if (
                sr_result.projection.projected
                and sr_result.projection.projected_plan is not None
            ):
                state["folder_selection"] = sr_result.projection.projected_plan
                if sr_result.projection.projected_validation is not None:
                    state["plan_validation"] = sr_result.projection.projected_validation
            if sr_result.overall_status == OverallScopeStatus.BLOCKED_SECURITY:
                state["result"] = {
                    "answer": SAFETY_DENIAL_RESPONSE,
                    "sources": [],
                    "is_personal_data": False,
                    "is_guardrail": True,
                    "is_refusal": True,
                    "status": "flagged",
                    "failure_stage": "scope_recheck",
                    "failure_reason": (
                        sr_result.reason_codes[0]
                        if sr_result.reason_codes
                        else "BLOCKED_SECURITY"
                    ),
                }
                state["is_guardrail"] = True
                return state
            if sr_result.overall_status == OverallScopeStatus.ALL_OUT_OF_SCOPE:
                state["result"] = {
                    "answer": OFF_TOPIC_RESPONSE,
                    "sources": [],
                    "is_personal_data": False,
                    "is_guardrail": True,
                    "status": "flagged",
                    "failure_stage": "scope_recheck",
                    "failure_reason": "OFF_TOPIC",
                }
                state["is_guardrail"] = True
                return state
            if sr_result.overall_status == OverallScopeStatus.PARTIAL_IN_SCOPE:
                for directive in sr_result.response_directives:
                    if getattr(getattr(directive, "kind", None), "value", "") == "answer_approved_subset":
                        continue
                    notice = (getattr(directive, "safe_user_notice", "") or "").strip()
                    if notice and notice not in state["prefix_parts"]:
                        state["prefix_parts"].append(notice)
                state["safety_verdict"] = Verdict.SAFE
            elif sr_result.overall_status == OverallScopeStatus.ALL_IN_SCOPE and state.get("scope_recheck"):
                state["safety_verdict"] = Verdict.SAFE
        except Exception as sr_exc:
            log_soft_failure(
                "AURA-NODE15-001",
                "scope_recheck",
                exc=sr_exc,
                degraded_to="legacy_scope_recheck",
            )
    if state.get("node16_handoff") is not None and state.get("result") is None:
        try:
            recovery = getattr(self, "recovery_engine", None)
            if recovery is None:
                return None
            from pipeline.fallback import build_recovery_input
            rec_in = build_recovery_input(
                state=state,
                stage="understand",
                handoff=state.get("node16_handoff"),
            )
            rec_res = recovery.recover(rec_in)
            state["recovery_result"] = rec_res
            state["cache_eligibility"] = rec_res.cache_eligibility.value
            notice = (rec_res.response_directive.user_safe_notice or "").strip()
            if rec_res.status.value in {
                "clarification_required",
                "confirmation_required",
                "policy_blocked",
                "reconciliation_pending",
                "terminal_failure",
                "cancelled",
            }:
                state["result"] = {
                    "answer": notice or "I couldn't safely complete that request. Please try again.",
                    "sources": [],
                    "is_personal_data": False,
                    "status": "flagged" if rec_res.status.value in {"clarification_required", "confirmation_required", "policy_blocked"} else "failed",
                    "failure_stage": "node16_recovery",
                    "failure_reason": rec_res.status.value.upper(),
                    "recovery_status": rec_res.status.value,
                    "cache_eligibility": rec_res.cache_eligibility.value,
                    "needs_clarification": rec_res.status.value == "clarification_required",
                    "is_guardrail": rec_res.status.value == "policy_blocked",
                    "is_refusal": rec_res.status.value == "policy_blocked",
                }
                return state
            elif notice and notice not in state["prefix_parts"]:
                state["prefix_parts"].append(notice)
        except Exception as rec_exc:
            log_soft_failure(
                "AURA-NODE16-001",
                "node16_recovery",
                exc=rec_exc,
                degraded_to="legacy_understand_continuation",
            )
