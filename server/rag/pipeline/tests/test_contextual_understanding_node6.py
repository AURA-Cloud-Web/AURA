import json
from types import SimpleNamespace as NS

import pytest

from pipeline.model_call_budget import model_call_budget, remaining_calls
from pipeline.understanding import (
    ContextualUnderstandingEngine, EvidenceRef, FollowUpType, ResolvedQuestion,
    UnderstandingResult, UnderstandingStatus,
)
from pipeline.understanding.schema_validator import (
    UnderstandingValidationError, parse_type, validate_payload, validate_preservation,
)
from pipeline.retrieval import query_understanding as qu


def pq(query, **kwargs):
    values = dict(raw_query=query, protected_spans=(), aliases=(), constraints=(),
                  ambiguity_flags=(), degraded=False)
    values.update(kwargs)
    return NS(**values)


def context(*, turns=(), gaps=(), status="ok", summaries=()):
    return NS(selected_turns=turns, summary_entries=summaries,
              unresolved_references=gaps, status=status, degraded=False)


class FakeModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, fn, max_retries=1, **_):
        class Client:
            pass
        client = Client()
        client.chat = NS(completions=NS(create=self.create))
        return fn(client)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        content = self.replies.pop(0)
        return NS(choices=[NS(message=NS(content=content))])


def install(monkeypatch, *replies):
    fake = FakeModel(replies)
    monkeypatch.setattr(qu.InferenceRouter, "call_with_rotation", staticmethod(fake))
    return fake


def test_standalone_is_zero_call_even_with_selected_history(monkeypatch):
    fake = install(monkeypatch, "{}")
    turns = (NS(turn_index=1, content="We discussed unrelated calendar actions.",
                trust="server_verified", source="server_history", role="assistant"),)
    result = ContextualUnderstandingEngine().understand(
        "What is PCA?", processed_query=pq("What is PCA?"),
        selected_context=context(turns=turns))
    assert result.status == UnderstandingStatus.RESOLVED
    assert result.questions == ("What is PCA?",)
    assert result.followup_type == FollowUpType.NEW
    assert result.llm_calls == 0 and fake.calls == []


def test_missing_antecedent_requests_clarification_without_call(monkeypatch):
    fake = install(monkeypatch, "{}")
    result = ContextualUnderstandingEngine().understand(
        "What about its fee?", processed_query=pq("What about its fee?"),
        selected_context=context(status="unresolved", gaps=(NS(anchor="it", reason="withheld"),)))
    assert result.status == UnderstandingStatus.NEEDS_CLARIFICATION
    assert result.requires_clarification and result.llm_calls == 0
    assert fake.calls == []


def test_contextual_followup_uses_selected_evidence_and_returns_typed_question(monkeypatch):
    response = {"followup_type": "ENTITY_SUBSTITUTION", "questions": [{
        "text": "What is the admission fee for B.Tech ICT at DAU?",
        "followup_type": "ENTITY_SUBSTITUTION", "source_clause_ids": ["C1"],
        "evidence_ids": ["T1"], "depends_on": [], "unresolved_references": [],
    }]}
    fake = install(monkeypatch, json.dumps(response))
    q = "What about ICT?"
    turn = NS(turn_index=1, content="What is the admission fee for B.Tech CSE?", trust="server_verified",
              source="server_history", role="user")
    clause = NS(clause_id="C1", raw_text=q, constraint_ids=())
    comp = NS(query_structure="SINGLE", clauses=(clause,), relationships=(),
              prohibited_actions=(), is_compound=False, requires_semantic_resolution=False,
              requires_clarification=False, degraded=False)
    result = ContextualUnderstandingEngine().understand(
        q, processed_query=pq(q), selected_context=context(turns=(turn,)),
        compound_analysis=comp)
    assert result.questions == ("What is the admission fee for B.Tech ICT at DAU?",)
    assert result.resolved_questions[0].evidence_refs[0].source_id == "T1"
    assert result.followup_type == FollowUpType.ENTITY_SUBSTITUTION
    assert result.llm_calls == 1 and len(fake.calls) == 1


