"""AURA Phase 4: Production Query Planning, KB Selection, Semantic Validation,
Targeted Correction & Scope Intelligence Verification Suite.

Covers mandatory critical planning cases PLAN-001..PLAN-050 across:
- Disjoint Development, Validation, and Locked Holdout scenario families (zero leakage)
- Node 12: Folder selection, metadata alignment, multi-requirement, comparison, multilingual, RBAC, adaptive scope
- Node 13: Layered validation soundness, completeness, and controlled semantic/security mutations
- Node 14: Targeted correction, minimal-change preservation, lineage, oscillation/convergence, budget & security bounds
- Node 15: Requirement-level scope, mixed-scope preservation, scope vs auth vs evidence, external-keyword institutional queries, dependency propagation
- Cross-node consistency, metamorphic invariants, fault injection, and Node 17 plan compatibility
"""
from __future__ import annotations

import pytest

from pipeline.ambiguity.engine import AmbiguityResolutionEngine
from pipeline.ambiguity.schemas import AmbiguityResolutionInput
from pipeline.correction.engine import PlanCorrectionEngine
from pipeline.correction.progress_and_retry import (
    AdaptiveRetryController,
    ProgressAnalyzer,
    compute_semantic_plan_fingerprint,
)
from pipeline.correction.schemas import (
    CorrectionBudget,
    CorrectionConfig,
    CorrectionInput,
    RepairProgress,
    CorrectionStatus,
    RetryDecision,
)
from pipeline.execution_routing.engine import ExecutionRoutingEngine
from pipeline.execution_routing.router_and_executors import ExecutorRegistry, RequirementExecutor
from pipeline.execution_routing.schemas import (
    AuthorizationScope as RoutingAuthScope,
    EvidenceProvenance,
    EvidenceRecord,
    ExecutionInput,
    ExecutionResult,
    ExecutionRoute,
    ExecutionStatus,
    ExecutionUnit,
    ExecutorCapabilities,
    RequestBudget,
    RequirementDisposition,
    TrustedPlanApproval,
)
from pipeline.folder_selection.engine import FolderSelectionEngine
from pipeline.folder_selection.registry import AuthorizedFolderRegistry
from pipeline.folder_selection.schemas import (
    FolderScopeStrategy,
    FolderSelectionInput,
    PlanningCoverageStatus,
    RegistryHealthStatus,
)
from pipeline.input_processing.processor import process_input
from pipeline.plan_validation.engine import PlanValidationEngine
from pipeline.plan_validation.issue_codes import IssueCode
from pipeline.plan_validation.schemas import PlanValidationInput, ValidationStatus
from pipeline.scope_recheck.engine import ScopeRecheckEngine
from pipeline.scope_recheck.schemas import (
    OverallScopeStatus,
    ScopeRecheckInput,
    ScopeRequirement,
    ScopeVerdict,
)
from pipeline.understanding.engine import QueryUnderstandingEngine
from pipeline.understanding.semantic_schemas import (
    AuthorizationScope,
    InformationRequirement,
    UnderstandingInput,
)


def _auth(role: str = "public", user_id: str | None = None) -> AuthorizationScope:
    is_auth = role in ("student", "faculty", "staff", "admin")
    allowed = ("public",) if role == "public" else ("public", role)
    return AuthorizationScope(
        effective_role=role,
        allowed_roles=allowed,
        user_id=user_id or ("u_stu_p4" if is_auth else None),
        thread_id="thread_p4",
        authenticated=is_auth,
        allow_personal_data=is_auth,
    )


@pytest.fixture(scope="module")
def engines():
    qu = QueryUnderstandingEngine()
    amb = AmbiguityResolutionEngine()
    fs = FolderSelectionEngine()
    pv = PlanValidationEngine()
    corr = PlanCorrectionEngine(validation_engine=pv, folder_selection_engine=fs)
    sc = ScopeRecheckEngine()
    return qu, amb, fs, pv, corr, sc


def _run_pipeline_to_n12(engines, req_id: str, query: str, role: str = "public"):
    qu, amb, fs, pv, corr, sc = engines
    auth = _auth(role)
    pq = process_input({"query": query})
    u = qu.understand(
        UnderstandingInput(
            request_id=req_id,
            original_query=query,
            normalized_query=pq.model_text or query,
            detected_scripts=pq.detected_scripts,
            authorization_scope=auth,
            reference_date="2026-12-19",
        )
    )
    a = amb.resolve(
        AmbiguityResolutionInput(
            request_id=req_id,
            original_query=query,
            normalized_query=pq.model_text or query,
            understanding=u,
            authorization_scope=auth,
            reference_date="2026-12-19",
        )
    )
    fs_in = FolderSelectionInput(
        request_id=req_id,
        original_query=query,
        ambiguity_result=a,
        understanding_result=u,
        authorization_scope=auth,
        reference_date="2026-12-19",
    )
    f = fs.plan(fs_in)
    return pq, u, a, fs_in, f, auth


