"""Node 9: Dependency-aware DAG Query Decomposer and Local Structural Validator."""
from __future__ import annotations

import re

from pipeline.retrieval.comparisons import comparison_parts
from pipeline.retrieval.programme_match import programmes_in, single_programme_mention

from ..node7_followup.inheritance import extract_turn_facets
from ..semantic_schemas import (
    ConstraintScopeLevel,
    DecompositionLimits,
    DecompositionResult,
    DecompositionType,
    DependencyEdge,
    InformationRequirement,
    LogicalOperator,
    OutputVariable,
    RewriteResult,
    RewriteStatus,
    ScopedConstraint,
    SharedSemanticProposal,
    UnderstandingInput,
    VariableBinding,
)
from ..signals import (
    ACADEMIC_YEAR_RE,
    AGGREGATION_RE,
    COMPARE_RE,
    CONDITIONAL_RE,
    COURSE_CODE_RE,
    NEGATION_RE,
    ExtractedSignals,
)

# Pattern: "Compare <X> (in <AY1>)? (with|and|vs) <Y> (in <AY2>)?"
_SCOPED_COURSE_COMPARE_RE = re.compile(
    r"(?:compare|difference(?:s)?\s+between)\s+"
    r"(?P<c1>[A-Z]{2,4}[- ]?\d{3,4})"
    r"(?:\s+(?P<attr1>grading\s+policy|attendance\s+policy|syllabus|credits?|policy))?"
    r"(?:\s+in\s+(?P<ay1>20\d{2}[-–/]\d{2,4}))?"
    r"\s+(?:with|and|vs\.?|versus)\s+"
    r"(?P<c2>[A-Z]{2,4}[- ]?\d{3,4})"
    r"(?:\s+(?P<attr2>grading\s+policy|attendance\s+policy|syllabus|credits?|policy))?"
    r"(?:\s+in\s+(?P<ay2>20\d{2}[-–/]\d{2,4}))?",
    re.IGNORECASE,
)

_WHO_TEACHES_HYBRID_RE = re.compile(
    r"who\s+teaches?\s+(?P<course>[A-Z]{2,4}[- ]?\d{3,4})\s*,?\s*and\s+(?:then\s+)?(?:what\s+(?:are|is)|tell\s+me|give\s+me|show\s+me)\s+(?:their|his|her)\s+(?P<attrs>.+?)(?:\?|$)",
    re.IGNORECASE,
)

_ATTR_OF_PROFS_TEACHING_RE = re.compile(
    r"what\s+(?:are|is)\s+(?:the\s+)?(?P<attrs>research\s+interests?|publications?|emails?|qualifications?|office\s+hours?)\s+"
    r"of\s+(?:the\s+)?(?:professors?|faculty|instructors?)\s+(?:who\s+teach|teaching)\s+(?P<course>[A-Z]{2,4}[- ]?\d{3,4}|[A-Za-z][A-Za-z\s]{1,40}?)(?:\?|$)",
    re.IGNORECASE,
)

_MIXED_TRANSFORM_SPLIT_RE = re.compile(
    r"^(?P<transform>.+?)\s+and\s+(?P<ask>(?:tell\s+me|give\s+me|show\s+me|what|who|when|where|list|find|check).+)$",
    re.IGNORECASE,
)

_FILTERED_PROF_RE = re.compile(
    r"which\s+(?:professors?|faculty)\s+teaching\s+(?P<teach>.+?)\s+(?:also\s+work\s+on|also\s+research|also\s+do|and\s+work\s+on)\s+(?P<area>.+?)(?:\?|$)",
    re.IGNORECASE,
)

_COMPARE_PROGS_RE = re.compile(
    r"compare\s+(?P<p1>B\.?\s?Tech\s+[A-Za-z\-]+|M\.?\s?Tech\s+[A-Za-z\-]+|M\.?\s?Sc\s+[A-Za-z\-]+|ICT|MnC|EVD|CS\s*(?:and|&)\s*AI)\s+"
    r"(?:and|with|vs\.?|versus)\s+"
    r"(?P<p2>B\.?\s?Tech\s+[A-Za-z\-]+|M\.?\s?Tech\s+[A-Za-z\-]+|M\.?\s?Sc\s+[A-Za-z\-]+|ICT|MnC|EVD|CS\s*(?:and|&)\s*AI)\s*(?P<rest>.*?)(?:\?|$)",
    re.IGNORECASE,
)

