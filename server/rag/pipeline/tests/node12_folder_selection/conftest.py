"""Shared fixtures and builders for AURA Node 12 Adaptive Hierarchical Retrieval Scope Planner tests."""
from __future__ import annotations

from typing import Any

import pytest

from pipeline.ambiguity.schemas import (
    AmbiguityResolutionResult,
    AssumptionRecord,
    RequirementResolution,
    RequirementStatus,
    ResolutionDecision,
    ResolutionDiagnostics,
)
from pipeline.folder_selection import (
    AuthorizedFolderRegistry,
    FolderSelectionConfig,
    FolderSelectionEngine,
    FolderSelectionInput,
    build_folder_selection_input,
)
from pipeline.understanding.semantic_schemas import (
    AuthorizationScope,
    ContextRelation,
    DecompositionResult,
    DecompositionType,
    EntityExtractionResult,
    EntityMention,
    FollowupResult,
    InformationRequirement,
    OutputVariable,
    ProcessingMode,
    ResolutionStatus,
    RewriteResult,
    RewriteStatus,
    ScopedConstraint,
    SemanticUnderstandingResult,
    SemanticUnderstandingStatus,
    UnderstandingDiagnostics,
    VariableBinding,
)


def make_sample_corpus_chunks() -> list[dict[str, Any]]:
    """Representative hierarchical corpus mirroring real AURA vector_store/metadata.json structure."""
    return [
        # 1. Nested course policy (spaces in folder name + filename/metadata mismatch)
        {
            "chunk_id": "c_ct437_1",
            "document_id": "doc_ct437",
            "relative_path": "data/academics/course policies/autumn/CT437_Speech_Communication_Autumn2025.md",
            "cluster": "academics",
            "category": "course_policy",
            "document_type": "course_policy",
            "academic_year": "2026-27",
            "semester": "autumn",
            "course_code": "CT437",
            "faculty_name": "Prof. Hemant Patil",
            "title": "CT437 Speech Communication Course Policy",
            "h1": "CT437 Speech Communication",
            "h2": "Grading and Evaluation Policy",
            "authorization": ["faculty", "student"],
            "text": "CT437 Speech Communication grading scheme: 30% in-sem, 50% end-sem, 20% project.",
        },
        {
            "chunk_id": "c_it314_1",
            "document_id": "doc_it314",
            "relative_path": "data/academics/course policies/winter/IT314_Software_Engineering_Winter2026.md",
            "cluster": "academics",
            "category": "course_policy",
            "document_type": "course_policy",
            "academic_year": "2025-26",
            "semester": "winter",
            "course_code": "IT314",
            "faculty_name": "Prof. Saurabh Tiwari",
            "title": "IT314 Software Engineering Course Policy",
            "h1": "IT314 Software Engineering",
            "h2": "Prerequisites and Syllabus",
            "authorization": ["public"],
            "text": "IT314 Software Engineering prerequisites: IT205 Data Structures.",
        },
        # Prefix-bypass trap folder: 'academics/course policies_old'
        {
            "chunk_id": "c_old_1",
            "document_id": "doc_old_cp",
            "relative_path": "data/academics/course policies_old/OLD101_Legacy.md",
            "cluster": "academics",
            "category": "course_policy",
            "academic_year": "2018-19",
            "course_code": "OLD101",
            "title": "Legacy Course Policy Archive",
            "authorization": ["public"],
            "text": "Archived course policy from 2018.",
        },
        # 2. Academic requirements & Programmes (UG + PG + Doctoral)
        {
            "chunk_id": "c_ar_1",
            "document_id": "doc_ar_btech",
            "relative_path": "data/academics/academic_requirements/BTech_ICT_Requirements.md",
            "cluster": "academics",
            "category": "academic_requirements",
            "program_name": "B.Tech ICT",
            "academic_year": "2025-26",
            "title": "B.Tech ICT Graduation and Credit Requirements",
            "h1": "Graduation Requirements",
            "h2": "Minimum Credits and Electives",
            "authorization": ["public"],
            "text": "B.Tech ICT requires 160 credits including core courses and open electives.",
        },
        {
            "chunk_id": "c_ug_1",
            "document_id": "doc_ug_ict",
            "relative_path": "data/academics/programs_of_study/undergraduate_programs/BTech_ICT.md",
            "cluster": "academics",
            "category": "program_list",
            "program_name": "B.Tech ICT",
            "title": "Undergraduate Programmes at DAU",
            "h1": "Undergraduate Programmes",
            "h2": "B.Tech in Information and Communication Technology",
            "authorization": ["public"],
            "text": "DAU offers B.Tech ICT, B.Tech ICT with CS, B.Tech MnC, and B.Tech EVD.",
        },
        {
            "chunk_id": "c_pg_1",
            "document_id": "doc_pg_mtech",
            "relative_path": "data/academics/programs_of_study/postgraduate_programs/MTech_ICT.md",
            "cluster": "academics",
            "category": "program_list",
            "program_name": "M.Tech ICT",
            "title": "Postgraduate Programmes at DAU",
            "h1": "Postgraduate Programmes",
            "h2": "M.Tech ICT and M.Sc IT",
            "authorization": ["public"],
            "text": "DAU offers M.Tech ICT, M.Sc IT, M.Sc Data Science, and M.Des.",
        },
        {
            "chunk_id": "c_phd_1",
            "document_id": "doc_phd",
            "relative_path": "data/academics/programs_of_study/doctoral_programs/PhD.md",
            "cluster": "academics",
            "category": "program_list",
            "program_name": "Ph.D.",
            "title": "Doctoral Programmes at DAU",
            "h1": "Doctoral Programmes",
            "authorization": ["public"],
            "text": "DAU offers Ph.D. programmes in ICT and allied areas.",
        },
        # 3. Faculty (regular + adjunct)
        {
            "chunk_id": "c_fac_1",
            "document_id": "doc_fac_hp",
            "relative_path": "data/faculty/regular/Hemant_Patil.md",
            "cluster": "faculty",
            "category": "faculty_profile",
            "faculty_name": "Prof. Hemant Patil",
            "course_code": "CT437",
            "title": "Prof. Hemant Patil — Faculty Profile",
            "h1": "Prof. Hemant Patil",
            "h2": "Research Interests and Office",
            "authorization": ["public"],
            "text": "Prof. Hemant Patil researches Speech Processing and teaches CT437. Office FB-4105.",
        },
        {
            "chunk_id": "c_fac_2",
            "document_id": "doc_fac_st",
            "relative_path": "data/faculty/regular/Saurabh_Tiwari.md",
            "cluster": "faculty",
            "category": "faculty_profile",
            "faculty_name": "Prof. Saurabh Tiwari",
            "course_code": "IT314",
            "title": "Prof. Saurabh Tiwari — Faculty Profile",
            "h1": "Prof. Saurabh Tiwari",
            "h2": "Research Interests",
            "authorization": ["public"],
            "text": "Prof. Saurabh Tiwari researches Software Engineering and teaches IT314.",
        },
        {
            "chunk_id": "c_fac_adj_1",
            "document_id": "doc_fac_adj",
            "relative_path": "data/faculty/adjunct/Adjunct_Faculty.md",
            "cluster": "faculty",
            "category": "faculty_profile",
            "faculty_name": "Dr. Adjunct Mentor",
            "title": "Adjunct Faculty Directory",
            "authorization": ["public"],
            "text": "Adjunct faculty members at DAU.",
        },
        # 4. Mixed-authorization folder (policies: public + superadmin secret doc)
        {
            "chunk_id": "c_pol_pub_1",
            "document_id": "doc_pol_att",
            "relative_path": "data/policies/Attendance_Policy.md",
            "cluster": "policies",
            "category": "policy",
            "title": "Student Attendance and Leave Policy",
            "h1": "Attendance Policy",
            "h2": "Medical Leave Rules",
            "authorization": ["public"],
            "text": "Minimum 80% attendance is required across all courses.",
        },
        {
            "chunk_id": "c_pol_secret_1",
            "document_id": "doc_pol_secret",
            "relative_path": "data/policies/Board_Confidential_Audit.md",
            "cluster": "policies",
            "category": "confidential_audit",
            "title": "SUPERSECRET_BOARD_AUDIT_2026",
            "h1": "Confidential Board Audit",
            "authorization": ["superadmin"],
            "text": "Confidential salary and board audit details.",
        },
        # 5. Strictly restricted folder (internal_policies: faculty/superadmin ONLY)
        {
            "chunk_id": "c_intpol_1",
            "document_id": "doc_intpol_hr",
            "relative_path": "data/internal_policies/Faculty_HR_Leave_Rules.md",
            "cluster": "internal_policies",
            "category": "internal_policy",
            "title": "INTERNAL_ONLY_HR_APPRAISAL_RULES",
            "h1": "Internal HR Leave and Appraisal Policy",
            "authorization": ["faculty", "superadmin"],
            "text": "Internal faculty sabbatical and HR appraisal policy.",
        },
        # 6. Admissions, Placements, Student Services, Infrastructure, Research, Events, Notices
        {
            "chunk_id": "c_adm_1",
            "document_id": "doc_adm_ug",
            "relative_path": "data/admissions/undergraduate/BTech_Admissions_2026.md",
            "cluster": "admissions",
            "category": "admissions",
            "program_name": "B.Tech ICT",
            "title": "B.Tech Admissions Eligibility and Scholarships",
            "h1": "Undergraduate Admissions",
            "h2": "Eligibility, JEE Cutoff and Tuition Fees",
            "authorization": ["public"],
            "text": "B.Tech admissions use JEE Main and GUJCET ranks. Merit scholarships available.",
        },
        {
            "chunk_id": "c_plc_1",
            "document_id": "doc_plc_2025",
            "relative_path": "data/placements/Placement_Statistics_2025.md",
            "cluster": "placements",
            "category": "placements",
            "title": "DAU Placement Statistics and Recruiters",
            "h1": "Placements",
            "h2": "Highest and Average Package",
            "authorization": ["public"],
            "text": "Top recruiters include Google, Microsoft, Goldman Sachs. Average package 16 LPA.",
        },
        {
            "chunk_id": "c_ss_1",
            "document_id": "doc_ss_hostel",
            "relative_path": "data/student_services/Hostel_and_Mess_Fees.md",
            "cluster": "student_services",
            "category": "student_services",
            "title": "Hostel Fees, Mess Facilities and Library Hours",
            "h1": "Student Services",
            "h2": "Hostel and Library",
            "authorization": ["public"],
            "text": "Hostel fee is INR 35,000 per semester. Resource Centre open 8 AM to midnight.",
        },
        {
            "chunk_id": "c_res_1",
            "document_id": "doc_res_labs",
            "relative_path": "data/research/Speech_and_AI_Labs.md",
            "cluster": "research",
            "category": "research",
            "faculty_name": "Prof. Hemant Patil",
            "title": "Research Labs and Seed Grant Policy",
            "h1": "Research Centres",
            "authorization": ["public"],
            "text": "Speech Research Lab led by Prof. Hemant Patil. Seed grant up to 5 Lakhs.",
        },
        {
            "chunk_id": "c_evt_1",
            "document_id": "doc_evt_synapse",
            "relative_path": "data/events/Synapse_2026.md",
            "cluster": "events",
            "category": "events",
            "title": "Synapse Annual Tech and Cultural Festival",
            "h1": "Synapse 2026",
            "authorization": ["public"],
            "text": "Synapse is DAU's annual cultural festival held in February.",
        },
        {
            "chunk_id": "c_not_1",
            "document_id": "doc_not_1",
            "relative_path": "data/notices/Exam_Notice_2026.md",
            "cluster": "notices",
            "category": "notices",
            "title": "Mid-Sem Examination Notice",
            "h1": "Notice",
            "authorization": ["public"],
            "text": "Mid-semester exams begin next Monday.",
        },
        # 7. Unicode folder name support
        {
            "chunk_id": "c_uni_1",
            "document_id": "doc_uni_gu",
            "relative_path": "data/announcements/ગુજરાતી_નોટિસ/Scholarship_Notice.md",
            "cluster": "announcements",
            "category": "announcements",
            "title": "ગુજરાતી સ્કોલરશિપ નોટિસ",
            "authorization": ["public"],
            "text": "ગુજરાતી સ્કોલરશિપ અને ફી માફી જાહેરાત.",
        },
        # 8. Large noise folder to test folder-size bias control (30 generic chunks in administration)
        *[
            {
                "chunk_id": f"c_admin_noise_{i}",
                "document_id": f"doc_admin_{i}",
                "relative_path": f"data/administration/Admin_Circular_{i}.md",
                "cluster": "administration",
                "category": "administration",
                "title": f"Administration Circular {i} Policy",
                "authorization": ["public"],
                "text": f"General administration office circular number {i}.",
            }
            for i in range(30)
        ],
    ]


