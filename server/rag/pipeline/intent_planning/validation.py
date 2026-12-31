"""Evidence and plan invariants. Lexical preservation is a necessary check only."""

import difflib
import re
from graphlib import TopologicalSorter
from typing import Any

from pipeline.compound_detection import validate_analysis
from pipeline.memory.context_selection import ContextStatus
from pipeline.prechecks.result_validator import validate_result
from pipeline.prechecks.schemas import PrivacyStatus, RouteHint, TargetScope
from pipeline.retrieval.folder_planner import ALLOWED_ENTITY_KEYS, validate_plan
from pipeline.understanding import FollowUpType, UnderstandingStatus
from pipeline.understanding.schema_validator import validate_preservation

from .classification import INFO, PRIVATE, WRITE, entities, permitted
from .schemas import Domain, Intent, Scope

ROUTES = {
    Intent.PUBLIC: "public_rag",
    Intent.PERSONAL: "personal_data",
    Intent.TIMETABLE: "timetable_read",
    Intent.REWORK: "generate",
    Intent.GREETING: "greeting_check",
    Intent.PULSE: "pulse_read",
    Intent.HYBRID: "pulse_read",
    Intent.CONTRIBUTE: "pulse_contribute",
}
PROTECTED = {Intent.TIMETABLE, Intent.PERSONAL, Intent.CONTRIBUTE}


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


_WEEKDAY_TRANSLATIONS = {
    "monday": ("સોમવાર", "सोमवार"),
    "tuesday": ("મંગળવાર", "मंगलवार"),
    "wednesday": ("બુધવાર", "बुधवार"),
    "thursday": ("ગુરુવાર", "गुरुवार"),
    "friday": ("શુક્રવાર", "शुक्रवार"),
    "saturday": ("શનિવાર", "शनिवार"),
    "sunday": ("રવિવાર", "रविवार"),
}


_GENERIC_FACULTY_NOUNS = frozenset({
    "faculty", "faculty member", "faculty members", "professor", "professors",
    "prof", "dr", "dean", "teacher", "teachers", "staff", "members", "member",
})


_INSTITUTION_ALIASES = frozenset({"dau", "daiict", "da-iict"})


