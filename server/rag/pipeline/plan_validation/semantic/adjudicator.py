"""Stage 13.9: Optional Bounded Semantic Adjudication.

Invoked ONLY when:
1. `config.allow_semantic_adjudication` is True
2. No deterministic blocking failure (especially zero security failures) exists
3. A semantic uncertainty trigger fires (low lexical overlap between original query and
   dispatched plan, or cross-script paraphrase where deterministic lexical checks are uncertain)
4. Model-call budget allows (`remaining_llm_budget >= 1` and `config.max_llm_calls >= 1`)

Guarantees:
- At most 1 LLM call per pass
- Strict structured output validation (`SemanticRelation` enum + finite confidence in [0, 1])
- NEVER overrides deterministic security or structural failures
- Typed failure handling for timeout, budget exhaustion, cancellation, provider error, invalid verdict
"""
from __future__ import annotations

import asyncio
import json
import math
import time
from concurrent.futures import TimeoutError as FuturesTimeoutError

from threading import BoundedSemaphore

from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.model_call_budget import planning_window, remaining_seconds
from pipeline.performance.contracts import InferenceTask, TaskType
from pipeline.performance.profiling import profiled
from typing import Any, Callable

from ..issue_codes import IssueCode
from ..schemas import (
    CheckStatus,
    IntentSignature,
    PlanValidationConfig,
    PlanValidationInput,
    SemanticAdjudicationOutcome,
    SemanticRelation,
    ValidationCheckResult,
    ValidationIssue,
)
from ..validators._helpers import IssueBuilder, lexical_overlap_ratio, make_check


_provider_workers = ContextThreadPoolExecutor(max_workers=2, thread_name_prefix="aura-adjudication")
_provider_capacity = BoundedSemaphore(2)


def _submit_provider(fn, payload):
    if not _provider_capacity.acquire(blocking=False):
        raise FuturesTimeoutError
    try:
        future = _provider_workers.submit(fn, payload)
    except BaseException:
        _provider_capacity.release()
        raise
    future.add_done_callback(lambda _: _provider_capacity.release())
    return future


LAYER = "13.9_semantic_adjudication"

AdjudicatorFn = Callable[[dict[str, Any]], dict[str, Any] | str]


def should_invoke_adjudicator(
    *,
    val_input: PlanValidationInput,
    intent_sig: IntentSignature,
    config: PlanValidationConfig,
    has_deterministic_blocking_issue: bool,
    has_security_failure: bool,
) -> tuple[bool, str]:
    """Deterministically decide whether optional semantic adjudication is eligible to run."""
    if not config.allow_semantic_adjudication or config.max_llm_calls <= 0:
        return False, "disabled_by_config"
    if has_security_failure:
        return False, "blocked_by_security_gate"
    if has_deterministic_blocking_issue:
        return False, "deterministic_blocking_failure_present"
    if val_input.remaining_llm_budget < 1:
        return False, "model_call_budget_exhausted"

    plan = val_input.folder_selection
    if plan is None:
        return False, "plan_missing"
    dispatchable = [rp for rp in plan.requirement_plans if rp.dispatchable_to_rag]
    if not dispatchable:
        return False, "no_dispatchable_requirements"

    combined_plan = " ".join(rp.resolved_query for rp in dispatchable)
    overlap = lexical_overlap_ratio(val_input.original_query, combined_plan)
    cross_script = len(intent_sig.detected_scripts - {"latin"}) > 0

    if overlap < config.min_lexical_overlap_for_entailment or cross_script:
        return True, f"semantic_uncertainty(overlap={overlap:.2f},cross_script={cross_script})"

    return False, f"deterministic_confident(overlap={overlap:.2f})"


def _parse_verdict(raw: dict[str, Any] | str) -> tuple[SemanticRelation, float, tuple[str, ...], tuple[str, ...], tuple[str, ...], str]:
    if isinstance(raw, str):
        parsed = json.loads(raw)
    elif isinstance(raw, dict):
        parsed = raw
    else:
        raise ValueError("Adjudicator verdict must be a dict or JSON string.")

    if not isinstance(parsed, dict):
        raise ValueError("Adjudicator JSON payload must be an object.")

    raw_rel = str(parsed.get("relation") or "").strip().lower()
    _rel_aliases = {
        "entails": "entailed",
        "contradicts": "contradicted",
        "partial": "partially_entailed",
    }
    raw_rel = _rel_aliases.get(raw_rel, raw_rel)
    try:
        relation = SemanticRelation(raw_rel)
    except ValueError as exc:
        raise ValueError(f"Invalid SemanticRelation '{raw_rel}'.") from exc

    raw_conf = parsed.get("confidence", 0.5)
    if not isinstance(raw_conf, (int, float)) or not math.isfinite(float(raw_conf)) or not (0.0 <= float(raw_conf) <= 1.0):
        raise ValueError(f"Invalid confidence value: {raw_conf!r}.")

    contradicted = tuple(str(x) for x in (parsed.get("contradicted_clauses") or ()) if str(x).strip())
    unsupported = tuple(str(x) for x in (parsed.get("unsupported_additions") or ()) if str(x).strip())
    missing = tuple(str(x) for x in (parsed.get("missing_clauses") or ()) if str(x).strip())
    summary = str(parsed.get("reasoning_summary") or "").strip()[:400]
    return relation, float(raw_conf), contradicted, unsupported, missing, summary


