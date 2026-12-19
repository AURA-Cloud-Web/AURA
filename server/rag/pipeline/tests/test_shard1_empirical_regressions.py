"""Empirical regression tests discovered during Gate 2 Shard 1 challenging."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.caching.backend import (
    _LUA_INVALIDATE_INDEX,
    _LUA_PUBLISH_INDEXED,
    CircuitBreaker,
    InMemoryCacheBackend,
    RedisCacheBackend,
)
from pipeline.caching.engine import CacheEngine
from pipeline.caching.public_response import PublicResponseTurn, _validated_payload
from pipeline.caching.schemas import (
    AuthorizationContext,
    CacheConfig,
    CacheEligibilityContext,
    CacheLayer,
    CacheLookupStatus,
    CacheRequest,
    ContextFingerprintInput,
)
from pipeline.execution_handoff.authorization import request_scope
from pipeline.execution_handoff.schemas import (
    ExecutionHandoff,
    OperationHandoff,
    OperationType,
    Status,
)
from pipeline.execution_routing import graph_adapter
from pipeline.execution_routing.idempotency_store import RedisIdempotencyStore
from pipeline.execution_routing.router_and_executors import (
    CalendarExecutor,
    CampusPulseExecutor,
    TimetableExecutor,
)
from pipeline.execution_routing.schemas import (
    AuthorizationScope,
    ExecutionContext,
    ExecutionRoute,
    ExecutionSemantics,
    ExecutionStatus,
    ExecutionUnit,
    RequestBudget,
    SideEffectState,
)
from pipeline.generation.grounding_notices import (
    MISSING_CITATIONS_NOTICE,
    UNSUPPORTED_FIGURES_NOTICE,
)
from pipeline.intent_planning import Domain, Intent
from pipeline.model_call_budget import model_call_budget


def _make_cache_req(query: str = "IE406 grading", req_id: str = "r1") -> CacheRequest:
    return CacheRequest(
        request_id=req_id,
        cache_layer=CacheLayer.L6_FINAL_RESPONSE,
        operation="answer",
        normalized_input=query,
        authorization=AuthorizationContext(effective_permissions=frozenset({"public"})),
        context_input=ContextFingerprintInput(standalone_query=query, resolved_date="2026-12-19"),
        eligibility_context=CacheEligibilityContext(),
    )


class _AtomicFakeRedis:
    """In-process atomic Lua-capable fake redis.Redis client for Node 17 and Node 18 tests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kv: dict[str, tuple[bytes, float | None]] = {}
        self._sets: dict[str, tuple[set[bytes], float | None]] = {}

    def _alive_kv(self, key: str, now: float) -> bytes | None:
        item = self._kv.get(key)
        if item is None:
            return None
        val, exp = item
        if exp is not None and exp <= now:
            del self._kv[key]
            return None
        return val

    def _alive_set(self, key: str, now: float) -> set[bytes] | None:
        item = self._sets.get(key)
        if item is None:
            return None
        members, exp = item
        if exp is not None and exp <= now:
            del self._sets[key]
            return None
        return members

    def get(self, key: str) -> bytes | None:
        with self._lock:
            return self._alive_kv(key, time.monotonic())

    def mget(self, keys: list[str]) -> list[bytes | None]:
        with self._lock:
            now = time.monotonic()
            return [self._alive_kv(k, now) for k in keys]

    def set(
        self,
        key: str,
        value: bytes,
        ex: int | None = None,
        nx: bool = False,
        px: int | None = None,
    ) -> bool:
        with self._lock:
            now = time.monotonic()
            if nx and self._alive_kv(key, now) is not None:
                return False
            exp = now + (px / 1000.0) if px is not None else (now + ex if ex is not None else None)
            self._kv[key] = (value if isinstance(value, bytes) else str(value).encode(), exp)
            return True

    def delete(self, key: str) -> int:
        with self._lock:
            removed = 0
            if key in self._kv:
                del self._kv[key]
                removed += 1
            if key in self._sets:
                del self._sets[key]
                removed += 1
            return removed

    def smembers(self, key: str) -> set[bytes]:
        with self._lock:
            members = self._alive_set(key, time.monotonic())
            return set(members) if members else set()

    def register_script(self, lua: str):
        def _run(*, keys: list[str], args: list[Any]):
            now = time.monotonic()
            with self._lock:
                if "local count = (#KEYS - 2) / 2" in lua:
                    entry_key, rev_key = keys[0], keys[1]
                    count = (len(keys) - 2) // 2
                    idx_keys = keys[2 : 2 + count]
                    rev_keys = keys[2 + count :]
                    value = args[0] if isinstance(args[0], bytes) else str(args[0]).encode()
                    ttl_s = int(args[1])
                    idx_ttl_s = int(args[2])
                    cap = int(args[3])
                    check_rev = str(args[4]) == "1"
                    expected_rev = args[5] if isinstance(args[5], bytes) else str(args[5]).encode()

                    cur_rev = self._alive_kv(rev_key, now) or b""
                    if check_rev and cur_rev != expected_rev:
                        return 0
                    for rk in rev_keys:
                        if self._alive_kv(rk, now) is not None:
                            return 0
                    entry_b = entry_key.encode()
                    for idx in idx_keys:
                        members = self._alive_set(idx, now) or set()
                        if entry_b not in members and len(members) >= cap:
                            members = {m for m in members if self._alive_kv(m.decode(), now) is not None}
                            self._sets[idx] = (members, self._sets[idx][1] if idx in self._sets else None)
                            if len(members) >= cap:
                                return 0
                    for idx in idx_keys:
                        members = self._alive_set(idx, now) or set()
                        members.add(entry_b)
                        cur_exp = self._sets[idx][1] if idx in self._sets else None
                        self._sets[idx] = (members, max(cur_exp or 0.0, now + idx_ttl_s))
                    self._kv[entry_key] = (value, now + ttl_s)
                    return 1

                if "redis.call('SET', KEYS[3], 'revoked')" in lua:
                    idx_key, rev_key, revoke_key = keys[0], keys[1], keys[2]
                    rev_val = args[0] if isinstance(args[0], bytes) else str(args[0]).encode()
                    revoke = str(args[1]) == "1"
                    self._kv[rev_key] = (rev_val, None)
                    if revoke:
                        self._kv[revoke_key] = (b"revoked", None)
                    members = self._alive_set(idx_key, now) or set()
                    deleted = 0
                    for m in members:
                        if self._kv.pop(m.decode(), None) is not None:
                            deleted += 1
                    self._sets.pop(idx_key, None)
                    return deleted

                if "return {0, existing}" in lua:
                    key = keys[0]
                    lease_val = args[0].encode("utf-8")
                    lease_ms = int(args[1])
                    existing = self._alive_kv(key, now)
                    if existing is None:
                        self._kv[key] = (lease_val, now + (lease_ms / 1000.0))
                        return [1, b""]
                    return [0, existing]

                if "existing == ARGV[2]" in lua:
                    key = keys[0]
                    completed_val = args[0].encode("utf-8")
                    expected_lease = args[1].encode("utf-8")
                    ttl_ms = int(args[2])
                    existing = self._alive_kv(key, now)
                    if existing is None or existing == expected_lease:
                        self._kv[key] = (completed_val, now + (ttl_ms / 1000.0))
                        return 1
                    return 0

                if 'redis.call("DEL", KEYS[1])' in lua or 'return redis.call("del", KEYS[1])' in lua:
                    key = keys[0]
                    expected_lease = args[0] if isinstance(args[0], bytes) else str(args[0]).encode("utf-8")
                    existing = self._alive_kv(key, now)
                    if existing == expected_lease:
                        self._kv.pop(key, None)
                        return 1
                    return 0

                if "existing == ARGV[1]" in lua:
                    key = keys[0]
                    binding = args[0].encode("utf-8")
                    ttl_ms = int(args[1])
                    existing = self._alive_kv(key, now)
                    if existing is None:
                        self._kv[key] = (binding, now + (ttl_ms / 1000.0))
                        return 1
                    return 1 if existing == binding else 0

            raise AssertionError(f"Unsupported Lua script: {lua}")

        return _run