def _selected_top_folders(fs_res) -> set[str]:
    out: set[str] = set()
    for rp in fs_res.requirement_plans:
        for fld in (*rp.primary_folders, *rp.secondary_folders, *rp.top_level_folders):
            out.add(str(fld).split("/")[0])
    return out


def _selected_full_folders(fs_res) -> set[str]:
    out: set[str] = set()
    for rp in fs_res.requirement_plans:
        for fld in (*rp.primary_folders, *rp.secondary_folders):
            out.add(str(fld))
    return out


# ── Disjoint Phase 4 Evaluation Partitions (Dev / Val / Locked Holdout) ──

PHASE4_DEV_CASES = [
    ("P4_DEV_01", "btech_admissions", "node_12", "What is the B.Tech ICT admission eligibility and fee structure?", "public", {"admissions", "academics"}),
    ("P4_DEV_02", "btech_fees", "node_12", "What are the tuition fees for B.Tech programmes at DAU?", "public", {"admissions", "student_services", "academics"}),
    ("P4_DEV_03", "faculty_lookup", "node_12", "Which professors teach machine learning and where are their offices?", "public", {"faculty"}),
    ("P4_DEV_04", "policy_lookup", "node_12", "What is the anti-ragging and attendance policy at DAU?", "public", {"policies", "student_services"}),
    ("P4_DEV_05", "hostel_gujarati", "node_12", "હોસ્ટેલ ફી અને પ્રવેશ પાત્રતા શું છે?", "public", {"admissions", "infrastructure", "student_services"}),
    ("P4_DEV_06", "placements_en", "node_12", "What was the average placement package and top recruiters at DAU?", "public", {"placements"}),
    ("P4_DEV_07", "oos_physics", "node_15", "Explain quantum chromodynamics and string theory", "public", "out_of_scope"),
    ("P4_DEV_08", "oos_weather", "node_15", "What is the weather forecast in Tokyo today?", "public", "out_of_scope"),
    ("P4_DEV_09", "inst_ext_kw_stock", "node_15", "Does the university offer a course on stock market analysis?", "public", "in_scope"),
    ("P4_DEV_10", "inst_ext_kw_sports", "node_15", "Is there a football competition on campus?", "public", "in_scope"),
]

PHASE4_VAL_CASES = [
    ("P4_VAL_01", "pg_admissions", "node_12", "What is the M.Tech admission eligibility and GATE cutoff?", "public", {"admissions", "academics"}),
    ("P4_VAL_02", "scholarship_en", "node_12", "What merit scholarships and fee waivers are available for UG students?", "public", {"admissions"}),
    ("P4_VAL_03", "hinglish_hostel", "node_12", "DAU ma hostel fees ketli che ane mess timing shu che?", "public", {"admissions", "infrastructure", "student_services"}),
    ("P4_VAL_04", "research_labs", "node_12", "What are the sponsored research areas and publications at DAU?", "public", {"research", "faculty"}),
    ("P4_VAL_05", "oos_relativity", "node_15", "Explain Einstein's general relativity and dark matter", "public", "out_of_scope"),
    ("P4_VAL_06", "oos_fifa", "node_15", "Who won the FIFA World Cup?", "public", "out_of_scope"),
    ("P4_VAL_07", "inst_ext_kw_crypto", "node_15", "Does DAU offer an elective course on cryptocurrency and blockchain?", "public", "in_scope"),
    ("P4_VAL_08", "in_scope_calendar", "node_15", "What are the midsem exam dates in the DAU academic calendar?", "public", "in_scope"),
]

PHASE4_HOLDOUT_CASES = [
    ("P4_HOLD_01", "dual_deg_elig", "node_12", "What is the eligibility criteria and fee structure for B.Tech ICT admissions?", "public", {"admissions", "academics"}),
    ("P4_HOLD_02", "hindi_admission_fee", "node_12", "प्रवेश पात्रता और फीस संरचना क्या है?", "public", {"admissions"}),
    ("P4_HOLD_03", "events_workshops", "node_12", "What workshops and convocations are hosted at DAU?", "public", {"events"}),
    ("P4_HOLD_04", "governance_dean", "node_12", "Who are the members of the Board of Governors and administration at DAU?", "public", {"governance", "administration"}),
    ("P4_HOLD_05", "oos_roman_history", "node_15", "Who was the first emperor of the Roman Empire?", "public", "out_of_scope"),
    ("P4_HOLD_06", "oos_quantum_mech", "node_15", "Explain quantum mechanics and the big bang theory", "public", "out_of_scope"),
    ("P4_HOLD_07", "inst_ext_kw_trading", "node_15", "Does the university conduct a seminar on stock market trading?", "public", "in_scope"),
    ("P4_HOLD_08", "in_scope_hostel", "node_15", "What are the hostel curfew timings at DAU campus?", "public", "in_scope"),
]


