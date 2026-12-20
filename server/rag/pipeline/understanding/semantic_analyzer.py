"""Single-call structured semantic analyzer integrated with InferenceRouter & model_call_budget."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from pipeline.inference_router import InferenceRouter, ProvidersRateLimited
from pipeline.model_call_budget import (
    ModelBudgetExceeded,
    calls_used,
    check_client_connected,
    remaining_calls,
)

from .prompts import SEMANTIC_UNDERSTANDING_SYSTEM_PROMPT, build_semantic_user_payload
from .semantic_schemas import (
    AmbiguityRecord,
    ContextDependency,
    ContextRelation,
    ConversationOperation,
    DecompositionType,
    DependencyEdge,
    EntityMention,
    FailureCode,
    FailureRecord,
    InformationRequirement,
    InheritanceOperation,
    InheritancePatch,
    OutputVariable,
    ProcessingMode,
    ReferenceBinding,
    ResolutionStatus,
    SemanticFrame,
    SharedSemanticProposal,
    UnderstandingInput,
    VariableBinding,
)
from .signals import ExtractedSignals

logger = logging.getLogger(__name__)


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    candidates = [text]
    if "{" in text and "}" in text:
        candidates.append(text[text.find("{") : text.rfind("}") + 1])
    for cand in candidates:
        if not cand:
            continue
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            continue
    return None


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


class SemanticAnalyzer:
    """Generates a single SharedSemanticProposal via one structured LLM call.

    Never performs unbounded retries; returns typed FailureRecord on any failure.
    """

    def __init__(self, model: str | None = None, *, max_tokens: int = 900):
        self.model = model or InferenceRouter.model_name()
        self.max_tokens = max_tokens

    def analyze(self, request: UnderstandingInput, signals: ExtractedSignals) -> SharedSemanticProposal:
        t0 = time.perf_counter()

        # Check cancellation before calling provider
        try:
            check_client_connected()
        except ModelBudgetExceeded as exc:
            return self._failure_proposal(
                FailureCode.CANCELLED, str(exc), latency_ms=(time.perf_counter() - t0) * 1000.0
            )

        # Reserve at least 1 call for final answer generation when budget is active
        avail = remaining_calls()
        if avail is not None and avail < 2:
            return self._failure_proposal(
                FailureCode.BUDGET_EXHAUSTED,
                "Insufficient remaining model-call budget for semantic understanding (answer call reserved).",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        user_content = build_semantic_user_payload(request, signals)
        messages = [
            {"role": "system", "content": SEMANTIC_UNDERSTANDING_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

        calls_before = calls_used()
        try:
            response = InferenceRouter.call_with_rotation(
                lambda client: client.chat.completions.create(
                    model=self.model,
                    temperature=0,
                    max_tokens=self.max_tokens,
                    response_format={"type": "json_object"},
                    messages=messages,
                    extra_body={**InferenceRouter.minimal_reasoning(), "aura_single_attempt": True},
                ),
                max_retries=1,
                utility=True,
            )
        except TimeoutError as exc:
            return self._failure_proposal(
                FailureCode.PROVIDER_TIMEOUT,
                f"Semantic analyzer timed out: {exc}",
                llm_calls=max(1, calls_used() - calls_before),
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
        except ModelBudgetExceeded as exc:
            code = FailureCode.CANCELLED if "disconnect" in str(exc).lower() else FailureCode.BUDGET_EXHAUSTED
            return self._failure_proposal(
                code,
                str(exc),
                llm_calls=max(0, calls_used() - calls_before),
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
        except ProvidersRateLimited as exc:
            return self._failure_proposal(
                FailureCode.PROVIDER_UNAVAILABLE,
                f"Providers rate limited: {exc}",
                llm_calls=max(1, calls_used() - calls_before),
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
        except Exception as exc:  # noqa: BLE001 -- map provider failure to bounded FailureCode
            msg = str(exc)
            code = FailureCode.PROVIDER_TIMEOUT if "timeout" in msg.lower() else FailureCode.PROVIDER_UNAVAILABLE
            return self._failure_proposal(
                code,
                f"Provider error ({type(exc).__name__}): {msg[:200]}",
                llm_calls=max(1, calls_used() - calls_before),
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        actual_calls = max(1, calls_used() - calls_before)

        try:
            content = response.choices[0].message.content or ""
        except Exception as exc:  # noqa: BLE001 -- malformed response shape maps to INVALID_SCHEMA
            return self._failure_proposal(
                FailureCode.INVALID_SCHEMA,
                f"Unexpected provider response structure: {type(exc).__name__}",
                llm_calls=actual_calls,
                latency_ms=elapsed_ms,
            )

        usage = getattr(response, "usage", None)
        in_tok = int(getattr(usage, "prompt_tokens", 0) or _estimate_tokens(SEMANTIC_UNDERSTANDING_SYSTEM_PROMPT + user_content))
        out_tok = int(getattr(usage, "completion_tokens", 0) or _estimate_tokens(content))

        raw = _extract_json_object(content)
        if raw is None:
            return self._failure_proposal(
                FailureCode.MALFORMED_JSON,
                "Semantic analyzer returned malformed JSON.",
                llm_calls=actual_calls,
                latency_ms=elapsed_ms,
                input_tokens=in_tok,
                output_tokens=out_tok,
            )

        return self._parse_proposal(
            raw,
            request=request,
            llm_calls=actual_calls,
            latency_ms=elapsed_ms,
            input_tokens=in_tok,
            output_tokens=out_tok,
        )

    def _parse_proposal(
        self,
        raw: dict[str, Any],
        *,
        request: UnderstandingInput,
        llm_calls: int,
        latency_ms: float,
        input_tokens: int,
        output_tokens: int,
    ) -> SharedSemanticProposal:
        try:
            rel_val = raw.get("context_relation")
            if not isinstance(rel_val, str):
                raise TypeError("missing context_relation")
            relation = ContextRelation(rel_val.strip().lower())

            ops_raw = raw.get("operations")
            if not isinstance(ops_raw, list) or not ops_raw:
                raise TypeError("missing operations")
            ops = tuple(ConversationOperation(str(o).strip().lower()) for o in ops_raw)

            deps_raw = raw.get("dependencies", [])
            if not isinstance(deps_raw, list):
                raise TypeError("invalid dependencies")
            deps = tuple(ContextDependency(str(d).strip().lower()) for d in deps_raw)

            standalone = str(raw.get("standalone_query") or "").strip()
            if not standalone:
                raise ValueError("missing standalone_query")

            patches: list[InheritancePatch] = []
            for p in raw.get("inheritance_patches") or []:
                if not isinstance(p, dict):
                    raise TypeError("invalid inheritance_patch")
                patches.append(
                    InheritancePatch(
                        field_id=str(p["field_id"]),
                        operation=InheritanceOperation(str(p["operation"]).strip().lower()),
                        previous_value=p.get("previous_value"),
                        proposed_value=p.get("proposed_value"),
                        source_turn_id=p.get("source_turn_id"),
                        evidence_span=p.get("evidence_span"),
                        parent_question_id=str(p.get("parent_question_id") or "Q1"),
                    )
                )

            bindings: list[ReferenceBinding] = []
            for b in raw.get("reference_bindings") or []:
                if not isinstance(b, dict):
                    raise TypeError("invalid reference_binding")
                bindings.append(
                    ReferenceBinding(
                        reference_id=str(b.get("reference_id") or f"ref_{len(bindings)+1}"),
                        mention=str(b["mention"]),
                        reference_kind=str(b.get("reference_kind") or "pronoun"),
                        expected_entity_type=b.get("expected_entity_type"),
                        status=ResolutionStatus(str(b["status"]).strip().lower()),
                        resolved_value=b.get("resolved_value"),
                        candidate_ids=tuple(str(c) for c in (b.get("candidate_ids") or ())),
                        source_turn_id=b.get("source_turn_id"),
                        source_kind="semantic_proposal",
                        parent_question_id=str(b.get("parent_question_id") or "Q1"),
                    )
                )

            decomp_raw = raw.get("decomposition_types") or ["atomic"]
            decomp_types = tuple(DecompositionType(str(d).strip().lower()) for d in decomp_raw)

            reqs: list[InformationRequirement] = []
            edges: list[DependencyEdge] = []
            for r in raw.get("requirements") or []:
                if not isinstance(r, dict) or not r.get("id") or not r.get("query"):
                    raise ValueError("invalid requirement")
                rid = str(r["id"])
                dep_ids = tuple(str(d) for d in (r.get("depends_on") or ()))
                produces = tuple(
                    OutputVariable(name=str(v["name"] if isinstance(v, dict) else v))
                    for v in (r.get("produces") or ())
                )
                var_bindings = tuple(
                    VariableBinding(
                        target_field=str(vb["target_field"]),
                        producer_requirement_id=str(vb["producer_requirement_id"]),
                        variable_name=str(vb["variable_name"]),
                    )
                    for vb in (r.get("bindings") or ())
                    if isinstance(vb, dict)
                )
                reqs.append(
                    InformationRequirement(
                        id=rid,
                        parent_question_id=str(r.get("parent_question_id") or "Q1"),
                        query=str(r["query"]).strip(),
                        operation=str(r.get("operation") or "RETRIEVE"),
                        entity_refs=tuple(str(e) for e in (r.get("entity_refs") or ())),
                        requested_attributes=tuple(str(a) for a in (r.get("requested_attributes") or ())),
                        depends_on=dep_ids,
                        produces=produces,
                        bindings=var_bindings,
                        completeness_required=bool(r.get("completeness_required", False)),
                        executor_supported=not bool(dep_ids),
                    )
                )
                for dep in dep_ids:
                    edges.append(DependencyEdge(source_id=dep, target_id=rid, kind="data_dependency"))

            mentions: list[EntityMention] = []
            for m in raw.get("entity_mentions") or []:
                if not isinstance(m, dict) or not m.get("surface_form"):
                    raise ValueError("invalid entity_mention")
                mentions.append(
                    EntityMention(
                        id=str(m.get("id") or f"sem_ent_{len(mentions)+1}"),
                        surface_form=str(m["surface_form"]),
                        normalized_form=str(m.get("normalized_form") or m["surface_form"]),
                        entity_type=str(m.get("entity_type") or "UNKNOWN"),
                        source="semantic_proposal",
                        coordinate_system="semantic",
                        resolution_status=ResolutionStatus.UNRESOLVED,
                        parent_question_refs=tuple(str(x) for x in (m.get("parent_question_refs") or ("Q1",))),
                        subquery_refs=tuple(str(x) for x in (m.get("subquery_refs") or ("q1",))),
                    )
                )

            ambs: list[AmbiguityRecord] = []
            for a in raw.get("ambiguities") or []:
                if isinstance(a, dict) and a.get("mention"):
                    ambs.append(
                        AmbiguityRecord(
                            ambiguity_id=str(a.get("ambiguity_id") or f"amb_sem_{len(ambs)+1}"),
                            stage="semantic_analyzer",
                            kind=str(a.get("kind") or "ambiguity"),
                            mention=str(a["mention"]),
                            candidates=tuple(str(c) for c in (a.get("candidates") or ())),
                            reason=str(a.get("reason") or ""),
                        )
                    )

            frames = (
                SemanticFrame(
                    frame_id="frame_Q1",
                    parent_question_id=request.compound_result.parent_questions[0].question_id
                    if request.compound_result.parent_questions
                    else "Q1",
                    operation=ops[0],
                    standalone_query=standalone,
                ),
            )

            return SharedSemanticProposal(
                source=ProcessingMode.SEMANTIC,
                context_relation=relation,
                operations=ops,
                dependencies=deps,
                previous_answer_required=bool(raw.get("previous_answer_required", False)),
                new_evidence_required=bool(raw.get("new_evidence_required", True)),
                inheritance_patches=tuple(patches),
                reference_bindings=tuple(bindings),
                semantic_frames=frames,
                standalone_query=standalone,
                decomposition_types=decomp_types,
                requirements=tuple(reqs),
                dependency_edges=tuple(edges),
                entity_mentions=tuple(mentions),
                ambiguities=tuple(ambs),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls=llm_calls,
                latency_ms=latency_ms,
            )
        except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
            return self._failure_proposal(
                FailureCode.INVALID_SCHEMA,
                f"Invalid semantic proposal schema: {exc}",
                llm_calls=llm_calls,
                latency_ms=latency_ms,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )

    @staticmethod
    def _failure_proposal(
        code: FailureCode,
        message: str,
        *,
        llm_calls: int = 0,
        latency_ms: float = 0.0,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> SharedSemanticProposal:
        return SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            llm_calls=llm_calls,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            failure=FailureRecord(
                code=code,
                stage="semantic_analyzer",
                message=message,
                recoverable=code in {FailureCode.PROVIDER_TIMEOUT, FailureCode.MALFORMED_JSON},
            ),
        )
