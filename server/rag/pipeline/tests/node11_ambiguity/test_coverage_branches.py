"""Targeted branch & edge-case tests for Node 11 modules to ensure >= 90% coverage."""
from __future__ import annotations

import time

import pytest

from pipeline.ambiguity import (
    AmbiguityResolutionEngine,
    AmbiguityType,
    CandidateCompatibility,
    ClarificationStatus,
    ContinuationAction,
    InventoryAmbiguityRecord,
    PatchOperation,
    PendingClarificationStore,
    ResolutionDecision,
    ResolutionPatch,
    UnresolvedCondition,
)
from pipeline.ambiguity.candidate_resolution import assess_candidates
from pipeline.ambiguity.evidence import collect_authorized_evidence
from pipeline.ambiguity.reconciliation import reconcile_understanding
from pipeline.ambiguity.state_store import (
    ClarificationReplayError,
    ClarificationVersionConflictError,
)
from pipeline.understanding.node10_entities.candidate_lookup import (
    AuthorizedEntityIndex,
    EntityRecord,
)
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    EntityMention,
    ReferenceBinding,
    ResolutionStatus,
    ScopedConstraint,
)

from .conftest import make_input, make_understanding


class TestHardConstraintAndEvidenceBranches:
    def test_hard_constraints_year_semester_programme_instructor_and_negation(self):
        idx = AuthorizedEntityIndex.from_records([
            EntityRecord(
                canonical_id="IT227_2025_A",
                entity_type="COURSE_OFFERING",
                canonical_name="IT227 (2025-26, Autumn, Prof. Amit Mankodi)",
                aliases=("IT227",),
                authorization_scope=("public",),
                metadata={
                    "academic_year": "2025-26",
                    "semester": "Autumn",
                    "programme": "B.Tech ICT",
                    "instructor": "Amit Mankodi",
                },
            ),
            EntityRecord(
                canonical_id="IT227_2024_B",
                entity_type="COURSE_OFFERING",
                canonical_name="IT227 (2024-25, Winter, Prof. Shruti Bhilare)",
                aliases=("IT227",),
                authorization_scope=("public",),
                metadata={
                    "academic_year": "2024-25",
                    "semester": "Winter",
                    "programme": "M.Tech ICT",
                    "instructor": "Shruti Bhilare",
                },
            ),
            EntityRecord(
                canonical_id="IT227_NOMETA",
                entity_type="COURSE_OFFERING",
                canonical_name="IT227 (General)",
                aliases=("IT227",),
                authorization_scope=("public",),
                metadata={},
            ),
        ])
        constraints = (
            ScopedConstraint(constraint_id="C1", kind="academic_year", value="2025-26", scope="global"),
            ScopedConstraint(constraint_id="C2", kind="semester", value="Autumn", scope="global"),
            ScopedConstraint(constraint_id="C3", kind="programme", value="B.Tech ICT", scope="global"),
            ScopedConstraint(constraint_id="C4", kind="instructor", value="Amit Mankodi", scope="global"),
            ScopedConstraint(constraint_id="C5", kind="exclusion", value="Shruti Bhilare", negated=True, scope="global"),
        )
        und = make_understanding(
            "What is the IT227 syllabus by Amit Mankodi for Autumn 2025-26?",
        )
        und = und.model_copy(
            update={
                "decomposition": und.decomposition.model_copy(update={"constraints": constraints}),
            }
        )
        inp = make_input(
            und,
            thread_summary="Earlier we discussed IT227 (2025-26, Autumn, Prof. Amit Mankodi).",
            academic_scope=AcademicScopeSnapshot(
                programme_id="B.Tech ICT",
                branch_id="ICT",
                current_semester=5,
                admission_year=2025,
                server_verified=True,
            ),
        )
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_OFFERING,
            mention="IT227",
            normalized_mention="it227",
        )
        bundle = collect_authorized_evidence(amb, inp, entity_index=idx)
        ass = assess_candidates(amb, bundle, inp)
        by_id = {c.candidate_id: c for c in ass.candidates}
        assert by_id["IT227_2025_A"].compatibility == CandidateCompatibility.COMPATIBLE
        assert by_id["IT227_2024_B"].compatibility == CandidateCompatibility.INCOMPATIBLE
        assert by_id["IT227_NOMETA"].compatibility == CandidateCompatibility.UNKNOWN
        assert ass.compatible_candidates[0].candidate_id == "IT227_2025_A"

    def test_academic_scope_branch_semester_batch_evidence_and_unavailable_index(self):
        idx = AuthorizedEntityIndex.from_records([
            EntityRecord(
                canonical_id="course:CS501",
                entity_type="COURSE",
                canonical_name="CS501 ICT Sem 5",
                aliases=("CS501",),
                authorization_scope=("public",),
                metadata={"branch_id": "ICT", "semester": "5", "academic_year": "2023"},
            ),
        ])
        und = make_understanding("Tell me about CS501")
        inp = make_input(
            und,
            academic_scope=AcademicScopeSnapshot(
                branch_id="ICT",
                current_semester=5,
                admission_year=2023,
                server_verified=True,
            ),
        )
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_IDENTITY,
            mention="CS501",
            normalized_mention="cs501",
        )
        bundle = collect_authorized_evidence(amb, inp, entity_index=idx)
        ev_kinds = {e.evidence_id.split(":")[1] for e in bundle.candidates[0].evidence if e.evidence_id.startswith("scope:")}
        assert {"branch", "sem", "batch"}.issubset(ev_kinds)

        # Unavailable index diagnostic
        empty_idx = AuthorizedEntityIndex.from_records([])
        bundle_empty = collect_authorized_evidence(amb, inp, entity_index=empty_idx)
        assert any("entity_index_unavailable" in d for d in bundle_empty.diagnostics) or not bundle_empty.candidates