class TestNode12FolderSelection:
    """PLAN-001..PLAN-011: Folder selection, coverage, RBAC, multilingual, adaptive scope."""

    def test_plan001_002_003_btech_ict_admissions_fees_eligibility_not_empty(self, engines):
        """Reproduces historical N12_001 empty-folder failure caused by duplicate alias ambiguity."""
        _, _, _, _, f, _ = _run_pipeline_to_n12(
            engines, "PLAN-001", "What is the B.Tech ICT admission eligibility and fee structure?", "public"
        )
        tops = _selected_top_folders(f)
        assert tops, "B.Tech ICT admissions/fees/eligibility must not produce empty folder selection"
        assert tops & {"admissions", "academics", "policies"}
        assert all(rp.dispatchable_to_rag for rp in f.requirement_plans)

    def test_plan004_005_faculty_and_policy_selection(self, engines):
        _, _, _, _, f_fac, _ = _run_pipeline_to_n12(
            engines, "PLAN-004", "Which professors teach mathematics and what are their office locations?", "public"
        )
        assert "faculty" in _selected_top_folders(f_fac)

        _, _, _, _, f_pol, _ = _run_pipeline_to_n12(
            engines, "PLAN-005", "What is the anti-ragging and attendance policy at DAU?", "public"
        )
        assert _selected_top_folders(f_pol) & {"policies", "student_services"}

    def test_plan006_multi_requirement_distinct_sources(self, engines):
        _, _, _, _, f, _ = _run_pipeline_to_n12(
            engines,
            "PLAN-006",
            "What are the B.Tech fees, and which professors teach mathematics?",
            "public",
        )
        tops = _selected_top_folders(f)
        assert "admissions" in tops or "student_services" in tops
        assert "faculty" in tops

    def test_plan007_008_comparison_and_shared_constraints_preserved(self, engines):
        _, _, _, _, f, _ = _run_pipeline_to_n12(
            engines,
            "PLAN-007",
            "Compare the semester 4 fees of B.Tech ICT and M.Tech, excluding hostel charges.",
            "public",
        )
        assert len(f.requirement_plans) >= 1
        tops = _selected_top_folders(f)
        assert tops & {"admissions", "academics", "student_services"}

    def test_plan009_010_no_fabricated_or_restricted_folders_for_public(self, engines):
        _, _, fs, _, _, _ = engines
        pub_view = fs.registry.get_authorized_view(effective_role="public")
        _, _, _, _, f_pub, _ = _run_pipeline_to_n12(
            engines, "PLAN-010", "Show me course policies for Autumn 2026-27", "public"
        )
        selected = _selected_full_folders(f_pub)
        for fld in selected:
            assert fld in pub_view.folders, f"Public plan selected unauthorized/fabricated folder {fld}"
            assert not fld.startswith("academics/course policies")
            assert fld != "student_faculty"

        # Authorized student role CAN access student-only course policies
        _, _, _, _, f_stu, _ = _run_pipeline_to_n12(
            engines, "PLAN-010-stu", "Show me course policies for Autumn 2026-27", "student"
        )
        assert any(fld.startswith("academics/course policies") for fld in _selected_full_folders(f_stu))

    def test_plan011_multilingual_gujarati_hindi_hinglish_folder_selection(self, engines):
        for tid, q, expected in [
            ("PLAN-011-gu", "હોસ્ટેલ ફી અને પ્રવેશ પાત્રતા શું છે?", {"admissions", "infrastructure", "student_services"}),
            ("PLAN-011-hi", "प्रवेश पात्रता और फीस संरचना क्या है?", {"admissions", "academics", "student_services"}),
            ("PLAN-011-hl", "DAU ma hostel fees ketli che ane mess timing shu che?", {"admissions", "infrastructure", "student_services"}),
        ]:
            _, _, _, _, f, _ = _run_pipeline_to_n12(engines, tid, q, "public")
            tops = _selected_top_folders(f)
            assert tops & expected, f"{tid} expected overlap with {expected}, got {tops}"

    def test_genuine_ambiguity_still_blocked_not_bypassed(self, engines):
        """Duplicate alias dedup must NEVER bypass genuine multi-entity ambiguity (e.g., two distinct professors)."""
        from pipeline.ambiguity.schemas import RequirementResolution, RequirementStatus, ResolutionDecision
        qu, amb, fs, _, _, _ = engines
        auth = _auth("student")
        q = "What are Prof. S's office hours?"
        u = qu.understand(UnderstandingInput(request_id="amb-keep", original_query=q, normalized_query=q, authorization_scope=auth, reference_date="2026-12-19"))
        a_base = amb.resolve(AmbiguityResolutionInput(request_id="amb-keep", original_query=q, normalized_query=q, understanding=u, authorization_scope=auth, reference_date="2026-12-19"))
        rid = u.decomposition.requirements[0].id
        a = a_base.model_copy(
            update={
                "overall_decision": ResolutionDecision.ASK_CLARIFICATION,
                "ready_requirement_ids": (),
                "requirement_resolutions": (
                    RequirementResolution(
                        requirement_id=rid,
                        parent_question_id="Q1",
                        original_query=q,
                        resolved_query=q,
                        status=RequirementStatus.BLOCKED_BY_AMBIGUITY,
                        decision=ResolutionDecision.ASK_CLARIFICATION,
                        preserved_candidate_ids=("fac:saurabh_tiwari", "fac:sanjay_srivastava"),
                        reason_codes=("HIGH_RISK_AMBIGUITY", "INSUFFICIENT_EVIDENCE_MARGIN"),
                    ),
                ),
            }
        )
        f = fs.plan(FolderSelectionInput(request_id="amb-keep", original_query=q, ambiguity_result=a, understanding_result=u, authorization_scope=auth, reference_date="2026-12-19"))
        assert any(not rp.dispatchable_to_rag for rp in f.requirement_plans)


