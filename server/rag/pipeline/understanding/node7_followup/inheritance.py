"""Explicit context inheritance patch builder for Node 7."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..semantic_schemas import (
    HistoryMessage,
    InheritanceOperation,
    InheritancePatch,
    UnderstandingInput,
)
from ..signals import (
    ACADEMIC_YEAR_RE,
    ADMISSION_BATCH_RE,
    COURSE_CODE_RE,
    PROFESSOR_MENTION_RE,
    SEMESTER_RE,
    ExtractedSignals,
)

# Academic attribute patterns extracted from user turns for inheritance.
_ATTRIBUTE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("grading_policy", re.compile(r"\b(?:grading\s+policy|grading\s+scheme|grading\s+criteria|grades?)\b", re.I)),
    ("attendance_policy", re.compile(r"\b(?:attendance\s+policy|attendance\s+rule|minimum\s+attendance)\b", re.I)),
    ("course_credits", re.compile(r"\b(?:credits?|credit\s+structure)\b", re.I)),
    ("syllabus", re.compile(r"\b(?:syllabus|course\s+outline|course\s+content|topics?\s+covered)\b", re.I)),
    ("eligibility", re.compile(r"\b(?:eligibility|eligible|admission\s+requirements?|prerequisites?)\b", re.I)),
    ("fees", re.compile(r"\b(?:fees?|tuition|hostel\s+fee|fee\s+structure)\b", re.I)),
    ("admission_deadline", re.compile(r"\b(?:admission\s+deadline|application\s+deadline|last\s+date\s+to\s+apply|deadline)\b", re.I)),
    ("research_interests", re.compile(r"\b(?:research\s+interests?|research\s+areas?|works?\s+on)\b", re.I)),
    ("publications", re.compile(r"\b(?:publications?|papers?)\b", re.I)),
    ("qualifications", re.compile(r"\b(?:qualifications?|education|phd|degrees?)\b", re.I)),
    ("email", re.compile(r"\b(?:e-?mail(?:\s+address)?)\b", re.I)),
    ("office_hours", re.compile(r"\b(?:office\s+hours?|cabin|room\s+number)\b", re.I)),
    ("course_instructor", re.compile(r"\b(?:who\s+teaches?|instructors?|professors?\s+teaching|faculty\s+for)\b", re.I)),
    ("curriculum", re.compile(r"\b(?:curriculum|course\s+structure|mandatory\s+courses?|electives?)\b", re.I)),
)

_PROGRAMME_RE = re.compile(
    r"\b(B\.?\s?Tech(?:\.?\s*\(?(?:ICT|ICT-CS|MnC|EVD|CS\s*(?:and|&)\s*AI|ECE-AI|Honours)[^)]*\)?)?"
    r"|M\.?\s?Tech(?:\.?\s*\(?(?:ICT|EC|CS&ML|Machine\s+Learning)[^)]*\)?)?"
    r"|M\.?\s?Sc(?:\.?\s*\(?(?:IT|Data\s+Science|DS|AA)[^)]*\)?)?"
    r"|M\.?\s?Des(?:\.?\s*\(?(?:CD|IUXD)[^)]*\)?)?"
    r"|Ph\.?\s?D\.?)\b",
    re.I,
)

_YEAR_ONLY_RE = re.compile(r"\b(20\d{2})\b")


@dataclass(frozen=True)
class TurnFacets:
    turn_id: str
    course_codes: tuple[str, ...] = ()
    programmes: tuple[str, ...] = ()
    professors: tuple[str, ...] = ()
    academic_years: tuple[str, ...] = ()
    admission_batches: tuple[str, ...] = ()
    semesters: tuple[str, ...] = ()
    attributes: tuple[str, ...] = ()
    raw_text: str = ""


def extract_turn_facets(text: str, turn_id: str = "current") -> TurnFacets:
    """Extract structured academic facets from a single utterance or turn."""
    t = text or ""
    course_codes: list[str] = []
    for m in COURSE_CODE_RE.finditer(t):
        if re.fullmatch(r"(?:19|20)\d{2}", m.group(2)):
            continue
        code = f"{m.group(1)}{m.group(2)}"
        if code not in course_codes:
            course_codes.append(code)

    programmes = tuple(dict.fromkeys(m.group(0).strip() for m in _PROGRAMME_RE.finditer(t)))
    professors = tuple(dict.fromkeys(m.group(1).strip() for m in PROFESSOR_MENTION_RE.finditer(t)))
    academic_years = tuple(
        dict.fromkeys(f"{m.group(1)}-{m.group(2)[-2:]}" for m in ACADEMIC_YEAR_RE.finditer(t))
    )
    admission_batches = tuple(
        dict.fromkeys(
            (m.group(1) or m.group(2))
            for m in ADMISSION_BATCH_RE.finditer(t)
            if (m.group(1) or m.group(2))
        )
    )
    semesters: list[str] = []
    for m in SEMESTER_RE.finditer(t):
        sem_tok = (m.group(1) or m.group(2) or "").strip()
        if sem_tok:
            norm_sem = sem_tok.capitalize() if sem_tok.isalpha() and len(sem_tok) > 2 else sem_tok.upper()
            if norm_sem not in semesters:
                semesters.append(norm_sem)

    attrs: list[str] = []
    for attr_name, pat in _ATTRIBUTE_PATTERNS:
        if pat.search(t) and attr_name not in attrs:
            attrs.append(attr_name)

    return TurnFacets(
        turn_id=turn_id,
        course_codes=tuple(course_codes),
        programmes=programmes,
        professors=professors,
        academic_years=academic_years,
        admission_batches=admission_batches,
        semesters=tuple(semesters),
        attributes=tuple(attrs),
        raw_text=t,
    )


def _find_most_recent_source_facets(history: tuple[HistoryMessage, ...]) -> TurnFacets | None:
    """Prefer the most recent user turn with substantive academic facets; fall back to assistant."""
    for turn in reversed(history):
        if turn.role == "user":
            f = extract_turn_facets(turn.content, turn.turn_id)
            if any((f.course_codes, f.programmes, f.professors, f.academic_years, f.semesters, f.attributes, f.admission_batches)):
                return f
    for turn in reversed(history):
        f = extract_turn_facets(turn.content, turn.turn_id)
        if any((f.course_codes, f.programmes, f.professors, f.academic_years, f.semesters, f.attributes, f.admission_batches)):
            return f
    return None


def build_inheritance_patches(
    request: UnderstandingInput,
    signals: ExtractedSignals,
    *,
    parent_question_id: str = "Q1",
    query_text: str | None = None,
    is_contextual: bool = True,
) -> tuple[InheritancePatch, ...]:
    """Compute explicit KEEP/REPLACE/REMOVE/ADD/UNRESOLVED inheritance patches.

    Never inherits facets when ``is_contextual`` is False (NEW topic).
    Explicit current user values ALWAYS override previous values via REPLACE.
    """
    if not is_contextual or not request.selected_history:
        return ()

    text = query_text if query_text is not None else request.original_query
    current = extract_turn_facets(text, "current")
    previous = _find_most_recent_source_facets(request.selected_history)
    if previous is None:
        return ()

    patches: list[InheritancePatch] = []
    src = previous.turn_id

    # Helper for single-valued slot inheritance
    def _reconcile_slot(
        field_id: str,
        prev_vals: tuple[str, ...],
        curr_vals: tuple[str, ...],
        *,
        allow_keep: bool = True,
    ) -> None:
        prev_v = prev_vals[-1] if prev_vals else None
        curr_v = curr_vals[-1] if curr_vals else None
        if curr_v and prev_v and curr_v.casefold() != prev_v.casefold():
            patches.append(
                InheritancePatch(
                    field_id=field_id,
                    operation=InheritanceOperation.REPLACE,
                    previous_value=prev_v,
                    proposed_value=curr_v,
                    source_turn_id=src,
                    evidence_span=curr_v,
                    parent_question_id=parent_question_id,
                )
            )
        elif curr_v and not prev_v:
            patches.append(
                InheritancePatch(
                    field_id=field_id,
                    operation=InheritanceOperation.ADD,
                    previous_value=None,
                    proposed_value=curr_v,
                    source_turn_id="current",
                    evidence_span=curr_v,
                    parent_question_id=parent_question_id,
                )
            )
        elif prev_v and not curr_v and allow_keep:
            patches.append(
                InheritancePatch(
                    field_id=field_id,
                    operation=InheritanceOperation.KEEP,
                    previous_value=prev_v,
                    proposed_value=prev_v,
                    source_turn_id=src,
                    evidence_span=prev_v,
                    parent_question_id=parent_question_id,
                )
            )

    # Handle explicit year-only replacement like "For 2025 instead."
    curr_years = current.academic_years
    if not curr_years and not current.admission_batches and (signals.has_correction or signals.is_elliptical):
        year_matches = _YEAR_ONLY_RE.findall(text)
        if year_matches and (previous.academic_years or previous.admission_batches):
            curr_years = (year_matches[-1],)

    # Detect explicit removal cues ("for all semesters", "regardless of year", "any semester")
    remove_semester = bool(re.search(r"\b(?:all\s+semesters?|any\s+semester|regardless\s+of\s+semester)\b", text, re.I))
    remove_year = bool(re.search(r"\b(?:all\s+years?|any\s+year|regardless\s+of\s+(?:academic\s+)?year)\b", text, re.I))

    # Course code replacement/keep (only keep previous course if current didn't name a different programme/professor)
    switched_entity_family = bool(
        (current.programmes and not previous.programmes)
        or (current.professors and not previous.professors)
    )
    _reconcile_slot("course_code", previous.course_codes, current.course_codes, allow_keep=not switched_entity_family)
    _reconcile_slot("programme", previous.programmes, current.programmes, allow_keep=not bool(current.course_codes and not previous.course_codes))
    _reconcile_slot("professor", previous.professors, current.professors, allow_keep=not bool(current.course_codes or current.programmes))

    # Requested attribute: keep previous requested attribute when current is elliptical/entity-substitution/temporal-replacement
    _reconcile_slot("requested_attribute", previous.attributes, current.attributes, allow_keep=True)

    # Semester
    if remove_semester and previous.semesters:
        patches.append(
            InheritancePatch(
                field_id="semester",
                operation=InheritanceOperation.REMOVE,
                previous_value=previous.semesters[-1],
                proposed_value=None,
                source_turn_id=src,
                evidence_span="all semesters",
                parent_question_id=parent_question_id,
            )
        )
    else:
        _reconcile_slot("semester", previous.semesters, current.semesters, allow_keep=True)

    # Academic year
    if remove_year and previous.academic_years:
        patches.append(
            InheritancePatch(
                field_id="academic_year",
                operation=InheritanceOperation.REMOVE,
                previous_value=previous.academic_years[-1],
                proposed_value=None,
                source_turn_id=src,
                evidence_span="all years",
                parent_question_id=parent_question_id,
            )
        )
    else:
        _reconcile_slot("academic_year", previous.academic_years, curr_years, allow_keep=True)

    # Admission batch (kept strictly separate from academic_year)
    _reconcile_slot("admission_batch", previous.admission_batches, current.admission_batches, allow_keep=True)

    return tuple(patches)