_OR_LOGIC_RE = re.compile(r"\b(?:either\s+.+?\s+or\s+|\bor\b)\b", re.IGNORECASE)


def _norm_course(raw: str) -> str:
    m = COURSE_CODE_RE.search(raw or "")
    return f"{m.group(1).upper()}{m.group(2)}" if m else raw.strip()


def _norm_attr(raw: str) -> str:
    low = (raw or "").strip().lower()
    if "grading" in low:
        return "grading_policy"
    if "attendance" in low:
        return "attendance_policy"
    if "research" in low:
        return "research_interests"
    if "publication" in low:
        return "publications"
    if "email" in low:
        return "email"
    if "qualification" in low:
        return "qualifications"
    if "office" in low or "room number" in low:
        return "office_hours" if "hours" in low else "office_room_number"
    if "syllabus" in low:
        return "syllabus"
    if "credit" in low:
        return "course_credits"
    if "admission" in low or "eligibility" in low:
        return "eligibility"
    return re.sub(r"\s+", "_", low) if low else "general"


def compute_dependency_depth(requirements: tuple[InformationRequirement, ...]) -> int:
    """Compute maximum dependency chain length in stages (0 if empty, 1 if independent, 2 for A->B, etc.)."""
    if not requirements:
        return 0
    dep_map = {r.id: r.depends_on for r in requirements}
    memo: dict[str, int] = {}

    def _depth(rid: str, visiting: set[str]) -> int:
        if rid in memo:
            return memo[rid]
        if rid in visiting:
            return 999  # cycle sentinel
        visiting.add(rid)
        deps = [d for d in dep_map.get(rid, ()) if d in dep_map]
        d = 1 if not deps else 1 + max(_depth(dep, visiting) for dep in deps)
        visiting.remove(rid)
        memo[rid] = d
        return d

    return max(_depth(r.id, set()) for r in requirements)


def validate_decomposition_structure(
    requirements: tuple[InformationRequirement, ...],
    dependency_edges: tuple[DependencyEdge, ...] = (),
    constraints: tuple[ScopedConstraint, ...] = (),
    valid_parent_ids: set[str] | None = None,
) -> tuple[bool, tuple[str, ...]]:
    """Run Node 9 local structural invariant checks (DAG, IDs, producers, bindings, constraints)."""
    errors: list[str] = []
    if not requirements:
        return False, ("missing_information_requirements",)

    req_map: dict[str, InformationRequirement] = {}
    for req in requirements:
        if req.id in req_map:
            errors.append(f"duplicate_requirement_id:{req.id}")
        req_map[req.id] = req
        if valid_parent_ids and req.parent_question_id not in valid_parent_ids:
            errors.append(f"invalid_parent_question_id:{req.parent_question_id}")

    constraint_ids = {c.constraint_id for c in constraints}
    producer_vars: dict[str, set[str]] = {
        req.id: {v.name for v in req.produces} for req in requirements
    }

    # Check dependencies, self-dependencies, variable bindings, and constraint refs
    adj: dict[str, list[str]] = {rid: [] for rid in req_map}
    for req in requirements:
        for dep in req.depends_on:
            if dep == req.id:
                errors.append(f"self_dependency:{req.id}")
            elif dep not in req_map:
                errors.append(f"invalid_dependency_id:{req.id}->{dep}")
            else:
                adj[dep].append(req.id)
        for binding in req.bindings:
            if binding.producer_requirement_id not in req_map:
                errors.append(f"invalid_variable_producer:{binding.producer_requirement_id}")
            elif binding.variable_name not in producer_vars.get(binding.producer_requirement_id, set()):
                errors.append(f"invalid_variable_binding:{binding.reference_expr}")
            if binding.producer_requirement_id not in req.depends_on:
                errors.append(f"binding_missing_dependency:{req.id}->{binding.producer_requirement_id}")
        for cid in req.constraint_refs:
            if cid not in constraint_ids:
                errors.append(f"dangling_constraint_ref:{cid}")

    for edge in dependency_edges:
        if edge.source_id not in req_map or edge.target_id not in req_map:
            errors.append(f"invalid_edge:{edge.source_id}->{edge.target_id}")
        elif edge.source_id == edge.target_id:
            errors.append(f"self_edge:{edge.source_id}")

    # Cycle detection via 3-color DFS
    color: dict[str, int] = {rid: 0 for rid in req_map}  # 0=white, 1=gray, 2=black
    has_cycle = False

    def _dfs(node: str) -> None:
        nonlocal has_cycle
        color[node] = 1
        for nxt in adj.get(node, ()):
            if color[nxt] == 1:
                has_cycle = True
                return
            if color[nxt] == 0:
                _dfs(nxt)
        color[node] = 2

    for rid in req_map:
        if color[rid] == 0:
            _dfs(rid)
            if has_cycle:
                errors.append("dependency_cycle_detected")
                break

    return len(errors) == 0, tuple(dict.fromkeys(errors))