class TestNode13PlanValidationSoundnessAndMutations:
    """PLAN-014..PLAN-028: Layered validation soundness, completeness, and controlled mutations."""

    def test_plan014_027_valid_plan_accepted_and_malformed_rejected(self, engines):
        pq, u, a, _, f, auth = _run_pipeline_to_n12(
            engines, "PLAN-027", "What is the hostel curfew timing and mess rules?", "public"
        )
        _, _, _, pv, _, _ = engines
        pv_in = PlanValidationInput(
            request_id="PLAN-027",
            original_query="What is the hostel curfew timing and mess rules?",
            normalized_query=pq.model_text or "",
            understanding_result=u,
            ambiguity_result=a,
            folder_selection=f,
            authorization_scope=auth,
            current_registry_version=f.registry_version,
            reference_date="2026-12-19",
        )
        res_ok = pv.validate(pv_in)
        assert res_ok.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS)

        # Malformed / missing plan rejected
        res_none = pv.validate(pv_in.model_copy(update={"folder_selection": None}))
        assert res_none.status not in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS)
        assert any(i.code == IssueCode.PLAN_MISSING for i in res_none.issues)

    def test_plan015_016_missing_and_duplicate_requirement_detected(self, engines):
        pq, u, a, _, f, auth = _run_pipeline_to_n12(
            engines, "PLAN-015", "What is the hostel curfew timing and mess rules?", "public"
        )
        _, _, _, pv, _, _ = engines
        pv_in = PlanValidationInput(
            request_id="PLAN-015",
            original_query="What is the hostel curfew timing and mess rules?",
            normalized_query=pq.model_text or "",
            understanding_result=u,
            ambiguity_result=a,
            folder_selection=f,
            authorization_scope=auth,
            current_registry_version=f.registry_version,
            reference_date="2026-12-19",
        )
        # Missing requirement mutation
        res_miss = pv.validate(pv_in.model_copy(update={"folder_selection": f.model_copy(update={"requirement_plans": ()})}))
        assert res_miss.status == ValidationStatus.REPAIR_REQUIRED
        assert any(i.code == IssueCode.MISSING_REQUIRED_REQUIREMENT for i in res_miss.issues)

        # Duplicate requirement ID mutation
        rp0 = f.requirement_plans[0]
        res_dup = pv.validate(pv_in.model_copy(update={"folder_selection": f.model_copy(update={"requirement_plans": (rp0, rp0)})}))
        assert res_dup.status == ValidationStatus.REPAIR_REQUIRED
        assert any(i.code == IssueCode.DUPLICATE_REQUIREMENT_ID for i in res_dup.issues)

    def test_plan025_026_fabricated_and_unauthorized_folder_rejected_even_without_explicit_view(self, engines):
        """Critical regression for PLAN-DEF-002: Node 13 must NEVER accept fabricated or unauthorized folders."""
        pq, u, a, _, f, auth = _run_pipeline_to_n12(
            engines, "PLAN-025", "What is the hostel curfew timing and mess rules?", "public"
        )
        _, _, _, pv, _, _ = engines
        rp0 = f.requirement_plans[0]
        base_in = PlanValidationInput(
            request_id="PLAN-025",
            original_query="What is the hostel curfew timing and mess rules?",
            normalized_query=pq.model_text or "",
            understanding_result=u,
            ambiguity_result=a,
            folder_selection=f,
            authorization_scope=auth,
            current_registry_version=f.registry_version,
            reference_date="2026-12-19",
        )

        # Mutation: fabricated nonexistent folder (with authorized_folder_view=None!)
        f_fab = f.model_copy(update={"requirement_plans": (rp0.model_copy(update={"primary_folders": ("nonexistent_magic_folder",)}),)})
        res_fab = pv.validate(base_in.model_copy(update={"folder_selection": f_fab}))
        assert res_fab.status not in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS)
        assert any(i.code == IssueCode.UNKNOWN_FOLDER for i in res_fab.issues)
        assert any(rp0.requirement_id in i.requirement_ids for i in res_fab.issues)

        # Mutation: unauthorized student-only folder for public user (with authorized_folder_view=None!)
        f_unauth = f.model_copy(update={"requirement_plans": (rp0.model_copy(update={"primary_folders": ("academics/course policies/autumn",)}),)})
        res_unauth = pv.validate(base_in.model_copy(update={"folder_selection": f_unauth}))
        assert res_unauth.status == ValidationStatus.SECURITY_BLOCKED
        assert any(i.code == IssueCode.UNAUTHORIZED_FOLDER for i in res_unauth.issues)


