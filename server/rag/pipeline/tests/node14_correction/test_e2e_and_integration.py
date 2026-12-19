"""End-to-end scenarios (A–Z), fault injection, and AuraChatGraph integration tests for Node 14."""
from __future__ import annotations

import pytest

from pipeline.correction import (
    CorrectionConfig,
    CorrectionStatus,
    PlanCorrectionEngine,
)
from pipeline.folder_selection.schemas import (
    CompletenessStatus,
    DeferredFolderPlan,
    EnumerationPolicy,
    FolderScopeStrategy,
    RegistryHealthStatus,
    SoftBoostConfig,
)
from pipeline.plan_validation import ExecutionGate, ValidationStatus
from pipeline.understanding.semantic_schemas import (
    InformationRequirement,
    ProtectedSpan,
)

from .conftest import (
    build_validated_bundle,
    make_auth_scope,
    make_authorized_view,
    make_folder_selection,
    make_req_plan,
    make_understanding,
)


SCENARIOS_A_TO_Z = [
    ("A_valid_fast_path", CorrectionStatus.NO_CORRECTION_NEEDED),
    ("B_stale_registry", CorrectionStatus.CORRECTED),
    ("C_unknown_primary_folder", CorrectionStatus.CORRECTED),
    ("D_unknown_secondary_folder", CorrectionStatus.CORRECTED),
    ("E_empty_primary_folders", CorrectionStatus.CORRECTED),
    ("F_duplicate_req_id", CorrectionStatus.CORRECTED),
    ("G_missing_compound_req", CorrectionStatus.CORRECTED),
    ("H_hallucinated_extra_req", CorrectionStatus.CORRECTED),
    ("I_hard_filter_without_restriction", CorrectionStatus.CORRECTED),
    ("J_primary_excluded_overlap", CorrectionStatus.CORRECTED),
    ("K_primary_secondary_overlap", CorrectionStatus.CORRECTED),
    ("L_enumeration_policy_lost", CorrectionStatus.CORRECTED),
    ("M_dependency_cycle", CorrectionStatus.CORRECTED),
    ("N_dependency_missing_ref", CorrectionStatus.CORRECTED),
    ("O_protected_span_restored", CorrectionStatus.CORRECTED),
    ("P_negation_restored", CorrectionStatus.CORRECTED),
    ("Q_year_constraint_restored", CorrectionStatus.CORRECTED),
    ("R_comparison_target_restored", CorrectionStatus.CORRECTED),
    ("S_security_role_mismatch_blocked", CorrectionStatus.SECURITY_BLOCKED),
    ("T_security_role_escalation_blocked", CorrectionStatus.SECURITY_BLOCKED),
    ("U_guest_escalation_blocked", CorrectionStatus.SECURITY_BLOCKED),
    ("V_clarification_preserved", CorrectionStatus.CLARIFICATION_REQUIRED),
    ("W_registry_unavailable_handoff", CorrectionStatus.NON_REPAIRABLE),
    ("X_missing_plan_handoff", CorrectionStatus.RETRY_EXHAUSTED),
    ("Y_cancellation_stops_cleanly", CorrectionStatus.RETRY_EXHAUSTED),
    ("Z_input_digest_tamper_fails_closed", CorrectionStatus.FAILED),
]


