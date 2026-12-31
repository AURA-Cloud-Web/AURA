"""Tests for M6: persistent dispatch gate reuse and injectable scoped IdempotencyStore."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from pipeline.execution_handoff.authorization import request_scope
from pipeline.execution_handoff.schemas import (
    ExecutionHandoff,
    OperationHandoff,
    OperationType,
    Status,
    TaskBinding,
)
from pipeline.execution_routing.execution_contract import (
    ExecutionContractBuilder,
    ExecutionIntegrityGate,
    compute_confirmation_digest,
)
from pipeline.execution_routing.graph_adapter import (
    configure_dispatch_gate,
    reset_dispatch_gates,
    verify_graph_dispatch,
)
from pipeline.execution_routing.idempotency_store import (
    IdempotencyStoreError,
    InMemoryIdempotencyStore,
    RedisIdempotencyStore,
)
from pipeline.execution_routing.router_and_executors import (
    CalendarExecutor,
    CampusPulseExecutor,
    TimetableExecutor,
)
from pipeline.execution_routing.schemas import (
    ExecutionContext,
    ExecutionRoute,
    ExecutionSemantics,
    ExecutionStatus,
    RequestBudget,
    SideEffectState,
)
from pipeline.intent_planning import Domain, Intent

from .conftest import make_auth, make_exec_input, make_unit


class _AtomicFakeRedisClient:
    """Thread-safe, TTL-aware fake redis.Redis client implementing M6 Lua scripts atomically."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kv: dict[str, tuple[bytes, float | None]] = {}
        self.fail_commands: Exception | None = None
        self.fail_on_complete_only: Exception | None = None
        self.scripts: list[str] = []

    def _get_live(self, key: str, now: float) -> bytes | None:
        entry = self._kv.get(key)
        if entry is None:
            return None
        val, exp = entry
        if exp is not None and exp <= now:
            del self._kv[key]
            return None
        return val

    def register_script(self, lua: str):
        self.scripts.append(lua)

        def _run(*, keys: list[str], args: list[str]):
            if self.fail_commands is not None:
                raise self.fail_commands
            key = keys[0]
            now = time.monotonic()
            with self._lock:
                # 1. _LUA_ACQUIRE: returns [1, ""] or [0, existing_bytes]
                if "return {1, \"\"}" in lua or "return {1, ''}" in lua or 'return {0, existing}' in lua:
                    lease_val = args[0].encode("utf-8")
                    lease_ms = int(args[1])
                    existing = self._get_live(key, now)
                    if existing is None:
                        self._kv[key] = (lease_val, now + (lease_ms / 1000.0))
                        return [1, b""]
                    return [0, existing]

                # 2. _LUA_COMPLETE: sets completed payload only if unset or still owned
                if "existing == ARGV[2]" in lua:
                    if self.fail_on_complete_only is not None:
                        raise self.fail_on_complete_only
                    completed_val = args[0].encode("utf-8")
                    expected_lease = args[1].encode("utf-8")
                    ttl_ms = int(args[2])
                    existing = self._get_live(key, now)
                    if existing is None or existing == expected_lease:
                        self._kv[key] = (completed_val, now + (ttl_ms / 1000.0))
                        return 1
                    return 0

                # 3. _LUA_RELEASE: compare-and-delete
                if 'redis.call("DEL", KEYS[1])' in lua:
                    expected_lease = args[0].encode("utf-8")
                    existing = self._get_live(key, now)
                    if existing == expected_lease:
                        del self._kv[key]
                        return 1
                    return 0

                # 4. _LUA_CONFIRM_TOKEN: bind token to digest+user+request atomically
                if "existing == ARGV[1]" in lua:
                    binding = args[0].encode("utf-8")
                    ttl_ms = int(args[1])
                    existing = self._get_live(key, now)
                    if existing is None:
                        self._kv[key] = (binding, now + (ttl_ms / 1000.0))
                        return 1
                    return 1 if existing == binding else 0

            raise AssertionError(f"Unsupported Lua script in test double: {lua}")

        return _run