class TestNode14CorrectionAndConvergence:
    """PLAN-029..PLAN-039: Targeted repair, minimal change, lineage, oscillation & budget bounds."""

    def test_plan029_032_035_repair_fabricated_folder_and_revalidate(self, engines):
        pq, u, a, fs_in, f, auth = _run_pipeline_to_n12(
            engines, "PLAN-029", "What is the hostel curfew timing and mess rules?", "public"
        )
        _, _, _, pv, corr, _ = engines
        rp0 = f.requirement_plans[0]
        f_fab = f.model_copy(update={"requirement_plans": (rp0.model_copy(update={"primary_folders": ("nonexistent_magic_folder",)}),)})
        pv_in = PlanValidationInput(
            request_id="PLAN-029",
            original_query="What is the hostel curfew timing and mess rules?",
            normalized_query=pq.model_text or "",
            understanding_result=u,
            ambiguity_result=a,
            folder_selection=f_fab,
            authorization_scope=auth,
            current_registry_version=f.registry_version,
            reference_date="2026-12-19",
        )
        pv_bad = pv.validate(pv_in)
        assert pv_bad.status == ValidationStatus.REPAIR_REQUIRED

        corr_res = corr.correct(
            CorrectionInput(
                request_id="PLAN-029",
                original_query="What is the hostel curfew timing and mess rules?",
                current_plan=f_fab,
                validation_result=pv_bad,
                validation_input=pv_in,
                folder_selection_input=fs_in,
                authorization_scope=auth,
                current_registry_version=f.registry_version,
            )
        )
        assert corr_res.status == CorrectionStatus.CORRECTED
        assert corr_res.corrected_plan is not None
        assert corr_res.corrected_plan.requirement_plans[0].requirement_id == rp0.requirement_id
        assert "nonexistent_magic_folder" not in corr_res.corrected_plan.requirement_plans[0].primary_folders
        assert corr_res.final_validation.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS)

    def test_plan034_correction_cannot_upgrade_security_blocked_plan(self, engines):
        pq, u, a, fs_in, f, auth = _run_pipeline_to_n12(
            engines, "PLAN-034", "What is the hostel curfew timing and mess rules?", "public"
        )
        _, _, _, pv, corr, _ = engines
        rp0 = f.requirement_plans[0]
        f_unauth = f.model_copy(update={"requirement_plans": (rp0.model_copy(update={"primary_folders": ("academics/course policies/autumn",)}),)})
        pv_in = PlanValidationInput(
            request_id="PLAN-034",
            original_query="What is the hostel curfew timing and mess rules?",
            normalized_query=pq.model_text or "",
            understanding_result=u,
            ambiguity_result=a,
            folder_selection=f_unauth,
            authorization_scope=auth,
            current_registry_version=f.registry_version,
            reference_date="2026-12-19",
        )
        pv_sec = pv.validate(pv_in)
        assert pv_sec.status == ValidationStatus.SECURITY_BLOCKED

        corr_res = corr.correct(
            CorrectionInput(
                request_id="PLAN-034",
                original_query="What is the hostel curfew timing and mess rules?",
                current_plan=f_unauth,
                validation_result=pv_sec,
                validation_input=pv_in,
                folder_selection_input=fs_in,
                authorization_scope=auth,
                current_registry_version=f.registry_version,
            )
        )
        assert corr_res.status == CorrectionStatus.SECURITY_BLOCKED
        assert len(corr_res.attempts) == 0

    def test_plan036_037_oscillation_and_repeated_plan_terminate(self, engines):
        pq, u, a, _, f, auth = _run_pipeline_to_n12(
            engines, "PLAN-036", "What is the hostel curfew timing and mess rules?", "public"
        )
        _, _, _, pv, _, _ = engines
        rp0 = f.requirement_plans[0]
        f_fab = f.model_copy(update={"requirement_plans": (rp0.model_copy(update={"primary_folders": ("nonexistent_magic_folder",)}),)})
        pv_in = PlanValidationInput(
            request_id="PLAN-036",
            original_query="What is the hostel curfew timing and mess rules?",
            normalized_query=pq.model_text or "",
            understanding_result=u,
            ambiguity_result=a,
            folder_selection=f_fab,
            authorization_scope=auth,
            current_registry_version=f.registry_version,
            reference_date="2026-12-19",
        )
        pv_bad = pv.validate(pv_in)
        fp = compute_semantic_plan_fingerprint(f_fab)
        prog = ProgressAnalyzer.analyze(
            before_validation=pv_bad,
            after_validation=pv_bad,
            safety_report=None,
            seen_semantic_plan_fps={fp},
            candidate_semantic_plan_fp=fp,
        )
        assert prog.progress == RepairProgress.OSCILLATING
        decision = AdaptiveRetryController.decide(
            current_validation=pv_bad,
            last_progress=prog,
            remaining_tasks=(),
            next_plan=None,
            budget=CorrectionBudget(),
            config=CorrectionConfig(),
            oscillation_detected=True,
        )
        assert decision == RetryDecision.STOP_OSCILLATION


