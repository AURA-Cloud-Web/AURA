"""Shared fixtures and builders for AURA Node 11 (REARE) tests."""
from __future__ import annotations

from typing import Any

import pytest

from pipeline.ambiguity import (
    AmbiguityResolutionEngine,
    AmbiguityResolutionInput,
    PendingClarificationStore,
    ResolutionBudget,
    build_ambiguity_input,
)
from pipeline.understanding.node10_entities.candidate_lookup import (
    AuthorizedEntityIndex,
    EntityRecord,
)
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AmbiguityRecord,
    AuthorizationScope,
    ContextRelation,
    ConversationOperation,
    DecompositionResult,
    DecompositionType,
    DependencyEdge,
    EntityCandidate,
    EntityExtractionResult,
    EntityMention,
    FollowupResult,
    HistoryMessage,
    InformationRequirement,
    OutputVariable,
    ProcessingMode,
    ReferenceBinding,
    RequestedAttribute,
    ResolutionStatus,
    RewriteResult,
    RewriteStatus,
    SemanticUnderstandingResult,
    SemanticUnderstandingStatus,
    UnderstandingDiagnostics,
    VariableBinding,
)


@pytest.fixture
def sample_entity_index() -> AuthorizedEntityIndex:
    """Rich synthetic DAU entity index with multi-offering courses, faculty collisions, and RBAC scopes."""
    records = [
        # Faculty with colliding initials "AM"
        EntityRecord(
            canonical_id="faculty:amit_mankodi",
            entity_type="FACULTY",
            canonical_name="Amit Mankodi",
            aliases=("Prof Amit Mankodi", "Dr Amit Mankodi", "Prof. Mankodi", "AM"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT", "courses": ["IT227", "CS201"]},
        ),
        EntityRecord(
            canonical_id="faculty:arpit_mehta",
            entity_type="FACULTY",
            canonical_name="Arpit Mehta",
            aliases=("Prof Arpit Mehta", "Dr Arpit Mehta", "Prof. Mehta", "AM"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "Mathematics", "courses": ["SC205"]},
        ),
        # Faculty with unique initials "PM"
        EntityRecord(
            canonical_id="faculty:prasenjit_majumder",
            entity_type="FACULTY",
            canonical_name="Prasenjit Majumder",
            aliases=("Prof Prasenjit Majumder", "Dr Prasenjit Majumder", "PM"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT", "courses": ["IT412"]},
        ),
        # Restricted faculty-only / admin-only entity (must NEVER leak to public/student)
        EntityRecord(
            canonical_id="faculty:confidential_dean_committee",
            entity_type="FACULTY",
            canonical_name="Arjun Malhotra",
            aliases=("AM", "Dr Arjun Malhotra"),
            authorization_scope=("superadmin", "dean_academic"),
            metadata={"department": "Academic Senate", "restricted": True},
        ),
        # Faculty Shruti Bhilare (second instructor of IT227)
        EntityRecord(
            canonical_id="faculty:shruti_bhilare",
            entity_type="FACULTY",
            canonical_name="Shruti Bhilare",
            aliases=("Prof Shruti Bhilare", "Dr Shruti Bhilare", "SB"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT", "courses": ["IT227"]},
        ),
        # Multi-offering course IT227 (2 offerings: Amit Mankodi & Shruti Bhilare)
        EntityRecord(
            canonical_id="IT227",
            entity_type="COURSE",
            canonical_name="IT227",
            aliases=("Computer Systems", "IT-227"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"course_names": ["Computer Systems"], "offering_count": 2, "has_multiple_offerings": True},
        ),
        EntityRecord(
            canonical_id="IT227:2025-26:Winter:amit_mankodi",
            entity_type="COURSE_OFFERING",
            canonical_name="IT227 (Amit Mankodi / Winter / 2025-26)",
            aliases=("IT227",),
            authorization_scope=("public", "student", "faculty"),
            temporal_scope="2025-26",
            metadata={
                "course_code": "IT227",
                "instructor": "Amit Mankodi",
                "academic_year": "2025-26",
                "semester": "Winter",
            },
        ),
        EntityRecord(
            canonical_id="IT227:2025-26:Winter:shruti_bhilare",
            entity_type="COURSE_OFFERING",
            canonical_name="IT227 (Shruti Bhilare / Winter / 2025-26)",
            aliases=("IT227",),
            authorization_scope=("public", "student", "faculty"),
            temporal_scope="2025-26",
            metadata={
                "course_code": "IT227",
                "instructor": "Shruti Bhilare",
                "academic_year": "2025-26",
                "semester": "Winter",
            },
        ),
        # Course abbreviation ML -> two courses
        EntityRecord(
            canonical_id="IT441",
            entity_type="COURSE",
            canonical_name="IT441",
            aliases=("Machine Learning", "ML"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"course_names": ["Machine Learning"], "programme": "B.Tech ICT"},
        ),
        EntityRecord(
            canonical_id="CS612",
            entity_type="COURSE",
            canonical_name="CS612",
            aliases=("Machine Learning", "Advanced Machine Learning", "ML"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"course_names": ["Advanced Machine Learning"], "programme": "M.Tech ICT"},
        ),
        # Programmes
        EntityRecord(
            canonical_id="prog:btech_ict",
            entity_type="PROGRAMME",
            canonical_name="B.Tech ICT",
            aliases=("BTech ICT", "B.Tech in ICT"),
            authorization_scope=("public", "student", "faculty"),
        ),
        EntityRecord(
            canonical_id="prog:mtech_ict",
            entity_type="PROGRAMME",
            canonical_name="M.Tech ICT",
            aliases=("MTech ICT", "M.Tech in ICT"),
            authorization_scope=("public", "student", "faculty"),
        ),
        EntityRecord(
            canonical_id="prog:msc_it",
            entity_type="PROGRAMME",
            canonical_name="M.Sc IT",
            aliases=("MSc IT",),
            authorization_scope=("public", "student", "faculty"),
        ),
        # Policies (multiple versions)
        EntityRecord(
            canonical_id="policy:academic_regulations_2024",
            entity_type="POLICY",
            canonical_name="Academic Regulations 2024",
            aliases=("academic regulations", "attendance policy", "exam policy"),
            authorization_scope=("public", "student", "faculty"),
            temporal_scope="2024-25",
            metadata={"academic_year": "2024-25", "version": "2024"},
        ),
        EntityRecord(
            canonical_id="policy:academic_regulations_2026",
            entity_type="POLICY",
            canonical_name="Academic Regulations 2026",
            aliases=("academic regulations", "attendance policy", "exam policy"),
            authorization_scope=("public", "student", "faculty"),
            temporal_scope="2025-26",
            metadata={"academic_year": "2025-26", "version": "2026"},
        ),
    ]
    return AuthorizedEntityIndex.from_records(records)


@pytest.fixture
def initials_choices() -> dict[str, tuple[str, ...]]:
    return {
        "AM": ("Amit Mankodi", "Arpit Mehta"),
        "PM": ("Prasenjit Majumder",),
        "SB": ("Shruti Bhilare",),
    }


def make_understanding(
    query: str,
    *,
    request_id: str = "req_test_1",
    standalone_query: str | None = None,
    requirements: tuple[InformationRequirement, ...] | None = None,
    dependency_edges: tuple[DependencyEdge, ...] = (),
    structural_valid: bool = True,
    mentions: tuple[EntityMention, ...] = (),
    candidates: tuple[EntityCandidate, ...] = (),
    requested_attributes: tuple[RequestedAttribute, ...] = (),
    unresolved_references: tuple[ReferenceBinding, ...] = (),
    reference_bindings: tuple[ReferenceBinding, ...] = (),
    ambiguities: tuple[AmbiguityRecord, ...] = (),
    unknown_mention_ids: tuple[str, ...] = (),
    unresolved_mention_ids: tuple[str, ...] = (),
    context_relation: ContextRelation = ContextRelation.NEW,
    status: SemanticUnderstandingStatus = SemanticUnderstandingStatus.COMPLETE,
) -> SemanticUnderstandingResult:
    """Build a valid SemanticUnderstandingResult for Node 11 unit & E2E tests."""
    sq = standalone_query or query
    reqs = requirements or (
        InformationRequirement(
            id="R1",
            parent_question_id="Q1",
            query=sq,
            operation="RETRIEVE",
            requested_attributes=tuple(a.name for a in requested_attributes),
        ),
    )
    return SemanticUnderstandingResult(
        request_id=request_id,
        original_query=query,
        normalized_query=query,
        followup=FollowupResult(
            context_relation=context_relation,
            operations=(ConversationOperation.ASK,),
        ),
        rewrite=RewriteResult(
            original_query=query,
            standalone_query=sq,
            reference_bindings=reference_bindings,
            unresolved_references=unresolved_references,
            status=RewriteStatus.RESOLVED if sq != query else RewriteStatus.UNCHANGED,
        ),
        decomposition=DecompositionResult(
            decomposition_types=(
                DecompositionType.MULTI_HOP if dependency_edges
                else (DecompositionType.PARALLEL if len(reqs) > 1 else DecompositionType.ATOMIC),
            ),
            requirements=reqs,
            dependency_edges=dependency_edges,
            structural_valid=structural_valid,
        ),
        extraction=EntityExtractionResult(
            mentions=mentions,
            candidates=candidates,
            requested_attributes=requested_attributes,
            unknown_mention_ids=unknown_mention_ids,
            unresolved_mention_ids=unresolved_mention_ids,
        ),
        ambiguities=ambiguities,
        processing_mode=ProcessingMode.DETERMINISTIC,
        status=status,
        diagnostics=UnderstandingDiagnostics(
            request_id=request_id,
            processing_mode=ProcessingMode.DETERMINISTIC,
            followup_classification=context_relation.value,
            rewrite_status="unchanged",
            subquery_count=len(reqs),
            entity_count=len(mentions),
            unresolved_reference_count=len(unresolved_references),
            ambiguous_candidate_count=len(ambiguities),
            semantic_model_calls=0,
        ),
    )


def make_input(
    understanding: SemanticUnderstandingResult,
    *,
    auth_scope: AuthorizationScope | None = None,
    academic_scope: AcademicScopeSnapshot | None = None,
    selected_history: tuple[HistoryMessage, ...] = (),
    thread_summary: str | None = None,
    faculty_initials_choices: dict[str, tuple[str, ...]] | None = None,
    folder_plan: dict[str, Any] | None = None,
    precheck_result: Any = None,
    budget: ResolutionBudget | None = None,
    reference_date: str | None = "2026-01-15",
) -> AmbiguityResolutionInput:
    return build_ambiguity_input(
        understanding,
        authorization_scope=auth_scope or AuthorizationScope(
            effective_role="student",
            allowed_roles=("public", "student"),
            user_id="202301001",
            thread_id="thread_1",
            authenticated=True,
        ),
        academic_scope=academic_scope,
        selected_history=selected_history,
        thread_summary=thread_summary,
        faculty_initials_choices=faculty_initials_choices,
        folder_plan=folder_plan,
        precheck_result=precheck_result,
        budget=budget,
        reference_date=reference_date,
    )


@pytest.fixture
def engine(sample_entity_index: AuthorizedEntityIndex) -> AmbiguityResolutionEngine:
    return AmbiguityResolutionEngine(
        entity_index=sample_entity_index,
        clarification_store=PendingClarificationStore(),
    )