def _make_store(kind: str, fake_redis: _AtomicFakeRedisClient | None = None):
    if kind == "in_memory":
        return InMemoryIdempotencyStore()
    client = fake_redis if fake_redis is not None else _AtomicFakeRedisClient()
    return RedisIdempotencyStore(client=client, key_prefix="aura:test:node17")


def _make_task_dispatch_state(
    *,
    turn_id: str,
    user_id: str = "202301001",
    token: str = "tok-confirm-1",
    title: str = "Exam Prep",
    plan_hash: str = "plan-hash-1",
    gate_scope: str | None = None,
) -> tuple[dict[str, Any], OperationHandoff]:
    identity = SimpleNamespace(erp_id=user_id, role="student")
    scope = request_scope(identity, None, "thread-1", authenticated=True)
    binding = TaskBinding(
        task_id="task-1",
        revision=1,
        plan_hash=plan_hash,
        expires_at="2099-01-01T00:00:00+00:00",
        decision="approve",
        idempotency_refs=(plan_hash,),
        arguments=(("confirmation_token", token), ("title", title)),
    )
    op = OperationHandoff(
        operation_id="op-cal-1",
        source_question_ids=("q-1",),
        source_clause_ids=(),
        query=f"Schedule {title}",
        intent=Intent.PERSONAL,
        domains=(Domain.CALENDAR,),
        route="personal_tools",
        operation_type=OperationType.TASK_DECISION,
        target_refs=(),
        arguments=(),
        evidence_refs=(),
        folder_candidates=(),
        dependency_ids=(),
        condition_refs=(),
        conditions=(),
        alternative_group_id=None,
        constraint_refs=(),
        requires_authorization=True,
        requires_confirmation=True,
        confirmation=binding,
        status=Status.READY,
    )
    state: dict[str, Any] = {
        "query": op.query,
        "standalone_query": op.query,
        "query_type": "PERSONAL",
        "identity": identity,
        "verified_identity": True,
        "history": [],
        "questions": [op.query],
        "thread_id": "thread-1",
        "handoff_turn_id": turn_id,
        "execution_handoff": ExecutionHandoff(
            raw_query=op.query,
            plan_id=turn_id,
            scope=scope,
            operations=(op,),
            dependency_order=("op-cal-1",),
            prohibited_actions=(),
            global_constraint_refs=(),
        ),
    }
    if gate_scope is not None:
        state["dispatch_gate_scope"] = gate_scope
    return state, op


