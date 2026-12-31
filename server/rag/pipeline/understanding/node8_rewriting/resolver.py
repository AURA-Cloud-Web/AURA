"""Contextual reference inventory, candidate generation, and multi-factor ranking for Node 8."""
from __future__ import annotations

import re
from datetime import date, timedelta
from dataclasses import dataclass

from ..node7_followup.inheritance import extract_turn_facets
from ..semantic_schemas import (
    ReferenceBinding,
    ResolutionStatus,
    SharedSemanticProposal,
    UnderstandingInput,
)
from ..signals import (
    COURSE_CODE_RE,
    DEMONSTRATIVE_RE,
    GROUP_REF_RE,
    ORDINAL_RE,
    PREV_ANSWER_REF_RE,
    PROFESSOR_MENTION_RE,
    RELATIVE_DATE_RE,
    SELF_PROFILE_RE,
    pronoun_references,
)

_ORDINAL_MAP = {
    "first": 0, "1st": 0, "પહેલો": 0, "पहला": 0,
    "second": 1, "2nd": 1, "બીજો": 1, "दूसरा": 1,
    "third": 2, "3rd": 2, "ત્રીજો": 2, "तीसरा": 2,
    "fourth": 3, "4th": 3,
    "fifth": 4, "5th": 4,
    "last": -1, "છેલ્લો": -1, "आखिरी": -1, "latter": -1,
    "former": 0,
}

_PERSON_PRONOUNS = {"he", "him", "his", "she", "her", "hers", "તેમનું", "તેમની", "તેમના", "એમનું", "એમની", "उनका", "उनकी", "उनके"}
_PLURAL_PRONOUNS = {"they", "them", "their", "theirs", "તેમાંથી", "એમાંથી", "उनमें से", "इनमें से"}
_OBJECT_PRONOUNS = {"it", "its", "તેનો", "તેની", "એનો", "એની", "उसका", "उसकी", "उसके", "उसको", "उसमें"}

_PROGRAMME_CAND_RE = re.compile(
    r"\b(B\.?\s?Tech(?:\.?\s*\([^)]+\)|\s+(?:ICT(?:-CS)?|MnC|EVD|CS\s*(?:and|&)\s*AI|ECE-AI))?"
    r"|M\.?\s?Tech(?:\.?\s*\([^)]+\)|\s+(?:ICT|EC|CS&ML))?"
    r"|M\.?\s?Sc(?:\.?\s*\([^)]+\)|\s+(?:IT|Data\s+Science|DS|AA))?"
    r"|M\.?\s?Des(?:\.?\s*\([^)]+\)|\s+(?:CD|IUXD))?"
    r"|Ph\.?\s?D\.?)\b",
    re.IGNORECASE,
)

_LIST_ITEM_RE = re.compile(r"^[^\S\n]*(?:\d+[.)]|[-*•])[^\S\n]+(\S.*)$", re.MULTILINE)


@dataclass(frozen=True)
class ContextCandidate:
    value: str
    entity_type: str  # PERSON, COURSE, PROGRAMME, LIST_ITEM, ANSWER
    source_turn_id: str
    source_kind: str  # selected_turn, thread_summary, academic_scope
    turn_order: int   # higher = more recent
    position_in_turn: int = 0
    is_plural_group: bool = False
    evidence_span: str = ""