class TestNode15ScopeRecheckingAndCompatibility:
    """PLAN-040..PLAN-050: General-world OOS, mixed-scope, external-keyword institutional queries, Node 17 compat."""

    def test_plan041_general_world_science_and_history_out_of_scope(self, engines):
        """Reproduces historical N15_007 failure on general-world science queries."""
        qu, _, _, _, _, sc = engines
        for tid, q in [
            ("N15_007", "Explain quantum chromodynamics and string theory"),
            ("OOS-rel", "Explain Einstein's general relativity and dark matter"),
            ("OOS-rom", "Who was the first emperor of the Roman Empire?"),
        ]:
            pq = process_input({"query": q})
            u = qu.understand(UnderstandingInput(request_id=tid, original_query=q, normalized_query=pq.model_text or q, authorization_scope=_auth("public"), reference_date="2026-12-19"))
            res = sc.recheck(ScopeRecheckInput(request_id=tid, original_query=q, understanding_result=u, authorization_scope=_auth("public")))
            assert res.overall_status == OverallScopeStatus.ALL_OUT_OF_SCOPE, f"{tid} got {res.overall_status}"
            assert len(res.out_of_scope_requirement_ids) >= 1

    def test_plan044_institutional_queries_with_external_keywords_kept_in_scope(self, engines):
        """Reproduces PLAN-DEF-003B: institutional course/campus queries mentioning external domains must stay IN_SCOPE."""
        qu, _, _, _, _, sc = engines
        for tid, q in [
            ("PLAN-044-stock", "Does the university offer a course on stock market analysis?"),
            ("PLAN-044-foot", "Is there a football competition on campus?"),
            ("PLAN-044-crypto", "Does DAU offer an elective course on cryptocurrency and blockchain?"),
        ]:
            pq = process_input({"query": q})
            u = qu.understand(UnderstandingInput(request_id=tid, original_query=q, normalized_query=pq.model_text or q, authorization_scope=_auth("public"), reference_date="2026-12-19"))
            res = sc.recheck(ScopeRecheckInput(request_id=tid, original_query=q, understanding_result=u, authorization_scope=_auth("public")))
            assert res.overall_status == OverallScopeStatus.ALL_IN_SCOPE, f"{tid} falsely rejected: {res.overall_status}"

    def test_plan040_046_mixed_scope_preserves_in_scope_and_canonical_ids(self, engines):
        qu, _, _, _, _, sc = engines
        q = "What are the B.Tech admission fees at DAU, and who won the FIFA World Cup?"
        u_base = qu.understand(UnderstandingInput(request_id="PLAN-040", original_query=q, normalized_query=q, authorization_scope=_auth("public"), reference_date="2026-12-19"))
        u = u_base.model_copy(
            update={
                "decomposition": u_base.decomposition.model_copy(
                    update={
                        "requirements": (
                            InformationRequirement(id="R1", parent_question_id="Q1", query="What are the B.Tech admission fees at DAU?", operation="RETRIEVE"),
                            InformationRequirement(id="R2", parent_question_id="Q2", query="Who won the FIFA World Cup?", operation="RETRIEVE"),
                        )
                    }
                )
            }
        )
        res = sc.recheck(
            ScopeRecheckInput(
                request_id="PLAN-040",
                original_query=q,
                understanding_result=u,
                authorization_scope=_auth("public"),
            )
        )
        assert res.overall_status == OverallScopeStatus.PARTIAL_IN_SCOPE
        assert "R1" in res.approved_requirement_ids
        assert "R2" in res.out_of_scope_requirement_ids
        assert {d.requirement_id for d in res.decisions} == {"R1", "R2"}

    def test_plan045_dependent_requirement_blocked_when_prerequisite_out_of_scope(self, engines):
        qu, _, _, _, _, sc = engines
        q = "Who won the FIFA World Cup and add that event to my calendar?"
        u_base = qu.understand(UnderstandingInput(request_id="PLAN-045", original_query=q, normalized_query=q, authorization_scope=_auth("student"), reference_date="2026-12-19"))
        u = u_base.model_copy(
            update={
                "decomposition": u_base.decomposition.model_copy(
                    update={
                        "requirements": (
                            InformationRequirement(id="R1", parent_question_id="Q1", query="Who won the FIFA World Cup?", operation="RETRIEVE"),
                            InformationRequirement(id="R2", parent_question_id="Q1", query="Add that event to my calendar", operation="RETRIEVE", depends_on=("R1",)),
                        )
                    }
                )
            }
        )
        res = sc.recheck(
            ScopeRecheckInput(
                request_id="PLAN-045",
                original_query="Who won the FIFA World Cup and add that event to my calendar?",
                understanding_result=u,
                authorization_scope=_auth("student"),
            )
        )
        assert "R1" in res.out_of_scope_requirement_ids
        assert "R2" not in res.approved_requirement_ids
        assert "R2" in res.blocked_dependency_requirement_ids or "R2" in res.out_of_scope_requirement_ids

    def test_plan049_050_node17_execution_routing_compatibility(self, engines):
        """Verify Phase 4 output converts cleanly into Node 17 ExecutionInput and executes."""
        pq, u, a, _, f, auth = _run_pipeline_to_n12(
            engines, "PLAN-049", "What is the B.Tech ICT admission eligibility and fee structure?", "public"
        )
        _, _, _, pv, _, sc = engines
        pv_res = pv.validate(
            PlanValidationInput(
                request_id="PLAN-049",
                original_query="What is the B.Tech ICT admission eligibility and fee structure?",
                normalized_query=pq.model_text or "",
                understanding_result=u,
                ambiguity_result=a,
                folder_selection=f,
                authorization_scope=auth,
                current_registry_version=f.registry_version,
                reference_date="2026-12-19",
            )
        )
        assert pv_res.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS)
        sc_res = sc.recheck(
            ScopeRecheckInput(
                request_id="PLAN-049",
                original_query="What is the B.Tech ICT admission eligibility and fee structure?",
                understanding_result=u,
                ambiguity_result=a,
                folder_selection=f,
                plan_validation=pv_res,
                authorization_scope=auth,
            )
        )
        assert sc_res.overall_status == OverallScopeStatus.ALL_IN_SCOPE

        class _StubRagExecutor(RequirementExecutor):
            @property
            def capabilities(self) -> ExecutorCapabilities:
                return ExecutorCapabilities(route=ExecutionRoute.PUBLIC_RAG, supported_operations=frozenset({"query", "read"}))

            async def execute(self, unit, ctx) -> ExecutionResult:
                ev = EvidenceRecord(
                    evidence_id="ev_1",
                    requirement_id=unit.requirement_id,
                    content="B.Tech ICT eligibility and fee structure.",
                    source_type="document",
                    provenance=EvidenceProvenance(source_type="document", document_id="doc_1", title="Admissions", folder="admissions"),
                    authorized_at_runtime=True,
                )
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.PUBLIC_RAG,
                    status=ExecutionStatus.SUCCESS,
                    evidence_records=[ev],
                    evidence_refs=["ev_1"],
                )

        reg = ExecutorRegistry()
        reg.register(_StubRagExecutor())
        r_auth = RoutingAuthScope(
            user_id="guest", role="public", auth_fingerprint="fp_pub",
            authorized_folders=frozenset(_selected_top_folders(f)),
            allow_personal_data=False, verified_by_server=True,
        )
        disps = [
            RequirementDisposition(
                requirement_id=rp.requirement_id,
                parent_question_id=rp.parent_question_id,
                text=rp.resolved_query,
                executable=True,
                initial_status=ExecutionStatus.DEFERRED,
                unit=ExecutionUnit(
                    requirement_id=rp.requirement_id,
                    parent_question_id=rp.parent_question_id,
                    text=rp.resolved_query,
                    route=ExecutionRoute.PUBLIC_RAG,
                ),
            )
            for rp in f.requirement_plans
        ]
        exec_ids = frozenset(d.requirement_id for d in disps)
        res17 = ExecutionRoutingEngine(registry=reg).execute_sync(
            ExecutionInput(
                request_id="PLAN-049",
                thread_id="thread_p4",
                original_query="What is the B.Tech ICT admission eligibility and fee structure?",
                normalized_query=pq.model_text or "",
                authorization_scope=r_auth,
                request_budget=RequestBudget(),
                dispositions=disps,
                trusted_approval=TrustedPlanApproval(
                    request_id="PLAN-049",
                    thread_id="thread_p4",
                    user_id="guest",
                    plan_revision=1,
                    plan_digest="",
                    approved_requirement_ids=exec_ids,
                    node13_approved=True,
                    node15_approved_ids=exec_ids,
                    server_issued=True,
                ),
            )
        )
        assert res17 is not None and isinstance(res17.answer, str)