class TestPersistentDispatchGateReplay:
    """verify_graph_dispatch must reuse a persistent gate and block token replay."""

    def test_verify_graph_dispatch_blocks_confirmation_token_replay_across_requests(self):
        reset_dispatch_gates("replay-test")
        try:
            state1, op1 = _make_task_dispatch_state(
                turn_id="turn-1",
                user_id="student-1",
                token="tok-replay-001",
                title="Midsem Review",
                gate_scope="replay-test",
            )
            assert verify_graph_dispatch(state1, (op1,)) is True

            # Replay with identical user and parameters in a new request turn -> blocked
            state2, op2 = _make_task_dispatch_state(
                turn_id="turn-2",
                user_id="student-1",
                token="tok-replay-001",
                title="Midsem Review",
                gate_scope="replay-test",
            )
            assert verify_graph_dispatch(state2, (op2,)) is False

            # Replay by a different user with the same confirmation token -> blocked
            state3, op3 = _make_task_dispatch_state(
                turn_id="turn-3",
                user_id="student-2",
                token="tok-replay-001",
                title="Midsem Review",
                gate_scope="replay-test",
            )
            assert verify_graph_dispatch(state3, (op3,)) is False

            # Replay with mutated action parameters and same token -> blocked
            state4, op4 = _make_task_dispatch_state(
                turn_id="turn-4",
                user_id="student-1",
                token="tok-replay-001",
                title="Delete All Events",
                gate_scope="replay-test",
            )
            assert verify_graph_dispatch(state4, (op4,)) is False

            # Distinct unused token for student-1 succeeds
            state5, op5 = _make_task_dispatch_state(
                turn_id="turn-5",
                user_id="student-1",
                token="tok-fresh-002",
                title="Midsem Review",
                gate_scope="replay-test",
            )
            assert verify_graph_dispatch(state5, (op5,)) is True
        finally:
            reset_dispatch_gates("replay-test")

    def test_verify_graph_dispatch_reuses_default_persistent_gate_without_explicit_scope(self):
        reset_dispatch_gates()
        try:
            state1, op1 = _make_task_dispatch_state(
                turn_id="default-turn-1",
                user_id="student-9",
                token="tok-default-scope-1",
                title="Lab Viva",
            )
            state2, op2 = _make_task_dispatch_state(
                turn_id="default-turn-2",
                user_id="student-9",
                token="tok-default-scope-1",
                title="Delete Lab",
            )
            assert verify_graph_dispatch(state1, (op1,)) is True
            assert verify_graph_dispatch(state2, (op2,)) is False
        finally:
            reset_dispatch_gates()

    def test_shared_redis_confirmation_store_blocks_replay_across_separate_gates(self):
        redis_store = RedisIdempotencyStore(client=_AtomicFakeRedisClient(), key_prefix="aura:test")
        configure_dispatch_gate("worker-a", confirmation_store=redis_store)
        configure_dispatch_gate("worker-b", confirmation_store=redis_store)
        try:
            s1, op1 = _make_task_dispatch_state(
                turn_id="w-turn-1",
                user_id="student-1",
                token="tok-cross-worker",
                title="Study Group",
                gate_scope="worker-a",
            )
            s2, op2 = _make_task_dispatch_state(
                turn_id="w-turn-2",
                user_id="student-1",
                token="tok-cross-worker",
                title="Study Group",
                gate_scope="worker-b",
            )
            assert verify_graph_dispatch(s1, (op1,)) is True
            assert verify_graph_dispatch(s2, (op2,)) is False
        finally:
            reset_dispatch_gates("worker-a")
            reset_dispatch_gates("worker-b")

    def test_execution_integrity_gate_fails_closed_when_confirmation_store_errors(self):
        fake = _AtomicFakeRedisClient()
        redis_store = RedisIdempotencyStore(client=fake)
        gate = ExecutionIntegrityGate(confirmation_store=redis_store)
        fake.fail_commands = RuntimeError("redis connection lost")

        params = {"title": "Exam", "confirmation_token": "tok-err-1"}
        dig = compute_confirmation_digest(
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            target_user_id="202301001",
            action_parameters=params,
        )
        u = make_unit(
            "r1",
            "Create event",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            confirmation_digest=dig,
            target_user_id="202301001",
            action_parameters=params,
        )
        contract = ExecutionContractBuilder().build(make_exec_input([u]))
        verdict = gate.verify(contract)
        assert verdict.approved is False
        assert verdict.rejected_units["r1"] == (ExecutionStatus.DEFERRED, "confirmation_store_unavailable")