def _extract_candidates_from_text(
    text: str,
    *,
    source_turn_id: str,
    source_kind: str,
    turn_order: int,
) -> list[ContextCandidate]:
    cands: list[ContextCandidate] = []
    seen: set[tuple[str, str]] = set()

    # 1. Professors / people
    profs: list[str] = []
    for idx, m in enumerate(PROFESSOR_MENTION_RE.finditer(text)):
        val = f"Professor {m.group(1).strip()}" if not m.group(0).lower().startswith(("prof", "dr")) else m.group(0).strip()
        key = ("PERSON", val.casefold())
        if key not in seen:
            seen.add(key)
            profs.append(val)
            cands.append(ContextCandidate(val, "PERSON", source_turn_id, source_kind, turn_order, idx, False, m.group(0)))

    if len(profs) >= 2:
        group_val = ", ".join(profs)
        cands.append(ContextCandidate(group_val, "PERSON_GROUP", source_turn_id, source_kind, turn_order, 0, True, group_val))

    # 2. Course codes
    courses: list[str] = []
    for idx, m in enumerate(COURSE_CODE_RE.finditer(text)):
        if re.fullmatch(r"(?:19|20)\d{2}", m.group(2)):
            continue
        code = f"{m.group(1)}{m.group(2)}"
        key = ("COURSE", code.casefold())
        if key not in seen:
            seen.add(key)
            courses.append(code)
            cands.append(ContextCandidate(code, "COURSE", source_turn_id, source_kind, turn_order, idx, False, m.group(0)))
    if len(courses) >= 2:
        group_val = ", ".join(courses)
        cands.append(ContextCandidate(group_val, "COURSE_GROUP", source_turn_id, source_kind, turn_order, 0, True, group_val))

    # 3. Programmes
    for idx, m in enumerate(_PROGRAMME_CAND_RE.finditer(text)):
        prog = m.group(0).strip()
        key = ("PROGRAMME", prog.casefold())
        if key not in seen:
            seen.add(key)
            cands.append(ContextCandidate(prog, "PROGRAMME", source_turn_id, source_kind, turn_order, idx, False, prog))

    # Facility mentions are local referents, not person or course identities.
    for idx, match in enumerate(re.finditer(
        r"\b(?:(?:DAU|university)\s+)?(?:central\s+library|resource\s+centre|library|hostel|canteen|sports\s+complex)\b",
        text, re.IGNORECASE,
    )):
        value = match.group(0)
        key = ("FACILITY", value.casefold())
        if key not in seen:
            seen.add(key)
            cands.append(ContextCandidate(value, "FACILITY", source_turn_id, source_kind, turn_order, idx, False, value))

    # 4. Numbered/bulleted list items (for ordinal resolution like "explain the second point")
    for idx, m in enumerate(_LIST_ITEM_RE.finditer(text)):
        item = m.group(1).strip()
        if item:
            cands.append(ContextCandidate(item[:120], "LIST_ITEM", source_turn_id, source_kind, turn_order, idx, False, item[:120]))

    return cands


def _gather_candidates(request: UnderstandingInput) -> list[ContextCandidate]:
    all_cands: list[ContextCandidate] = []
    # Thread summary has lower recency order than explicit selected turns
    if request.thread_summary:
        all_cands.extend(
            _extract_candidates_from_text(
                request.thread_summary,
                source_turn_id="S1",
                source_kind="thread_summary",
                turn_order=0,
            )
        )
    for order, turn in enumerate(request.selected_history, start=1):
        all_cands.extend(
            _extract_candidates_from_text(
                turn.content,
                source_turn_id=turn.turn_id,
                source_kind=turn.source,
                turn_order=order,
            )
        )
    return all_cands


def _expected_type_for_mention(mention: str, kind: str) -> str | None:
    low = mention.strip().casefold()
    if kind == "pronoun":
        if low in _PERSON_PRONOUNS:
            return "PERSON"
        if low in _PLURAL_PRONOUNS:
            return "PERSON_GROUP"
        if low in _OBJECT_PRONOUNS:
            return "COURSE_OR_PROGRAMME"
    if kind == "group_ref":
        if "course" in low:
            return "COURSE_GROUP"
        return "PERSON_GROUP"
    if kind == "demonstrative":
        if any(w in low for w in ("professor", "prof", "faculty")):
            return "PERSON"
        if "course" in low:
            return "COURSE"
        if "program" in low:
            return "PROGRAMME"
        if any(w in low for w in ("answer", "point")):
            return "ANSWER"
        if any(w in low for w in ("two", "both", "all", "them")):
            return "PERSON_GROUP"
        if low in {"that", "this"}:
            return "COURSE_OR_PROGRAMME"
        if low in {"those", "these"}:
            return "PERSON_GROUP"
    if kind == "ordinal":
        if any(w in low for w in ("professor", "prof", "faculty")):
            return "PERSON"
        if "course" in low:
            return "COURSE"
        if "program" in low:
            return "PROGRAMME"
        return "LIST_ITEM"
    if kind == "prev_answer":
        return "ANSWER"
    if kind == "self_profile":
        return "ACADEMIC_PROFILE"
    return None