def test_bug_singleflight_leader_cancellation_does_not_cancel_uncancelled_followers():
    """Bug 1: Cancelling a SingleFlightCoordinator leader must not crash uncancelled followers with CancelledError."""
    cfg = CacheConfig(singleflight_wait_ms=1000)
    eng = CacheEngine(config=cfg, backend=InMemoryCacheBackend())
    leader_started = asyncio.Event()
    calls: list[str] = []

    async def leader_compute():
        calls.append("leader")
        leader_started.set()
        await asyncio.sleep(5.0)
        return {"answer": "leader", "sources": ["d1"]}

    async def follower_compute():
        calls.append("follower")
        return {"answer": "follower_recovered", "sources": ["d1"]}

    async def scenario():
        t_leader = asyncio.create_task(
            eng.get_or_compute(_make_cache_req("Shared FAQ", "r-leader"), leader_compute)
        )
        await asyncio.wait_for(leader_started.wait(), timeout=2.0)

        t_follower = asyncio.create_task(
            eng.get_or_compute(_make_cache_req("Shared FAQ", "r-follower"), follower_compute)
        )
        await asyncio.sleep(0.02)

        t_leader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(t_leader, timeout=2.0)

        payload, _, _ = await asyncio.wait_for(t_follower, timeout=2.0)
        assert payload["answer"] == "follower_recovered"
        assert calls == ["leader", "follower"]

    asyncio.run(asyncio.wait_for(scenario(), timeout=5.0))