@pytest.mark.parametrize("store_kind", ["in_memory", "redis_fake"])
class TestCrossInstanceIdempotencyStores:
    """Two separate executor instances sharing an IdempotencyStore enforce exactly-once semantics."""

    def test_calendar_executors_enforce_exactly_once_sequentially(self, store_kind: str):
        store = _make_store(store_kind)
        calls = 0

        def cal_fn(user_id, unit, bindings):
            nonlocal calls
            calls += 1
            return {"event_id": f"evt_{calls}", "summary": "Project Demo"}

        ex1 = CalendarExecutor(calendar_fn=cal_fn, idempotency_store=store)
        ex2 = CalendarExecutor(calendar_fn=cal_fn, idempotency_store=store)

        ctx = ExecutionContext(
            request_id="req-1",
            thread_id="thr-1",
            authorization_scope=make_auth(user_id="student-1"),
            budget=RequestBudget(),
        )
        u1 = make_unit(
            "r-cal-1",
            "Add Project Demo",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem-cal-seq-1",
            action_parameters={"title": "Project Demo"},
            selected_folders=(),
        )
        u2 = make_unit(
            "r-cal-2",
            "Add Project Demo",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem-cal-seq-1",
            action_parameters={"title": "Project Demo"},
            selected_folders=(),
        )

        r1 = asyncio.run(ex1.execute(u1, ctx))
        r2 = asyncio.run(ex2.execute(u2, ctx))

        assert calls == 1
        assert r1.status == ExecutionStatus.SUCCESS
        assert r2.status == ExecutionStatus.SUCCESS
        assert r1.external_reference_id == "evt_1"
        assert r2.external_reference_id == "evt_1"
        assert r2.evidence_records[0].requirement_id == "r-cal-2"
        assert ex2.duplicate_actions_prevented == 1

    def test_campus_pulse_executors_enforce_exactly_once_sequentially(self, store_kind: str):
        store = _make_store(store_kind)
        calls = 0

        def pulse_fn(user_id, unit, bindings):
            nonlocal calls
            calls += 1
            return {"feedback_id": f"fb_{calls}", "summary": "Rated IE406 5/5"}

        ex1 = CampusPulseExecutor(pulse_fn=pulse_fn, idempotency_store=store)
        ex2 = CampusPulseExecutor(pulse_fn=pulse_fn, idempotency_store=store)

        ctx = ExecutionContext(
            request_id="req-p",
            thread_id="thr-p",
            authorization_scope=make_auth(user_id="student-1"),
            budget=RequestBudget(),
        )
        u = make_unit(
            "r-cp-1",
            "Submit feedback",
            route=ExecutionRoute.CAMPUS_PULSE,
            operation="submit_feedback",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem-cp-seq-1",
            action_parameters={"course": "IE406", "rating": 5},
            selected_folders=(),
        )

        r1 = asyncio.run(ex1.execute(u, ctx))
        r2 = asyncio.run(ex2.execute(u, ctx))

        assert calls == 1
        assert r1.status == ExecutionStatus.SUCCESS
        assert r2.status == ExecutionStatus.SUCCESS
        assert r2.external_reference_id == "fb_1"
        assert ex2.duplicate_actions_prevented == 1

    def test_timetable_executors_support_injectable_idempotency_store(self, store_kind: str):
        store = _make_store(store_kind)
        calls = 0

        def tt_fn(user_id, unit, bindings):
            nonlocal calls
            calls += 1
            return {"rendered_table": "Mon 10:00 IE406"}

        ex1 = TimetableExecutor(timetable_fn=tt_fn, idempotency_store=store)
        ex2 = TimetableExecutor(timetable_fn=tt_fn, idempotency_store=store)
        ctx = ExecutionContext(
            request_id="req-tt",
            thread_id="thr-tt",
            authorization_scope=make_auth(user_id="student-1"),
            budget=RequestBudget(),
        )
        u = make_unit(
            "r-tt-1",
            "Read timetable",
            route=ExecutionRoute.TIMETABLE,
            operation="read_timetable",
            execution_semantics=ExecutionSemantics.READ_ONLY,
            idempotency_key="idem-tt-1",
            selected_folders=(),
        )
        r1 = asyncio.run(ex1.execute(u, ctx))
        r2 = asyncio.run(ex2.execute(u, ctx))
        assert calls == 1
        assert r1.status == ExecutionStatus.SUCCESS
        assert r2.status == ExecutionStatus.SUCCESS
        assert ex2.duplicate_actions_prevented == 1

    def test_concurrent_calendar_writes_across_instances_yield_execution_uncertain(self, store_kind: str):
        store = _make_store(store_kind)
        entered = threading.Event()
        release = threading.Event()
        calls = 0
        lock = threading.Lock()

        def slow_cal(user_id, unit, bindings):
            nonlocal calls
            with lock:
                calls += 1
            entered.set()
            release.wait(timeout=2.0)
            return {"event_id": "evt_conc_1", "summary": "Concurrent Event"}

        ex1 = CalendarExecutor(calendar_fn=slow_cal, idempotency_store=store)
        ex2 = CalendarExecutor(calendar_fn=slow_cal, idempotency_store=store)
        ctx = ExecutionContext(
            request_id="req-conc",
            thread_id="thr-conc",
            authorization_scope=make_auth(user_id="student-1"),
            budget=RequestBudget(),
        )
        u = make_unit(
            "r-conc",
            "Create event",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem-conc-cal",
            action_parameters={"title": "Sync"},
            selected_folders=(),
        )

        async def _race():
            t1 = asyncio.create_task(ex1.execute(u, ctx))
            await asyncio.to_thread(entered.wait, 2.0)
            r2 = await ex2.execute(u, ctx)
            release.set()
            r1 = await t1
            return r1, r2

        r1, r2 = asyncio.run(_race())
        assert calls == 1
        assert r1.status == ExecutionStatus.SUCCESS
        assert r2.status == ExecutionStatus.EXECUTION_UNCERTAIN
        assert r2.side_effect_status == SideEffectState.IN_PROGRESS
        assert ex2.duplicate_actions_prevented == 1

    def test_concurrent_campus_pulse_writes_across_instances_yield_execution_uncertain(self, store_kind: str):
        store = _make_store(store_kind)
        entered = threading.Event()
        release = threading.Event()
        calls = 0
        lock = threading.Lock()

        def slow_pulse(user_id, unit, bindings):
            nonlocal calls
            with lock:
                calls += 1
            entered.set()
            release.wait(timeout=2.0)
            return {"feedback_id": "fb_conc_1", "summary": "Saved"}

        ex1 = CampusPulseExecutor(pulse_fn=slow_pulse, idempotency_store=store)
        ex2 = CampusPulseExecutor(pulse_fn=slow_pulse, idempotency_store=store)
        ctx = ExecutionContext(
            request_id="req-cp-conc",
            thread_id="thr-cp-conc",
            authorization_scope=make_auth(user_id="student-1"),
            budget=RequestBudget(),
        )
        u = make_unit(
            "r-cp-conc",
            "Submit feedback",
            route=ExecutionRoute.CAMPUS_PULSE,
            operation="submit_feedback",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem-conc-cp",
            action_parameters={"course": "IE406", "rating": 5},
            selected_folders=(),
        )

        async def _race():
            t1 = asyncio.create_task(ex1.execute(u, ctx))
            await asyncio.to_thread(entered.wait, 2.0)
            r2 = await ex2.execute(u, ctx)
            release.set()
            r1 = await t1
            return r1, r2

        r1, r2 = asyncio.run(_race())
        assert calls == 1
        assert r1.status == ExecutionStatus.SUCCESS
        assert r2.status == ExecutionStatus.EXECUTION_UNCERTAIN
        assert r2.side_effect_status == SideEffectState.IN_PROGRESS
        assert ex2.duplicate_actions_prevented == 1

    @pytest.mark.parametrize("mode", ["timeout", "uncertain_flag"])
    def test_calendar_execution_uncertain_propagates_across_instances(self, store_kind: str, mode: str):
        store = _make_store(store_kind)
        calls = 0

        def cal_fn(user_id, unit, bindings):
            nonlocal calls
            calls += 1
            if mode == "timeout":
                raise TimeoutError("calendar api timed out")
            return {"uncertain": True}

        ex1 = CalendarExecutor(calendar_fn=cal_fn, idempotency_store=store)
        ex2 = CalendarExecutor(
            calendar_fn=lambda **kw: (_ for _ in ()).throw(AssertionError("Instance 2 must not re-dispatch")),
            idempotency_store=store,
        )
        ctx = ExecutionContext(
            request_id="req-unc",
            thread_id="thr-unc",
            authorization_scope=make_auth(user_id="student-1"),
            budget=RequestBudget(),
        )
        u = make_unit(
            "r-unc",
            "Create event",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key=f"idem-unc-cal-{mode}",
            action_parameters={"title": "Uncertain"},
            selected_folders=(),
        )
        r1 = asyncio.run(ex1.execute(u, ctx))
        r2 = asyncio.run(ex2.execute(u, ctx))

        assert calls == 1
        assert r1.status == ExecutionStatus.EXECUTION_UNCERTAIN
        assert r1.side_effect_status == SideEffectState.UNKNOWN_OUTCOME
        assert r2.status == ExecutionStatus.EXECUTION_UNCERTAIN
        assert r2.side_effect_status == SideEffectState.UNKNOWN_OUTCOME
        assert ex2.duplicate_actions_prevented == 1

    @pytest.mark.parametrize("mode", ["timeout", "uncertain_flag"])
    def test_campus_pulse_execution_uncertain_propagates_across_instances(self, store_kind: str, mode: str):
        store = _make_store(store_kind)
        calls = 0

        def pulse_fn(user_id, unit, bindings):
            nonlocal calls
            calls += 1
            if mode == "timeout":
                raise TimeoutError("pulse api timed out")
            return {"uncertain": True}

        ex1 = CampusPulseExecutor(pulse_fn=pulse_fn, idempotency_store=store)
        ex2 = CampusPulseExecutor(
            pulse_fn=lambda **kw: (_ for _ in ()).throw(AssertionError("Instance 2 must not re-dispatch")),
            idempotency_store=store,
        )
        ctx = ExecutionContext(
            request_id="req-cp-unc",
            thread_id="thr-cp-unc",
            authorization_scope=make_auth(user_id="student-1"),
            budget=RequestBudget(),
        )
        u = make_unit(
            "r-cp-unc",
            "Submit feedback",
            route=ExecutionRoute.CAMPUS_PULSE,
            operation="submit_feedback",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key=f"idem-unc-cp-{mode}",
            action_parameters={"course": "IE406"},
            selected_folders=(),
        )
        r1 = asyncio.run(ex1.execute(u, ctx))
        r2 = asyncio.run(ex2.execute(u, ctx))

        assert calls == 1
        assert r1.status == ExecutionStatus.EXECUTION_UNCERTAIN
        assert r1.side_effect_status == SideEffectState.UNKNOWN_OUTCOME
        assert r2.status == ExecutionStatus.EXECUTION_UNCERTAIN
        assert r2.side_effect_status == SideEffectState.UNKNOWN_OUTCOME
        assert ex2.duplicate_actions_prevented == 1

    def test_key_scoping_isolates_user_route_operation_and_delimiters(self, store_kind: str):
        store = _make_store(store_kind)
        cal_calls: list[str] = []
        pulse_calls: list[str] = []

        ex_cal = CalendarExecutor(
            calendar_fn=lambda user_id, unit, bindings: (
                cal_calls.append(f"{user_id}:{unit.operation}:{unit.idempotency_key}")
                or {"event_id": f"ev_{len(cal_calls)}"}
            ),
            idempotency_store=store,
        )
        ex_pulse = CampusPulseExecutor(
            pulse_fn=lambda user_id, unit, bindings: (
                pulse_calls.append(f"{user_id}:{unit.operation}:{unit.idempotency_key}")
                or {"feedback_id": f"fb_{len(pulse_calls)}"}
            ),
            idempotency_store=store,
        )

        # Delimiter collision check: ("a:b", "c") vs ("a", "b:c")
        u_ab = make_unit(
            "r1",
            "Create",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="c",
            selected_folders=(),
        )
        u_a = make_unit(
            "r2",
            "Create",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="b:c",
            selected_folders=(),
        )
        u_upd = make_unit(
            "r3",
            "Update",
            route=ExecutionRoute.CALENDAR,
            operation="update_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="c",
            selected_folders=(),
        )
        u_pulse = make_unit(
            "r4",
            "Feedback",
            route=ExecutionRoute.CAMPUS_PULSE,
            operation="submit_feedback",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="c",
            selected_folders=(),
        )

        ctx_ab = ExecutionContext("rq1", "th1", make_auth(user_id="a:b"), RequestBudget())
        ctx_a = ExecutionContext("rq2", "th2", make_auth(user_id="a"), RequestBudget())

        r1 = asyncio.run(ex_cal.execute(u_ab, ctx_ab))
        r2 = asyncio.run(ex_cal.execute(u_a, ctx_a))
        r3 = asyncio.run(ex_cal.execute(u_upd, ctx_ab))
        r4 = asyncio.run(ex_pulse.execute(u_pulse, ctx_ab))

        assert len(cal_calls) == 3
        assert len(pulse_calls) == 1
        assert r1.external_reference_id == "ev_1"
        assert r2.external_reference_id == "ev_2"
        assert r3.external_reference_id == "ev_3"
        assert r4.external_reference_id == "fb_1"

    def test_unconfirmed_failure_keeps_lease_after_dispatch(self, store_kind: str):
        store = _make_store(store_kind)
        attempts = 0

        def flaky_then_ok(user_id, unit, bindings):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ConnectionError("response dropped")
            return {"event_id": "evt_retry_ok"}

        ex1 = CalendarExecutor(calendar_fn=flaky_then_ok, idempotency_store=store)
        ex2 = CalendarExecutor(calendar_fn=flaky_then_ok, idempotency_store=store)
        ctx = ExecutionContext("rq", "th", make_auth(user_id="student-1"), RequestBudget())
        u = make_unit(
            "r1",
            "Create event",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem-retry-1",
            selected_folders=(),
        )

        r1 = asyncio.run(ex1.execute(u, ctx))
        r2 = asyncio.run(ex2.execute(u, ctx))
        assert attempts == 1
        assert r1.status == r2.status == ExecutionStatus.EXECUTION_UNCERTAIN
        assert r1.side_effect_status == SideEffectState.UNKNOWN_OUTCOME