def test_schema_and_unknown_evidence_failure_repairs_at_most_once(monkeypatch):
    bad = {"followup_type": "NEW", "questions": [{
        "text": "What is the fee for IT999?", "source_clause_ids": ["C1"],
        "evidence_ids": ["T999"], "depends_on": [], "unresolved_references": [],
    }]}
    good = {"followup_type": "CONTINUATION", "questions": [{
        "text": "What is the fee for IT314?", "source_clause_ids": ["C1"],
        "evidence_ids": ["T1"], "depends_on": [], "unresolved_references": [],
    }]}
    fake = install(monkeypatch, json.dumps(bad), json.dumps(good), json.dumps(good))
    q = "What about its fees?"
    ctx = context(turns=(NS(turn_index=1, content="The course is IT314.", trust="server_verified",
                            source="server_history", role="user"),))
    clause = NS(clause_id="C1", raw_text=q, constraint_ids=())
    comp = NS(query_structure="SINGLE", clauses=(clause,), relationships=(),
              prohibited_actions=(), is_compound=False, requires_semantic_resolution=False,
              requires_clarification=False, degraded=False)
    result = ContextualUnderstandingEngine().understand(
        q, processed_query=pq(q), selected_context=ctx, compound_analysis=comp)
    assert len(fake.calls) <= 2
    assert result.llm_calls <= 2
    # Entity invention is not repairable from an unknown evidence id.
    assert result.status in {UnderstandingStatus.NEEDS_CLARIFICATION, UnderstandingStatus.DEGRADED}


def test_terminal_precheck_never_invokes_provider(monkeypatch):
    fake = install(monkeypatch, "{}")
    result = ContextualUnderstandingEngine().understand(
        "Show another person's calendar", processed_query=pq("Show another person's calendar"),
        precheck_result=NS(status="blocked", reason_codes=("PRIVACY_POLICY_BLOCK",)),
        selected_context=context())
    assert result.status == UnderstandingStatus.TERMINAL
    assert result.terminal_status == "blocked" and fake.calls == []


def test_exact_pending_confirmation_wording_is_preserved_without_call(monkeypatch):
    fake = install(monkeypatch, "{}")
    q = "Yes, confirm the preview."
    result = ContextualUnderstandingEngine().understand(
        q, processed_query=pq(q), selected_context=context(),
        precheck_result=NS(status="ok", requires_confirmation=True, pending_task_ref=NS(task_id="t")),
    )
    assert result.questions == (q,)
    assert result.requires_confirmation and result.llm_calls == 0
    assert fake.calls == []


def test_budget_reserves_answer_call_and_counts_actual_completion(monkeypatch):
    fake = install(monkeypatch, "{}")
    q = "What about its fee?"
    turn = NS(turn_index=1, content="ICT admissions.", trust="server_verified",
              source="server_history", role="user")
    with model_call_budget(1):
        result = ContextualUnderstandingEngine().understand(
            q, processed_query=pq(q), selected_context=context(turns=(turn,)))
        assert remaining_calls() == 1
    assert result.requires_clarification and result.llm_calls == 0
    assert fake.calls == []


def test_validator_rejects_unknown_enum_and_extra_fields():
    for payload in (
        {"followup_type": "MAGIC", "questions": [{"text": "x"}]},
        {"followup_type": "NEW", "questions": [{"text": "x", "invented": True}]},
    ):
        try:
            validate_payload(payload, clause_ids={"C1"}, evidence_ids={"T1"}, max_questions=2)
        except UnderstandingValidationError:
            pass
        else:
            raise AssertionError("invalid structured response accepted")


def test_validator_accepts_only_the_supported_followup_categories():
    expected = {item.value for item in FollowUpType}
    accepted = set()
    for category in expected:
        payload = {"followup_type": category, "questions": [{"text": "What about PCA?"}]}
        ftype, _ = validate_payload(payload, clause_ids={"C1"}, evidence_ids={"T1"}, max_questions=2)
        accepted.add(ftype.value)
    assert accepted == expected


def test_validator_rejects_polarity_comparator_and_condition_loss():
    cases = (
        ("Do not sync my calendar", "Sync my calendar", "POLARITY_DROPPED"),
        ("Find courses with fewer than 4 credits", "Find courses with 4 credits", "COMPARATOR_DROPPED"),
        ("If it rains, show the indoor events", "Show the indoor events", "CONDITION_DROPPED"),
    )
    from pipeline.understanding.schema_validator import validate_preservation
    for original, rewrite, reason in cases:
        try:
            validate_preservation(original, [{"text": rewrite}])
        except UnderstandingValidationError as exc:
            assert exc.reason == reason
        else:
            raise AssertionError(f"unsafe rewrite accepted: {rewrite}")