def test_bug_public_response_turn_rejects_unsupported_figures_notice_and_none_versions():
    """Bug 2: PublicResponseTurn must reject UNSUPPORTED_FIGURES_NOTICE and handle dependency_versions=None."""
    payload = {
        "answer": f"The fee is Rs. 999.{UNSUPPORTED_FIGURES_NOTICE}",
        "sources": [{"path": "data/fees.md"}],
    }
    assert _validated_payload(payload) is None

    eng = CacheEngine(backend=InMemoryCacheBackend())
    req_no_deps = CacheRequest(
        request_id="r-nodeps",
        cache_layer=CacheLayer.L6_FINAL_RESPONSE,
        operation="guest_chat_answer",
        normalized_input="What are the fees?",
        authorization=AuthorizationContext(effective_permissions=frozenset({"public"})),
        context_input=ContextFingerprintInput(standalone_query="What are the fees?", resolved_date="2026-12-19"),
        eligibility_context=CacheEligibilityContext(),
        dependency_versions=None,
    )
    turn = PublicResponseTurn(eng, req_no_deps)
    stored = asyncio.run(turn.store({"cache_eligibility": {"eligible": True}}, payload))
    assert stored is False


def test_node18_redis_lua_capacity_revision_fencing_and_revocation_tombstones():
    """Verify _LUA_PUBLISH_INDEXED and _LUA_INVALIDATE_INDEX via atomic fake Redis."""
    fake = _AtomicFakeRedis()
    cfg = CacheConfig(max_reverse_index_members=2)
    be = RedisCacheBackend.__new__(RedisCacheBackend)
    be._config = cfg
    be._client = fake
    be._cad_script = fake.register_script('return redis.call("del", KEYS[1])')
    be._sadd_script = fake.register_script("sadd")
    be._publish_script = fake.register_script(_LUA_PUBLISH_INDEXED)
    be._invalidate_script = fake.register_script(_LUA_INVALIDATE_INDEX)

    eng1 = CacheEngine(config=cfg, backend=be)
    eng2 = CacheEngine(config=cfg, backend=be)

    async def scenario():
        rev = await eng1.invalidation_manager.current_revision()
        assert rev == b""
        assert (
            await eng1.store(
                _make_cache_req("Q1", "q1"),
                {"answer": "A1", "sources": ["d1"]},
                invalidation_revision=rev,
                document_ids=["doc-1"],
            )
        ).stored is True
        assert (
            await eng1.store(
                _make_cache_req("Q2", "q2"),
                {"answer": "A2", "sources": ["d1"]},
                invalidation_revision=rev,
                document_ids=["doc-1"],
            )
        ).stored is True
        # Reverse-index capacity=2 blocks 3rd entry
        assert (
            await eng1.store(
                _make_cache_req("Q3", "q3"),
                {"answer": "A3", "sources": ["d1"]},
                invalidation_revision=rev,
                document_ids=["doc-1"],
            )
        ).stored is False

        # Invalidation on eng2 fences out eng1's stale-revision write
        await eng2.invalidate_document("doc-1", revoke=False)
        assert (
            await eng1.store(
                _make_cache_req("Q1", "q1"),
                {"answer": "Stale", "sources": ["d1"]},
                invalidation_revision=rev,
                document_ids=["doc-1"],
            )
        ).stored is False

        # Permanent revocation tombstone blocks writes and invalidates surviving unindexed entries
        req_surv = _make_cache_req("Surviving", "qs")
        rev2 = await eng1.invalidation_manager.current_revision()
        assert (
            await eng1.store(
                req_surv,
                {"answer": "Old", "sources": ["d2"]},
                invalidation_revision=rev2,
                document_ids=["doc-2"],
            )
        ).stored is True
        fake._sets.pop(eng1.invalidation_manager._doc_index_key("doc-2"), None)
        await eng2.invalidate_document("doc-2", revoke=True)
        assert (await eng1.lookup(req_surv)).status == CacheLookupStatus.INVALIDATED
        rev3 = await eng1.invalidation_manager.current_revision()
        assert (
            await eng1.store(
                req_surv,
                {"answer": "Blocked", "sources": ["d2"]},
                invalidation_revision=rev3,
                document_ids=["doc-2"],
            )
        ).stored is False

    asyncio.run(asyncio.wait_for(scenario(), timeout=5.0))