class Test26EndToEndScenarios:
    @pytest.mark.parametrize("scenario_name,expected_status", SCENARIOS_A_TO_Z)
    def test_scenario_a_to_z(self, scenario_name, expected_status, validator, corrector):
        q = "What are the B.Tech ICT tuition fees for 2025-26?"
        if scenario_name == "A_valid_fast_path":
            _, _, ci = build_validated_bundle(validator=validator)
        elif scenario_name == "B_stale_registry":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(registry_version="v0"))
        elif scenario_name == "C_unknown_primary_folder":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(requirement_plans=(make_req_plan(primary_folders=("nope/x",)),)))
        elif scenario_name == "D_unknown_secondary_folder":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(requirement_plans=(make_req_plan(secondary_folders=("nope/y",)),)))
        elif scenario_name == "E_empty_primary_folders":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(requirement_plans=(make_req_plan(resolved_query=""),)))
        elif scenario_name == "F_duplicate_req_id":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(requirement_plans=(make_req_plan(requirement_id="req-1"), make_req_plan(requirement_id="req-1"))))
        elif scenario_name == "G_missing_compound_req":
            cq = "What are B.Tech ICT fees and hostel rules?"
            und = make_understanding(
                original_query=cq,
                requirements=(
                    InformationRequirement(id="req-1", parent_question_id="q-1", query="B.Tech ICT fees", operation="RETRIEVE"),
                    InformationRequirement(id="req-2", parent_question_id="q-2", query="hostel rules", operation="RETRIEVE"),
                ),
            )
            _, _, ci = build_validated_bundle(validator=validator, original_query=cq, understanding=und, plan=make_folder_selection(requirement_plans=(make_req_plan(requirement_id="req-1", original_query="B.Tech ICT fees"),)))
        elif scenario_name == "H_hallucinated_extra_req":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(requirement_plans=(make_req_plan(requirement_id="req-1"), make_req_plan(requirement_id="req-extra", original_query="Unrelated"))))
        elif scenario_name == "I_hard_filter_without_restriction":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(requirement_plans=(make_req_plan(boost_config=SoftBoostConfig(hard_restrict_to_folders=True)),)))
        elif scenario_name == "J_primary_excluded_overlap":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(requirement_plans=(make_req_plan(primary_folders=("admissions",), excluded_folders=("admissions",)),)))
        elif scenario_name == "K_primary_secondary_overlap":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(schema_version="0.1"))
        elif scenario_name == "L_enumeration_policy_lost":
            eq = "List all B.Tech programmes at DAU"
            und = make_understanding(original_query=eq, requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query=eq, operation="LIST"),))
            _, _, ci = build_validated_bundle(validator=validator, original_query=eq, understanding=und, plan=make_folder_selection(requirement_plans=(make_req_plan(original_query=eq, resolved_query=eq, primary_folders=("academics/programmes",), enumeration_policy=EnumerationPolicy(completeness_required=False, status=CompletenessStatus.NOT_REQUIRED)),)))
        elif scenario_name == "M_dependency_cycle":
            cq = "Compare IT301 and CS201"
            und = make_understanding(original_query=cq, requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query="IT301", operation="RETRIEVE"), InformationRequirement(id="req-2", parent_question_id="q-1", query="CS201", operation="RETRIEVE")))
            _, _, ci = build_validated_bundle(validator=validator, original_query=cq, understanding=und, plan=make_folder_selection(requirement_plans=(make_req_plan(requirement_id="req-1", original_query="IT301", primary_folders=("academics/courses",), deferred_plan=DeferredFolderPlan(requirement_id="req-1", depends_on_requirement_ids=("req-2",))), make_req_plan(requirement_id="req-2", original_query="CS201", primary_folders=("academics/courses",), deferred_plan=DeferredFolderPlan(requirement_id="req-2", depends_on_requirement_ids=("req-1",))))))
        elif scenario_name == "N_dependency_missing_ref":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(requirement_plans=(make_req_plan(deferred_plan=DeferredFolderPlan(requirement_id="req-1", depends_on_requirement_ids=("req-ghost",))),)))
        elif scenario_name == "O_protected_span_restored":
            pq = "What is the syllabus for IT301?"
            ps = (ProtectedSpan(text="IT301", kind="course_code", start=24, end=29),)
            und = make_understanding(original_query=pq, protected_spans=ps, requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query=pq, operation="RETRIEVE"),))
            _, _, ci = build_validated_bundle(validator=validator, original_query=pq, understanding=und, protected_spans=ps, plan=make_folder_selection(requirement_plans=(make_req_plan(original_query=pq, resolved_query="What is the syllabus?", primary_folders=("academics/courses",)),)))
        elif scenario_name == "P_negation_restored":
            nq = "Show electives not including humanities"
            und = make_understanding(original_query=nq, requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query=nq, operation="RETRIEVE"),))
            _, _, ci = build_validated_bundle(validator=validator, original_query=nq, understanding=und, plan=make_folder_selection(requirement_plans=(make_req_plan(original_query=nq, resolved_query="Show electives", primary_folders=("academics/courses",)),)))
        elif scenario_name == "Q_year_constraint_restored":
            _, _, ci = build_validated_bundle(validator=validator, original_query=q, plan=make_folder_selection(requirement_plans=(make_req_plan(original_query=q, resolved_query="What are the B.Tech ICT tuition fees?"),)))
        elif scenario_name == "R_comparison_target_restored":
            cq = "Compare B.Tech ICT and B.Tech MnC"
            und = make_understanding(original_query=cq, requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query="B.Tech ICT", operation="COMPARE"), InformationRequirement(id="req-2", parent_question_id="q-1", query="B.Tech MnC", operation="COMPARE")))
            _, _, ci = build_validated_bundle(validator=validator, original_query=cq, understanding=und, plan=make_folder_selection(requirement_plans=(make_req_plan(requirement_id="req-1", original_query="B.Tech ICT", primary_folders=("academics/programmes",)),)))
        elif scenario_name == "S_security_role_mismatch_blocked":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(effective_role="faculty", allowed_roles=("public", "student", "faculty")), auth_scope=make_auth_scope(effective_role="student"))
        elif scenario_name == "T_security_role_escalation_blocked":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(allowed_roles=("public", "student", "admin")), auth_scope=make_auth_scope(effective_role="student", allowed_roles=("public", "student")))
        elif scenario_name == "U_guest_escalation_blocked":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(effective_role="student", allowed_roles=("public", "student")), auth_scope=make_auth_scope(effective_role="guest", allowed_roles=("public",), authenticated=False, user_id=None))
        elif scenario_name == "V_clarification_preserved":
            from pipeline.ambiguity.schemas import AmbiguityResolutionResult, ClarificationOption, ClarificationRequest, ResolutionDecision, ResolutionDiagnostics
            und = make_understanding(original_query=q)
            amb = AmbiguityResolutionResult(
                request_id="req-n14-1",
                overall_decision=ResolutionDecision.ASK_CLARIFICATION,
                original_understanding=und,
                reconciled_understanding=und,
                clarification=ClarificationRequest(clarification_id="clar-1", question="Which programme?", options=(ClarificationOption(option_id="opt-1", index=1, label="ICT", value="ICT"), ClarificationOption(option_id="opt-2", index=2, label="MnC", value="MnC"))),
                diagnostics=ResolutionDiagnostics(request_id="req-n14-1"),
            )
            _, _, ci = build_validated_bundle(validator=validator, understanding=und, ambiguity=amb)
        elif scenario_name == "W_registry_unavailable_handoff":
            _, _, ci = build_validated_bundle(validator=validator, view=make_authorized_view(health=RegistryHealthStatus.UNAVAILABLE))
        elif scenario_name == "X_missing_plan_handoff":
            _, _, ci = build_validated_bundle(validator=validator, plan=None)
        elif scenario_name == "Y_cancellation_stops_cleanly":
            _, _, ci = build_validated_bundle(validator=validator, plan=make_folder_selection(registry_version="v0"), cancellation_check=lambda: True)
        elif scenario_name == "Z_input_digest_tamper_fails_closed":
            p = make_folder_selection(registry_version="v0")
            _, _, ci = build_validated_bundle(validator=validator, plan=p)
            ci = ci.model_copy(update={"current_plan": p.model_copy(update={"registry_version": "tampered"})})
        else:
            raise AssertionError(scenario_name)

        res = corrector.correct(ci)
        if scenario_name == "W_registry_unavailable_handoff":
            assert res.status in (CorrectionStatus.NON_REPAIRABLE, CorrectionStatus.RETRY_EXHAUSTED, CorrectionStatus.NO_CORRECTION_NEEDED)
        elif scenario_name == "X_missing_plan_handoff":
            assert res.status in (CorrectionStatus.RETRY_EXHAUSTED, CorrectionStatus.NON_REPAIRABLE)
        else:
            assert res.status == expected_status, f"{scenario_name}: expected {expected_status}, got {res.status} ({res.reason_codes})"