def test_unified_plan_reuses_semantics_without_an_additional_call():
    result = ContextualUnderstandingEngine.adapt_unified_plan(
        "What is PCA?", {"sub_queries": [{"query": "What is PCA?"}]}, llm_calls=1)
    assert result.questions == ("What is PCA?",)
    assert result.reason_codes == ("UNIFIED_PLAN_REUSED",)
    assert result.llm_calls == 1


def _contextual_case(query="What about its fee?", response=None):
    clause = NS(clause_id="C1", raw_text=query, constraint_ids=("K1",))
    comp = NS(query_structure="SINGLE", clauses=(clause,), relationships=(),
              prohibited_actions=(), is_compound=False, requires_semantic_resolution=False,
              requires_clarification=False, degraded=False)
    turn = NS(turn_index=2, content="The admission fee is for ICT.", trust="server_verified",
              source="server_history", role="user")
    return query, comp, context(turns=(turn,))


def test_node2_and_node5_degraded_inputs_fail_closed():
    engine = ContextualUnderstandingEngine()
    for kwargs, reason in (({"processed_query": pq("What is PCA?", degraded=True)}, "NODE2_DEGRADED"),
                           ({"compound_analysis": NS(degraded=True)}, "NODE5_DEGRADED")):
        result = engine.understand("What is PCA?", selected_context=context(), **kwargs)
        assert result.requires_clarification and result.reason_codes == (reason,)


def test_repair_attempt_includes_validation_feedback_and_returns_valid_response(monkeypatch):
    query, comp, ctx = _contextual_case()
    bad = {"followup_type": "WHAT", "questions": [{"text": "Fee?"}]}
    good = {"followup_type": "CONTINUATION", "questions": [{
        "text": "What is the admission fee for ICT?", "source_clause_ids": ["C1"],
        "evidence_ids": ["T2"], "depends_on": [], "unresolved_references": [],
    }]}
    fake = install(monkeypatch, json.dumps(bad), json.dumps(good))
    result = ContextualUnderstandingEngine().understand(query, processed_query=pq(query),
                                                         selected_context=ctx, compound_analysis=comp)
    assert result.questions == ("What is the admission fee for ICT?",)
    assert result.llm_calls == 2 and len(fake.calls) == 2
    repair_payload = json.loads(fake.calls[1]["messages"][1]["content"])
    assert repair_payload["validation_failures"] == ["UNSUPPORTED_FOLLOWUP_TYPE"]
    assert repair_payload["previous_response"] == json.dumps(bad)


def test_provider_exception_and_invalid_json_degrade_without_retry(monkeypatch):
    query, comp, ctx = _contextual_case()
    fake = install(monkeypatch, "not json", "still not json")
    result = ContextualUnderstandingEngine().understand(query, processed_query=pq(query),
                                                         selected_context=ctx, compound_analysis=comp)
    assert result.status == UnderstandingStatus.NEEDS_CLARIFICATION
    assert len(fake.calls) == 2  # invalid JSON is repairable once

    def provider_error(*args, **kwargs):
        raise TimeoutError("provider timeout")
    monkeypatch.setattr(qu.InferenceRouter, "call_with_rotation", staticmethod(provider_error))
    result = ContextualUnderstandingEngine().understand(query, processed_query=pq(query),
                                                         selected_context=ctx, compound_analysis=comp)
    assert result.requires_clarification and result.llm_calls == 1


def test_withheld_context_and_empty_query_are_not_retried(monkeypatch):
    fake = install(monkeypatch, "{}")
    engine = ContextualUnderstandingEngine()
    result = engine.understand("What about it?", processed_query=pq("What about it?"),
                               selected_context=context(status="unresolved"))
    assert result.requires_clarification and fake.calls == []
    result = engine.understand("  ", processed_query=pq("  "), selected_context=context())
    assert result.reason_codes == ("EMPTY_QUERY",) and fake.calls == []


def test_contextual_question_can_explicitly_remain_unresolved(monkeypatch):
    query, comp, ctx = _contextual_case()
    response = {"followup_type": "UNCERTAIN", "questions": [{
        "text": query, "source_clause_ids": ["C1"], "evidence_ids": [],
        "depends_on": [], "unresolved_references": ["fee subject"],
    }]}
    install(monkeypatch, json.dumps(response))
    result = ContextualUnderstandingEngine().understand(query, processed_query=pq(query),
                                                         selected_context=ctx, compound_analysis=comp)
    assert result.status == UnderstandingStatus.NEEDS_CLARIFICATION
    assert result.resolved_questions[0].standalone_resolved is False