def test_node18_circuit_breaker_half_open_cancellation_lookup_and_store():
    """Half-open lookup and store cancellations must reset inflight=0 and re-open the breaker."""
    now_t = [100.0]
    be = InMemoryCacheBackend()
    eng = CacheEngine(config=CacheConfig(operation_timeout_ms=2000), backend=be)
    eng.circuit_breaker = CircuitBreaker(
        failure_threshold=1,
        cooldown_seconds=1.0,
        half_open_max_probes=1,
        clock=lambda: now_t[0],
    )
    req = _make_cache_req("HalfOpen")
    assert asyncio.run(eng.store(req, {"answer": "ok", "sources": ["d1"]})).stored is True

    async def scenario():
        eng.circuit_breaker.record_failure()
        now_t[0] = 102.0
        assert eng.circuit_breaker.state == "HALF_OPEN"

        started = asyncio.Event()
        orig_get = be.get

        async def slow_get(k: str):
            started.set()
            await asyncio.sleep(5.0)
            return await orig_get(k)

        be.get = slow_get  # type: ignore[method-assign]
        t_get = asyncio.create_task(eng.lookup(req))
        await asyncio.wait_for(started.wait(), timeout=2.0)
        t_get.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t_get
        be.get = orig_get  # type: ignore[method-assign]
        assert eng.circuit_breaker.state == "OPEN"
        assert eng.circuit_breaker._half_open_inflight == 0

        now_t[0] = 104.0
        assert eng.circuit_breaker.state == "HALF_OPEN"
        pub_started = asyncio.Event()
        orig_pub = eng.invalidation_manager.publish

        async def slow_pub(*args, **kwargs):
            pub_started.set()
            await asyncio.sleep(5.0)
            return await orig_pub(*args, **kwargs)

        eng.invalidation_manager.publish = slow_pub  # type: ignore[method-assign]
        t_put = asyncio.create_task(eng.store(_make_cache_req("HalfOpen2"), {"answer": "ok", "sources": ["d1"]}))
        await asyncio.wait_for(pub_started.wait(), timeout=2.0)
        t_put.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t_put
        eng.invalidation_manager.publish = orig_pub  # type: ignore[method-assign]
        assert eng.circuit_breaker.state == "OPEN"
        assert eng.circuit_breaker._half_open_inflight == 0

    asyncio.run(asyncio.wait_for(scenario(), timeout=5.0))