class TestStoreFailureAndEdgeCases:
    """Fail-closed store errors, legacy dict compatibility, and bounded memory/TTL behavior."""

    def test_redis_store_fail_closed_before_and_after_dispatch(self):
        fake = _AtomicFakeRedisClient()
        store = RedisIdempotencyStore(client=fake)
        dispatches = 0

        def cal_fn(user_id, unit, bindings):
            nonlocal dispatches
            dispatches += 1
            return {"event_id": "evt_1"}

        ex = CalendarExecutor(calendar_fn=cal_fn, idempotency_store=store)
        ctx = ExecutionContext("rq", "th", make_auth(user_id="student-1"), RequestBudget())
        u = make_unit(
            "r1",
            "Create",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem-fail-1",
            selected_folders=(),
        )

        # 1. Store unavailable before dispatch -> fail closed, zero side effects
        fake.fail_commands = ConnectionError("redis down")
        res_before = asyncio.run(ex.execute(u, ctx))
        assert dispatches == 0
        assert res_before.status == ExecutionStatus.FAILED
        assert res_before.side_effect_status == SideEffectState.NOT_STARTED

        # 2. Store fails during complete() after dispatch -> EXECUTION_UNCERTAIN
        fake.fail_commands = None
        fake.fail_on_complete_only = ConnectionError("redis write timeout")
        res_after = asyncio.run(ex.execute(u, ctx))
        assert dispatches == 1
        assert res_after.status == ExecutionStatus.EXECUTION_UNCERTAIN
        assert res_after.side_effect_status == SideEffectState.UNKNOWN_OUTCOME

    def test_legacy_dict_idempotency_store_remains_supported(self):
        shared_dict: dict[str, Any] = {}
        calls = 0

        def cal_fn(user_id, unit, bindings):
            nonlocal calls
            calls += 1
            return {"event_id": f"evt_{calls}"}

        ex1 = CalendarExecutor(calendar_fn=cal_fn, idempotency_store=shared_dict)
        ex2 = CalendarExecutor(calendar_fn=cal_fn, idempotency_store=shared_dict)
        ctx = ExecutionContext("rq", "th", make_auth(user_id="student-1"), RequestBudget())
        u = make_unit(
            "r1",
            "Create",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem-legacy-1",
            selected_folders=(),
        )
        r1 = asyncio.run(ex1.execute(u, ctx))
        r2 = asyncio.run(ex2.execute(u, ctx))
        assert calls == 1
        assert r1.status == ExecutionStatus.SUCCESS
        assert r2.status == ExecutionStatus.SUCCESS
        assert len(shared_dict) == 1

    def test_in_memory_store_bounds_capacity_and_expires_leases(self, monkeypatch):
        store = InMemoryIdempotencyStore(max_entries=2)
        now = 0.0
        monkeypatch.setattr(store, "_now", lambda: now)
        a1 = store.acquire_or_get(
            user_id="u1",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            idempotency_key="k1",
            lease_ttl_seconds=0.05,
        )
        assert a1.owner_token is not None
        now = 0.049
        pending = store.acquire_or_get(
            user_id="u1", route=ExecutionRoute.CALENDAR, operation="create_event", idempotency_key="k1",
        )
        assert pending.owner_token is None
        now = 0.05
        # Expired lease can be re-acquired
        a2 = store.acquire_or_get(
            user_id="u1",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            idempotency_key="k1",
            lease_ttl_seconds=5.0,
        )
        assert a2.owner_token is not None and a2.owner_token != a1.owner_token

        for idx in range(5):
            acq = store.acquire_or_get(
                user_id="u1",
                route=ExecutionRoute.CALENDAR,
                operation="create_event",
                idempotency_key=f"cap-{idx}",
            )
            assert acq.owner_token is not None
            unit_res = ExecutionContext("rq", "th", make_auth(user_id="u1"), RequestBudget())
            assert unit_res is not None
            ex_res = asyncio.run(
                CalendarExecutor(
                    calendar_fn=lambda i=idx, **kw: {"event_id": f"e-{i}"},
                    idempotency_store=store,
                ).execute(
                    make_unit(
                        f"r-{idx}",
                        "Create",
                        route=ExecutionRoute.CALENDAR,
                        operation="create_event",
                        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
                        requires_confirmation=True,
                        confirmed_by_user=True,
                        idempotency_key=f"cap-exec-{idx}",
                        selected_folders=(),
                    ),
                    unit_res,
                )
            )
            assert ex_res.status == ExecutionStatus.SUCCESS
        assert len(store._completed) <= 2

    def test_redis_store_requires_url_or_client(self):
        with pytest.raises(ValueError):
            RedisIdempotencyStore()
        with pytest.raises(IdempotencyStoreError):
            store = RedisIdempotencyStore(client=_AtomicFakeRedisClient())
            store._client._kv["k"] = (b"CORRUPT", None)
            # Trigger unexpected state check via custom script returning invalid payload
            store._acquire_script = lambda **kw: [0, b"CORRUPT"]
            store.acquire_or_get(
                user_id="u1",
                route=ExecutionRoute.CALENDAR,
                operation="create_event",
                idempotency_key="k1",
            )