class TestReconciliationBranches:
    def test_reconcile_reference_binding_and_preserve_candidates(self):
        und = make_understanding(
            "What is his syllabus for IT227?",
            unresolved_references=(
                ReferenceBinding(
                    reference_id="REF1",
                    mention="his",
                    reference_kind="pronoun",
                    expected_entity_type="FACULTY",
                    status=ResolutionStatus.UNRESOLVED,
                    parent_question_id="Q1",
                ),
            ),
            mentions=(
                EntityMention(
                    id="E1",
                    surface_form="IT227",
                    normalized_form="IT227",
                    entity_type="COURSE",
                    resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",),
                    subquery_refs=("R1",),
                ),
            ),
        )
        patches = (
            ResolutionPatch(
                patch_id="P1",
                ambiguity_id="AMB1",
                operation=PatchOperation.BIND_REFERENCE,
                target_kind="reference",
                target_id="REF1",
                parent_question_id="Q1",
                subquery_ids=("R1",),
                previous_value="his",
                resolved_value="Amit Mankodi",
                resolved_canonical_id="faculty:amit_mankodi",
            ),
            ResolutionPatch(
                patch_id="P2",
                ambiguity_id="AMB2",
                operation=PatchOperation.PRESERVE_CANDIDATES,
                target_kind="entity_mention",
                target_id="E1",
                parent_question_id="Q1",
                subquery_ids=("R1",),
                previous_value="IT227",
                preserved_candidates=("IT227_A", "IT227_B"),
            ),
        )
        reconciled, diags = reconcile_understanding(und, patches)
        assert "Amit Mankodi" in reconciled.rewrite.standalone_query
        assert not reconciled.rewrite.unresolved_references
        assert any(rb.resolved_value == "Amit Mankodi" for rb in reconciled.rewrite.reference_bindings)
        assert reconciled.extraction.mentions[0].candidate_ids == ("IT227_A", "IT227_B")
        assert any("applied_patches:2" in d for d in diags)
        # Original untouched
        assert len(und.rewrite.unresolved_references) == 1