@pytest.fixture
def sample_registry() -> AuthorizedFolderRegistry:
    return AuthorizedFolderRegistry.from_chunks(make_sample_corpus_chunks(), source_label="test_corpus")


@pytest.fixture
def sample_engine(sample_registry: AuthorizedFolderRegistry) -> FolderSelectionEngine:
    return FolderSelectionEngine(registry=sample_registry, config=FolderSelectionConfig())


def make_understanding(
    query: str,
    *,
    requirements: tuple[InformationRequirement, ...] | None = None,
    mentions: tuple[EntityMention, ...] = (),
    constraints: tuple[ScopedConstraint, ...] = (),
    request_id: str = "req-test",
) -> SemanticUnderstandingResult:
    reqs = requirements or (
        InformationRequirement(
            id="R1",
            parent_question_id="Q1",
            query=query,
            operation="RETRIEVE",
        ),
    )
    return SemanticUnderstandingResult(
        request_id=request_id,
        original_query=query,
        normalized_query=query,
        followup=FollowupResult(context_relation=ContextRelation.NEW),
        rewrite=RewriteResult(
            original_query=query,
            standalone_query=query,
            status=RewriteStatus.UNCHANGED,
        ),
        decomposition=DecompositionResult(
            decomposition_types=(DecompositionType.ATOMIC,),
            requirements=reqs,
            constraints=constraints,
        ),
        extraction=EntityExtractionResult(
            mentions=mentions,
            constraints=constraints,
            subquery_entity_map={r.id: r.entity_refs for r in reqs if r.entity_refs},
        ),
        processing_mode=ProcessingMode.DETERMINISTIC,
        status=SemanticUnderstandingStatus.COMPLETE,
        diagnostics=UnderstandingDiagnostics(
            request_id=request_id,
            processing_mode=ProcessingMode.DETERMINISTIC,
            followup_classification="new",
            rewrite_status="unchanged",
            subquery_count=len(reqs),
        ),
    )


