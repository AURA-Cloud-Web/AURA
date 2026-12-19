"""All 20 mandatory end-to-end Cases A-T executed through AmbiguityResolutionEngine."""
from __future__ import annotations

from pipeline.ambiguity import (
    AmbiguityResolutionEngine,
    ContinuationAction,
    PendingClarificationStore,
    RequirementStatus,
    ResolutionBudget,
    ResolutionDecision,
)
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AmbiguityRecord,
    AuthorizationScope,
    DependencyEdge,
    EntityMention,
    HistoryMessage,
    InformationRequirement,
    OutputVariable,
    ReferenceBinding,
    RequestedAttribute,
    ResolutionStatus,
    VariableBinding,
)

from .conftest import make_input, make_understanding


class TestMandatoryE2ECasesAT:
    def test_case_a_unique_faculty_initials_auto_resolves(self, engine, initials_choices):
        und = make_understanding(
            "What is PM's office?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="PM", normalized_form="PM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        res = engine.resolve(make_input(und, faculty_initials_choices=initials_choices))
        assert res.overall_decision == ResolutionDecision.AUTO_RESOLVE
        assert "Prasenjit Majumder" in res.reconciled_understanding.rewrite.standalone_query
        assert res.diagnostics.llm_calls == 0

    def test_case_b_colliding_faculty_initials_asks_clarification(self, engine, initials_choices):
        und = make_understanding(
            "What is AM's office?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        res = engine.resolve(make_input(und, faculty_initials_choices=initials_choices))
        assert res.overall_decision == ResolutionDecision.ASK_CLARIFICATION
        assert res.clarification is not None
        labels = {o.label for o in res.clarification.options}
        assert "Amit Mankodi" in labels and "Arpit Mehta" in labels

    def test_case_c_colliding_faculty_initials_disambiguated_by_history(self, engine, initials_choices):
        und = make_understanding(
            "What is AM's office?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        inp = make_input(
            und,
            faculty_initials_choices=initials_choices,
            selected_history=(
                HistoryMessage(turn_id="T1", turn_index=0, role="user", content="Tell me about Amit Mankodi"),
            ),
        )
        res = engine.resolve(inp)
        assert res.overall_decision in (ResolutionDecision.AUTO_RESOLVE, ResolutionDecision.ASSUME_WITH_DISCLOSURE)
        assert "Amit Mankodi" in res.reconciled_understanding.rewrite.standalone_query

    def test_case_d_course_abbreviation_ml_filtered_by_verified_btech_scope(self, engine):
        und = make_understanding(
            "What is the ML syllabus?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="ML", normalized_form="ML",
                    entity_type="COURSE", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        inp = make_input(
            und,
            academic_scope=AcademicScopeSnapshot(programme_id="B.Tech ICT", server_verified=True),
        )
        res = engine.resolve(inp)
        assert res.overall_decision in (ResolutionDecision.AUTO_RESOLVE, ResolutionDecision.ASSUME_WITH_DISCLOSURE)
        assert "IT441" in res.reconciled_understanding.rewrite.standalone_query

    def test_case_e_multi_offering_course_non_material_credits_proceeds_unchanged(self, engine):
        und = make_understanding(
            "How many credits is IT227?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="IT227", normalized_form="IT227",
                    entity_type="COURSE", canonical_id="IT227",
                    resolution_status=ResolutionStatus.RESOLVED, offering_ambiguous=True,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
            requested_attributes=(
                RequestedAttribute(
                    attribute_id="A1", name="credits", surface_form="credits",
                    target_entity_ids=("E1",), subquery_refs=("R1",), parent_question_refs=("Q1",),
                ),
            ),
        )
        res = engine.resolve(make_input(und))
        assert res.overall_decision == ResolutionDecision.PROCEED_UNCHANGED

    def test_case_f_multi_offering_course_material_syllabus_preserves_multiple(self, engine):
        und = make_understanding(
            "What is the syllabus for IT227?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="IT227", normalized_form="IT227",
                    entity_type="COURSE", canonical_id="IT227",
                    resolution_status=ResolutionStatus.RESOLVED, offering_ambiguous=True,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
            requested_attributes=(
                RequestedAttribute(
                    attribute_id="A1", name="syllabus", surface_form="syllabus",
                    target_entity_ids=("E1",), subquery_refs=("R1",), parent_question_refs=("Q1",),
                ),
            ),
        )
        res = engine.resolve(make_input(und))
        assert res.overall_decision == ResolutionDecision.PRESERVE_MULTIPLE
        assert len(res.resolutions[0].preserved_candidates) == 2

    def test_case_g_joint_faculty_and_course_offering_resolution(self, engine, initials_choices):
        und = make_understanding(
            "What is AM's syllabus for IT227?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
                EntityMention(
                    id="E2", surface_form="IT227", normalized_form="IT227",
                    entity_type="COURSE", canonical_id="IT227",
                    resolution_status=ResolutionStatus.RESOLVED, offering_ambiguous=True,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        res = engine.resolve(make_input(und, faculty_initials_choices=initials_choices))
        assert res.overall_decision in (ResolutionDecision.AUTO_RESOLVE, ResolutionDecision.ASSUME_WITH_DISCLOSURE)
        assert "Amit Mankodi" in res.reconciled_understanding.rewrite.standalone_query

    def test_case_h_high_risk_policy_version_asks_clarification(self, engine):
        und = make_understanding(
            "What is the attendance policy penalty?",
            ambiguities=(
                AmbiguityRecord(
                    ambiguity_id="AMB_POL", stage="node10", kind="policy_version",
                    mention="attendance policy",
                    candidates=("Academic Regulations 2024", "Academic Regulations 2026"),
                    parent_question_id="Q1", subquery_id="R1",
                ),
            ),
        )
        res = engine.resolve(make_input(und))
        assert res.overall_decision == ResolutionDecision.ASK_CLARIFICATION
        assert res.clarification is not None

    def test_case_i_compound_query_partial_continue(self, engine, initials_choices):
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="What are the library hours?")
        r2 = InformationRequirement(id="R2", parent_question_id="Q2", query="What is AM's office?")
        und = make_understanding(
            "What are the library hours and what is AM's office?",
            requirements=(r1, r2),
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q2",), subquery_refs=("R2",),
                ),
            ),
        )
        res = engine.resolve(make_input(und, faculty_initials_choices=initials_choices))
        assert res.overall_decision == ResolutionDecision.PARTIAL_CONTINUE
        assert "R1" in res.ready_requirement_ids
        assert "R2" in res.blocked_requirement_ids
        assert res.clarification is not None

    def test_case_j_multihop_dag_deferred_retrieval_dependency(self, engine):
        r1 = InformationRequirement(
            id="R1", parent_question_id="Q1", query="Who teaches CS201?", operation="IDENTIFY",
            produces=(OutputVariable(name="instructor"),),
        )
        r2 = InformationRequirement(
            id="R2", parent_question_id="Q1", query="What is $R1.instructor's office?", operation="RETRIEVE",
            depends_on=("R1",),
            bindings=(VariableBinding(target_field="subject", producer_requirement_id="R1", variable_name="instructor"),),
        )
        und = make_understanding(
            "What is the office of the professor who teaches CS201?",
            requirements=(r1, r2),
            dependency_edges=(DependencyEdge(source_id="R1", target_id="R2"),),
            mentions=(
                EntityMention(
                    id="E1", surface_form="$R1.instructor", normalized_form="$R1.instructor",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.DEFERRED,
                    parent_question_refs=("Q1",), subquery_refs=("R2",),
                ),
            ),
        )
        res = engine.resolve(make_input(und))
        assert res.overall_decision == ResolutionDecision.DEFER_TO_RETRIEVAL
        assert "R2" in res.ready_requirement_ids

    def test_case_k_multihop_blocked_upstream_propagates_blocked_by_dependency(self, engine, initials_choices):
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="Who is AM?", operation="IDENTIFY")
        r2 = InformationRequirement(id="R2", parent_question_id="Q1", query="What courses does $R1 teach?", depends_on=("R1",))
        und = make_understanding(
            "What courses does AM teach?",
            requirements=(r1, r2),
            dependency_edges=(DependencyEdge(source_id="R1", target_id="R2"),),
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        res = engine.resolve(make_input(und, faculty_initials_choices=initials_choices))
        assert res.overall_decision == ResolutionDecision.ASK_CLARIFICATION
        status_map = {r.requirement_id: r.status for r in res.requirement_resolutions}
        assert status_map["R1"] == RequirementStatus.BLOCKED_BY_AMBIGUITY
        assert status_map["R2"] == RequirementStatus.BLOCKED_BY_DEPENDENCY

    def test_case_l_unknown_entity_defers_to_retrieval(self, engine):
        und = make_understanding(
            "Tell me about Prof. Zyxwvut",
            mentions=(
                EntityMention(
                    id="E1", surface_form="Prof. Zyxwvut", normalized_form="zyxwvut",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.UNRESOLVED,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
            unknown_mention_ids=("E1",),
        )
        res = engine.resolve(make_input(und))
        assert res.overall_decision == ResolutionDecision.DEFER_TO_RETRIEVAL

    def test_case_m_conflicting_context_asks_clarification(self, engine):
        und = make_understanding(
            "What are the graduation credits?",
            ambiguities=(
                AmbiguityRecord(
                    ambiguity_id="AMB_CONF", stage="node7", kind="conflicting_context",
                    mention="programme", candidates=("B.Tech ICT", "M.Tech ICT"),
                    parent_question_id="Q1", subquery_id="R1",
                ),
            ),
        )
        res = engine.resolve(make_input(und))
        assert res.overall_decision == ResolutionDecision.ASK_CLARIFICATION

    def test_case_n_unresolved_pronoun_without_antecedent_asks_clarification(self, engine):
        und = make_understanding(
            "What is his email?",
            unresolved_references=(
                ReferenceBinding(
                    reference_id="REF1", mention="his", reference_kind="pronoun",
                    expected_entity_type="FACULTY", status=ResolutionStatus.UNRESOLVED,
                    parent_question_id="Q1",
                ),
            ),
        )
        res = engine.resolve(make_input(und))
        assert res.overall_decision == ResolutionDecision.ASK_CLARIFICATION

    def test_case_o_multilingual_gujarati_clarification(self, engine, initials_choices):
        und = make_understanding(
            "AM ની ઓફિસ ક્યાં છે?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        res = engine.resolve(make_input(und, faculty_initials_choices=initials_choices))
        assert res.overall_decision == ResolutionDecision.ASK_CLARIFICATION
        assert res.clarification is not None
        assert res.clarification.language == "gu"

    def test_case_p_stateful_continuation_roundtrip(self, sample_entity_index, initials_choices):
        store = PendingClarificationStore()
        eng = AmbiguityResolutionEngine(entity_index=sample_entity_index, clarification_store=store)
        # Turn 1: Ambiguous "AM" -> ASK_CLARIFICATION + stored pending state
        und1 = make_understanding(
            "What is AM's office?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        r1 = eng.resolve(make_input(und1, faculty_initials_choices=initials_choices))
        assert r1.overall_decision == ResolutionDecision.ASK_CLARIFICATION
        assert r1.pending_clarification is not None

        # Turn 2: User replies "1" -> RESOLVED_SINGLE -> AUTO_RESOLVE with chosen faculty
        und2 = make_understanding("1", request_id="req_test_2")
        r2 = eng.resolve(make_input(und2))
        assert r2.continuation is not None
        assert r2.continuation.action == ContinuationAction.RESOLVED_SINGLE
        assert r2.overall_decision == ResolutionDecision.AUTO_RESOLVE
        chosen_label = r1.clarification.options[0].label
        assert chosen_label in r2.reconciled_understanding.rewrite.standalone_query

    def test_case_q_calendar_domain_delegation(self, engine):
        und = make_understanding(
            "Sync my timetable to Google Calendar",
            ambiguities=(
                AmbiguityRecord(
                    ambiguity_id="AMB_CAL", stage="node8", kind="temporal",
                    mention="next week", parent_question_id="Q1", subquery_id="R1",
                ),
            ),
        )
        res = engine.resolve(make_input(und, folder_plan={"intent": "calendar"}))
        assert res.overall_decision == ResolutionDecision.DELEGATE_DOMAIN
        assert res.delegated_domain == "calendar_timetable"

    def test_case_r_campus_pulse_domain_delegation(self, engine):
        und = make_understanding(
            "Show student reviews for IT227 on Campus Pulse",
            mentions=(
                EntityMention(
                    id="E1", surface_form="IT227", normalized_form="IT227",
                    entity_type="COURSE", canonical_id="IT227",
                    resolution_status=ResolutionStatus.RESOLVED, offering_ambiguous=True,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        res = engine.resolve(make_input(und, folder_plan={"intent": "pulse_query"}))
        assert res.overall_decision == ResolutionDecision.DELEGATE_DOMAIN
        assert res.delegated_domain == "campus_pulse"

    def test_case_s_rbac_unauthorized_candidate_never_leaks_in_clarification(self, engine):
        und = make_understanding(
            "Who is AM?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        res = engine.resolve(
            make_input(
                und,
                auth_scope=AuthorizationScope(
                    effective_role="public", allowed_roles=("public",),
                    user_id="guest_1", thread_id="t_pub", authenticated=False,
                ),
            )
        )
        assert res.overall_decision == ResolutionDecision.ASK_CLARIFICATION
        assert res.clarification is not None
        assert "Arjun Malhotra" not in res.clarification.question
        assert all("Arjun Malhotra" != o.label for o in res.clarification.options)

    def test_case_t_fast_path_unambiguous_query_zero_lookups(self, engine):
        und = make_understanding("What are the library timings at DAU?")
        res = engine.resolve(make_input(und))
        assert res.overall_decision == ResolutionDecision.PROCEED_UNCHANGED
        assert res.diagnostics.ambiguities_found == 0
        assert res.diagnostics.total_lookups == 0
        assert res.diagnostics.llm_calls == 0