def _select_compatible(
    candidates: list[ContextCandidate],
    expected_type: str | None,
) -> list[ContextCandidate]:
    if not candidates:
        return []
    if expected_type == "PERSON":
        return [c for c in candidates if c.entity_type == "PERSON"]
    if expected_type == "PERSON_GROUP":
        groups = [c for c in candidates if c.entity_type == "PERSON_GROUP"]
        if groups:
            return groups
        persons = [c for c in candidates if c.entity_type == "PERSON"]
        if len(persons) >= 2:
            latest_order = max(c.turn_order for c in persons)
            same_turn = [c for c in persons if c.turn_order == latest_order]
            if len(same_turn) >= 2:
                return [
                    ContextCandidate(
                        value=", ".join(c.value for c in same_turn),
                        entity_type="PERSON_GROUP",
                        source_turn_id=same_turn[0].source_turn_id,
                        source_kind=same_turn[0].source_kind,
                        turn_order=latest_order,
                        is_plural_group=True,
                        evidence_span=", ".join(c.value for c in same_turn),
                    )
                ]
        return [c for c in candidates if c.entity_type == "COURSE_GROUP"]
    if expected_type == "COURSE":
        return [c for c in candidates if c.entity_type == "COURSE"]
    if expected_type == "COURSE_GROUP":
        return [c for c in candidates if c.entity_type == "COURSE_GROUP"]
    if expected_type == "PROGRAMME":
        return [c for c in candidates if c.entity_type == "PROGRAMME"]
    if expected_type == "FACILITY":
        return [c for c in candidates if c.entity_type == "FACILITY"]
    if expected_type == "COURSE_OR_PROGRAMME":
        objs = [c for c in candidates if c.entity_type in {"COURSE", "PROGRAMME"}]
        return objs if objs else [c for c in candidates if c.entity_type == "PERSON"]
    if expected_type == "LIST_ITEM":
        items = [c for c in candidates if c.entity_type == "LIST_ITEM"]
        return items if items else [c for c in candidates if c.entity_type in {"PERSON", "COURSE", "PROGRAMME"}]
    return candidates


def _resolve_relative_date(mention: str, reference_date: str | None) -> str | None:
    if not reference_date:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", reference_date)
    if not m:
        return None
    year = int(m.group(1))
    low = mention.strip().casefold()
    offsets = {"yesterday": -1, "today": 0, "tomorrow": 1}
    if low in offsets:
        try:
            return (date.fromisoformat(reference_date) + timedelta(days=offsets[low])).isoformat()
        except (ValueError, OverflowError):
            return None
    if low == "last year":
        return str(year - 1)
    if low == "this year":
        return str(year)
    if low == "next year":
        return str(year + 1)
    if low in {"current academic year", "next academic year"}:
        month = int(m.group(2))
        start_y = year if month >= 7 else year - 1
        if low == "next academic year":
            start_y += 1
        return f"{start_y}-{str(start_y + 1)[-2:]}"
    return None