def test_immutable_contract_legacy_adapters_and_status_properties():
    question = ResolvedQuestion("Q1", ("C1",), "PCA?", "What is PCA?", FollowUpType.NEW,
                                evidence_refs=(EvidenceRef("server_history", "T1"),))
    result = UnderstandingResult("PCA?", (question,), FollowUpType.NEW,
                                 status=UnderstandingStatus.RESOLVED, llm_calls=1)
    assert result.questions == ("What is PCA?",)
    assert result.legacy_questions == result.questions and result.primary == "What is PCA?"
    assert result.resolved and result.used_llm and not result.is_compound_query
    assert result.legacy_followup_type == "new"
    transformed = UnderstandingResult("shorten", (question,), FollowUpType.TRANSFORMATION)
    continuing = UnderstandingResult("again", (question,), FollowUpType.CONTINUATION)
    assert transformed.legacy_followup_type == "transform_previous"
    assert continuing.legacy_followup_type == "follow_up"
    try:
        question.standalone_query = "other"
    except (AttributeError, TypeError):
        pass
    else:
        raise AssertionError("typed question contract is mutable")


def test_schema_validator_rejects_malformed_values_and_untrusted_entities():
    invalid_payloads = (
        {"followup_type": None, "questions": [{"text": "x"}]},
        {"followup_type": "NEW", "questions": []},
        {"followup_type": "NEW", "questions": ["x", "y"]},
        {"followup_type": "NEW", "questions": [{"text": " "}]},
        {"followup_type": "NEW", "questions": [{"text": "x", "unresolved_references": [1]}]},
    )
    for payload in invalid_payloads:
        try:
            validate_payload(payload, clause_ids={"C1"}, evidence_ids={"T1"}, max_questions=1)
        except UnderstandingValidationError:
            pass
        else:
            raise AssertionError(f"invalid response accepted: {payload}")
    assert parse_type("FOLLOW_UP") == FollowUpType.CONTINUATION
    valid_legacy, _ = validate_payload({"type": "NEW", "questions": ["plain question"]},
                                       clause_ids={"C1"}, evidence_ids={"T1"}, max_questions=1)
    assert valid_legacy == FollowUpType.NEW
    from pipeline.understanding.schema_validator import validate_preservation
    for query, rewrite, reason in (("What about ICT?", "What about ICT and ECE?", "UNSUPPORTED_ENTITY_SUBSTITUTION"),
                                   ("What costs 4?", "What costs 4 and 5?", "UNSUPPORTED_NUMBER")):
        try:
            validate_preservation(query, [{"text": rewrite}])
        except UnderstandingValidationError as exc:
            assert exc.reason == reason
        else:
            raise AssertionError(f"unsupported data accepted: {rewrite}")


def test_unified_plan_malformed_empty_dependency_and_preservation_cases():
    assert ContextualUnderstandingEngine.adapt_unified_plan("PCA?", {"sub_queries": [None]}).requires_clarification
    assert ContextualUnderstandingEngine.adapt_unified_plan("PCA?", {"sub_queries": []}).reason_codes == ("UNIFIED_PLAN_EMPTY",)
    clause = NS(clause_id="C2", raw_text="What about ICT?", constraint_ids=())
    relation = NS(source_id="C1", target_id="C2", relationship="SEQUENCE")
    comp = NS(clauses=(NS(clause_id="C1", raw_text="Find CSE", constraint_ids=()), clause),
              relationships=(relation,), prohibited_actions=(), is_compound=True)
    result = ContextualUnderstandingEngine.adapt_unified_plan(
        "Find CSE and what about ICT?", {"sub_queries": [{"query": "Find CSE"}, {"query": "What about ICT?"}]},
        compound_analysis=comp)
    assert result.resolved_questions[1].depends_on == ("C1",)
    assert ContextualUnderstandingEngine.adapt_unified_plan("What is ICT?", {"sub_queries": [{"query": "What is CSE?"}]}).requires_clarification