class QueryDecomposer:
    """Node 9 logical stage: builds typed DAG InformationRequirements with scoped constraints."""

    def __init__(self, limits: DecompositionLimits | None = None):
        self.limits = limits or DecompositionLimits()

    def process(
        self,
        request: UnderstandingInput,
        signals: ExtractedSignals,
        rewrite: RewriteResult,
        proposal: SharedSemanticProposal | None = None,
    ) -> DecompositionResult:
        parent_questions = request.compound_result.parent_questions
        valid_parent_ids = {pq.question_id for pq in parent_questions} or {"Q1"}

        # 1. Transformation-only shortcut: zero external retrieval requirements
        if rewrite.status == RewriteStatus.TRANSFORMATION_ONLY:
            return DecompositionResult(
                decomposition_types=(DecompositionType.NONE,),
                requirements=(),
                dependency_edges=(),
                constraints=(),
                composition_operations=("TRANSFORM",),
                completeness_required=False,
                structural_valid=True,
                executor_dependency_supported=True,
            )

        # 2. If proposal supplied requirements, validate them strictly (auto-deriving edges from depends_on if omitted)
        if proposal is not None and proposal.failure is None and proposal.requirements:
            prop_edges = proposal.dependency_edges
            if not prop_edges:
                derived: list[DependencyEdge] = []
                for r in proposal.requirements:
                    for dep_id in r.depends_on:
                        derived.append(DependencyEdge(source_id=dep_id, target_id=r.id, kind="data_dependency"))
                prop_edges = tuple(derived)
            ok, errs = validate_decomposition_structure(
                proposal.requirements,
                prop_edges,
                proposal.constraints,
                valid_parent_ids,
            )
            explicit_parts = comparison_parts(request.original_query)
            subjects = [single_programme_mention(part) for part in explicit_parts]
            explicit_programmes = programmes_in(request.original_query)
            # For an explicit programme comparison, a structurally valid plan
            # can still omit a subject. Each subject needs its own requirement.
            if len(subjects) >= 2 and all(subjects) and len(explicit_programmes) >= 2:
                coverage = {}
                for requirement in proposal.requirements:
                    names = programmes_in(" ".join((requirement.query, *requirement.entity_refs)))
                    if len(names) == 1:
                        name = next(iter(names))
                        coverage.setdefault(name, set()).update((
                            *requirement.requested_attributes,
                            *extract_turn_facets(requirement.query).attributes,
                        ))
                missing_target_or_attribute = any(
                    not set(extract_turn_facets(part).attributes) <= coverage.get(
                        next(iter(programmes_in(part))), set()
                    ) or next(iter(programmes_in(part))) not in coverage
                    for part in explicit_parts
                )
                if missing_target_or_attribute and ok:
                    # Recover the original, explicitly named comparison
                    # using deterministic decomposition below.
                    proposal = None
            if ok and proposal is not None:
                return self._finalize_with_limits(
                    proposal.requirements,
                    prop_edges,
                    proposal.constraints,
                    proposal.decomposition_types,
                    valid_parent_ids,
                    rewrite.standalone_query,
                )
            # Structural violation (e.g., cycle/dangling dep/invalid binding) -> fail explicitly
            if proposal is not None:
                return DecompositionResult(
                    decomposition_types=proposal.decomposition_types,
                    requirements=proposal.requirements,
                    dependency_edges=prop_edges,
                    constraints=proposal.constraints,
                    structural_valid=False,
                    incomplete_due_to_limits=False,
                    executor_dependency_supported=False,
                    diagnostics=errs,
                )

        # 3. Deterministic rule-based DAG decomposition per SemanticFrame
        requirements: list[InformationRequirement] = []
        edges: list[DependencyEdge] = []
        constraints: list[ScopedConstraint] = []
        decomp_types: list[DecompositionType] = []
        compositions: list[str] = []
        req_counter = 0
        c_counter = 0

        def _next_req_id() -> str:
            nonlocal req_counter
            req_counter += 1
            return f"q{req_counter}"

        def _next_cid() -> str:
            nonlocal c_counter
            c_counter += 1
            return f"c{c_counter}"

        frames = rewrite.semantic_frames
        if not frames:
            from ..semantic_schemas import SemanticFrame
            frames = (
                SemanticFrame(
                    frame_id="frame_Q1",
                    parent_question_id="Q1",
                    standalone_query=rewrite.standalone_query or request.original_query,
                ),
            )

        for frame in frames:
            text = (frame.standalone_query or request.original_query).strip()
            pid = frame.parent_question_id
            negated = bool(NEGATION_RE.search(text))
            logic_op = LogicalOperator.OR if _OR_LOGIC_RE.search(text) else LogicalOperator.AND
            is_agg = bool(AGGREGATION_RE.search(text))
            is_cond = bool(CONDITIONAL_RE.search(text))

            # Case H: Mixed transformation + new information request
            m_mix = _MIXED_TRANSFORM_SPLIT_RE.match(text)
            if m_mix and signals.is_mixed_transform_and_ask:
                r1_id = _next_req_id()
                r2_id = _next_req_id()
                requirements.append(
                    InformationRequirement(
                        id=r1_id,
                        parent_question_id=pid,
                        query=m_mix.group("transform").strip(),
                        operation="TRANSFORM",
                    )
                )
                requirements.append(
                    InformationRequirement(
                        id=r2_id,
                        parent_question_id=pid,
                        query=m_mix.group("ask").strip(),
                        operation="RETRIEVE",
                    )
                )
                decomp_types.extend([DecompositionType.PARALLEL, DecompositionType.HYBRID])
                compositions.append("COMBINE_TRANSFORM_AND_RETRIEVE")
                continue

            # Case D / Hybrid: "Who teaches IE406, and what are their research interests and publications?"
            m_hyb = _WHO_TEACHES_HYBRID_RE.search(text)
            if m_hyb:
                course = _norm_course(m_hyb.group("course"))
                attrs_raw = re.split(r"\s*(?:,|and)\s*", m_hyb.group("attrs").strip())
                attrs = [_norm_attr(a) for a in attrs_raw if a.strip()]
                r1_id = _next_req_id()
                out_var = OutputVariable(name="instructor_ids", value_type="person_id_list", description=f"Instructors teaching {course}")
                requirements.append(
                    InformationRequirement(
                        id=r1_id,
                        parent_question_id=pid,
                        query=f"Identify instructors teaching {course}",
                        operation="IDENTIFY",
                        entity_refs=(course,),
                        requested_attributes=("course_instructor",),
                        produces=(out_var,),
                    )
                )
                for attr in attrs or ["research_interests"]:
                    r_dep_id = _next_req_id()
                    binding = VariableBinding(
                        target_field="person_ids",
                        producer_requirement_id=r1_id,
                        variable_name="instructor_ids",
                    )
                    requirements.append(
                        InformationRequirement(
                            id=r_dep_id,
                            parent_question_id=pid,
                            query=f"Retrieve {attr.replace('_', ' ')} of the identified instructors of {course}",
                            operation="RETRIEVE",
                            requested_attributes=(attr,),
                            depends_on=(r1_id,),
                            bindings=(binding,),
                            executor_supported=False,
                        )
                    )
                    edges.append(DependencyEdge(source_id=r1_id, target_id=r_dep_id, kind="data_dependency"))
                decomp_types.append(DecompositionType.HYBRID if len(attrs) > 1 else DecompositionType.MULTI_HOP)
                compositions.append("JOIN_BY_INSTRUCTOR")
                continue

            # Case D: "What are the research interests of professors teaching IE406?"
            m_hop = _ATTR_OF_PROFS_TEACHING_RE.search(text)
            if m_hop:
                target_course = _norm_course(m_hop.group("course"))
                attr = _norm_attr(m_hop.group("attrs"))
                r1_id = _next_req_id()
                r2_id = _next_req_id()
                out_var = OutputVariable(name="instructor_ids", value_type="person_id_list", description=f"Instructors teaching {target_course}")
                requirements.append(
                    InformationRequirement(
                        id=r1_id,
                        parent_question_id=pid,
                        query=f"Identify instructors of {target_course}",
                        operation="IDENTIFY",
                        entity_refs=(target_course,),
                        requested_attributes=("course_instructor",),
                        produces=(out_var,),
                    )
                )
                requirements.append(
                    InformationRequirement(
                        id=r2_id,
                        parent_question_id=pid,
                        query=f"Find {attr.replace('_', ' ')} of the identified instructors",
                        operation="RETRIEVE",
                        requested_attributes=(attr,),
                        depends_on=(r1_id,),
                        bindings=(
                            VariableBinding(
                                target_field="person_ids",
                                producer_requirement_id=r1_id,
                                variable_name="instructor_ids",
                            ),
                        ),
                        executor_supported=False,
                    )
                )
                edges.append(DependencyEdge(source_id=r1_id, target_id=r2_id, kind="data_dependency"))
                decomp_types.append(DecompositionType.MULTI_HOP)
                compositions.append("MULTI_HOP_JOIN")
                continue

            # Case E & L: Scoped course comparison ("Compare IE406 in 2025-26 with IT582 in 2026-27"
            # or "Compare IE406 grading policy with IT582 attendance policy")
            m_cmp_course = _SCOPED_COURSE_COMPARE_RE.search(text)
            if m_cmp_course:
                c1 = _norm_course(m_cmp_course.group("c1"))
                c2 = _norm_course(m_cmp_course.group("c2"))
                a1 = _norm_attr(m_cmp_course.group("attr1")) if m_cmp_course.group("attr1") else None
                a2 = _norm_attr(m_cmp_course.group("attr2")) if m_cmp_course.group("attr2") else None
                ay1 = m_cmp_course.group("ay1")
                ay2 = m_cmp_course.group("ay2")
                r1_id = _next_req_id()
                r2_id = _next_req_id()
                c1_refs: list[str] = []
                c2_refs: list[str] = []
                if ay1:
                    cid1 = _next_cid()
                    constraints.append(
                        ScopedConstraint(
                            constraint_id=cid1,
                            kind="academic_year",
                            value=ay1,
                            scope=ConstraintScopeLevel.SUBQUERY,
                            target_ids=(r1_id,),
                            source_text=ay1,
                        )
                    )
                    c1_refs.append(cid1)
                if ay2:
                    cid2 = _next_cid()
                    constraints.append(
                        ScopedConstraint(
                            constraint_id=cid2,
                            kind="academic_year",
                            value=ay2,
                            scope=ConstraintScopeLevel.SUBQUERY,
                            target_ids=(r2_id,),
                            source_text=ay2,
                        )
                    )
                    c2_refs.append(cid2)
                q1_str = f"Retrieve {a1.replace('_', ' ') if a1 else 'details'} for {c1}" + (f" in {ay1}" if ay1 else "")
                q2_str = f"Retrieve {a2.replace('_', ' ') if a2 else 'details'} for {c2}" + (f" in {ay2}" if ay2 else "")
                requirements.append(
                    InformationRequirement(
                        id=r1_id,
                        parent_question_id=pid,
                        query=q1_str,
                        operation="RETRIEVE",
                        entity_refs=(c1,),
                        requested_attributes=(a1,) if a1 else frame.requested_attributes,
                        constraint_refs=tuple(c1_refs),
                    )
                )
                requirements.append(
                    InformationRequirement(
                        id=r2_id,
                        parent_question_id=pid,
                        query=q2_str,
                        operation="RETRIEVE",
                        entity_refs=(c2,),
                        requested_attributes=(a2,) if a2 else frame.requested_attributes,
                        constraint_refs=tuple(c2_refs),
                    )
                )
                decomp_types.extend([DecompositionType.PARALLEL, DecompositionType.COMPARATIVE])
                compositions.append("COMPARISON")
                continue

            # Preserve every explicitly named comparison target and its shared
            # facets. Use the original comparison if a rewrite lost a target.
            original_parts = comparison_parts(request.original_query)
            parts = comparison_parts(text)
            if len(frames) == 1 and len(original_parts) >= 2 and (
                len(original_parts) > len(parts)
                or not programmes_in(request.original_query) <= programmes_in(text)
            ):
                parts = original_parts
            names = [single_programme_mention(part) for part in parts]
            if len(parts) >= 2 and all(names):
                req_ids = [_next_req_id() for _ in parts]
                shared_cids = []
                for ay in ACADEMIC_YEAR_RE.finditer(text):
                    cid = _next_cid()
                    constraints.append(ScopedConstraint(
                        constraint_id=cid,
                        kind="academic_year",
                        value=f"{ay.group(1)}-{ay.group(2)[-2:]}",
                        scope=ConstraintScopeLevel.PARENT_QUESTION,
                        target_ids=tuple(req_ids),
                        source_text=ay.group(0),
                    ))
                    shared_cids.append(cid)
                for rid, part, name in zip(req_ids, parts, names):
                    attrs = tuple(dict.fromkeys((*frame.requested_attributes, *extract_turn_facets(part).attributes)))
                    requirements.append(InformationRequirement(
                        id=rid, parent_question_id=pid, query=f"Retrieve {part}",
                        operation="RETRIEVE", entity_refs=(name,),
                        requested_attributes=attrs,
                        constraint_refs=tuple(shared_cids),
                    ))
                decomp_types.extend([DecompositionType.PARALLEL, DecompositionType.COMPARATIVE])
                compositions.append("COMPARISON")
                continue

            # Parallel programme comparison: "Compare B.Tech ICT and MnC admission requirements."
            m_cmp_prog = _COMPARE_PROGS_RE.search(text)
            if m_cmp_prog:
                p1 = m_cmp_prog.group("p1").strip()
                p2 = m_cmp_prog.group("p2").strip()
                rest = (m_cmp_prog.group("rest") or "details").strip()
                r1_id = _next_req_id()
                r2_id = _next_req_id()
                shared_cids: list[str] = []
                for ay in ACADEMIC_YEAR_RE.finditer(text):
                    cid = _next_cid()
                    val = f"{ay.group(1)}-{ay.group(2)[-2:]}"
                    constraints.append(
                        ScopedConstraint(
                            constraint_id=cid,
                            kind="academic_year",
                            value=val,
                            scope=ConstraintScopeLevel.PARENT_QUESTION,
                            target_ids=(r1_id, r2_id),
                            source_text=ay.group(0),
                        )
                    )
                    shared_cids.append(cid)
                requirements.append(
                    InformationRequirement(
                        id=r1_id,
                        parent_question_id=pid,
                        query=f"Retrieve {p1} {rest}".strip(),
                        operation="RETRIEVE",
                        entity_refs=(p1,),
                        requested_attributes=frame.requested_attributes,
                        constraint_refs=tuple(shared_cids),
                    )
                )
                requirements.append(
                    InformationRequirement(
                        id=r2_id,
                        parent_question_id=pid,
                        query=f"Retrieve {p2} {rest}".strip(),
                        operation="RETRIEVE",
                        entity_refs=(p2,),
                        requested_attributes=frame.requested_attributes,
                        constraint_refs=tuple(shared_cids),
                    )
                )
                decomp_types.extend([DecompositionType.PARALLEL, DecompositionType.COMPARATIVE])
                compositions.append("COMPARISON")
                continue

            # Filtered-set: "Which professors teaching Machine Learning also work on Computer Vision?"
            m_filt = _FILTERED_PROF_RE.search(text)
            if m_filt:
                teach_topic = m_filt.group("teach").strip()
                research_area = m_filt.group("area").strip()
                r1_id = _next_req_id()
                r2_id = _next_req_id()
                out_var = OutputVariable(name="candidate_faculty", value_type="person_id_list")
                requirements.append(
                    InformationRequirement(
                        id=r1_id,
                        parent_question_id=pid,
                        query=f"Identify professors teaching {teach_topic}",
                        operation="IDENTIFY",
                        entity_refs=(teach_topic,),
                        produces=(out_var,),
                        completeness_required=True,
                    )
                )
                requirements.append(
                    InformationRequirement(
                        id=r2_id,
                        parent_question_id=pid,
                        query=f"Filter identified professors who also work on {research_area}",
                        operation="FILTER",
                        entity_refs=(research_area,),
                        depends_on=(r1_id,),
                        bindings=(
                            VariableBinding(
                                target_field="person_ids",
                                producer_requirement_id=r1_id,
                                variable_name="candidate_faculty",
                            ),
                        ),
                        completeness_required=True,
                        executor_supported=False,
                    )
                )
                edges.append(DependencyEdge(source_id=r1_id, target_id=r2_id, kind="filter_input"))
                decomp_types.append(DecompositionType.FILTERED_SET)
                compositions.append("SET_INTERSECTION")
                continue

            # Atomic (with optional aggregation / conditional / negation / temporal constraints)
            rid = _next_req_id()
            local_cids: list[str] = []
            facets = extract_turn_facets(text, pid)
            for ay in facets.academic_years:
                cid = _next_cid()
                constraints.append(
                    ScopedConstraint(
                        constraint_id=cid,
                        kind="academic_year",
                        value=ay,
                        scope=ConstraintScopeLevel.SUBQUERY,
                        target_ids=(rid,),
                        source_text=ay,
                    )
                )
                local_cids.append(cid)
            for batch in facets.admission_batches:
                cid = _next_cid()
                constraints.append(
                    ScopedConstraint(
                        constraint_id=cid,
                        kind="admission_batch",
                        value=batch,
                        scope=ConstraintScopeLevel.SUBQUERY,
                        target_ids=(rid,),
                        source_text=batch,
                    )
                )
                local_cids.append(cid)
            for sem in facets.semesters:
                cid = _next_cid()
                constraints.append(
                    ScopedConstraint(
                        constraint_id=cid,
                        kind="semester",
                        value=sem,
                        scope=ConstraintScopeLevel.SUBQUERY,
                        target_ids=(rid,),
                        source_text=sem,
                    )
                )
                local_cids.append(cid)
            if negated:
                cid = _next_cid()
                constraints.append(
                    ScopedConstraint(
                        constraint_id=cid,
                        kind="negation",
                        value="NOT",
                        scope=ConstraintScopeLevel.RELATIONSHIP,
                        operator=LogicalOperator.NOT,
                        negated=True,
                        target_ids=(rid,),
                        source_text="not",
                    )
                )
                local_cids.append(cid)

            op_label = "AGGREGATE" if is_agg else ("CONDITIONAL_CHECK" if is_cond else "RETRIEVE")
            requirements.append(
                InformationRequirement(
                    id=rid,
                    parent_question_id=pid,
                    query=text,
                    operation=op_label,
                    entity_refs=frame.referenced_entities,
                    requested_attributes=frame.requested_attributes,
                    constraint_refs=tuple(local_cids),
                    completeness_required=is_agg,
                    logical_operator=logic_op,
                    negated=negated,
                )
            )
            if is_agg:
                decomp_types.append(DecompositionType.AGGREGATION)
                compositions.append("AGGREGATE_COMPLETE_SET")
            if is_cond:
                decomp_types.append(DecompositionType.CONDITIONAL)
            if COMPARE_RE.search(text):
                decomp_types.append(DecompositionType.COMPARATIVE)
            if not decomp_types:
                decomp_types.append(DecompositionType.ATOMIC)

        if len(parent_questions) > 1 and DecompositionType.PARALLEL not in decomp_types:
            decomp_types.append(DecompositionType.PARALLEL)

        return self._finalize_with_limits(
            tuple(requirements),
            tuple(edges),
            tuple(constraints),
            tuple(dict.fromkeys(decomp_types)) or (DecompositionType.ATOMIC,),
            valid_parent_ids,
            rewrite.standalone_query or request.original_query,
            compositions=tuple(dict.fromkeys(compositions)),
        )

    def _finalize_with_limits(
        self,
        requirements: tuple[InformationRequirement, ...],
        edges: tuple[DependencyEdge, ...],
        constraints: tuple[ScopedConstraint, ...],
        decomp_types: tuple[DecompositionType, ...],
        valid_parent_ids: set[str],
        original_fallback_query: str,
        compositions: tuple[str, ...] = (),
    ) -> DecompositionResult:
        structural_valid, errs = validate_decomposition_structure(
            requirements, edges, constraints, valid_parent_ids
        )
        diagnostics = list(errs)

        # Enforce configurable decomposition limits WITHOUT silently truncating
        per_parent_counts: dict[str, int] = {}
        for r in requirements:
            per_parent_counts[r.parent_question_id] = per_parent_counts.get(r.parent_question_id, 0) + 1

        depth = compute_dependency_depth(requirements) if structural_valid else 999
        limit_exceeded = False
        if any(cnt > self.limits.max_requirements_per_parent for cnt in per_parent_counts.values()):
            limit_exceeded = True
            diagnostics.append("limit_exceeded:max_requirements_per_parent")
        if depth > self.limits.max_dependency_depth:
            limit_exceeded = True
            diagnostics.append("limit_exceeded:max_dependency_depth")
        if len(edges) > self.limits.max_dependency_edges:
            limit_exceeded = True
            diagnostics.append("limit_exceeded:max_dependency_edges")

        if limit_exceeded:
            # Preserve the original requirement rather than silently truncating!
            pid = next(iter(valid_parent_ids))
            preserved = InformationRequirement(
                id="q_preserved",
                parent_question_id=pid,
                query=original_fallback_query,
                operation="RETRIEVE",
                completeness_required=any(r.completeness_required for r in requirements),
            )
            return DecompositionResult(
                decomposition_types=decomp_types,
                requirements=(preserved,),
                dependency_edges=(),
                constraints=(),
                composition_operations=compositions,
                completeness_required=preserved.completeness_required,
                structural_valid=structural_valid,
                incomplete_due_to_limits=True,
                executor_dependency_supported=True,
                diagnostics=tuple(diagnostics),
            )

        executor_supported = all(r.executor_supported for r in requirements) and not any(
            r.depends_on for r in requirements
        )
        return DecompositionResult(
            decomposition_types=decomp_types,
            requirements=requirements,
            dependency_edges=edges,
            constraints=constraints,
            composition_operations=compositions,
            completeness_required=any(r.completeness_required for r in requirements),
            structural_valid=structural_valid,
            incomplete_due_to_limits=False,
            executor_dependency_supported=executor_supported,
            diagnostics=tuple(diagnostics),
        )
