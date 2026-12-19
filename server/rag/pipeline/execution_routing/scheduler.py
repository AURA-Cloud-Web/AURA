"""Stages 17.4 & 17.5: Bounded Async O(V+E) Dependency Scheduler, Runtime Binding Validator, and Result Collector."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .router_and_executors import ExecutorRegistry
from .schemas import (
    CompletenessStatus,
    ExecutionContract,
    ExecutionContext,
    ExecutionResult,
    ExecutionSemantics,
    ExecutionStatus,
    ExecutionUnit,
    RequestBudget,
    SideEffectState,
    VariableBinding,
)


class AtomicBudgetManager:
    """Thread-safe atomic reservation wrapper around RequestBudget."""

    def __init__(self, budget: RequestBudget) -> None:
        self._budget = budget
        self._lock = threading.Lock()
        self._started_at = time.monotonic()

    def remaining_seconds(self) -> float:
        with self._lock:
            elapsed = time.monotonic() - self._started_at
            return max(0.0, self._budget.remaining_seconds - elapsed)

    def is_cancelled_or_expired(self) -> Tuple[bool, str]:
        with self._lock:
            if self._budget.cancelled or not self._budget.client_connected:
                return True, "cancelled_or_disconnected"
            elapsed = time.monotonic() - self._started_at
            if self._budget.remaining_seconds - elapsed <= 0.0:
                return True, "deadline_exceeded"
            return False, ""

    def reserve_model_call(self, *, kind: str = "generation", tokens: int = 0) -> Tuple[bool, str]:
        with self._lock:
            if self._budget.cancelled or not self._budget.client_connected:
                return False, "cancelled"
            if self._budget.remaining_model_calls <= 0:
                return False, "model_budget_exhausted"
            if tokens > 0 and self._budget.remaining_tokens < tokens:
                return False, "token_budget_exhausted"
            if kind == "semantic_verification":
                if self._budget.semantic_verification_calls_used >= self._budget.max_semantic_verification_calls:
                    return False, "semantic_verification_cap_reached"
                self._budget.semantic_verification_calls_used += 1
            elif kind == "response_repair":
                if self._budget.response_repair_calls_used >= self._budget.max_response_repair_calls:
                    return False, "response_repair_cap_reached"
                self._budget.response_repair_calls_used += 1
            self._budget.remaining_model_calls -= 1
            if tokens > 0:
                self._budget.remaining_tokens -= tokens
            return True, ""

    def cancel(self) -> None:
        with self._lock:
            self._budget.cancelled = True


class RuntimeBindingValidator:
    """Validates typed producer-consumer bindings; rejects fabricated or ambiguous values."""

    _TYPE_MAP = {
        "str": str,
        "int": int,
        "float": (int, float),
        "bool": bool,
        "list": list,
        "dict": dict,
    }

    def resolve_and_validate(
        self,
        unit: ExecutionUnit,
        completed_results: Dict[str, ExecutionResult],
    ) -> Tuple[bool, Dict[str, Any], Optional[ExecutionStatus], str]:
        resolved: Dict[str, Any] = {}
        for binding in unit.input_bindings:
            src = completed_results.get(binding.source_requirement_id)
            if src is None or src.status not in (ExecutionStatus.SUCCESS, ExecutionStatus.PARTIAL):
                if binding.required:
                    return (
                        False,
                        {},
                        ExecutionStatus.BLOCKED_BY_DEPENDENCY,
                        f"missing_producer_result:{binding.source_requirement_id}",
                    )
                continue

            if binding.source_field not in src.produced_bindings:
                if binding.required:
                    return (
                        False,
                        {},
                        ExecutionStatus.BLOCKED_BY_DEPENDENCY,
                        f"missing_binding_field:{binding.source_requirement_id}.{binding.source_field}",
                    )
                continue

            val = src.produced_bindings[binding.source_field]
            if val is None or (isinstance(val, str) and not val.strip()):
                if binding.required:
                    return (
                        False,
                        {},
                        ExecutionStatus.BLOCKED_BY_DEPENDENCY,
                        f"empty_binding_value:{binding.name}",
                    )
                continue

            # Ambiguous multiplicity (e.g. multiple instructors returned when single string/scalar expected)
            if binding.expected_type in ("str", "scalar") and isinstance(val, list) and len(val) > 1:
                return (
                    False,
                    {},
                    ExecutionStatus.CLARIFICATION_REQUIRED,
                    f"ambiguous_binding_multiplicity:{binding.name}",
                )

            expected_py_type = self._TYPE_MAP.get(binding.expected_type)
            if expected_py_type is not None and not isinstance(val, expected_py_type):
                return (
                    False,
                    {},
                    ExecutionStatus.FAILED,
                    f"binding_type_mismatch:{binding.name}:expected_{binding.expected_type}",
                )

            resolved[binding.name] = val

        return True, resolved, None, ""


class DependencyScheduler:
    """Stage 17.4: O(V + E) bounded asynchronous DAG scheduler.

    - Detects cycles up front via Kahn's algorithm.
    - Runs independent read-only requirements concurrently under a bounded semaphore.
    - Deduplicates equivalent read-only shared dependencies when auth & constraints match.
    - Propagates mandatory dependency failures without erasing independent completed results.
    - Enforces request deadlines and cancellation.
    """

    def __init__(
        self,
        registry: ExecutorRegistry,
        *,
        binding_validator: Optional[RuntimeBindingValidator] = None,
    ) -> None:
        self.registry = registry
        self.binding_validator = binding_validator or RuntimeBindingValidator()

    @staticmethod
    def detect_cycle(units: Sequence[ExecutionUnit]) -> bool:
        """Kahn's algorithm O(V + E) cycle detection over executable units."""
        unit_ids = {u.requirement_id for u in units}
        adj: Dict[str, List[str]] = {u.requirement_id: [] for u in units}
        indegree: Dict[str, int] = {u.requirement_id: 0 for u in units}
        for u in units:
            for dep in u.depends_on:
                if dep in unit_ids:
                    adj[dep].append(u.requirement_id)
                    indegree[u.requirement_id] += 1
        q = deque([rid for rid, deg in indegree.items() if deg == 0])
        visited = 0
        while q:
            cur = q.popleft()
            visited += 1
            for nxt in adj[cur]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    q.append(nxt)
        return visited != len(units)

    async def execute(
        self,
        units: Sequence[ExecutionUnit],
        *,
        contract: ExecutionContract,
        initial_results: Dict[str, ExecutionResult],
        budget_manager: AtomicBudgetManager,
    ) -> Tuple[Dict[str, ExecutionResult], float, int]:
        """Execute DAG of routed units and return (all_results, scheduler_latency_ms, dep_failures)."""
        t0 = time.perf_counter()
        results: Dict[str, ExecutionResult] = dict(initial_results)
        dep_failures = 0

        if not units:
            return results, (time.perf_counter() - t0) * 1000.0, dep_failures

        # Cycle check: fail all cyclic units cleanly rather than deadlocking
        if self.detect_cycle(units):
            for u in units:
                results[u.requirement_id] = ExecutionResult(
                    requirement_id=u.requirement_id,
                    parent_question_id=u.parent_question_id,
                    route=u.route,
                    status=ExecutionStatus.FAILED,
                    failure_refs=["dependency_cycle_detected"],
                    user_notice="Execution could not proceed due to a circular dependency.",
                )
            return results, (time.perf_counter() - t0) * 1000.0, len(units)

        unit_by_id: Dict[str, ExecutionUnit] = {u.requirement_id: u for u in units}
        adj: Dict[str, List[str]] = {u.requirement_id: [] for u in units}
        indegree: Dict[str, int] = {u.requirement_id: 0 for u in units}

        for u in units:
            for dep in u.depends_on:
                if dep in unit_by_id:
                    adj[dep].append(u.requirement_id)
                    indegree[u.requirement_id] += 1

        # Deduplication cache for equivalent read-only shared dependencies within the same request
        dedup_cache: Dict[str, ExecutionResult] = {}
        dedup_lock = asyncio.Lock()
        sem = asyncio.Semaphore(max(1, contract.execution_input.request_budget.max_concurrency))

        ready_wave = [u.requirement_id for u in units if indegree[u.requirement_id] == 0]

        async def _run_single(rid: str) -> ExecutionResult:
            nonlocal dep_failures
            unit = unit_by_id[rid]

            # 1. Check cancellation / deadline before dispatch
            stop, stop_reason = budget_manager.is_cancelled_or_expired()
            if stop:
                st = ExecutionStatus.CANCELLED if "cancel" in stop_reason else ExecutionStatus.FAILED
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=unit.route,
                    status=st,
                    failure_refs=[stop_reason],
                )

            # 2. Check all upstream dependencies succeeded
            for dep_id in unit.depends_on:
                dep_res = results.get(dep_id)
                if dep_res is None or dep_res.status not in (ExecutionStatus.SUCCESS, ExecutionStatus.PARTIAL):
                    dep_failures += 1
                    return ExecutionResult(
                        requirement_id=unit.requirement_id,
                        parent_question_id=unit.parent_question_id,
                        route=unit.route,
                        status=ExecutionStatus.BLOCKED_BY_DEPENDENCY,
                        failure_refs=[f"upstream_dependency_failed:{dep_id}"],
                        user_notice=f"Skipped because prerequisite {dep_id} did not complete.",
                    )

            # 3. Validate runtime bindings
            ok_bind, resolved_bindings, bind_status, bind_reason = self.binding_validator.resolve_and_validate(
                unit, results
            )
            if not ok_bind:
                dep_failures += 1
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=unit.route,
                    status=bind_status or ExecutionStatus.BLOCKED_BY_DEPENDENCY,
                    failure_refs=[bind_reason],
                    user_notice=bind_reason,
                )

            # 4. Shared read-only dependency deduplication (scoped to auth, route, folders & dedup_key)
            is_read_only = unit.execution_semantics in (
                ExecutionSemantics.READ_ONLY,
                ExecutionSemantics.PURE_TRANSFORMATION,
            )
            auth = contract.execution_input.authorization_scope
            scoped_dedup_key = (
                f"{auth.user_id}:{auth.auth_fingerprint}:{unit.route.value}:{','.join(sorted(unit.selected_folders))}:{unit.dedup_key}"
                if (is_read_only and unit.dedup_key)
                else None
            )
            if scoped_dedup_key:
                async with dedup_lock:
                    cached = dedup_cache.get(scoped_dedup_key)
                if cached is not None:
                    from dataclasses import replace as _dc_replace

                    cloned_records = [
                        _dc_replace(ev, requirement_id=unit.requirement_id)
                        for ev in cached.evidence_records
                    ]
                    return ExecutionResult(
                        requirement_id=unit.requirement_id,
                        parent_question_id=unit.parent_question_id,
                        route=cached.route,
                        status=cached.status,
                        structured_data=cached.structured_data,
                        evidence_records=cloned_records,
                        evidence_refs=[e.evidence_id for e in cloned_records],
                        produced_bindings=dict(cached.produced_bindings),
                        completeness=cached.completeness,
                        side_effect_status=cached.side_effect_status,
                        latency_ms=0.0,
                    )

            executor = self.registry.get(unit.route)
            if executor is None:
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=unit.route,
                    status=ExecutionStatus.FAILED,
                    failure_refs=[f"executor_missing:{unit.route.value}"],
                )

            ctx = ExecutionContext(
                request_id=contract.execution_input.request_id,
                thread_id=contract.execution_input.thread_id,
                authorization_scope=contract.execution_input.authorization_scope,
                budget=contract.execution_input.request_budget,
                resolved_bindings=resolved_bindings,
                prior_grounded_context=contract.execution_input.prior_grounded_context,
                prior_grounded_authorized=contract.execution_input.prior_grounded_authorized,
                metadata=dict(contract.execution_input.metadata),
            )

            async with sem:
                rem = budget_manager.remaining_seconds()
                if rem <= 0.0:
                    return ExecutionResult(
                        requirement_id=unit.requirement_id,
                        parent_question_id=unit.parent_question_id,
                        route=unit.route,
                        status=ExecutionStatus.FAILED,
                        failure_refs=["deadline_exceeded"],
                    )
                try:
                    exec_res = await asyncio.wait_for(executor.execute(unit, ctx), timeout=rem)
                except asyncio.TimeoutError:
                    is_write = unit.execution_semantics in (
                        ExecutionSemantics.IDEMPOTENT_MUTATION,
                        ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
                        ExecutionSemantics.EXTERNALLY_OBSERVABLE_ACTION,
                    )
                    return ExecutionResult(
                        requirement_id=unit.requirement_id,
                        parent_question_id=unit.parent_question_id,
                        route=unit.route,
                        status=ExecutionStatus.EXECUTION_UNCERTAIN if is_write else ExecutionStatus.FAILED,
                        side_effect_status=SideEffectState.UNKNOWN_OUTCOME if is_write else SideEffectState.NOT_APPLICABLE,
                        failure_refs=["executor_timeout"],
                    )
                except asyncio.CancelledError:
                    return ExecutionResult(
                        requirement_id=unit.requirement_id,
                        parent_question_id=unit.parent_question_id,
                        route=unit.route,
                        status=ExecutionStatus.CANCELLED,
                        failure_refs=["task_cancelled"],
                    )
                except Exception as exc:
                    return ExecutionResult(
                        requirement_id=unit.requirement_id,
                        parent_question_id=unit.parent_question_id,
                        route=unit.route,
                        status=ExecutionStatus.FAILED,
                        failure_refs=[f"executor_exception:{type(exc).__name__}"],
                    )

            if scoped_dedup_key and exec_res.status == ExecutionStatus.SUCCESS:
                async with dedup_lock:
                    dedup_cache[scoped_dedup_key] = exec_res
            return exec_res

        # Wave-by-wave execution: independent ready read-only units run concurrently via asyncio.gather;
        # side-effecting writes execute sequentially to avoid write races.
        while ready_wave:
            read_wave = [
                rid for rid in ready_wave
                if unit_by_id[rid].execution_semantics in (ExecutionSemantics.READ_ONLY, ExecutionSemantics.PURE_TRANSFORMATION)
            ]
            write_wave = [rid for rid in ready_wave if rid not in read_wave]

            wave_outcomes: List[ExecutionResult] = []
            if read_wave:
                # If multiple units share the exact same dedup_key in the same wave, run the first
                # then let siblings reuse the cached result so the shared dependency executes once.
                seen_dedup: Set[str] = set()
                first_pass: List[str] = []
                deferred_dedup: List[str] = []
                for rid in read_wave:
                    dk = unit_by_id[rid].dedup_key
                    if dk and dk in seen_dedup:
                        deferred_dedup.append(rid)
                    else:
                        if dk:
                            seen_dedup.add(dk)
                        first_pass.append(rid)

                wave_outcomes.extend(await asyncio.gather(*(_run_single(rid) for rid in first_pass)))
                if deferred_dedup:
                    wave_outcomes.extend(await asyncio.gather(*(_run_single(rid) for rid in deferred_dedup)))

            for rid in write_wave:
                wave_outcomes.append(await _run_single(rid))

            next_wave: List[str] = []
            for res in wave_outcomes:
                results[res.requirement_id] = res
                for nxt in adj.get(res.requirement_id, []):
                    indegree[nxt] -= 1
                    if indegree[nxt] == 0:
                        next_wave.append(nxt)
            ready_wave = next_wave

        return results, (time.perf_counter() - t0) * 1000.0, dep_failures