def test_context_missing_branches_and_summary_evidence_filtering(monkeypatch):
    engine = ContextualUnderstandingEngine()
    q = "What about its fee?"
    missing = engine.understand(q, processed_query=pq(q), selected_context=context(),
                                compound_analysis=NS(requires_clarification=True))
    assert missing.reason_codes == ("MISSING_ANTECEDENT",)
    unresolved_but_present = engine.understand(q, processed_query=pq(q),
        selected_context=context(turns=(NS(turn_index=1, content="ICT fee", trust="server_verified"),),
                                 status="unresolved"))
    assert unresolved_but_present.reason_codes == ("CONTEXT_UNRESOLVED",)

    summary = NS(entry_index=3, text="ICT admissions", superseded=False, source="summary", trust="untrusted_client_summary")
    stale = NS(entry_index=2, text="CSE admissions", superseded=True, source="summary", trust="untrusted_client_summary")
    response = {"followup_type": "ENTITY_SUBSTITUTION", "questions": [{
        "text": "What is the ICT fee?", "source_clause_ids": [], "evidence_ids": ["S3"],
        "depends_on": [], "unresolved_references": [],
    }]}
    install(monkeypatch, json.dumps(response))
    blocked_turn = NS(turn_index=9, content="withheld evidence", trust="unsupported_trust")
    result = engine.understand(q, processed_query=pq(q),
        selected_context=context(turns=(blocked_turn,), summaries=(summary, stale)))
    assert result.questions == ("What is the ICT fee?",)


def test_single_remaining_budget_call_prevents_repair(monkeypatch):
    from pipeline.model_call_budget import consume_call
    query, comp, ctx = _contextual_case()
    fake = install(monkeypatch, '{"bad":true}')
    original = fake.create
    def charged_create(**kwargs):
        response = original(**kwargs)
        consume_call()
        return response
    fake.create = charged_create
    with model_call_budget(2):
        result = ContextualUnderstandingEngine().understand(query, processed_query=pq(query),
            selected_context=ctx, compound_analysis=comp)
    assert len(fake.calls) == 1 and result.llm_calls == 1


def test_fast_type_classifier_all_deterministic_labels():
    from pipeline.understanding.understanding_engine import _fast_type
    assert _fast_type("Actually, I meant IT315") == FollowUpType.CORRECTION
    assert _fast_type("Simplify that answer") == FollowUpType.TRANSFORMATION
    assert _fast_type("Please repeat") == FollowUpType.REPEAT
    assert _fast_type("Yes, proceed") == FollowUpType.CONFIRMATION
    assert _fast_type("Compare PCA versus LDA") == FollowUpType.COMPARISON
    assert _fast_type("What is PCA?") == FollowUpType.NEW


def test_contextual_reference_without_evidence_and_goal_drop(monkeypatch):
    engine = ContextualUnderstandingEngine()
    result = engine.understand("What about it?", processed_query=pq("What about it?"), selected_context=context())
    assert result.reason_codes == ("MISSING_ANTECEDENT",)

    query = "What about ICT and what about its fee?"
    clauses = (NS(clause_id="C1", raw_text="What about ICT", constraint_ids=()),
               NS(clause_id="C2", raw_text="what about its fee?", constraint_ids=()))
    comp = NS(query_structure="SINGLE", clauses=clauses, relationships=(), prohibited_actions=(), is_compound=True)
    ctx = context(turns=(NS(turn_index=1, content="ICT admissions", trust="server_verified"),))
    one = {"followup_type": "CONTINUATION", "questions": [{
        "text": "What is the ICT fee?", "source_clause_ids": ["C1"], "evidence_ids": ["T1"],
        "depends_on": [], "unresolved_references": [],
    }]}
    fake = install(monkeypatch, json.dumps(one), json.dumps(one))
    result = engine.understand(query, processed_query=pq(query), selected_context=ctx, compound_analysis=comp)
    assert len(fake.calls) == 2 and result.requires_clarification


def test_nonrepairable_validation_error_stops_after_first_attempt(monkeypatch):
    import pipeline.understanding.understanding_engine as module
    query, comp, ctx = _contextual_case()
    fake = install(monkeypatch, '{"followup_type":"NEW","questions":[{"text":"x"}]}')
    def reject(*args, **kwargs):
        raise UnderstandingValidationError("POLICY", repairable=False)
    monkeypatch.setattr(module, "validate_payload", reject)
    result = ContextualUnderstandingEngine().understand(query, processed_query=pq(query),
        selected_context=ctx, compound_analysis=comp)
    assert result.requires_clarification and len(fake.calls) == 1