def test_changed_operation_and_expired_card_do_not_authorize_dispatch():
    from dataclasses import replace
    state, op = _make_task_dispatch_state(turn_id="binding-check")
    assert not verify_graph_dispatch(state, (replace(op, query="another action"),))
    expired = replace(op, confirmation=replace(op.confirmation, expires_at="2001-01-01T00:00:00Z"))
    state["execution_handoff"] = replace(state["execution_handoff"], operations=(expired,))
    assert not verify_graph_dispatch(state, (expired,))


def test_public_retrieval_requires_folder_grants_and_document_provenance():
    from pipeline.execution_routing.router_and_executors import PublicRAGExecutor

    calls = []

    def retrieve(**kwargs):
        calls.append(kwargs["folders"])
        return {"documents": [{"content": "missing folder"}, {"folder": "restricted", "content": "other"}]}

    unit = make_unit("r1", "Question", route=ExecutionRoute.PUBLIC_RAG, selected_folders=("academics",))
    for allowed in ((), ("academics",)):
        context = ExecutionContext("turn", "thread", make_auth(authorized_folders=allowed), RequestBudget())
        result = asyncio.run(PublicRAGExecutor(retriever_fn=retrieve).execute(unit, context))
        assert not result.evidence_records
    assert calls == [["academics"]]


def test_default_gate_can_reject_a_read(monkeypatch):
    from dataclasses import replace
    from unittest.mock import Mock
    from pipeline.execution_routing import graph_adapter

    state, op = _make_task_dispatch_state(turn_id="read-check")
    read = replace(op, operation_type=OperationType.READ, requires_confirmation=False,
                   confirmation=None, query="Show my schedule")
    state.update(query=read.query, standalone_query=read.query, questions=[read.query])
    state["execution_handoff"] = replace(state["execution_handoff"], raw_query=read.query, operations=(read,))
    assert graph_adapter.eligible(state, (read.route,)) == (read,)
    gate = Mock()
    gate.verify.return_value.approved = False
    monkeypatch.setattr(graph_adapter, "get_dispatch_gate", lambda scope: gate)
    assert not verify_graph_dispatch(state, (read,))
    gate.verify.assert_called_once()