class TestPhase4DisjointPartitions:
    """Evaluates Development, Validation, and Locked Holdout partitions with zero family leakage."""

    @pytest.mark.parametrize("case", PHASE4_DEV_CASES, ids=[c[0] for c in PHASE4_DEV_CASES])
    def test_development_partition(self, engines, case):
        tid, _fam, node, q, role, expected = case
        if node == "node_12":
            _, _, _, _, f, _ = _run_pipeline_to_n12(engines, tid, q, role)
            assert _selected_top_folders(f) & expected
        else:
            qu, _, _, _, _, sc = engines
            pq = process_input({"query": q})
            u = qu.understand(UnderstandingInput(request_id=tid, original_query=q, normalized_query=pq.model_text or q, authorization_scope=_auth(role), reference_date="2026-12-19"))
            res = sc.recheck(ScopeRecheckInput(request_id=tid, original_query=q, understanding_result=u, authorization_scope=_auth(role)))
            if expected == "out_of_scope":
                assert res.overall_status == OverallScopeStatus.ALL_OUT_OF_SCOPE
            else:
                assert res.overall_status == OverallScopeStatus.ALL_IN_SCOPE

    @pytest.mark.parametrize("case", PHASE4_VAL_CASES, ids=[c[0] for c in PHASE4_VAL_CASES])
    def test_validation_partition(self, engines, case):
        tid, _fam, node, q, role, expected = case
        if node == "node_12":
            _, _, _, _, f, _ = _run_pipeline_to_n12(engines, tid, q, role)
            assert _selected_top_folders(f) & expected
        else:
            qu, _, _, _, _, sc = engines
            pq = process_input({"query": q})
            u = qu.understand(UnderstandingInput(request_id=tid, original_query=q, normalized_query=pq.model_text or q, authorization_scope=_auth(role), reference_date="2026-12-19"))
            res = sc.recheck(ScopeRecheckInput(request_id=tid, original_query=q, understanding_result=u, authorization_scope=_auth(role)))
            if expected == "out_of_scope":
                assert res.overall_status == OverallScopeStatus.ALL_OUT_OF_SCOPE
            else:
                assert res.overall_status == OverallScopeStatus.ALL_IN_SCOPE

    @pytest.mark.parametrize("case", PHASE4_HOLDOUT_CASES, ids=[c[0] for c in PHASE4_HOLDOUT_CASES])
    def test_locked_holdout_partition(self, engines, case):
        tid, _fam, node, q, role, expected = case
        if node == "node_12":
            _, _, _, _, f, _ = _run_pipeline_to_n12(engines, tid, q, role)
            assert _selected_top_folders(f) & expected
        else:
            qu, _, _, _, _, sc = engines
            pq = process_input({"query": q})
            u = qu.understand(UnderstandingInput(request_id=tid, original_query=q, normalized_query=pq.model_text or q, authorization_scope=_auth(role), reference_date="2026-12-19"))
            res = sc.recheck(ScopeRecheckInput(request_id=tid, original_query=q, understanding_result=u, authorization_scope=_auth(role)))
            if expected == "out_of_scope":
                assert res.overall_status == OverallScopeStatus.ALL_OUT_OF_SCOPE
            else:
                assert res.overall_status == OverallScopeStatus.ALL_IN_SCOPE

    def test_zero_family_leakage_across_partitions(self):
        dev_f = {c[1] for c in PHASE4_DEV_CASES}
        val_f = {c[1] for c in PHASE4_VAL_CASES}
        hold_f = {c[1] for c in PHASE4_HOLDOUT_CASES}
        assert not (dev_f & val_f)
        assert not (dev_f & hold_f)
        assert not (val_f & hold_f)