def test_validator_allows_prepositional_under_and_year_range_expansion():
    from pipeline.understanding.schema_validator import validate_preservation
    original = "Under DAU's Placement Policy 2026-27, what minimum CPI is required for PG and UG students?"
    for rewrite in (
        "What minimum CPI is required for PG and UG students under DAU's Placement Policy 2026-2027?",
        "What minimum CPI is required for PG and UG students in DAU's Placement Policy 2026-2027?",
        "According to DAU's Placement Policy 2026-27, what minimum CPI is required for PG and UG students?",
    ):
        validate_preservation(original, [{"text": rewrite}])

    for bad_orig, bad_rewrite, expected_reason in (
        ("Find courses under 4 credits", "Find courses with 4 credits", "COMPARATOR_DROPPED"),
        ("Find courses over Rs. 500", "Find courses for Rs. 500", "COMPARATOR_DROPPED"),
        ("Under DAU's Placement Policy 2026-27, what minimum CPI is required?",
         "In DAU's Placement Policy 2026-2028, what minimum CPI is required?", "NUMBER_DROPPED"),
        ("Under DAU's Placement Policy 2026-27, what minimum CPI is required?",
         "In DAU's Placement Policy 2026-2027 (2028), what minimum CPI is required?", "UNSUPPORTED_NUMBER"),
        ("What costs 4?", "What costs 4 and 5?", "UNSUPPORTED_NUMBER"),
    ):
        try:
            validate_preservation(bad_orig, [{"text": bad_rewrite}])
        except UnderstandingValidationError as exc:
            assert exc.reason == expected_reason
        else:
            raise AssertionError(f"unsafe rewrite accepted: {bad_rewrite}")


def test_validator_allows_english_number_word_to_digit_conversion():
    from pipeline.understanding.schema_validator import validate_preservation
    original = "According to DAU's About Us page, what CGPA out of four did its 2023 accreditation receive?"
    rewrite = "According to DAU's About Us page, what CGPA out of 4 did its 2023 accreditation receive?"
    validate_preservation(original, [{"text": rewrite}])


def test_ace100_degree_punctuation_and_presentation_constraints():
    from pipeline.understanding.schema_validator import validate_preservation
    validate_preservation(
        "What is the B.Tech tuition fee?",
        [{"text": "What is the tuition fee for BTech students at DAU?"}],
    )
    validate_preservation(
        "Explain DAU's admission process in fewer than 100 words without including fee information.",
        [{"text": "What is the admission process for DAU programmes excluding fee information?"}],
        strip_presentation_constraints=True,
    )
    validate_preservation(
        "Tell me about Arpit Rana's research interests, but do not include his biography or contact details.",
        [{"text": "What are the research interests of Arpit Rana at DAU?"}],
        strip_presentation_constraints=True,
    )


@pytest.mark.parametrize(("original", "rewrite", "earlier", "reason"), [
    ("What if I miss the exam in semester 5?", "What if I miss the exam in semester 3?", "Semester 3 and 5 results", "NUMBER_DROPPED"),
    ("Which courses are not open to ICT?", "Which courses are open to ICT?", "Is it not open?", "POLARITY_DROPPED"),
    ("Can I get the certificate if I leave?", "Can I get the certificate when I leave?", "", "CONDITION_DROPPED"),
    ("Is 3 the limit?", "Is it the limit of 2023?", "In 2023 the limit was 3", "NUMBER_DROPPED"),
])
def test_the_earlier_chat_does_not_make_up_for_a_lost_restriction(original, rewrite, earlier, reason):
    with pytest.raises(UnderstandingValidationError, match=reason):
        validate_preservation(original, [{"text": rewrite}], eligible_evidence=earlier)


@pytest.mark.parametrize(("original", "rewrite", "earlier"), [
    ("And its fees?", "What are the fees of semester 3 of B.Tech ICT?", "Tell me about semester 3 of B.Tech ICT"),
    ("Which electives don't need a lab?", "Which electives do not need a lab?", ""),
])
def test_the_earlier_chat_can_still_add_what_the_question_leaves_out(original, rewrite, earlier):
    validate_preservation(original, [{"text": rewrite}], eligible_evidence=earlier)