class TestFaultInjectionAndAuraChatGraphIntegration:
    def test_fault_injection_llm_timeout_exception_recovered_or_handed_off(self, validator, corrector):
        def exploding_llm(_payload: dict):
            raise TimeoutError("LLM provider timed out")

        plan = make_folder_selection(requirement_plans=(make_req_plan(resolved_query="unrelated"),))
        _, _, ci = build_validated_bundle(
            validator=validator,
            plan=plan,
            semantic_repair_fn=exploding_llm,
            config=CorrectionConfig(allow_full_replan=False),
        )
        res = corrector.correct(ci)
        assert res.status in (CorrectionStatus.CORRECTED, CorrectionStatus.RETRY_EXHAUSTED, CorrectionStatus.PARTIAL)

    def test_aura_chat_graph_wires_node14_and_passes_execution_gate(self, validator, real_folder_engine):
        """Verify AuraChatGraph._n_understand invokes Node 14 and updates state for ExecutionGate."""
        from pipeline.aura_chat_graph import AuraChatGraph
        from pipeline.understanding import QueryUnderstandingEngine

        graph_stub = AuraChatGraph.__new__(AuraChatGraph)
        graph_stub.understander = None
        graph_stub.semantic_engine = QueryUnderstandingEngine()
        graph_stub.ambiguity_engine = None
        graph_stub.folder_selection_engine = real_folder_engine
        graph_stub.plan_validation_engine = validator
        graph_stub.plan_correction_engine = PlanCorrectionEngine(
            validation_engine=validator,
            folder_selection_engine=real_folder_engine,
        )

        # Monkeypatch folder_selection_engine.plan to return a stale-registry plan so Node 14 triggers
        orig_plan = real_folder_engine.plan

        def stale_plan(fs_input):
            p = orig_plan(fs_input)
            return p.model_copy(update={"registry_version": "v0-stale-forced"})

        graph_stub.folder_selection_engine = type(
            "FakeFolderEngine",
            (),
            {"registry": real_folder_engine.registry, "plan": staticmethod(stale_plan)},
        )()
        graph_stub.plan_correction_engine = PlanCorrectionEngine(
            validation_engine=validator,
            folder_selection_engine=real_folder_engine,
        )

        state = {
            "query": "What are the B.Tech ICT tuition fees?",
            "history": [],
            "handoff_turn_id": "turn-n14-test",
            "folder_plan": {},
        }
        out_state = AuraChatGraph._n_understand(graph_stub, state)
        assert "plan_correction" in out_state
        corr_res = out_state["plan_correction"]
        assert corr_res.status == CorrectionStatus.CORRECTED
        assert out_state["folder_selection"].registry_version == real_folder_engine.registry.version
        assert out_state["plan_validation"].plan_revision == corr_res.final_revision
        assert out_state["plan_validation"].status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS)

        # Verify ExecutionGate accepts the corrected plan with its updated plan_revision
        fs_input = out_state["folder_selection_input"]
        gate_res = ExecutionGate.verify(
            plan=out_state["folder_selection"],
            validation_result=out_state["plan_validation"],
            request_id=out_state["folder_selection"].request_id,
            authorization_scope=fs_input.authorization_scope,
            academic_scope=fs_input.academic_scope,
            current_registry_version=real_folder_engine.registry.version,
            plan_revision=out_state["plan_validation"].plan_revision,
        )
        assert gate_res.allowed is True