class ResultCollector:
    """Stage 17.5: Enforces 100% requirement accounting, result integrity, cross-user isolation, and zero unauthorized refs."""

    _OWNER_KEYS = ("owner_id", "user_id", "target_user_id", "student_id", "erp_id")

    def collect(
        self,
        contract: ExecutionContract,
        raw_results: Dict[str, ExecutionResult],
    ) -> List[ExecutionResult]:
        ordered: List[ExecutionResult] = []
        auth = contract.execution_input.authorization_scope
        auth_folders = auth.authorized_folders
        disp_by_id = {d.requirement_id: d for d in contract.execution_input.dispositions}

        for rid in contract.all_requirement_ids:
            res = raw_results.get(rid)
            if res is None:
                disp = disp_by_id[rid]
                res = ExecutionResult(
                    requirement_id=rid,
                    parent_question_id=disp.parent_question_id,
                    route=disp.unit.route if disp.unit else None,
                    status=ExecutionStatus.FAILED,
                    failure_refs=["missing_execution_result"],
                )
            elif res.requirement_id != rid:
                disp = disp_by_id[rid]
                res = ExecutionResult(
                    requirement_id=rid,
                    parent_question_id=disp.parent_question_id,
                    route=res.route,
                    status=ExecutionStatus.FAILED,
                    failure_refs=["execution_result_requirement_id_mismatch"],
                    user_notice="Discarded mismatched execution result.",
                )
            else:
                # Reject cross-user contaminated structured payloads for non-admin users
                contaminated = False
                if auth.role != "admin" and isinstance(res.structured_data, dict):
                    for key in self._OWNER_KEYS:
                        val = res.structured_data.get(key)
                        if isinstance(val, str) and val.strip() and val.strip() != auth.user_id:
                            contaminated = True
                            break
                if contaminated:
                    res = ExecutionResult(
                        requirement_id=rid,
                        parent_question_id=res.parent_question_id,
                        route=res.route,
                        status=ExecutionStatus.BLOCKED,
                        structured_data=None,
                        evidence_records=[],
                        evidence_refs=[],
                        side_effect_status=SideEffectState.NOT_APPLICABLE,
                        failure_refs=["cross_user_result_contamination"],
                        user_notice="Blocked result due to cross-user ownership mismatch.",
                    )
                else:
                    # Strip any unauthorized evidence records as defense-in-depth
                    safe_ev = [
                        ev
                        for ev in res.evidence_records
                        if ev.authorized_at_runtime
                        and (
                            not auth_folders
                            or ev.provenance.folder is None
                            or ev.provenance.folder in auth_folders
                        )
                    ]
                    if len(safe_ev) != len(res.evidence_records):
                        res.evidence_records = safe_ev
                        res.evidence_refs = [e.evidence_id for e in safe_ev]
            ordered.append(res)
        return ordered