def _span_present(span_text: str, target_text: str) -> bool:
    s = _norm_dashes(span_text.casefold())
    t = _norm_dashes(target_text.casefold())
    if s in t:
        return True
    if s in _INSTITUTION_ALIASES:
        return any(re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", t) for alias in _INSTITUTION_ALIASES)
    return False


def _norm_dashes(text: str) -> str:
    return text.translate({0x2013: ord("-"), 0x2014: ord("-"), 0x2212: ord("-")})


def _entity_present(kind: str, value: str, source_blob: str) -> bool:
    cf_val = _norm_dashes(value.casefold())
    cf_blob = _norm_dashes(source_blob.casefold())
    if cf_val in cf_blob:
        return True
    if kind == "date" and cf_val in _WEEKDAY_TRANSLATIONS:
        return any(trans in cf_blob for trans in _WEEKDAY_TRANSLATIONS[cf_val])
    if kind == "faculty_name":
        val_tokens = re.findall(r"[a-z]+", cf_val)
        blob_tokens = re.findall(r"[a-z]+", cf_blob)
        if 2 <= len(val_tokens) <= 4 and len(blob_tokens) >= len(val_tokens):
            n = len(val_tokens)
            for i in range(len(blob_tokens) - n + 1):
                window = " ".join(blob_tokens[i:i + n])
                if difflib.SequenceMatcher(None, " ".join(val_tokens), window).ratio() >= 0.85:
                    return True
    return False


def verified_policy(policy):
    return (
        isinstance(policy.target_scope, TargetScope)
        and isinstance(policy.route_hint, RouteHint)
        and policy.privacy_status is PrivacyStatus.CLEAR
    )


def validate_inputs(u, processed, context, policy, compound):
    validate_result(policy)
    check(verified_policy(policy), "unverified_scope")
    check(
        u.raw_query == processed.raw_query == compound.original_query and u.raw_query.strip(),
        "query_mismatch",
    )
    verified_reply = policy.pending_task_ref is not None and u.questions == (u.raw_query,)
    check(
        (
            verified_reply
            or (
                context.status in (ContextStatus.OK, ContextStatus.PARTIAL)
                and not context.degraded
                and not context.unresolved_references
            )
        )
        and not processed.degraded
        and not compound.degraded
        and not u.degraded
        and not policy.degraded,
        "upstream_degraded",
    )
    check(
        u.status in (UnderstandingStatus.RESOLVED, UnderstandingStatus.PARTIAL)
        and isinstance(u.followup_type, FollowUpType)
        and u.question_records
        and validate_analysis(compound),
        "invalid_understanding",
    )
    check(
        set(compound.prohibited_actions) == {a.action for a in policy.prohibited_actions}
        and set(u.prohibited_actions) == set(compound.prohibited_actions),
        "prohibitions_changed",
    )
    clauses = {c.clause_id: c for c in compound.clauses}
    check(
        clauses and {c for q in u.question_records for c in q.source_clause_ids} == set(clauses),
        "missing_goal",
    )
    ids = {q.question_id for q in u.question_records}
    check(
        len(ids) == len(u.question_records) and all(isinstance(k, str) and k for k in ids),
        "duplicate_question",
    )
    evidence = {f"T{t.turn_index}": t.content for t in context.selected_turns}
    evidence.update({f"S{e.entry_index}": e.text for e in context.summary_entries if not e.superseded})
    grouped_records: dict[tuple[str, ...], list] = {}
    for q in u.question_records:
        grouped_records.setdefault(q.source_clause_ids, []).append(q)

    unified_reused = "UNIFIED_PLAN_REUSED" in u.reason_codes
    checked_groups: set[tuple[str, ...]] = set()
    for q in u.question_records:
        check(
            q.source_clause_ids and isinstance(q.followup_type, FollowUpType) and q.standalone_query.strip(),
            "invalid_question",
        )
        expected_constraints = {ref for k in q.source_clause_ids for ref in clauses[k].constraint_ids}
        check(
            expected_constraints
            <= set(q.inherited_constraint_ids)
            <= {ref.constraint_id for ref in compound.constraints},
            "changed_constraints",
        )
        original = " ".join(clauses[k].raw_text for k in q.source_clause_ids)
        check(
            original == q.original_text and all(r.source_id in evidence for r in q.evidence_refs),
            "invalid_source",
        )
        selected = " ".join(evidence[r.source_id] for r in q.evidence_refs)
        if unified_reused:
            selected = " ".join(evidence.values())
        text = q.standalone_query

        def _is_informational_attribution(span) -> bool:
            return (
                span.kind == "reported_speech"
                and bool(re.match(r"^\s*according\s+to\b", span.text, re.I))
                and not processed.constraints
                and not policy.prohibited_actions
            )

        group = grouped_records.get(q.source_clause_ids, [q])
        if unified_reused and len(group) > 1:
            if q.source_clause_ids not in checked_groups:
                checked_groups.add(q.source_clause_ids)
                group_questions = [{"text": gq.standalone_query} for gq in group]
                validate_preservation(
                    original, group_questions,
                    eligible_evidence=selected,
                    strip_presentation_constraints=bool(unified_reused),
                )
                combined_group_text = " ".join(gq.standalone_query for gq in group)
                for span in processed.protected_spans:
                    if span.text in original and not _is_informational_attribution(span):
                        check(_span_present(span.text, combined_group_text), "lost_protected_span")
                if re.search(r"\b(if|unless|not|never|don't|only if)\b", original + " " + combined_group_text, re.IGNORECASE):
                    check(
                        original.casefold() == combined_group_text.casefold(),
                        "changed_restriction",
                    )
        else:
            validate_preservation(
                original, [{"text": text}],
                eligible_evidence=selected,
                strip_presentation_constraints=bool(unified_reused),
            )
            for span in processed.protected_spans:
                if span.text in original and not _is_informational_attribution(span):
                    check(_span_present(span.text, text), "lost_protected_span")
            # The same words in selected history cannot replace a present restriction.
            if re.search(r"\b(if|unless|not|never|don't|only if)\b", original + " " + text, re.IGNORECASE):
                check(original.casefold() == text.casefold(), "changed_restriction")
        if PRIVATE.search(original):
            check(PRIVATE.search(text), "lost_private_target")
        if any(WRITE.search(t) and not INFO.search(t) for t in (original, text)):
            check(WRITE.search(original) and text.strip() == original.strip(), "changed_action")
        for kind, value in entities(text, processed):
            if kind in {"resource_id", "time", "date", "course_code", "faculty_name", "academic_year"}:
                check(_entity_present(kind, value, original + " " + selected), "invented_entity")
    return clauses


def validate_draft(draft, u, role):
    if draft is None:
        return None
    normalized_draft = draft
    extra_entities: list[dict[str, Any]] = []
    if isinstance(draft, dict) and draft.get("safety") == "safe":
        draft_copy = dict(draft)
        if "comparison" in draft_copy and isinstance(draft_copy["comparison"], bool):
            draft_copy.pop("comparison")
        raw_sub_queries = draft_copy.get("sub_queries")
        if isinstance(raw_sub_queries, list):
            clean_sub_queries = []
            for item in raw_sub_queries:
                if not isinstance(item, dict):
                    clean_sub_queries.append(item)
                    extra_entities.append({})
                    continue
                ents = item.get("entities")
                if isinstance(ents, dict):
                    scalar_ents: dict[str, str] = {}
                    full_ents: dict[str, Any] = {}
                    for ek, ev in ents.items():
                        if ek not in (ALLOWED_ENTITY_KEYS | {"semester"}):
                            raise ValueError("Invalid entity fields")
                        if ek == "faculty_name" and isinstance(ev, str) and ev.strip().casefold() in _GENERIC_FACULTY_NOUNS:
                            continue
                        if isinstance(ev, (list, tuple)):
                            vals = [v.strip() for v in ev if isinstance(v, str) and 0 < len(v.strip()) <= 200]
                            if ek == "faculty_name":
                                vals = [v for v in vals if v.casefold() not in _GENERIC_FACULTY_NOUNS]
                                if not vals:
                                    continue
                            if not vals or len(vals) != len(ev):
                                raise ValueError("Invalid entity fields")
                            if ek in ALLOWED_ENTITY_KEYS:
                                scalar_ents[ek] = vals[0]
                            full_ents[ek] = vals[0] if len(vals) == 1 else tuple(vals)
                        elif isinstance(ev, str) and 0 < len(ev.strip()) <= 200:
                            s_val = ev.strip()
                            if ek in ALLOWED_ENTITY_KEYS:
                                scalar_ents[ek] = s_val
                            full_ents[ek] = s_val
                        else:
                            raise ValueError("Invalid entity fields")
                    item_copy = {**item, "entities": scalar_ents}
                    clean_sub_queries.append(item_copy)
                    extra_entities.append(full_ents)
                else:
                    clean_sub_queries.append(item)
                    extra_entities.append({})
            draft_copy["sub_queries"] = clean_sub_queries
        normalized_draft = draft_copy

    clean = validate_plan(normalized_draft, query=u.raw_query)
    if extra_entities and len(extra_entities) == len(clean["sub_queries"]):
        for item, full_ents in zip(clean["sub_queries"], extra_entities):
            if full_ents:
                item["entities"] = full_ents

    check(clean["safety"] == "safe", "unverified_safety")
    items = clean["sub_queries"]
    if clean["intent"] == Intent.HYBRID:
        check(all(item["query"].casefold() in u.raw_query.casefold() for item in items), "draft_mismatch")
    else:
        check(not items or tuple(item["query"] for item in items) == u.questions, "draft_mismatch")
    for item in items:
        check(all(permitted(f, role) for f in item["folders"]), "restricted_folder")
        for key, value in item["entities"].items():
            vals = value if isinstance(value, (list, tuple)) else (value,)
            for v in vals:
                if key == "semester":
                    check(
                        isinstance(v, str)
                        and v.strip()
                        and (v.casefold() in item["query"].casefold() or "sem" in item["query"].casefold()),
                        "invented_entity",
                    )
                else:
                    check(
                        isinstance(v, str) and v.strip() and v.casefold() in item["query"].casefold(),
                        "invented_entity",
                    )
    return clean


# Words that point back at the part before: "find my next exam, then add a reminder for it".
_POINTS_BACK = re.compile(
    r"\b(?:it|its|that|those|these|them|their|they|there|one|ones|same|accordingly|result|above)\b"
    r"|\bthis(?!\s+(?:week|weekend|month|semester|sem|term|year|morning|afternoon|evening|\w+day)\b)"
    r"|\b(?:based on|according to|using) (?:this|that|it)\b|\bbefore\b|\bafter\b", re.IGNORECASE)


def stands_alone(question):
    """Whether a part can be done without the one before, although "then" joins them."""
    return question.standalone_resolved and not question.unresolved_references and not _POINTS_BACK.search(
        f"{question.original_text} {question.standalone_query}")


def dependencies(u, compound):
    owner = {}
    for q in u.question_records:
        for k in q.source_clause_ids:
            owner.setdefault(k, []).append(q.question_id)
    deps, alternatives, conditions = {}, {}, {}
    # "Show my timetable, then tell me the hostel fees" is an order of telling, not a dependency.
    alone = {q.question_id for q in u.question_records if stands_alone(q)}
    only_order = {(source, key) for edge in compound.relationships if edge.relationship == "SEQUENCE"
                  for source in (edge.source_id, *owner.get(edge.source_id, ()))
                  for key in owner.get(edge.target_id, ()) if key in alone}
    for q in u.question_records:
        refs = []
        for ref in q.depends_on:
            if (ref, q.question_id) not in only_order:
                refs.extend(owner.get(ref, [ref]))
        deps[q.question_id] = refs
        conditions[q.question_id] = []
    for edge in compound.relationships:
        source, target = edge.source_id, edge.target_id
        check(
            edge.relationship
            in {"CONDITION", "DEPENDS_ON", "SEQUENCE", "ALTERNATIVE", "CONTRAST", "PARALLEL"},
            "unknown_relationship",
        )
        if edge.relationship == "ALTERNATIVE":
            check(source != target and target not in alternatives, "invalid_alternative")
            group = alternatives.setdefault(source, "alt:" + source)
            alternatives[target] = group
        for key in owner[target]:
            if edge.relationship in {"CONDITION", "DEPENDS_ON", "SEQUENCE"} and (source, key) not in only_order:
                deps[key].extend(owner[source])
            if edge.relationship == "CONDITION":
                conditions[key].append(source)
    check(all(k in deps for refs in deps.values() for k in refs), "missing_dependency")
    order = tuple(TopologicalSorter(deps).static_order())
    return order, deps, conditions, alternatives


def validate_output(plan, policy, compound, role):
    check(
        plan.policy == policy
        and plan.relationships == compound.relationships
        and plan.constraints == compound.constraints
        and plan.global_constraint_refs == compound.global_constraint_ids,
        "policy_changed",
    )
    u = plan.understanding
    check(
        tuple(q.question_id for q in plan.questions) == tuple(q.question_id for q in u.question_records),
        "incomplete_plan",
    )
    _, deps, conditions, alternatives = dependencies(u, compound)
    for q, original in zip(plan.questions, u.question_records):
        check(
            q.standalone_query == original.standalone_query
            and q.source_clause_ids == original.source_clause_ids
            and set(q.depends_on) == set(deps[q.question_id])
            and set(conditions[q.question_id]) <= set(q.condition_refs)
            and q.alternative_group_id == alternatives.get(q.source_clause_ids[0])
            and set(original.inherited_constraint_ids) <= set(q.constraint_refs),
            "changed_relationship",
        )
        def _entity_ref_in_query(k: str, v: Any, text_val: str) -> bool:
            vals = v if isinstance(v, (tuple, list)) else (v,)
            cf_text = _norm_dashes(text_val.casefold())
            if k == "semester":
                return all(
                    isinstance(item, str)
                    and (_norm_dashes(item.casefold()) in cf_text or "sem" in cf_text)
                    for item in vals
                )
            return all(isinstance(item, str) and _norm_dashes(item.casefold()) in cf_text for item in vals)

        check(
            isinstance(q.scope_status, Scope)
            and isinstance(q.intent, Intent)
            and all(isinstance(d, Domain) for d in q.domains)
            and all(permitted(f, role) for f in q.folder_candidates)
            and all(_entity_ref_in_query(k, v, q.standalone_query) for k, v in q.entity_refs),
            "invalid_hints",
        )
        if q.scope_status != Scope.ACCEPTED or q.requires_clarification:
            check(q.route is None, "excluded_route")
            continue
        check(
            not q.requires_confirmation
            or (
                q.intent == Intent.CONTRIBUTE
                or policy.pending_task_ref
                or (
                    WRITE.search(original.original_text)
                    and not INFO.search(original.original_text)
                    and not q.condition_refs
                    and not q.alternative_group_id
                    and not q.depends_on
                    and not policy.prohibited_actions
                )
            ),
            "unsupported_confirmation",
        )
        check(
            q.intent in ROUTES
            and q.route
            == (
                "personal_tools"
                if q.requires_confirmation and q.intent != Intent.CONTRIBUTE
                else ROUTES[q.intent]
            ),
            "invalid_route",
        )
        check(
            q.requires_authorization or not (q.intent in PROTECTED or q.requires_confirmation),
            "authorization_lost",
        )
        if policy.pending_task_ref or (
            (policy.requires_confirmation or u.requires_confirmation) and len(plan.questions) == 1
        ):
            check(q.requires_confirmation, "confirmation_lost")
    return plan