class SemanticAdjudicator:
    """Bounded single-call semantic adjudicator with strict output & timeout enforcement."""

    def __init__(self, provider_fn: AdjudicatorFn | None = None) -> None:
        self._provider_fn = provider_fn

    def _build_payload(self, val_input: PlanValidationInput, intent_sig: IntentSignature) -> dict[str, Any]:
        plan = val_input.folder_selection
        dispatchable = [rp for rp in (plan.requirement_plans if plan else ()) if rp.dispatchable_to_rag]
        return {
            "request_id": val_input.request_id,
            "original_query": val_input.original_query,
            "language_hint": intent_sig.language_hint,
            "requested_attributes": list(intent_sig.requested_attributes),
            "negation_markers": list(intent_sig.negation_markers),
            "planned_queries": [
                {"requirement_id": rp.requirement_id, "query": rp.resolved_query}
                for rp in dispatchable
            ],
        }

    @profiled("semantic_adjudication", InferenceTask(TaskType.VALIDATION))
    def adjudicate(
        self,
        *,
        val_input: PlanValidationInput,
        intent_sig: IntentSignature,
        config: PlanValidationConfig,
        has_deterministic_blocking_issue: bool,
        has_security_failure: bool,
        builder: IssueBuilder,
    ) -> tuple[SemanticAdjudicationOutcome, list[ValidationIssue], ValidationCheckResult]:
        t0 = time.perf_counter()
        issues: list[ValidationIssue] = []

        eligible, reason = should_invoke_adjudicator(
            val_input=val_input,
            intent_sig=intent_sig,
            config=config,
            has_deterministic_blocking_issue=has_deterministic_blocking_issue,
            has_security_failure=has_security_failure,
        )

        if not eligible:
            if reason == "model_call_budget_exhausted" and config.allow_semantic_adjudication:
                iss = builder.make(
                    code=IssueCode.SEMANTIC_ADJUDICATION_BUDGET_EXHAUSTED,
                    layer=LAYER,
                    field_path="adjudication",
                    message="Semantic adjudication skipped: request model-call budget exhausted.",
                )
                issues.append(iss)
                outcome = SemanticAdjudicationOutcome(
                    invoked=False,
                    eligible=False,
                    skip_reason=reason,
                    failure_code=IssueCode.SEMANTIC_ADJUDICATION_BUDGET_EXHAUSTED,
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                )
                return outcome, issues, make_check(
                    check_id="semantic.adjudication",
                    layer=LAYER,
                    status=CheckStatus.UNKNOWN,
                    issues=issues,
                    detail=reason,
                )

            outcome = SemanticAdjudicationOutcome(
                invoked=False,
                eligible=False,
                skip_reason=reason,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            return outcome, issues, make_check(
                check_id="semantic.adjudication",
                layer=LAYER,
                status=CheckStatus.NOT_RUN,
                detail=reason,
            )

        if self._provider_fn is None:
            outcome = SemanticAdjudicationOutcome(
                invoked=False,
                eligible=True,
                skip_reason="no_provider_configured",
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            return outcome, issues, make_check(
                check_id="semantic.adjudication",
                layer=LAYER,
                status=CheckStatus.UNKNOWN,
                detail="Adjudication eligible but no provider configured.",
            )

        payload = self._build_payload(val_input, intent_sig)
        try:
            remaining = remaining_seconds()
            timeout = (
                min(remaining, config.adjudication_timeout_seconds)
                if remaining is not None else config.adjudication_timeout_seconds
            )
            with planning_window(timeout):
                fut = _submit_provider(self._provider_fn, payload)
                try:
                    raw_verdict = fut.result(timeout=timeout)
                finally:
                    fut.cancel()
        except FuturesTimeoutError:
            iss = builder.make(
                code=IssueCode.SEMANTIC_ADJUDICATION_TIMEOUT,
                layer=LAYER,
                field_path="adjudication",
                message=f"Semantic adjudicator timed out after {config.adjudication_timeout_seconds}s.",
            )
            issues.append(iss)
            outcome = SemanticAdjudicationOutcome(
                invoked=True,
                eligible=True,
                llm_calls=1,
                failure_code=IssueCode.SEMANTIC_ADJUDICATION_TIMEOUT,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            return outcome, issues, make_check(
                check_id="semantic.adjudication",
                layer=LAYER,
                status=CheckStatus.UNKNOWN,
                issues=issues,
                detail="timeout",
            )
        except asyncio.CancelledError:
            iss = builder.make(
                code=IssueCode.SEMANTIC_ADJUDICATION_CANCELLED,
                layer=LAYER,
                field_path="adjudication",
                message="Semantic adjudicator call was cancelled.",
            )
            issues.append(iss)
            outcome = SemanticAdjudicationOutcome(
                invoked=True,
                eligible=True,
                llm_calls=1,
                failure_code=IssueCode.SEMANTIC_ADJUDICATION_CANCELLED,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            return outcome, issues, make_check(
                check_id="semantic.adjudication",
                layer=LAYER,
                status=CheckStatus.UNKNOWN,
                issues=issues,
                detail="cancelled",
            )
        except Exception as exc:
            iss = builder.make(
                code=IssueCode.SEMANTIC_ADJUDICATION_PROVIDER_ERROR,
                layer=LAYER,
                field_path="adjudication",
                message=f"Semantic adjudicator provider error: {type(exc).__name__}.",
            )
            issues.append(iss)
            outcome = SemanticAdjudicationOutcome(
                invoked=True,
                eligible=True,
                llm_calls=1,
                failure_code=IssueCode.SEMANTIC_ADJUDICATION_PROVIDER_ERROR,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            return outcome, issues, make_check(
                check_id="semantic.adjudication",
                layer=LAYER,
                status=CheckStatus.UNKNOWN,
                issues=issues,
                detail=type(exc).__name__,
            )

        try:
            relation, confidence, contradicted, unsupported, missing, summary = _parse_verdict(raw_verdict)
        except Exception as exc:
            iss = builder.make(
                code=IssueCode.SEMANTIC_ADJUDICATION_INVALID_VERDICT,
                layer=LAYER,
                field_path="adjudication",
                message=f"Semantic adjudicator returned invalid structured verdict: {exc}",
            )
            issues.append(iss)
            outcome = SemanticAdjudicationOutcome(
                invoked=True,
                eligible=True,
                llm_calls=1,
                failure_code=IssueCode.SEMANTIC_ADJUDICATION_INVALID_VERDICT,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            return outcome, issues, make_check(
                check_id="semantic.adjudication",
                layer=LAYER,
                status=CheckStatus.UNKNOWN,
                issues=issues,
                detail="invalid_verdict",
            )

        all_dispatch_ids = [
            rp.requirement_id
            for rp in (val_input.folder_selection.requirement_plans if val_input.folder_selection else ())
            if rp.dispatchable_to_rag
        ]

        if relation == SemanticRelation.CONTRADICTED:
            issues.append(
                builder.make(
                    code=IssueCode.SEMANTIC_CONTRADICTION,
                    layer=LAYER,
                    requirement_ids=all_dispatch_ids,
                    field_path="adjudication",
                    message=summary or "Semantic adjudicator detected contradiction with original user query.",
                )
            )
        elif relation == SemanticRelation.UNSUPPORTED:
            issues.append(
                builder.make(
                    code=IssueCode.SEMANTIC_UNSUPPORTED,
                    layer=LAYER,
                    requirement_ids=all_dispatch_ids,
                    field_path="adjudication",
                    message=summary or "Semantic adjudicator found planned queries unsupported by original query.",
                )
            )
        elif relation == SemanticRelation.PARTIALLY_ENTAILED:
            issues.append(
                builder.make(
                    code=IssueCode.SEMANTIC_PARTIAL_ENTAILMENT,
                    layer=LAYER,
                    requirement_ids=all_dispatch_ids,
                    field_path="adjudication",
                    message=summary or "Semantic adjudicator found only partial entailment.",
                )
            )
        elif relation == SemanticRelation.UNCERTAIN:
            issues.append(
                builder.make(
                    code=IssueCode.SEMANTIC_UNCERTAIN,
                    layer=LAYER,
                    requirement_ids=all_dispatch_ids,
                    field_path="adjudication",
                    message=summary or "Semantic adjudicator remained uncertain about semantic equivalence.",
                )
            )

        outcome = SemanticAdjudicationOutcome(
            invoked=True,
            eligible=True,
            relation=relation,
            confidence=confidence,
            contradicted_clauses=contradicted,
            unsupported_additions=unsupported,
            missing_clauses=missing,
            reasoning_summary=summary,
            llm_calls=1,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
        check_status = (
            CheckStatus.FAIL
            if relation in (SemanticRelation.CONTRADICTED, SemanticRelation.UNSUPPORTED)
            else (CheckStatus.UNKNOWN if relation == SemanticRelation.UNCERTAIN else CheckStatus.PASS)
        )
        return outcome, issues, make_check(
            check_id="semantic.adjudication",
            layer=LAYER,
            status=check_status,
            issues=issues,
            detail=f"relation={relation.value}, confidence={confidence:.2f}",
            latency_ms=outcome.latency_ms,
        )