def test_node17_executors_cancel_releases_lease_and_timeout_propagates_across_instances():
    """Task cancellation releases idempotency lease; TimeoutError propagates EXECUTION_UNCERTAIN across instances."""
    redis_store = RedisIdempotencyStore(client=_AtomicFakeRedis(), key_prefix="shard1")
    auth = AuthorizationScope(
        user_id="u1",
        role="student",
        auth_fingerprint="fp",
        allow_personal_data=True,
        allow_calendar_write=True,
        allow_campus_pulse_write=True,
        verified_by_server=True,
    )
    ctx = ExecutionContext("rq", "th", auth, RequestBudget())

    async def scenario():
        started = threading.Event()
        release = threading.Event()

        def slow_cal(**kw):
            started.set()
            release.wait(timeout=2.0)
            return {"event_id": "e1"}

        cal_ex = CalendarExecutor(slow_cal, idempotency_store=redis_store)
        u_cancel = ExecutionUnit(
            requirement_id="rc",
            parent_question_id="rc",
            text="Add event",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem-cancel",
        )
        task = asyncio.create_task(cal_ex.execute(u_cancel, ctx))
        await asyncio.to_thread(started.wait, 2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        await asyncio.sleep(0.02)
        acq = redis_store.acquire_or_get(
            user_id="u1",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            idempotency_key="idem-cancel",
        )
        assert acq.status.value == "acquired"
        if acq.owner_token:
            redis_store.release(
                user_id="u1",
                route=ExecutionRoute.CALENDAR,
                operation="create_event",
                idempotency_key="idem-cancel",
                owner_token=acq.owner_token,
            )

        for cls, route, op_name, sem in [
            (CalendarExecutor, ExecutionRoute.CALENDAR, "create_event", ExecutionSemantics.NON_IDEMPOTENT_MUTATION),
            (CampusPulseExecutor, ExecutionRoute.CAMPUS_PULSE, "submit_feedback", ExecutionSemantics.NON_IDEMPOTENT_MUTATION),
            (TimetableExecutor, ExecutionRoute.TIMETABLE, "read_timetable", ExecutionSemantics.IDEMPOTENT_MUTATION),
        ]:
            ex1 = cls(lambda **kw: (_ for _ in ()).throw(TimeoutError("timeout")), idempotency_store=redis_store)
            ex2 = cls(lambda **kw: (_ for _ in ()).throw(AssertionError("must not re-dispatch")), idempotency_store=redis_store)
            unit = ExecutionUnit(
                requirement_id=f"r-{op_name}",
                parent_question_id=f"r-{op_name}",
                text="Action",
                route=route,
                operation=op_name,
                execution_semantics=sem,
                requires_confirmation=(route != ExecutionRoute.TIMETABLE),
                confirmed_by_user=True,
                idempotency_key=f"idem-timeout-{op_name}",
            )
            r1 = await ex1.execute(unit, ctx)
            r2 = await ex2.execute(unit, ctx)
            assert r1.status == ExecutionStatus.EXECUTION_UNCERTAIN
            assert r1.side_effect_status == SideEffectState.UNKNOWN_OUTCOME
            assert r2.status == ExecutionStatus.EXECUTION_UNCERTAIN
            assert r2.side_effect_status == SideEffectState.UNKNOWN_OUTCOME

    asyncio.run(asyncio.wait_for(scenario(), timeout=5.0))


def test_node17_graph_adapter_suppresses_deltas_on_seal_failure_and_preserves_notices(monkeypatch):
    """Unvalidated deltas are suppressed when seal_graph_response fails, and grounding notices are preserved."""
    monkeypatch.setenv("AURA_NODE17_PUBLIC_EXECUTION", "true")
    scope = request_scope(None, None, "t1", authenticated=False)
    op = OperationHandoff(
        "op-1",
        ("q1",),
        (),
        "Library capacity?",
        Intent.PUBLIC,
        (Domain.LIBRARY,),
        "public_rag",
        OperationType.READ,
        (),
        (),
        (),
        ("student_services",),
        (),
        (),
        (),
        None,
        (),
        False,
        False,
        None,
        Status.READY,
    )

    def _state(deltas: list[str]):
        return {
            "query": "Library capacity?",
            "standalone_query": "Library capacity?",
            "query_type": "PUBLIC",
            "history": [],
            "questions": ["Library capacity?"],
            "rag_questions": ["Library capacity?"],
            "thread_id": "t1",
            "handoff_turn_id": "turn-1",
            "on_delta": deltas.append,
            "execution_handoff": ExecutionHandoff("Library capacity?", "turn-1", scope, (op,), ("op-1",), (), ()),
        }

    def _ret(*a, **k):
        text = "Resource Centre is the Library accommodating 450 users."
        return {
            "chunks": [{"id": "rc", "metadata": {"title": "Resource Centre", "cluster": "student_services"}}],
            "sources": [{"title": "Resource Centre", "path": "data/rc.md", "start_line": 1, "end_line": 2}],
            "citation_map": {1: 0},
            "evidence_texts": {1: text},
            "context": f'<context><doc id="1">{text}</doc></context>',
        }

    # 1. Seal failure suppresses all intermediate and final deltas
    deltas_fail: list[str] = []
    g1 = AuraChatGraph.__new__(AuraChatGraph)
    g1.pipeline = SimpleNamespace(get_context=_ret)
    g1.generator = SimpleNamespace(
        generate=lambda **kw: (kw["on_delta"]("UNVALIDATED ") if kw.get("on_delta") else None)
        or "Resource Centre is the Library accommodating 450 users.\n\n[Sources: 1]"
    )
    orig_seal = graph_adapter.seal_graph_response
    monkeypatch.setattr(
        graph_adapter,
        "seal_graph_response",
        lambda r: orig_seal({**r, "answer": "Bearer sk-leaked-credential-1234567890"}),
    )
    with model_call_budget(3):
        out1 = g1._n_public_rag(_state(deltas_fail))["result"]
    assert out1["status"] == "failed"
    assert out1["failure_reason"] == "UNAUTHORIZED_DISCLOSURE"
    assert deltas_fail == []

    # 2. Notice preservation + single post-validation delta emission
    monkeypatch.setattr(graph_adapter, "seal_graph_response", orig_seal)
    for raw_answer in (
        f"It accommodates 450 users.{MISSING_CITATIONS_NOTICE}",
        f"It accommodates 999 users.{UNSUPPORTED_FIGURES_NOTICE}\n\n[Sources: 1]",
    ):
        deltas_ok: list[str] = []
        g2 = AuraChatGraph.__new__(AuraChatGraph)
        g2.pipeline = SimpleNamespace(get_context=_ret)
        g2.generator = SimpleNamespace(
            generate=lambda ans=raw_answer, **kw: (kw["on_delta"]("DRAFT ") if kw.get("on_delta") else None) or ans
        )
        with model_call_budget(3):
            out2 = g2._n_public_rag(_state(deltas_ok))["result"]
        assert out2["cache_eligibility"]["eligible"] is False
        assert deltas_ok == [out2["answer"]]
        assert ("450" in out2["answer"] and MISSING_CITATIONS_NOTICE in out2["answer"]) or (
            "999" in out2["answer"] and UNSUPPORTED_FIGURES_NOTICE in out2["answer"]
        )