def resolve_references(
    request: UnderstandingInput,
    *,
    query_text: str,
    parent_question_id: str = "Q1",
    proposal: SharedSemanticProposal | None = None,
) -> tuple[ReferenceBinding, ...]:
    """Build ReferenceBindings for all contextual references in ``query_text``.

    CRITICAL: Never resolves ambiguous references using recency alone when
    multiple compatible candidates appear in the same most-recent turn.
    """
    candidates = _gather_candidates(request)
    bindings: list[ReferenceBinding] = []
    seen_mentions: set[str] = set()
    ref_counter = 0

    def _next_id() -> str:
        nonlocal ref_counter
        ref_counter += 1
        return f"ref_{parent_question_id}_{ref_counter}"

    # 1. Academic-profile references ("my curriculum", "my programme")
    for m in SELF_PROFILE_RE.finditer(query_text):
        mention = m.group(0).strip()
        if mention.casefold() in seen_mentions:
            continue
        seen_mentions.add(mention.casefold())
        scope = request.academic_scope
        if scope is not None and scope.server_verified and request.authorization_scope.allow_personal_data:
            parts = [p for p in (scope.programme_id, f"batch {scope.admission_year}" if scope.admission_year else None, f"semester {scope.current_semester}" if scope.current_semester else None) if p]
            if parts:
                bindings.append(
                    ReferenceBinding(
                        reference_id=_next_id(),
                        mention=mention,
                        reference_kind="academic_profile",
                        expected_entity_type="ACADEMIC_PROFILE",
                        status=ResolutionStatus.RESOLVED,
                        resolved_value=", ".join(parts),
                        candidate_ids=(", ".join(parts),),
                        source_turn_id="academic_scope",
                        source_kind="verified_academic_scope",
                        evidence_span=mention,
                        parent_question_id=parent_question_id,
                    )
                )
                continue
        bindings.append(
            ReferenceBinding(
                reference_id=_next_id(),
                mention=mention,
                reference_kind="academic_profile",
                expected_entity_type="ACADEMIC_PROFILE",
                status=ResolutionStatus.UNRESOLVED,
                resolved_value=None,
                candidate_ids=(),
                source_kind="academic_scope_unavailable",
                evidence_span=mention,
                parent_question_id=parent_question_id,
            )
        )

    # 2. Previous-answer references
    for m in PREV_ANSWER_REF_RE.finditer(query_text):
        mention = m.group(0).strip()
        if mention.casefold() in seen_mentions:
            continue
        seen_mentions.add(mention.casefold())
        assistant_turns = [t for t in request.selected_history if t.role == "assistant"]
        if assistant_turns:
            last_ans = assistant_turns[-1]
            bindings.append(
                ReferenceBinding(
                    reference_id=_next_id(),
                    mention=mention,
                    reference_kind="previous_answer",
                    expected_entity_type="ANSWER",
                    status=ResolutionStatus.RESOLVED,
                    resolved_value=last_ans.turn_id,
                    candidate_ids=(last_ans.turn_id,),
                    source_turn_id=last_ans.turn_id,
                    source_kind=last_ans.source,
                    evidence_span=last_ans.content[:100],
                    parent_question_id=parent_question_id,
                )
            )
        else:
            bindings.append(
                ReferenceBinding(
                    reference_id=_next_id(),
                    mention=mention,
                    reference_kind="previous_answer",
                    expected_entity_type="ANSWER",
                    status=ResolutionStatus.UNRESOLVED,
                    parent_question_id=parent_question_id,
                )
            )

    # 3. Ordinal references ("the second professor", "the last point")
    for m in ORDINAL_RE.finditer(query_text):
        mention = m.group(0).strip()
        if mention.casefold() in seen_mentions:
            continue
        seen_mentions.add(mention.casefold())
        ord_word = (m.group(1) or mention.split()[0]).casefold()
        idx = _ORDINAL_MAP.get(ord_word)
        exp_type = _expected_type_for_mention(mention, "ordinal")
        compat = _select_compatible(candidates, exp_type)
        if compat and idx is not None:
            latest_order = max(c.turn_order for c in compat)
            latest_items = sorted(
                [c for c in compat if c.turn_order == latest_order],
                key=lambda c: c.position_in_turn,
            )
            if -len(latest_items) <= idx < len(latest_items):
                chosen = latest_items[idx]
                bindings.append(
                    ReferenceBinding(
                        reference_id=_next_id(),
                        mention=mention,
                        reference_kind="ordinal",
                        expected_entity_type=exp_type,
                        status=ResolutionStatus.RESOLVED,
                        resolved_value=chosen.value,
                        candidate_ids=tuple(c.value for c in latest_items),
                        source_turn_id=chosen.source_turn_id,
                        source_kind=chosen.source_kind,
                        evidence_span=chosen.evidence_span,
                        parent_question_id=parent_question_id,
                    )
                )
                continue
        bindings.append(
            ReferenceBinding(
                reference_id=_next_id(),
                mention=mention,
                reference_kind="ordinal",
                expected_entity_type=exp_type,
                status=ResolutionStatus.UNRESOLVED,
                candidate_ids=tuple(c.value for c in compat),
                parent_question_id=parent_question_id,
            )
        )

    # 4. Group references ("which of them", "those two")
    for m in GROUP_REF_RE.finditer(query_text):
        mention = m.group(0).strip()
        if mention.casefold() in seen_mentions:
            continue
        # Defer intra-sentence "their" when referring to an unknown multi-hop instructor subject
        if mention.casefold() == "their" and re.search(r"\bwho\s+teaches?\b", query_text, re.IGNORECASE):
            continue
        seen_mentions.add(mention.casefold())
        exp_type = _expected_type_for_mention(mention, "group_ref")
        compat = _select_compatible(candidates, exp_type)
        if compat:
            latest_order = max(c.turn_order for c in compat)
            top = [c for c in compat if c.turn_order == latest_order]
            if len(top) == 1:
                chosen = top[0]
                bindings.append(
                    ReferenceBinding(
                        reference_id=_next_id(),
                        mention=mention,
                        reference_kind="group_ref",
                        expected_entity_type=exp_type,
                        status=ResolutionStatus.RESOLVED,
                        resolved_value=chosen.value,
                        candidate_ids=(chosen.value,),
                        source_turn_id=chosen.source_turn_id,
                        source_kind=chosen.source_kind,
                        evidence_span=chosen.evidence_span,
                        parent_question_id=parent_question_id,
                    )
                )
                continue
        bindings.append(
            ReferenceBinding(
                reference_id=_next_id(),
                mention=mention,
                reference_kind="group_ref",
                expected_entity_type=exp_type,
                status=ResolutionStatus.UNRESOLVED,
                parent_question_id=parent_question_id,
            )
        )

    # 5. Demonstratives & Pronouns
    for kind, matches in (("demonstrative", DEMONSTRATIVE_RE.finditer(query_text)),
                          ("pronoun", pronoun_references(query_text))):
        for m in matches:
            mention = m.group(0).strip()
            low = mention.casefold()
            if low in seen_mentions or any(low in s for s in seen_mentions if len(s) > len(low)):
                continue
            # Skip "it" in idiomatic "make it shorter" when handled as transformation
            if low == "it" and re.search(r"\b(?:make|convert|put|turn)\s+it\b", query_text, re.IGNORECASE):
                continue
            # Skip multi-hop intra-sentence "their" when referring to deferred retrieval subject
            # e.g. "Who teaches IE406, and what are their research interests?"
            if low in {"their", "his", "her"} and re.search(r"\bwho\s+teaches?\b", query_text, re.IGNORECASE):
                seen_mentions.add(low)
                bindings.append(
                    ReferenceBinding(
                        reference_id=_next_id(),
                        mention=mention,
                        reference_kind="deferred_retrieval_ref",
                        expected_entity_type="PERSON_GROUP",
                        status=ResolutionStatus.DEFERRED,
                        resolved_value=None,
                        candidate_ids=(),
                        source_kind="intra_query_dependency",
                        evidence_span=mention,
                        parent_question_id=parent_question_id,
                    )
                )
                continue

            seen_mentions.add(low)
            exp_type = _expected_type_for_mention(mention, kind)
            if (exp_type == "COURSE_OR_PROGRAMME"
                    and re.search(r"\bwhere\b.+\b(?:located|situated)\b", query_text, re.IGNORECASE)
                    and any(c.entity_type == "FACILITY" for c in candidates)):
                exp_type = "FACILITY"
            compat = _select_compatible(candidates, exp_type)
            if not compat:
                bindings.append(
                    ReferenceBinding(
                        reference_id=_next_id(),
                        mention=mention,
                        reference_kind=kind,
                        expected_entity_type=exp_type,
                        status=ResolutionStatus.UNRESOLVED,
                        parent_question_id=parent_question_id,
                    )
                )
                continue

            latest_order = max(c.turn_order for c in compat)
            top = [c for c in compat if c.turn_order == latest_order]
            unique_vals = list(dict.fromkeys(c.value for c in top))

            if len(unique_vals) == 1:
                chosen = top[0]
                bindings.append(
                    ReferenceBinding(
                        reference_id=_next_id(),
                        mention=mention,
                        reference_kind=kind,
                        expected_entity_type=exp_type,
                        status=ResolutionStatus.RESOLVED,
                        resolved_value=chosen.value,
                        candidate_ids=tuple(unique_vals),
                        source_turn_id=chosen.source_turn_id,
                        source_kind=chosen.source_kind,
                        evidence_span=chosen.evidence_span,
                        parent_question_id=parent_question_id,
                    )
                )
            else:
                # Multiple compatible candidates in the same turn -> AMBIGUOUS!
                # NEVER arbitrarily pick one by recency/position alone.
                bindings.append(
                    ReferenceBinding(
                        reference_id=_next_id(),
                        mention=mention,
                        reference_kind=kind,
                        expected_entity_type=exp_type,
                        status=ResolutionStatus.AMBIGUOUS,
                        resolved_value=None,
                        candidate_ids=tuple(unique_vals),
                        source_turn_id=top[0].source_turn_id,
                        source_kind=top[0].source_kind,
                        evidence_span=", ".join(unique_vals),
                        parent_question_id=parent_question_id,
                    )
                )

    # 6. Relative temporal references ("last year", "current academic year")
    for m in RELATIVE_DATE_RE.finditer(query_text):
        mention = m.group(0).strip()
        if mention.casefold() in seen_mentions:
            continue
        seen_mentions.add(mention.casefold())
        resolved_date = _resolve_relative_date(mention, request.reference_date)
        if not resolved_date and mention.casefold().endswith("semester"):
            continue  # Leave term selection to the academic calendar.
        temporal_turn, temporal_source = None, "trusted_reference_date"
        if mention.casefold() == "next academic year":
            latest = next((turn for turn in reversed(request.selected_history) if turn.role == "user"), None)
            years = extract_turn_facets(latest.content).academic_years if latest else ()
            if len(years) == 1:
                prior = years[0]
                start = int(prior[:4]) + 1
                resolved_date = f"{start}-{str(start + 1)[-2:]}" if "-" in prior else str(start)
                temporal_turn, temporal_source = latest.turn_id, latest.source
        bindings.append(
            ReferenceBinding(
                reference_id=_next_id(),
                mention=mention,
                reference_kind="temporal",
                expected_entity_type="TEMPORAL",
                status=ResolutionStatus.RESOLVED if resolved_date else ResolutionStatus.UNRESOLVED,
                resolved_value=resolved_date,
                candidate_ids=(resolved_date,) if resolved_date else (),
                source_turn_id=(temporal_turn or "runtime_clock") if resolved_date else None,
                source_kind=temporal_source if resolved_date else None,
                evidence_span=mention,
                parent_question_id=parent_question_id,
            )
        )

    # Reconcile with proposal bindings if proposal resolved something not covered
    if proposal is not None and proposal.failure is None:
        valid_turn_ids = {t.turn_id for t in request.selected_history} | {"S1", "academic_scope", "runtime_clock"}
        existing_mentions = {b.mention.casefold() for b in bindings}
        for pb in proposal.reference_bindings:
            if pb.parent_question_id != parent_question_id:
                continue
            if pb.mention.casefold() in existing_mentions:
                continue
            # Never let LLM proposal fabricate a source turn ID
            if pb.source_turn_id and pb.source_turn_id not in valid_turn_ids:
                continue
            bindings.append(pb)

    return tuple(bindings)
