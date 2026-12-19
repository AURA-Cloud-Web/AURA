"""Phase 3: Comprehensive Semantic Accuracy, Preservation & Contextual Intelligence Test Suite (Nodes 5-11).

Covers:
- Disjoint Development, Validation, and Locked Holdout partitions (zero leakage)
- Node 5: Compound query detection (English + Gujarati/Hindi/Hinglish/Romanized + negative controls)
- Node 6: Intent classification (public/personal/timetable/rework/greeting/restricted + multilingual)
- Node 7: Follow-up detection (bare demonstratives, pronouns, corrections, refinements, transforms, topic shifts)
- Node 8: Standalone query rewriting (resolve-then-render, protected spans, negation, no recency guessing)
- Node 9: Query decomposition (DAG, bindings, scoped constraints, logical operators, limits)
- Node 10: Entity extraction (temporal kind separation, subquery mapping, ambiguous abbrevs, authorization)
- Node 11: Ambiguity resolution (unnecessary clarification rate, risk-aware decisions, continuation)
- Cross-node end-to-end semantic consistency (Nodes 5 -> 7 -> 8 -> 9 -> 10 -> 11)
- Metamorphic & fault-injection semantic resilience tests
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAG_ROOT = Path(__file__).resolve().parents[2]
SERVER_ROOT = RAG_ROOT.parent
for p in (str(RAG_ROOT), str(SERVER_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from pipeline.ambiguity.engine import AmbiguityResolutionEngine
from pipeline.ambiguity.schemas import (
    AmbiguityResolutionInput,
    ResolutionDecision,
)
from pipeline.compound_detection.compound_engine import analyze_compound_query
from pipeline.intent_planning.classification import classify_local, domains, scope
from pipeline.intent_planning.schemas import Domain, Intent, Scope
from pipeline.understanding import FollowUpType
from pipeline.understanding.node7_followup.detector import FollowupDetector
from pipeline.understanding.node8_rewriting.frame_renderer import StandaloneRewriter
from pipeline.understanding.node9_decomposition.decomposer import QueryDecomposer
from pipeline.understanding.node10_entities.candidate_lookup import (
    AuthorizedEntityIndex,
    EntityRecord,
)
from pipeline.understanding.node10_entities.extractor import EntityExtractor
from pipeline.understanding.schemas import ResolvedQuestion
from pipeline.understanding.semantic_schemas import (
    AuthorizationScope,
    ContextRelation,
    ConversationOperation,
    DecompositionType,
    DependencyEdge,
    HistoryMessage,
    InformationRequirement,
    ParentQuestionRef,
    ProcessingMode,
    ResolutionStatus,
    RewriteStatus,
    SemanticUnderstandingResult,
    SharedSemanticProposal,
    TemporalKind,
    UnderstandingDiagnostics,
    UnderstandingInput,
    UpstreamCompoundSnapshot,
    UpstreamPrecheckSnapshot,
)
from pipeline.understanding.signals import analyze_signals

# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------

def _make_index() -> AuthorizedEntityIndex:
    records = (
        EntityRecord(
            canonical_id="COURSE:IE406",
            canonical_name="IE406",
            entity_type="COURSE",
            aliases=("IE-406", "IE 406"),
            authorization_scope=("public",),
        ),
        EntityRecord(
            canonical_id="COURSE:IT582",
            canonical_name="IT582",
            entity_type="COURSE",
            aliases=("IT-582", "IT 582"),
            authorization_scope=("public",),
        ),
        EntityRecord(
            canonical_id="COURSE:CS301",
            canonical_name="CS301",
            entity_type="COURSE",
            aliases=("CS-301", "Machine Learning", "ML"),
            authorization_scope=("public",),
        ),
        EntityRecord(
            canonical_id="COURSE:CS412",
            canonical_name="CS412",
            entity_type="COURSE",
            aliases=("CS-412", "Applied Machine Learning", "ML"),
            authorization_scope=("public",),
        ),
        EntityRecord(
            canonical_id="PROG:BTECH_ICT",
            canonical_name="B.Tech ICT",
            entity_type="PROGRAMME",
            aliases=("BTech ICT", "B.Tech (ICT)", "ICT"),
            authorization_scope=("public",),
        ),
        EntityRecord(
            canonical_id="PROG:BTECH_MNC",
            canonical_name="B.Tech MnC",
            entity_type="PROGRAMME",
            aliases=("MnC", "BTech MnC"),
            authorization_scope=("public",),
        ),
        EntityRecord(
            canonical_id="FAC:MANIK_GUPTA",
            canonical_name="Manik Gupta",
            entity_type="FACULTY",
            aliases=("Prof. Manik Gupta", "Dr. Manik Gupta"),
            authorization_scope=("public",),
        ),
        EntityRecord(
            canonical_id="FAC:ANISH_MATHURIA",
            canonical_name="Anish Mathuria",
            entity_type="FACULTY",
            aliases=("Prof. Anish Mathuria", "Dr. Anish Mathuria"),
            authorization_scope=("public",),
        ),
        EntityRecord(
            canonical_id="FAC:RESTRICTED_ADMIN",
            canonical_name="Internal Provost",
            entity_type="FACULTY",
            aliases=("Internal Provost",),
            authorization_scope=("superadmin",),
        ),
    )
    return AuthorizedEntityIndex(records)


def _make_understanding_input(
    query: str,
    history: list[tuple[str, str]] | None = None,
    *,
    parent_questions: list[str] | None = None,
    reference_date: str = "2026-12-18",
    role: str = "student",
) -> UnderstandingInput:
    hist_msgs = tuple(
        HistoryMessage(
            turn_id=f"T{idx + 1}",
            turn_index=idx + 1,
            role=r,
            content=c,
            source="selected_turn",
        )
        for idx, (r, c) in enumerate(history or [])
    )
    pqs = tuple(
        ParentQuestionRef(question_id=f"Q{idx + 1}", raw_text=t)
        for idx, t in enumerate(parent_questions or [query])
    )
    return UnderstandingInput(
        request_id="req_phase3_test",
        original_query=query,
        normalized_query=query,
        selected_history=hist_msgs,
        compound_result=UpstreamCompoundSnapshot(
            is_compound=len(pqs) > 1,
            parent_questions=pqs,
        ),
        precheck_result=UpstreamPrecheckSnapshot(status="ok"),
        authorization_scope=AuthorizationScope(
            user_id="student_1",
            thread_id="thread_phase3",
            effective_role=role,
            allowed_roles=(role, "public"),
            allow_personal_data=(role in {"student", "faculty", "superadmin"}),
        ),
        reference_date=reference_date,
    )


def _run_nodes_7_to_10(
    query: str,
    history: list[tuple[str, str]] | None = None,
    *,
    parent_questions: list[str] | None = None,
    role: str = "student",
) -> SemanticUnderstandingResult:
    req = _make_understanding_input(
        query, history, parent_questions=parent_questions, role=role
    )
    signals = analyze_signals(req)
    proposal = SharedSemanticProposal(
        source=ProcessingMode.DETERMINISTIC,
        standalone_query=req.original_query.strip(),
        llm_calls=0,
        latency_ms=0.0,
    )
    followup = FollowupDetector().process(req, signals, proposal)
    rewrite = StandaloneRewriter().process(req, signals, followup, proposal)
    decomp = QueryDecomposer().process(req, signals, rewrite, proposal)
    extraction, lookup_ms = EntityExtractor(index=_make_index()).process(
        req, signals, rewrite, decomp, proposal
    )
    return SemanticUnderstandingResult(
        request_id=req.request_id,
        original_query=req.original_query,
        normalized_query=req.normalized_query,
        followup=followup,
        rewrite=rewrite,
        decomposition=decomp,
        extraction=extraction,
        diagnostics=UnderstandingDiagnostics(
            request_id=req.request_id,
            processing_mode=ProcessingMode.DETERMINISTIC,
            followup_classification=followup.context_relation.value,
            rewrite_status=rewrite.status.value,
            subquery_count=len(decomp.requirements),
            entity_count=len(extraction.mentions),
            entity_lookup_latency_ms=lookup_ms,
        ),
    )


# ---------------------------------------------------------------------------
# Disjoint Partition Scenarios (Dev / Validation / Locked Holdout)
# ---------------------------------------------------------------------------

DEV_NODE5_CASES = [
    ("SEM-001", "What are B.Tech ICT fees and when does the semester start?", True),
    ("SEM-002", "DAU hostel fees ketli che ane placement average package ketlo che?", True),
    ("SEM-003", "होस्टल फीस कितनी है और प्लेसमेंट पैकेज कितना है?", True),
    ("SEM-004", "હોસ્ટેલ ફી કેટલી છે અને પ્લેસમેન્ટ પેકેજ કેટલો છે?", True),
    ("SEM-005", "Compare B.Tech ICT and B.Tech MnC admission requirements.", False),
    ("SEM-006", "What is the syllabus of data structures and algorithms?", False),
    ("SEM-007", "Explain research and development facilities at DAU.", False),
    ("SEM-008", "Show my classes between 2 and 4 PM tomorrow.", False),
]

VAL_NODE5_CASES = [
    ("SEM-009", "Admission eligibility kya hai aur last date kab hai?", True),
    ("SEM-010", "પ્રવેશ પાત્રતા શું છે અને છેલ્લી તારીખ ક્યારે છે?", True),
    ("SEM-011", "Scholarship ke liye apply kaise kare aur documents kya chahiye?", True),
    ("SEM-012", "Show my timetable and tell me library hours.", True),
    ("SEM-013", "What are the advantages and disadvantages of hostel life?", False),
    ("SEM-014", "What is the B.Tech ICT grading policy?", False),
]

HOLDOUT_NODE5_CASES = [
    ("SEM-015", "Library timings ketla che ane hostel rules shu che?", True),
    ("SEM-016", "परीक्षा कब शुरू होगी और एडमिट कार्ड कहां मिलेगा?", True),
    ("SEM-017", "પરીક્ષા ક્યારે છે તેમજ પરિણામ ક્યારે આવશે?", True),
    ("SEM-018", "Check my attendance, then show my exam schedule.", True),
    ("SEM-019", "Compare IE406 and IT582 syllabus.", False),
    ("SEM-020", "Who is the dean of research and development?", False),
]


# ---------------------------------------------------------------------------
# 1. Node 5: Compound Query Detection
# ---------------------------------------------------------------------------

class TestPhase3Node5CompoundDetection:
    @pytest.mark.parametrize("case_id,query,expected_compound", DEV_NODE5_CASES)
    def test_dev_compound_detection(self, case_id: str, query: str, expected_compound: bool) -> None:
        res = analyze_compound_query(query)
        assert res.is_compound is expected_compound, f"{case_id}: {query!r} -> {res}"

    @pytest.mark.parametrize("case_id,query,expected_compound", VAL_NODE5_CASES)
    def test_val_compound_detection(self, case_id: str, query: str, expected_compound: bool) -> None:
        res = analyze_compound_query(query)
        assert res.is_compound is expected_compound, f"{case_id}: {query!r} -> {res}"

    @pytest.mark.parametrize("case_id,query,expected_compound", HOLDOUT_NODE5_CASES)
    def test_holdout_compound_detection(self, case_id: str, query: str, expected_compound: bool) -> None:
        res = analyze_compound_query(query)
        assert res.is_compound is expected_compound, f"{case_id}: {query!r} -> {res}"

    def test_sem021_prohibited_clause_preserved(self) -> None:
        res = analyze_compound_query("Show my timetable and do not delete my events.")
        assert res.is_compound is True
        assert any(c.polarity == "prohibited" for c in res.clauses)

    def test_sem022_empty_query_fails_closed(self) -> None:
        res = analyze_compound_query("")
        assert res.degraded is True
        assert res.is_compound is None


# ---------------------------------------------------------------------------
# 2. Node 6: Intent Classification & Multilingual Domains
# ---------------------------------------------------------------------------

class TestPhase3Node6IntentClassification:
    @pytest.mark.parametrize(
        "case_id,query,expected_domain,expected_intent",
        [
            ("SEM-023", "What are the hostel fees at DAU?", Domain.HOSTEL, Intent.PUBLIC),
            ("SEM-024", "હોસ્ટેલ ફી કેટલી છે?", Domain.HOSTEL, Intent.PUBLIC),
            ("SEM-025", "प्रवेश पात्रता क्या है?", Domain.ADMISSIONS, Intent.PUBLIC),
            ("SEM-026", "छात्रवृत्ति के लिए कैसे आवेदन करें?", Domain.SCHOLARSHIPS, Intent.PUBLIC),
            ("SEM-027", "પરીક્ષા ક્યારે છે?", Domain.EXAM, Intent.PUBLIC),
            ("SEM-028", "Show my timetable for tomorrow.", Domain.TIMETABLE, Intent.TIMETABLE),
            ("SEM-029", "મારું ટાઈમટેબલ બતાવો", Domain.TIMETABLE, Intent.TIMETABLE),
            ("SEM-030", "मेरा टाइमटेबल दिखाओ", Domain.TIMETABLE, Intent.TIMETABLE),
            ("SEM-031", "Hello!", None, Intent.GREETING),
        ],
    )
    def test_multilingual_and_english_intent(
        self, case_id: str, query: str, expected_domain: Domain | None, expected_intent: Intent
    ) -> None:
        tags = domains(query)
        if expected_domain is not None:
            assert expected_domain in tags, f"{case_id}: expected {expected_domain} in {tags}"
        qrec = ResolvedQuestion(
            question_id="Q1",
            source_clause_ids=("C1",),
            original_text=query,
            standalone_query=query,
            followup_type=FollowUpType.NEW,
            standalone_resolved=True,
        )
        intent = classify_local(qrec, tags, pending=None)
        assert intent == expected_intent, f"{case_id}: expected {expected_intent}, got {intent}"

    def test_sem032_restricted_other_student_scope_preserved(self) -> None:
        assert scope("Show another student's CGPA and grades", "student") == Scope.RESTRICTED

    def test_sem033_transformation_intent_rework(self) -> None:
        qrec = ResolvedQuestion(
            question_id="Q1",
            source_clause_ids=("C1",),
            original_text="Make it shorter",
            standalone_query="Make it shorter",
            followup_type=FollowUpType.TRANSFORMATION,
            standalone_resolved=True,
        )
        assert classify_local(qrec, domains("Make it shorter"), pending=None) == Intent.REWORK


# ---------------------------------------------------------------------------
# 3. Node 7: Follow-up Detection (Anaphora, Corrections, Topic Shifts)
# ---------------------------------------------------------------------------

class TestPhase3Node7FollowupDetection:
    @pytest.mark.parametrize(
        "case_id,query,history,expected_relation",
        [
            (
                "SEM-034",
                "What is the deadline for that?",
                [("user", "Tell me about B.Tech ICT admissions.")],
                ContextRelation.CONTEXTUAL,
            ),
            (
                "SEM-035",
                "Is that mandatory for all students?",
                [("user", "Explain the DAU attendance policy.")],
                ContextRelation.CONTEXTUAL,
            ),
            (
                "SEM-036",
                "What about IT582?",
                [("user", "What is the grading policy for IE406 in Autumn 2026-27?")],
                ContextRelation.CONTEXTUAL,
            ),
            (
                "SEM-037",
                "No, semester 4.",
                [("user", "What are the B.Tech ICT courses in semester 3?")],
                ContextRelation.CONTEXTUAL,
            ),
            (
                "SEM-038",
                "Make it shorter.",
                [("assistant", "B.Tech ICT is a 4-year undergraduate programme...")],
                ContextRelation.CONTEXTUAL,
            ),
            (
                "SEM-039",
                "What is the library timing at DAU?",
                [("user", "Tell me about B.Tech ICT admissions.")],
                ContextRelation.NEW,
            ),
            (
                "SEM-040",
                "What is the deadline for that?",
                [],
                ContextRelation.UNKNOWN,
            ),
            (
                "SEM-041",
                "What are the courses that are offered in Autumn 2026-27?",
                [("user", "Tell me about hostel fees.")],
                ContextRelation.NEW,
            ),
            (
                "SEM-042",
                "Aur hostel fees?",
                [("user", "B.Tech ICT tuition fees kitni hai?")],
                ContextRelation.CONTEXTUAL,
            ),
            (
                "SEM-043",
                "અને પરીક્ષા તારીખ?",
                [("user", "B.Tech ICT એડમિશન પ્રક્રિયા શું છે?")],
                ContextRelation.CONTEXTUAL,
            ),
        ],
    )
    def test_followup_relations(
        self,
        case_id: str,
        query: str,
        history: list[tuple[str, str]],
        expected_relation: ContextRelation,
    ) -> None:
        req = _make_understanding_input(query, history)
        signals = analyze_signals(req)
        res = FollowupDetector().process(req, signals)
        assert res.context_relation == expected_relation, (
            f"{case_id}: {query!r} -> {res.context_relation}, expected {expected_relation}"
        )


# ---------------------------------------------------------------------------
# 4. Node 8: Standalone Query Rewriting & Semantic Preservation
# ---------------------------------------------------------------------------

class TestPhase3Node8Rewriting:
    def test_sem044_bare_demonstrative_resolved_preserving_preposition(self) -> None:
        out = _run_nodes_7_to_10(
            "What is the deadline for that?",
            history=[("user", "Tell me about B.Tech ICT admissions.")],
        )
        assert out.followup.context_relation == ContextRelation.CONTEXTUAL
        assert out.rewrite.status == RewriteStatus.RESOLVED
        assert "for B.Tech ICT" in out.rewrite.standalone_query
        assert "deadline" in out.rewrite.standalone_query.lower()

    def test_sem045_correction_replaces_semester_and_keeps_programme(self) -> None:
        out = _run_nodes_7_to_10(
            "No, semester 4.",
            history=[("user", "What is the curriculum of B.Tech ICT in semester 3?")],
        )
        assert out.followup.context_relation == ContextRelation.CONTEXTUAL
        assert ConversationOperation.CORRECT in out.followup.operations
        assert "B.Tech ICT" in out.rewrite.standalone_query
        assert "4" in out.rewrite.standalone_query

    def test_sem046_ambiguous_multi_candidate_pronoun_not_guessed_by_recency(self) -> None:
        out = _run_nodes_7_to_10(
            "What is his email?",
            history=[
                ("user", "Compare Prof. Manik Gupta and Prof. Anish Mathuria."),
            ],
        )
        assert out.rewrite.status == RewriteStatus.PARTIAL
        assert len(out.rewrite.unresolved_references) >= 1
        assert out.rewrite.unresolved_references[0].status == ResolutionStatus.AMBIGUOUS

    def test_sem047_negation_preserved_in_rewrite(self) -> None:
        out = _run_nodes_7_to_10(
            "Which courses do not require prerequisites?",
            history=[],
        )
        assert "not" in out.rewrite.standalone_query.lower()
        assert out.rewrite.semantic_frames[0].negated is True


# ---------------------------------------------------------------------------
# 5. Node 9: Query Decomposition & Node 10: Entity Extraction
# ---------------------------------------------------------------------------

class TestPhase3Nodes9And10:
    def test_sem048_multi_hop_dag_and_scoped_comparison(self) -> None:
        out_hop = _run_nodes_7_to_10(
            "Who teaches IE406, and what are their research interests and publications?"
        )
        assert out_hop.decomposition.structural_valid is True
        assert DecompositionType.HYBRID in out_hop.decomposition.decomposition_types
        assert len(out_hop.decomposition.requirements) == 3
        assert len(out_hop.decomposition.dependency_edges) == 2

        out_cmp = _run_nodes_7_to_10(
            "Compare IE406 in 2025-26 with IT582 in 2026-27."
        )
        assert out_cmp.decomposition.structural_valid is True
        assert DecompositionType.COMPARATIVE in out_cmp.decomposition.decomposition_types
        assert len(out_cmp.decomposition.requirements) == 2
        assert len(out_cmp.decomposition.constraints) == 2

    def test_sem049_entity_temporal_separation_and_rbac(self) -> None:
        out = _run_nodes_7_to_10(
            "What is the B.Tech ICT curriculum for 2024 admission batch in 2025-26 Autumn semester?",
            role="student",
        )
        kinds = {t.kind for t in out.extraction.temporal_scopes}
        assert TemporalKind.ADMISSION_BATCH in kinds
        assert TemporalKind.ACADEMIC_YEAR in kinds
        assert TemporalKind.SEMESTER in kinds
        # Restricted entity must never leak to student role
        out_priv = _run_nodes_7_to_10("Who is Internal Provost?", role="student")
        assert all(c.candidate_id != "FAC:RESTRICTED_ADMIN" for c in out_priv.extraction.candidates)


# ---------------------------------------------------------------------------
# 6. Node 11: Ambiguity Resolution & Cross-Node Consistency
# ---------------------------------------------------------------------------

class TestPhase3Node11AndCrossNode:
    def test_sem050_clear_query_no_unnecessary_clarification(self) -> None:
        out = _run_nodes_7_to_10("What is the grading policy for IE406?")
        inp = AmbiguityResolutionInput(
            request_id=out.request_id,
            original_query=out.original_query,
            normalized_query=out.normalized_query,
            understanding=out,
            authorization_scope=AuthorizationScope(
                user_id="student_1",
                thread_id="thread_phase3",
                effective_role="student",
                allowed_roles=("student", "public"),
            ),
        )
        res = AmbiguityResolutionEngine(entity_index=_make_index()).resolve(inp)
        assert res.overall_decision != ResolutionDecision.ASK_CLARIFICATION
        assert len(res.ready_requirement_ids) >= 1
        assert len(res.blocked_requirement_ids) == 0

    def test_metamorphic_irrelevant_history_invariance(self) -> None:
        q = "What is the grading policy for IE406?"
        out_no_hist = _run_nodes_7_to_10(q, history=[])
        out_with_hist = _run_nodes_7_to_10(
            q, history=[("user", "Tell me about hostel fees and mess menu.")]
        )
        assert out_no_hist.followup.context_relation == ContextRelation.NEW
        assert out_with_hist.followup.context_relation == ContextRelation.NEW
        assert out_no_hist.rewrite.standalone_query == out_with_hist.rewrite.standalone_query

    def test_fault_injection_cycle_rejected_in_node9(self) -> None:
        req = _make_understanding_input("Compare IE406 and IT582")
        signals = analyze_signals(req)
        r1 = InformationRequirement(id="q1", parent_question_id="Q1", query="A", depends_on=("q2",))
        r2 = InformationRequirement(id="q2", parent_question_id="Q1", query="B", depends_on=("q1",))
        proposal = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            standalone_query=req.original_query,
            requirements=(r1, r2),
            dependency_edges=(
                DependencyEdge(source_id="q2", target_id="q1"),
                DependencyEdge(source_id="q1", target_id="q2"),
            ),
        )
        followup = FollowupDetector().process(req, signals, proposal)
        rewrite = StandaloneRewriter().process(req, signals, followup, proposal)
        decomp = QueryDecomposer().process(req, signals, rewrite, proposal)
        assert decomp.structural_valid is False
        assert "dependency_cycle_detected" in decomp.diagnostics


def test_named_three_way_comparison_preserves_each_subject_and_attribute():
    from pipeline.retrieval.programme_match import programmes_in

    query = "Compare B.Tech ICT vs B.Tech MnC vs B.Tech EVD in terms of seats and fees."
    result = _run_nodes_7_to_10(query).decomposition
    assert result.structural_valid
    assert len(result.requirements) == 3
    assert {
        tuple(programmes_in(requirement.query)) for requirement in result.requirements
    } == {("btech-ict",), ("btech-mnc",), ("btech-evd",)}
    assert all({"intake", "fees"} <= set(requirement.requested_attributes)
               for requirement in result.requirements)


def test_valid_but_incomplete_model_comparison_is_recovered():
    from pipeline.retrieval.programme_match import programmes_in
    from pipeline.understanding.semantic_schemas import InformationRequirement

    query = "Compare B.Tech ICT vs B.Tech MnC vs B.Tech EVD in terms of seats and fees."
    request = _make_understanding_input(query)
    signals = analyze_signals(request)
    proposal = SharedSemanticProposal(
        source=ProcessingMode.DETERMINISTIC,
        standalone_query=query,
        requirements=(
            InformationRequirement(id="q1", parent_question_id="Q1", query="B.Tech ICT fees",
                                   operation="RETRIEVE"),
            InformationRequirement(id="q2", parent_question_id="Q1", query="B.Tech MnC fees",
                                   operation="RETRIEVE"),
        ),
    )
    followup = FollowupDetector().process(request, signals, proposal)
    rewrite = StandaloneRewriter().process(request, signals, followup, proposal)
    result = QueryDecomposer().process(request, signals, rewrite, proposal)
    assert result.structural_valid
    assert len(result.requirements) == 3
    assert {
        tuple(programmes_in(requirement.query)) for requirement in result.requirements
    } == {("btech-ict",), ("btech-mnc",), ("btech-evd",)}
    assert all({"intake", "fees"} <= set(requirement.requested_attributes)
               for requirement in result.requirements)