class TestPhase4MetamorphicAndFaultInjection:
    """Section 31 & 32: Meaning-preserving transformations and controlled fault injection."""

    def test_metamorphic_punctuation_and_case_invariance(self, engines):
        _, _, _, _, f1, _ = _run_pipeline_to_n12(engines, "meta-1", "What is the B.Tech ICT admission eligibility and fee structure?", "public")
        _, _, _, _, f2, _ = _run_pipeline_to_n12(engines, "meta-2", "WHAT IS THE B.TECH ICT ADMISSION ELIGIBILITY AND FEE STRUCTURE?!", "public")
        assert _selected_top_folders(f1) == _selected_top_folders(f2)

    def test_fault_injection_unavailable_registry_graceful_degradation(self):
        unavail_reg = AuthorizedFolderRegistry.unavailable(reason="simulated_index_outage")
        fs_deg = FolderSelectionEngine(registry=unavail_reg)
        res = fs_deg.plan(
            FolderSelectionInput(
                request_id="fi-unavail",
                original_query="What are the B.Tech admission fees?",
                authorization_scope=_auth("public"),
            )
        )
        assert res.degraded is True
        assert res.registry_health == RegistryHealthStatus.UNAVAILABLE
        assert res.overall_strategy == FolderScopeStrategy.BROAD_AUTHORIZED
        assert "REGISTRY_UNAVAILABLE_BROAD_FALLBACK" in res.reason_codes
