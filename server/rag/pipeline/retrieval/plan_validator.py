"""Semantic plan normalization, schema validation, coverage scoring, and expansion.

Implements Stages 3–5a of the AUR-001 hybrid planning pipeline:
  1. Lenient normalization of recoverable LLM formatting slips (folder aliases,
     list-valued entities, duplicate removal, priority-preserving limits).
  2. Strict schema & safety validation (never relaxes safety or auth checks).
  3. Semantic coverage scoring against ``QueryRequirements`` with both a weighted
     score (C = 0.50*E + 0.25*F + 0.25*D) and hard acceptance invariants.
  4. Zero-LLM-call deterministic expansion for under-split comparisons, missing
     folders, and dropped entities, plus safe standalone deterministic fallback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pipeline.campus_pulse import enabled as pulse_enabled

from .folder_planner import (
    ALLOWED_ENTITY_KEYS,
    FOLDERS,
    MAX_FOLDERS_PER_QUERY,
    MAX_SUB_QUERIES,
    PULSE_INTENTS,
    canonicalize_folder,
)
from .query_requirements import DetectedEntity, QueryRequirements

DEFAULT_COVERAGE_THRESHOLD = 0.85
_NORMALIZED_ENTITY_KEYS = ALLOWED_ENTITY_KEYS | {"semester"}


@dataclass
class CoverageReport:
    coverage_score: float
    entity_coverage: float
    facet_coverage: float
    folder_coverage: float
    comparison_side_coverage: float
    entity_binding_coverage: float = 1.0
    evaluated_dimensions: list[str] = field(default_factory=list)
    missing_entities: list[dict[str, str]] = field(default_factory=list)
    missing_facets: list[str] = field(default_factory=list)
    missing_folders: list[str] = field(default_factory=list)
    missing_comparison_sides: list[str] = field(default_factory=list)
    needs_split: bool = False
    accepted: bool = True
    expanded_deterministically: bool = False
    repair_attempted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "coverage_score": round(self.coverage_score, 4),
            "entity_coverage": round(self.entity_coverage, 4),
            "facet_coverage": round(self.facet_coverage, 4),
            "folder_coverage": round(self.folder_coverage, 4),
            "comparison_side_coverage": round(self.comparison_side_coverage, 4),
            "entity_binding_coverage": round(self.entity_binding_coverage, 4),
            "evaluated_dimensions": list(self.evaluated_dimensions),
            "missing_entities": list(self.missing_entities),
            "missing_facets": list(self.missing_facets),
            "missing_folders": list(self.missing_folders),
            "missing_comparison_sides": list(self.missing_comparison_sides),
            "needs_split": self.needs_split,
            "accepted": self.accepted,
            "expanded_deterministically": self.expanded_deterministically,
            "repair_attempted": self.repair_attempted,
        }


# ── Stage 3: Lenient Normalization + Strict Schema Validation ───────────────


def _normalize_entities(raw_entities: Any) -> dict[str, Any]:
    """Normalize scalar and list-valued entities without silently dropping lists."""
    if raw_entities is None:
        return {}
    if not isinstance(raw_entities, dict):
        raise ValueError("Invalid entities")  # noqa: TRY004
    out: dict[str, Any] = {}
    for k, v in raw_entities.items():
        if k not in _NORMALIZED_ENTITY_KEYS or v is None:
            continue
        if isinstance(v, str):
            val = v.strip()
            if val and len(val) <= 200:
                out[k] = val
        elif isinstance(v, list):
            cleaned: list[str] = []
            for elem in v:
                if isinstance(elem, str):
                    s = elem.strip()
                    if s and len(s) <= 200 and s not in cleaned:
                        cleaned.append(s)
            if len(cleaned) == 1:
                out[k] = cleaned[0]
            elif len(cleaned) > 1:
                out[k] = cleaned
    return out


def _normalize_folders(
    raw_folders: Any,
    *,
    require_folders: bool,
    requirements: QueryRequirements | None = None,
) -> list[str]:
    """Resolve folder aliases, deduplicate, and bound to 1..MAX_FOLDERS_PER_QUERY."""
    if not isinstance(raw_folders, list):
        if require_folders:
            if requirements and requirements.candidate_folders:
                return list(requirements.candidate_folders[:MAX_FOLDERS_PER_QUERY])
            raise ValueError("Invalid target folders")
        return []

    resolved: list[str] = []
    unknown: list[Any] = []
    for f in raw_folders:
        if not isinstance(f, str):
            unknown.append(f)
            continue
        canon = canonicalize_folder(f)
        if canon in FOLDERS:
            if canon not in resolved:
                resolved.append(canon)
        else:
            unknown.append(f)

    if require_folders:
        # Reject genuinely bogus/malicious folder specs (e.g. "../../secret") when no valid folder survived.
        if not resolved:
            if unknown:
                raise ValueError("Invalid target folders")
            if requirements and requirements.candidate_folders:
                resolved = list(requirements.candidate_folders[:MAX_FOLDERS_PER_QUERY])
            else:
                raise ValueError("Invalid target folders")
        # If any unknown folder looks like path traversal or has no valid companion, fail closed.
        if any(isinstance(u, str) and (".." in u or "/" in u or "\\" in u) for u in unknown):
            raise ValueError("Invalid target folders")
        return resolved[:MAX_FOLDERS_PER_QUERY]

    return resolved[:MAX_FOLDERS_PER_QUERY]


def _deduplicate_sub_queries(items: list[dict[str, Any]], max_queries: int) -> list[dict[str, Any]]:
    """Deduplicate equivalent sub-queries while merging their folders and entities."""
    merged: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    for item in items:
        key = " ".join(item["query"].casefold().split())
        if key in by_key:
            existing = by_key[key]
            for f in item["folders"]:
                if f not in existing["folders"] and len(existing["folders"]) < MAX_FOLDERS_PER_QUERY:
                    existing["folders"].append(f)
            for ek, ev in item["entities"].items():
                if ek not in existing["entities"]:
                    existing["entities"][ek] = ev
        else:
            copy = {
                "query": item["query"],
                "folders": list(item["folders"]),
                "entities": dict(item["entities"]),
            }
            by_key[key] = copy
            merged.append(copy)
    return merged[:max_queries]


def normalize_and_validate_plan(
    raw: Any,
    *,
    requirements: QueryRequirements | None = None,
) -> dict[str, Any]:
    """Normalize recoverable formatting slips and strictly validate safety & schema."""
    if not isinstance(raw, dict):
        raise ValueError("Invalid routing intent")  # noqa: TRY004

    raw_safety = raw.get("safety")
    safety = raw_safety.strip().lower() if isinstance(raw_safety, str) else raw_safety
    if safety not in {"safe", "unsafe", "off_topic", "wellness"}:
        raise ValueError("Missing safety decision")

    raw_intent = raw.get("intent")
    intent = raw_intent.strip().lower() if isinstance(raw_intent, str) else raw_intent
    valid_intents = {"public_rag", "timetable", "personal", "greeting"} | (
        PULSE_INTENTS if pulse_enabled() else set()
    )
    if intent not in valid_intents:
        if safety in {"off_topic", "unsafe", "wellness"}:
            intent = "public_rag"
        else:
            raise ValueError("Invalid routing intent")

    queries = raw.get("sub_queries")
    if queries is None and (intent in {"timetable", "personal", "greeting"} or safety != "safe"):
        queries = []
    if not isinstance(queries, list):
        raise ValueError("Expected at most four questions")  # noqa: TRY004

    require_folders = intent not in {"timetable", "personal", "greeting"} and safety == "safe"
    normalized_items: list[dict[str, Any]] = []
    for item in queries:
        if not isinstance(item, dict):
            raise ValueError("Invalid question")  # noqa: TRY004
        q = item.get("query")
        if not isinstance(q, str) or not q.strip() or len(q) > 2000:
            raise ValueError("Invalid question text")
        folders = _normalize_folders(
            item.get("folders"),
            require_folders=require_folders,
            requirements=requirements,
        )
        entities = _normalize_entities(item.get("entities"))
        normalized_items.append(
            {"query": q.strip(), "folders": folders, "entities": entities}
        )

    normalized_items = _deduplicate_sub_queries(normalized_items, MAX_SUB_QUERIES)

    plan: dict[str, Any] = {
        "intent": intent,
        "safety": safety,
        "sub_queries": normalized_items,
    }
    if raw.get("comparison"):
        plan["comparison"] = True
    if intent == "public_rag" and safety == "safe" and normalized_items:
        guidance = raw.get("guidance")
        if guidance in ("procedure", "emergency"):
            plan["guidance"] = guidance

    if intent in PULSE_INTENTS:
        rewritten = raw.get("rewritten_query")
        if rewritten is not None:
            if not isinstance(rewritten, str) or not 1 <= len(rewritten.strip()) <= 2000:
                raise ValueError("Invalid rewritten Campus Pulse question")
            plan["rewritten_query"] = rewritten.strip()
        fields = raw.get("pulse_filter")
        if not isinstance(fields, dict) or fields.get("category") not in {
            "course", "professor", "food", "hostel", "tip"
        }:
            raise ValueError("Invalid Campus Pulse category")
        terms = fields.get("lookup_terms")
        if (
            not isinstance(terms, list)
            or len(terms) > 4
            or any(not isinstance(t, str) or not 1 <= len(t) <= 100 for t in terms)
        ):
            raise ValueError("Invalid Campus Pulse subjects")
        action, category = fields.get("contribution_action"), fields["category"]
        if intent == "pulse_contribute":
            allowed = (
                {"new_issue", "confirm_issue", "resolve_issue"}
                if category == "hostel"
                else {"new_review"}
            )
            if action not in allowed:
                raise ValueError("Invalid contribution action")
        search = fields.get("search") or ""
        if not isinstance(search, str) or len(search) > 70:
            raise ValueError("Invalid search text")
        if category == "hostel" and search not in {
            "", "wifi", "water", "electricity", "hygiene", "washing_machine", "other"
        }:
            raise ValueError("Unknown issue type")
        if intent == "hybrid_rag_pulse" and not normalized_items:
            raise ValueError("Missing official document question")
        plan["pulse_filter"] = {
            "category": category,
            "lookup_terms": terms,
            "contribution_action": action,
            "search": search if category in {"food", "hostel"} else "",
        }

    return plan


# ── Stage 4: Semantic Coverage Audit ────────────────────────────────────────


def _norm_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()).strip()


def _sub_query_mentions_text(sub_query: dict[str, Any], needle: str) -> bool:
    target = _norm_token(needle)
    if not target:
        return True
    haystack = _norm_token(sub_query.get("query") or "")
    if target in haystack:
        return True
    # Also check entity values
    for val in (sub_query.get("entities") or {}).values():
        vals = val if isinstance(val, list) else [val]
        for v in vals:
            if target in _norm_token(str(v)) or _norm_token(str(v)) in target:
                return True
    return False


def _sub_query_covers_entity(sub_query: dict[str, Any], entity: DetectedEntity) -> bool:
    if _sub_query_mentions_text(sub_query, entity.value):
        return True
    # Handle common degree/programme abbreviations (e.g. "MSc" vs "M.Sc.", "BS MS" vs "BS-MS")
    compact_val = re.sub(r"[^a-z0-9]", "", entity.value.casefold())
    compact_q = re.sub(r"[^a-z0-9]", "", (sub_query.get("query") or "").casefold())
    return bool(compact_val and len(compact_val) >= 3 and compact_val in compact_q)


def _facet_covered(sub_queries: list[dict[str, Any]], facet: str, expected_folders: list[str]) -> bool:
    from .query_requirements import _FACET_BY_NAME

    spec = _FACET_BY_NAME.get(facet)
    pattern = spec[1] if spec else None
    facet_word_re = re.compile(rf"\b{re.escape(facet)}\b", re.IGNORECASE)
    if pattern is not None:
        return any(
            pattern.search(sq.get("query") or "") or facet_word_re.search(sq.get("query") or "")
            for sq in sub_queries
        )
    all_folders = {f for sq in sub_queries for f in (sq.get("folders") or ())}
    return bool(expected_folders and expected_folders[0] in all_folders)


def calculate_coverage(
    plan: dict[str, Any],
    requirements: QueryRequirements | None,
    *,
    threshold: float = DEFAULT_COVERAGE_THRESHOLD,
) -> CoverageReport:
    """Compute semantic coverage score and hard acceptance invariants."""
    if requirements is None or plan.get("intent") != "public_rag" or plan.get("safety") != "safe":
        return CoverageReport(
            coverage_score=1.0,
            entity_coverage=1.0,
            facet_coverage=1.0,
            folder_coverage=1.0,
            comparison_side_coverage=1.0,
            accepted=True,
        )

    sub_queries = plan.get("sub_queries") or []
    hi_entities = requirements.high_confidence_entities()

    # 1. Entity coverage (E)
    missing_entities: list[dict[str, str]] = []
    if hi_entities:
        covered_e = 0
        bound_e = 0
        for ent in hi_entities:
            if any(_sub_query_covers_entity(sq, ent) for sq in sub_queries):
                covered_e += 1
            else:
                missing_entities.append({"field": ent.field, "value": ent.value})
            def bound(sq):
                value = (sq.get("entities") or {}).get(ent.field)
                values = value if isinstance(value, list) else [value]
                return any(value is not None and _norm_token(str(value)) == _norm_token(ent.value)
                           for value in values)
            if any(bound(sq) for sq in sub_queries):
                bound_e += 1
        entity_cov = covered_e / len(hi_entities)
        binding_cov = bound_e / len(hi_entities)
    else:
        entity_cov = 1.0
        binding_cov = 1.0

    # 2. Facet coverage (F)
    missing_facets: list[str] = []
    if requirements.required_facets:
        covered_f = 0
        for facet in requirements.required_facets:
            exp_folders = requirements.facet_folders.get(facet, [])
            if _facet_covered(sub_queries, facet, exp_folders):
                covered_f += 1
            else:
                missing_facets.append(facet)
        facet_cov = covered_f / len(requirements.required_facets)
    else:
        facet_cov = 1.0

    # 3. Domain/folder coverage (D) — check primary required folder for each facet
    planned_folders = {f for sq in sub_queries for f in (sq.get("folders") or ())}
    expected_primary_folders: list[str] = []
    for facet in requirements.required_facets:
        flist = requirements.facet_folders.get(facet) or []
        if flist and flist[0] not in expected_primary_folders:
            expected_primary_folders.append(flist[0])
        # For explicit dual-cluster facets (e.g. placement rules/categorization, hostel policy)
        if (
            len(flist) >= 2
            and facet in {"placements", "hostel", "policy"}
            and flist[1] not in expected_primary_folders
            and (
                facet == "placements"
                or ("hostel" in requirements.required_facets and "policy" in requirements.required_facets)
            )
        ):
            expected_primary_folders.append(flist[1])

    missing_folders = [f for f in expected_primary_folders if f not in planned_folders]
    if expected_primary_folders:
        folder_cov = (len(expected_primary_folders) - len(missing_folders)) / len(expected_primary_folders)
    else:
        folder_cov = 1.0

    # 4. Comparison-side isolation (mandatory hard invariant)
    missing_sides: list[str] = []
    needs_split = False
    if requirements.structure == "comparison" and len(requirements.comparison_sides) >= 2:
        matched_side_indices: list[set[int]] = []
        for side in requirements.comparison_sides:
            matching_sq_idx = {
                idx
                for idx, sq in enumerate(sub_queries)
                if _sub_query_mentions_text(sq, side.label)
                or (
                    side.entity
                    and any(
                        _sub_query_covers_entity(sq, DetectedEntity(k, v, 0.95))
                        for k, v in side.entity.items()
                    )
                )
            }
            if not matching_sq_idx:
                missing_sides.append(side.label)
            matched_side_indices.append(matching_sq_idx)

        # Even if both sides appear in text, a single combined sub-query fails side isolation.
        if len(sub_queries) < len(requirements.comparison_sides):
            needs_split = True
        else:
            # Check that distinct sub-queries can cover each side independently
            unique_sq_used = set().union(*matched_side_indices) if matched_side_indices else set()
            if len(unique_sq_used) < len(requirements.comparison_sides):
                needs_split = True

        side_cov = (
            (len(requirements.comparison_sides) - len(missing_sides))
            / len(requirements.comparison_sides)
        )
        if needs_split:
            side_cov = min(side_cov, 0.5)
    else:
        side_cov = 1.0

    # Multi-domain split check: 2 distinct primary clusters with only 1 sub-query missing a folder
    if (
        requirements.structure == "multi_part"
        and len(expected_primary_folders) >= 2
        and missing_folders
        and len(sub_queries) == 1
    ):
        needs_split = True

    entity_cov = round(entity_cov, 4)
    facet_cov = round(facet_cov, 4)
    folder_cov = round(folder_cov, 4)
    side_cov = round(side_cov, 4)
    coverage_score = round(0.50 * entity_cov + 0.25 * facet_cov + 0.25 * folder_cov, 4)

    folders_ok = (not missing_folders) or (
        requirements.structure == "single" and not needs_split and folder_cov >= 0.75
    )

    # Hard invariants + weighted threshold
    accepted = bool(
        sub_queries
        and coverage_score >= threshold
        and not missing_entities
        and not missing_sides
        and folders_ok
        and not needs_split
    )

    return CoverageReport(
        coverage_score=coverage_score,
        entity_coverage=entity_cov,
        facet_coverage=facet_cov,
        folder_coverage=folder_cov,
        comparison_side_coverage=side_cov,
        entity_binding_coverage=binding_cov,
        evaluated_dimensions=[
            name for name, applicable in (
                ("entities", bool(hi_entities)),
                ("facets", bool(requirements.required_facets)),
                ("folders", bool(expected_primary_folders)),
                ("comparison_sides", requirements.structure == "comparison" and len(requirements.comparison_sides) >= 2),
            ) if applicable
        ],
        missing_entities=missing_entities,
        missing_facets=missing_facets,
        missing_folders=missing_folders,
        missing_comparison_sides=missing_sides,
        needs_split=needs_split,
        accepted=accepted,
    )


# ── Stage 5a: Zero-LLM Deterministic Plan Expansion ─────────────────────────


def _merge_entity(target: dict[str, Any], field_name: str, value: str) -> None:
    if field_name not in ALLOWED_ENTITY_KEYS or not value:
        return
    existing = target.get(field_name)
    if not existing:
        target[field_name] = value
    elif isinstance(existing, str):
        if existing.casefold() != value.casefold():
            target[field_name] = [existing, value]
    elif isinstance(existing, list) and all(str(v).casefold() != value.casefold() for v in existing):
        target[field_name] = [*existing, value]


def expand_plan(
    plan: dict[str, Any],
    requirements: QueryRequirements | None,
) -> tuple[dict[str, Any], bool]:
    """Deterministically repair under-split comparisons, missing folders, and dropped entities.

    Returns ``(updated_plan, changed)``. Never relaxes safety or alters non-public intents.
    """
    if (
        requirements is None
        or plan.get("intent") != "public_rag"
        or plan.get("safety") != "safe"
    ):
        return plan, False

    sub_queries = [
        {
            "query": sq["query"],
            "folders": list(sq.get("folders") or []),
            "entities": dict(sq.get("entities") or {}),
        }
        for sq in (plan.get("sub_queries") or [])
    ]
    if not sub_queries:
        return plan, False

    changed = False
    is_comparison = bool(plan.get("comparison"))

    # 1. Comparison side isolation: ensure each side has its own dedicated sub-query
    if requirements.structure == "comparison" and len(requirements.comparison_sides) >= 2:
        is_comparison = True
        if len(sub_queries) < len(requirements.comparison_sides):
            base_folders = sub_queries[0]["folders"]
            rebuilt: list[dict[str, Any]] = []
            for side in requirements.comparison_sides[:MAX_SUB_QUERIES]:
                side_folders = list(side.folders)
                for bf in base_folders:
                    if bf not in side_folders and len(side_folders) < MAX_FOLDERS_PER_QUERY:
                        side_folders.append(bf)
                rebuilt.append(
                    {
                        "query": side.query,
                        "folders": side_folders[:MAX_FOLDERS_PER_QUERY] or ["academics"],
                        "entities": dict(side.entity),
                    }
                )
            sub_queries = rebuilt
            changed = True
        else:
            # Ensure each side's entity and folders are attached to its matching sub-query
            for side in requirements.comparison_sides:
                matched = next(
                    (sq for sq in sub_queries if _sub_query_mentions_text(sq, side.label)),
                    None,
                )
                if matched is None and len(sub_queries) < MAX_SUB_QUERIES:
                    sub_queries.append(
                        {
                            "query": side.query,
                            "folders": list(side.folders)[:MAX_FOLDERS_PER_QUERY] or ["academics"],
                            "entities": dict(side.entity),
                        }
                    )
                    changed = True
                elif matched is not None:
                    for ek, ev in side.entity.items():
                        if ek not in matched["entities"]:
                            _merge_entity(matched["entities"], ek, ev)
                            changed = True
                    for sf in side.folders:
                        if sf not in matched["folders"] and len(matched["folders"]) < MAX_FOLDERS_PER_QUERY:
                            matched["folders"].append(sf)
                            changed = True

    # 2. Backfill missing high-confidence entities (non-comparison or extra entities like semester/course)
    for ent in requirements.high_confidence_entities():
        if ent.field not in ALLOWED_ENTITY_KEYS:
            continue
        matched_sq = next((sq for sq in sub_queries if _sub_query_covers_entity(sq, ent)), None)
        if matched_sq is not None:
            if ent.field not in matched_sq["entities"]:
                _merge_entity(matched_sq["entities"], ent.field, ent.value)
                changed = True
        elif len(sub_queries) == 1 and requirements.structure != "comparison":
            # Entity completely missing from all sub-queries
            sub_queries[0]["query"] = f"{sub_queries[0]['query']} ({ent.value})"
            _merge_entity(sub_queries[0]["entities"], ent.field, ent.value)
            changed = True
        elif len(sub_queries) < MAX_SUB_QUERIES:
            folders = requirements.candidate_folders[:MAX_FOLDERS_PER_QUERY] or ["academics"]
            sub_queries.append(
                {
                    "query": f"{ent.value} {requirements.original_query}".strip()[:300],
                    "folders": list(folders),
                    "entities": {ent.field: ent.value},
                }
            )
            changed = True

    # 3. Cover missing required folders and uncovered facets within MAX_SUB_QUERIES / MAX_FOLDERS_PER_QUERY
    from .query_requirements import _FACET_BY_NAME

    planned_folders = {f for sq in sub_queries for f in sq["folders"]}
    needed_folders: list[str] = []
    uncovered_facets: list[str] = []

    for facet in requirements.required_facets:
        exp_folders = requirements.facet_folders.get(facet) or []
        if not exp_folders:
            continue
        if exp_folders[0] not in needed_folders:
            needed_folders.append(exp_folders[0])
        if (
            len(exp_folders) >= 2
            and (
                facet == "placements"
                or ("hostel" in requirements.required_facets and "policy" in requirements.required_facets)
            )
            and exp_folders[1] not in needed_folders
        ):
            needed_folders.append(exp_folders[1])
        if not _facet_covered(sub_queries, facet, exp_folders):
            uncovered_facets.append(facet)

    missing_folders = [f for f in needed_folders if f not in planned_folders]
    for folder in list(missing_folders):
        target_sq = next((sq for sq in sub_queries if len(sq["folders"]) < MAX_FOLDERS_PER_QUERY), None)
        if target_sq is None:
            break
        target_sq["folders"].append(folder)
        planned_folders.add(folder)
        missing_folders.remove(folder)
        changed = True

    while missing_folders and len(sub_queries) < MAX_SUB_QUERIES:
        batch_folders = missing_folders[:MAX_FOLDERS_PER_QUERY]
        missing_folders = missing_folders[MAX_FOLDERS_PER_QUERY:]
        matching_labels: list[str] = []
        for facet in list(uncovered_facets):
            exp = requirements.facet_folders.get(facet) or []
            if any(f in batch_folders for f in exp):
                spec = _FACET_BY_NAME.get(facet)
                matching_labels.append(spec[4] if spec else facet)
                uncovered_facets.remove(facet)
        if not matching_labels and uncovered_facets:
            for facet in uncovered_facets:
                spec = _FACET_BY_NAME.get(facet)
                matching_labels.append(spec[4] if spec else facet)
            uncovered_facets.clear()
        label_text = " ".join(matching_labels).strip()
        if not label_text:
            # The planned searches already name every part of the question. A
            # folder only adjusts ranking, so the same words sent again would
            # spend a second search and rerank on the same passages.
            break
        ent_prefix = " ".join(
            e.value
            for e in requirements.high_confidence_entities()
            if e.field in {"program_name", "course_code"}
        )
        q_text = f"{ent_prefix} {label_text} DAU".strip()
        sub_queries.append(
            {
                "query": q_text,
                "folders": list(batch_folders),
                "entities": {
                    e.field: e.value
                    for e in requirements.high_confidence_entities()
                    if e.field in ALLOWED_ENTITY_KEYS
                }
                if len(requirements.high_confidence_entities()) <= 1
                else {},
            }
        )
        planned_folders.update(batch_folders)
        changed = True

    # If all required folders are covered, still cover any remaining uncovered facets if a slot exists
    # and multi-facet separation is needed, or annotate the last sub-query only if needed.
    if uncovered_facets and len(sub_queries) < MAX_SUB_QUERIES and len(requirements.required_facets) >= 2:
        labels = []
        folders_for_extra: list[str] = []
        for facet in uncovered_facets:
            spec = _FACET_BY_NAME.get(facet)
            labels.append(spec[4] if spec else facet)
            for f in (requirements.facet_folders.get(facet) or []):
                if f not in folders_for_extra and len(folders_for_extra) < MAX_FOLDERS_PER_QUERY:
                    folders_for_extra.append(f)
        sub_queries.append(
            {
                "query": f"DAU {' '.join(labels)}".strip(),
                "folders": folders_for_extra or list(sub_queries[0]["folders"][:MAX_FOLDERS_PER_QUERY]),
                "entities": {},
            }
        )
        changed = True

    updated = {**plan, "sub_queries": sub_queries}
    if is_comparison:
        updated["comparison"] = True
    return updated, changed


def build_deterministic_fallback_plan(requirements: QueryRequirements) -> dict[str, Any] | None:
    """Build a safe deterministic plan when the LLM planner fails on a clear standalone public query."""
    if not requirements or not requirements.is_standalone_public:
        return None

    if requirements.structure == "comparison" and len(requirements.comparison_sides) >= 2:
        return {
            "intent": "public_rag",
            "safety": "safe",
            "comparison": True,
            "sub_queries": [
                {
                    "query": side.query,
                    "folders": list(side.folders)[:MAX_FOLDERS_PER_QUERY] or ["academics"],
                    "entities": dict(side.entity),
                }
                for side in requirements.comparison_sides[:MAX_SUB_QUERIES]
            ],
        }

    folders = requirements.candidate_folders[:MAX_FOLDERS_PER_QUERY] or ["academics"]
    entities: dict[str, Any] = {}
    for ent in requirements.high_confidence_entities():
        _merge_entity(entities, ent.field, ent.value)

    base = {
        "intent": "public_rag",
        "safety": "safe",
        "sub_queries": [
            {
                "query": requirements.original_query,
                "folders": list(folders),
                "entities": entities,
            }
        ],
    }
    expanded, _ = expand_plan(base, requirements)
    return expanded