def make_ambiguity_result(
    understanding: SemanticUnderstandingResult,
    *,
    overall_decision: ResolutionDecision = ResolutionDecision.PROCEED_UNCHANGED,
    req_resolutions: tuple[RequirementResolution, ...] | None = None,
    delegated_domain: str | None = None,
) -> AmbiguityResolutionResult:
    if req_resolutions is None:
        req_resolutions = tuple(
            RequirementResolution(
                requirement_id=r.id,
                parent_question_id=r.parent_question_id,
                original_query=understanding.original_query,
                resolved_query=r.query,
                status=RequirementStatus.READY,
                decision=overall_decision,
            )
            for r in understanding.decomposition.requirements
        )
    ready_ids = tuple(
        rr.requirement_id for rr in req_resolutions
        if rr.status in (
            RequirementStatus.READY,
            RequirementStatus.READY_WITH_ASSUMPTION,
            RequirementStatus.READY_WITH_ALTERNATIVES,
            RequirementStatus.DEFERRED_TO_RETRIEVAL,
        )
    )
    blocked_ids = tuple(
        rr.requirement_id for rr in req_resolutions if rr.requirement_id not in ready_ids
    )
    return AmbiguityResolutionResult(
        request_id=understanding.request_id,
        overall_decision=overall_decision,
        original_understanding=understanding,
        reconciled_understanding=understanding,
        requirement_resolutions=req_resolutions,
        delegated_domain=delegated_domain,
        ready_requirement_ids=ready_ids,
        blocked_requirement_ids=blocked_ids,
        diagnostics=ResolutionDiagnostics(request_id=understanding.request_id),
    )