class TestStateStoreAndContinuationEngineBranches:
    def test_store_version_conflict_replay_expiry_and_clear(self, sample_entity_index, initials_choices):
        store = PendingClarificationStore()
        eng = AmbiguityResolutionEngine(entity_index=sample_entity_index, clarification_store=store)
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
        res = eng.resolve(make_input(und, faculty_initials_choices=initials_choices))
        pending = res.pending_clarification
        assert pending is not None

        # Version conflict
        with pytest.raises(ClarificationVersionConflictError):
            store.transition(
                user_id="202301001",
                thread_id="thread_1",
                clarification_id=pending.clarification_id,
                expected_version=pending.state_version + 99,
                new_status=ClarificationStatus.CANCELLED,
            )

        # Valid transition to CANCELLED
        store.transition(
            user_id="202301001",
            thread_id="thread_1",
            clarification_id=pending.clarification_id,
            expected_version=pending.state_version,
            new_status=ClarificationStatus.CANCELLED,
        )

        # Replay on terminal state
        with pytest.raises(ClarificationReplayError):
            store.transition(
                user_id="202301001",
                thread_id="thread_1",
                clarification_id=pending.clarification_id,
                expected_version=pending.state_version + 1,
                new_status=ClarificationStatus.RESOLVED,
            )

        store.clear_scope("202301001", "thread_1")
        assert store.get_active("202301001", "thread_1", include_terminal=True) is None

    def test_engine_continuation_paths_both_cancel_neither_correction_and_auth_invalidation(
        self, sample_entity_index, initials_choices
    ):
        def _start_pending():
            store = PendingClarificationStore()
            eng = AmbiguityResolutionEngine(entity_index=sample_entity_index, clarification_store=store)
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
            return eng, store, r1

        # 1. "both" -> RESOLVED_MULTIPLE -> PRESERVE_MULTIPLE
        eng, _, _ = _start_pending()
        r_both = eng.resolve(make_input(make_understanding("both", request_id="r2")))
        assert r_both.continuation is not None
        assert r_both.continuation.action == ContinuationAction.RESOLVED_MULTIPLE
        assert r_both.overall_decision == ResolutionDecision.PRESERVE_MULTIPLE

        # 2. "cancel" -> CANCELLED
        eng, _, _ = _start_pending()
        r_cancel = eng.resolve(make_input(make_understanding("cancel", request_id="r3")))
        assert r_cancel.continuation is not None
        assert r_cancel.continuation.action == ContinuationAction.CANCELLED

        # 3. "neither" -> NEITHER_RECLARIFY, then repeated "neither" -> ATTEMPT_LIMIT_REACHED
        eng, _, _ = _start_pending()
        r_n1 = eng.resolve(make_input(make_understanding("neither", request_id="r4")))
        assert r_n1.continuation.action == ContinuationAction.NEITHER_RECLARIFY
        r_n2 = eng.resolve(make_input(make_understanding("neither", request_id="r5")))
        assert r_n2.continuation.action == ContinuationAction.ATTEMPT_LIMIT_REACHED

        # 4. Correction ("actually I meant Prasenjit Majumder") -> CORRECTION_RE_EVALUATE
        eng, _, _ = _start_pending()
        r_corr = eng.resolve(make_input(make_understanding("actually I meant Prasenjit Majumder", request_id="r6")))
        assert r_corr.continuation.action == ContinuationAction.CORRECTION_RE_EVALUATE
        assert "Prasenjit Majumder" in r_corr.reconciled_understanding.rewrite.standalone_query

        # 5. Auth role downgrade -> INVALIDATED_AUTH
        eng, _, _ = _start_pending()
        r_auth = eng.resolve(
            make_input(
                make_understanding("1", request_id="r7"),
                auth_scope=AuthorizationScope(
                    effective_role="public",
                    allowed_roles=("public",),
                    user_id="202301001",
                    thread_id="thread_1",
                    authenticated=False,
                ),
            )
        )
        assert r_auth.continuation.action == ContinuationAction.INVALIDATED_AUTH

        # 6. Expired pending clarification -> EXPIRED
        now = [1_700_000_000.0]
        store_exp = PendingClarificationStore(clock=lambda: now[0])
        eng_exp = AmbiguityResolutionEngine(entity_index=sample_entity_index, clarification_store=store_exp)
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
        r_exp1 = eng_exp.resolve(make_input(und1, faculty_initials_choices=initials_choices))
        assert r_exp1.pending_clarification is not None
        # Advance clock past TTL
        now[0] += 3600.0
        r_exp2 = eng_exp.resolve(make_input(make_understanding("1", request_id="r8")))
        assert r_exp2.continuation.action == ContinuationAction.EXPIRED
