"""Shared test doubles, fake clients, and synthetic entity indexes for Node 4-19 tests."""
from __future__ import annotations

import builtins
import json
import threading
import time
from types import SimpleNamespace
from typing import Any, Callable, Optional

from pipeline.inference_router import InferenceRouter
from pipeline.understanding.node10_entities.candidate_lookup import (
    AuthorizedEntityIndex,
    EntityRecord,
)


class FakeAnswerRedis:
    """The two scripts of ResponseCache without its limits; test_popular_answers.py runs the real ones."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def eval(self, script, key_count, *args):
        from pipeline.memory.response_cache import _STORE

        keys, argv = args[:key_count], args[key_count:]
        if script is _STORE:
            self.values[keys[4]], self.ttls[keys[4]] = argv[1], argv[2]
            return 1
        return next((self.values[key] for key in keys[2:] if key in self.values), None)


class AtomicFakeRedis:
    """Thread-safe, TTL-aware in-memory fake redis.Redis supporting Node 17 & Node 18 Lua scripts."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kv: dict[str, tuple[bytes, float | None]] = {}
        self._sets: dict[str, tuple[builtins.set[bytes], float | None]] = {}
        self.fail_commands: Exception | None = None
        self.fail_on_complete_only: Exception | None = None
        self.scripts: list[str] = []

    @property
    def kv(self) -> dict[str, bytes]:
        now = time.monotonic()
        with self._lock:
            return {k: v for k, (v, exp) in self._kv.items() if exp is None or exp > now}

    @property
    def sets(self) -> dict[str, builtins.set[bytes]]:
        now = time.monotonic()
        with self._lock:
            return {k: builtins.set(m) for k, (m, exp) in self._sets.items() if exp is None or exp > now}

    def _alive_kv(self, key: str, now: float) -> bytes | None:
        item = self._kv.get(key)
        if item is None:
            return None
        val, exp = item
        if exp is not None and exp <= now:
            del self._kv[key]
            return None
        return val

    def _alive_set(self, key: str, now: float) -> builtins.set[bytes] | None:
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
        value: Any,
        ex: int | None = None,
        nx: bool = False,
        px: int | None = None,
    ) -> bool | None:
        with self._lock:
            now = time.monotonic()
            if nx and self._alive_kv(key, now) is not None:
                return None if px is None else False
            exp = now + (px / 1000.0) if px is not None else (now + ex if ex is not None else None)
            raw = value if isinstance(value, bytes) else str(value).encode("utf-8")
            self._kv[key] = (raw, exp)
            return True

    def delete(self, *keys: str) -> int:
        with self._lock:
            removed = 0
            for key in keys:
                if key in self._kv:
                    del self._kv[key]
                    removed += 1
                if key in self._sets:
                    del self._sets[key]
                    removed += 1
            return removed

    def sadd(self, key: str, *members: Any) -> int:
        with self._lock:
            now = time.monotonic()
            existing = self._alive_set(key, now)
            exp = self._sets[key][1] if key in self._sets and existing is not None else None
            s = existing if existing is not None else builtins.set()
            before = len(s)
            for m in members:
                s.add(m.encode("utf-8") if isinstance(m, str) else m)
            self._sets[key] = (s, exp)
            return len(s) - before

    def scard(self, key: str) -> int:
        with self._lock:
            members = self._alive_set(key, time.monotonic())
            return len(members) if members else 0

    def expire(self, key: str, ttl: int) -> bool:
        with self._lock:
            now = time.monotonic()
            if key in self._sets:
                members = self._alive_set(key, now)
                if members is not None:
                    self._sets[key] = (members, now + ttl)
                    return True
            if key in self._kv:
                val = self._alive_kv(key, now)
                if val is not None:
                    self._kv[key] = (val, now + ttl)
                    return True
            return True

    def smembers(self, key: str) -> builtins.set[bytes]:
        with self._lock:
            members = self._alive_set(key, time.monotonic())
            return builtins.set(members) if members else builtins.set()

    def register_script(self, lua: str):
        self.scripts.append(lua)

        def _run(*, keys: list[str], args: list[Any]):
            if self.fail_commands is not None:
                raise self.fail_commands
            now = time.monotonic()
            with self._lock:
                # Node 18: _LUA_PUBLISH_INDEXED
                if "local count = (#KEYS - 2) / 2" in lua:
                    entry_key, rev_key = keys[0], keys[1]
                    count = (len(keys) - 2) // 2
                    idx_keys = keys[2 : 2 + count]
                    rev_keys = keys[2 + count :]
                    value = args[0] if isinstance(args[0], bytes) else str(args[0]).encode("utf-8")
                    ttl_s = int(args[1])
                    idx_ttl_s = int(args[2])
                    cap = int(args[3])
                    check_rev = str(args[4]) == "1"
                    expected_rev = args[5] if isinstance(args[5], bytes) else str(args[5]).encode("utf-8")

                    cur_rev = self._alive_kv(rev_key, now) or b""
                    if check_rev and cur_rev != expected_rev:
                        return 0
                    for rk in rev_keys:
                        if self._alive_kv(rk, now) is not None:
                            return 0
                    entry_b = entry_key.encode("utf-8")
                    for idx in idx_keys:
                        members = self._alive_set(idx, now) or builtins.set()
                        if entry_b not in members and len(members) >= cap:
                            members = {m for m in members if self._alive_kv(m.decode(), now) is not None}
                            self._sets[idx] = (members, self._sets[idx][1] if idx in self._sets else None)
                            if len(members) >= cap:
                                return 0
                    for idx in idx_keys:
                        members = self._alive_set(idx, now) or builtins.set()
                        members.add(entry_b)
                        cur_exp = self._sets[idx][1] if idx in self._sets else None
                        self._sets[idx] = (members, max(cur_exp or 0.0, now + idx_ttl_s))
                    self._kv[entry_key] = (value, now + ttl_s)
                    return 1

                # Node 18: _LUA_INVALIDATE_INDEX
                if "redis.call('SET', KEYS[3], 'revoked')" in lua:
                    idx_key, rev_key, revoke_key = keys[0], keys[1], keys[2]
                    rev_val = args[0] if isinstance(args[0], bytes) else str(args[0]).encode("utf-8")
                    revoke = str(args[1]) == "1"
                    self._kv[rev_key] = (rev_val, None)
                    if revoke:
                        self._kv[revoke_key] = (b"revoked", None)
                    members = self._alive_set(idx_key, now) or builtins.set()
                    deleted = 0
                    for m in members:
                        if self._kv.pop(m.decode(), None) is not None:
                            deleted += 1
                    self._sets.pop(idx_key, None)
                    return deleted

                # Node 18: bounded SADD script
                if "sismember" in lua:
                    k = keys[0]
                    member, limit, ttl = str(args[0]), int(args[1]), int(args[2])
                    members = self._alive_set(k, now) or builtins.set()
                    if member.encode("utf-8") not in members and len(members) >= limit:
                        return 0
                    members.add(member.encode("utf-8"))
                    self._sets[k] = (members, now + ttl)
                    return 1

                # Node 17: _LUA_ACQUIRE
                if "return {0, existing}" in lua or 'return {1, ""}' in lua or "return {1, ''}" in lua:
                    key = keys[0]
                    lease_val = str(args[0]).encode("utf-8")
                    lease_ms = int(args[1])
                    existing = self._alive_kv(key, now)
                    if existing is None:
                        self._kv[key] = (lease_val, now + (lease_ms / 1000.0))
                        return [1, b""]
                    return [0, existing]

                # Node 17: _LUA_COMPLETE
                if "existing == ARGV[2]" in lua:
                    if self.fail_on_complete_only is not None:
                        raise self.fail_on_complete_only
                    key = keys[0]
                    completed_val = str(args[0]).encode("utf-8")
                    expected_lease = str(args[1]).encode("utf-8")
                    ttl_ms = int(args[2])
                    existing = self._alive_kv(key, now)
                    if existing is None or existing == expected_lease:
                        self._kv[key] = (completed_val, now + (ttl_ms / 1000.0))
                        return 1
                    return 0

                # Node 17/18: _LUA_RELEASE / compare_and_delete
                if 'redis.call("DEL", KEYS[1])' in lua or 'return redis.call("del", KEYS[1])' in lua or "redis.call('del', KEYS[1])" in lua:
                    key = keys[0]
                    expected = args[0] if isinstance(args[0], bytes) else str(args[0]).encode("utf-8")
                    existing = self._alive_kv(key, now)
                    if existing is not None and existing == expected:
                        del self._kv[key]
                        return 1
                    return 0

                # Node 17: _LUA_CONFIRM_TOKEN
                if "existing == ARGV[1]" in lua:
                    key = keys[0]
                    binding = str(args[0]).encode("utf-8")
                    ttl_ms = int(args[1])
                    existing = self._alive_kv(key, now)
                    if existing is None:
                        self._kv[key] = (binding, now + (ttl_ms / 1000.0))
                        return 1
                    return 1 if existing == binding else 0

            raise AssertionError(f"Unsupported Lua script in AtomicFakeRedis: {lua}")

        return _run


class FakeInferenceRouter:
    """Minimal router stub matching InferenceRouter circuit-breaker introspection for Node 16."""

    def __init__(
        self,
        providers: Optional[list[str]] = None,
        tripped: Optional[set[str]] = None,
    ) -> None:
        self.providers = providers or ["groq", "gemini", "openrouter"]
        self._tripped = tripped or set()

    def is_provider_healthy(self, name: str) -> bool:
        return name not in self._tripped

    def get_available_providers(self) -> list[str]:
        return [p for p in self.providers if p not in self._tripped]


class FakeRouterHarness:
    """Monkeypatches InferenceRouter.call_with_rotation for deterministic LLM tests."""

    def __init__(
        self,
        response: dict[str, Any] | str | Callable[..., str] | None = None,
        *,
        exc: BaseException | None = None,
    ):
        self.response = response
        self.exc = exc
        self.calls: list[dict[str, Any]] = []

    def call_with_rotation(self, fn, **kwargs):
        self.calls.append({"kwargs": kwargs})
        if self.exc is not None:
            raise self.exc
        if callable(self.response):
            content = self.response(fn, kwargs)
        elif isinstance(self.response, str):
            content = self.response
        else:
            content = json.dumps(self.response or {})
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=60),
        )


def build_synthetic_understanding_index() -> AuthorizedEntityIndex:
    """Deterministic in-memory AuthorizedEntityIndex mirroring AURA's real corpus (Nodes 7-10)."""
    records = [
        EntityRecord(
            canonical_id="IT227",
            entity_type="COURSE",
            canonical_name="IT227",
            aliases=("IT227", "Computer Networks", "CN"),
            authorization_scope=("public", "student", "faculty"),
            metadata={
                "course_code": "IT227",
                "course_names": ["Computer Networks"],
                "offering_count": 2,
                "has_multiple_offerings": True,
                "instructors": ["Amit Mankodi", "Shruti Bhilare"],
                "academic_years": ["2025-26", "2026-27"],
            },
        ),
        EntityRecord(
            canonical_id="IT227:2025-26:Autumn 2025-26:amit_mankodi",
            entity_type="COURSE_OFFERING",
            canonical_name="IT227 (Amit Mankodi / Autumn 2025-26 / 2025-26)",
            aliases=("IT227", "IT227 Amit Mankodi 2025-26"),
            authorization_scope=("public", "student", "faculty"),
            temporal_scope="2025-26",
            metadata={"course_code": "IT227", "instructor": "Amit Mankodi", "academic_year": "2025-26", "semester": "Autumn 2025-26"},
        ),
        EntityRecord(
            canonical_id="IT227:2026-27:Autumn 2026-27:shruti_bhilare",
            entity_type="COURSE_OFFERING",
            canonical_name="IT227 (Shruti Bhilare / Autumn 2026-27 / 2026-27)",
            aliases=("IT227", "IT227 Shruti Bhilare 2026-27"),
            authorization_scope=("public", "student", "faculty"),
            temporal_scope="2026-27",
            metadata={"course_code": "IT227", "instructor": "Shruti Bhilare", "academic_year": "2026-27", "semester": "Autumn 2026-27"},
        ),
        EntityRecord(
            canonical_id="CS301", entity_type="COURSE", canonical_name="CS301",
            aliases=("CS301", "Machine Learning"), authorization_scope=("public", "student", "faculty"),
            metadata={"course_code": "CS301", "course_names": ["Machine Learning"], "offering_count": 1},
        ),
        EntityRecord(
            canonical_id="IT410", entity_type="COURSE", canonical_name="IT410",
            aliases=("IT410", "Machine Learning Systems", "MLS"), authorization_scope=("public", "student", "faculty"),
            metadata={"course_code": "IT410", "course_names": ["Machine Learning Systems"], "offering_count": 1},
        ),
        EntityRecord(
            canonical_id="SC107", entity_type="COURSE", canonical_name="SC107",
            aliases=("SC107", "Calculus"), authorization_scope=("public", "student", "faculty"),
            metadata={"course_code": "SC107", "course_names": ["Calculus"], "offering_count": 1},
        ),
        EntityRecord(
            canonical_id="faculty:amit_mankodi", entity_type="FACULTY", canonical_name="Amit Mankodi",
            aliases=("Prof Amit Mankodi", "Professor Amit Mankodi", "Dr Amit Mankodi", "Prof. Mankodi"),
            authorization_scope=("public", "student", "faculty"), metadata={"department": "ICT"},
        ),
        EntityRecord(
            canonical_id="faculty:shruti_bhilare", entity_type="FACULTY", canonical_name="Shruti Bhilare",
            aliases=("Prof Shruti Bhilare", "Professor Shruti Bhilare", "Dr Shruti Bhilare", "Prof. Bhilare"),
            authorization_scope=("public", "student", "faculty"), metadata={"department": "ICT"},
        ),
        EntityRecord(
            canonical_id="faculty:maniklal_das", entity_type="FACULTY", canonical_name="Maniklal Das",
            aliases=("Prof Maniklal Das", "Professor Maniklal Das", "Dr Maniklal Das", "MLD"),
            authorization_scope=("public", "student", "faculty"), metadata={"department": "ICT"},
        ),
        EntityRecord(
            canonical_id="faculty:anish_mathuria", entity_type="FACULTY", canonical_name="Anish Mathuria",
            aliases=("Prof Anish Mathuria", "Professor Anish Mathuria", "Dr Anish Mathuria"),
            authorization_scope=("public", "student", "faculty"), metadata={"department": "ICT"},
        ),
        EntityRecord(
            canonical_id="prog:btech_ict", entity_type="PROGRAMME", canonical_name="B.Tech ICT",
            aliases=("B.Tech ICT", "BTech ICT", "B.Tech in ICT"),
            authorization_scope=("public", "student", "faculty"), metadata={"degree_level": "UG"},
        ),
        EntityRecord(
            canonical_id="prog:btech_ict_cs", entity_type="PROGRAMME", canonical_name="B.Tech ICT-CS",
            aliases=("B.Tech ICT-CS", "ICT-CS", "ICT with Minor in CS"),
            authorization_scope=("public", "student", "faculty"), metadata={"degree_level": "UG"},
        ),
        EntityRecord(
            canonical_id="prog:btech_mnc", entity_type="PROGRAMME", canonical_name="B.Tech MnC",
            aliases=("B.Tech MnC", "MnC", "Mathematics and Computing"),
            authorization_scope=("public", "student", "faculty"), metadata={"degree_level": "UG"},
        ),
        EntityRecord(
            canonical_id="prog:mtech_ict", entity_type="PROGRAMME", canonical_name="M.Tech ICT",
            aliases=("M.Tech ICT", "M.Tech", "MTech"),
            authorization_scope=("public", "student", "faculty"), metadata={"degree_level": "PG"},
        ),
        EntityRecord(
            canonical_id="prog:msc_it", entity_type="PROGRAMME", canonical_name="M.Sc IT",
            aliases=("M.Sc IT", "MSc IT"),
            authorization_scope=("public", "student", "faculty"), metadata={"degree_level": "PG"},
        ),
        EntityRecord(
            canonical_id="event:synapse_2026", entity_type="EVENT", canonical_name="Synapse 2026",
            aliases=("Synapse", "Synapse 2026"),
            authorization_scope=("public", "student", "faculty"), metadata={"event_name": "Synapse 2026"},
        ),
        EntityRecord(
            canonical_id="policy:attendance_2024", entity_type="POLICY", canonical_name="Attendance Policy 2024",
            aliases=("Attendance Policy", "Attendance Policy 2024"),
            authorization_scope=("public", "student", "faculty"), metadata={"document_year": "2024"},
        ),
        EntityRecord(
            canonical_id="policy:hostel_2025", entity_type="POLICY", canonical_name="Hostel Policy 2025",
            aliases=("Hostel Policy", "Hostel Rules", "Hostel Policy 2025"),
            authorization_scope=("public", "student", "faculty"), metadata={"document_year": "2025"},
        ),
        EntityRecord(
            canonical_id="research:cybersecurity", entity_type="RESEARCH_AREA", canonical_name="Cybersecurity",
            aliases=("Cybersecurity", "Information Security", "Network Security"),
            authorization_scope=("public", "student", "faculty"), metadata={"research_domain": "Cybersecurity"},
        ),
        EntityRecord(
            canonical_id="research:vlsi", entity_type="RESEARCH_AREA", canonical_name="VLSI",
            aliases=("VLSI", "VLSI Design"),
            authorization_scope=("public", "student", "faculty"), metadata={"research_domain": "VLSI"},
        ),
        EntityRecord(
            canonical_id="policy:faculty_promotion_2026", entity_type="POLICY", canonical_name="Faculty Promotion Policy 2026",
            aliases=("Faculty Promotion Policy", "Faculty Promotion Policy 2026", "FPP2026"),
            authorization_scope=("faculty", "dean_academic", "superadmin"),
            metadata={"secret_marker": "FACULTY_ONLY_MARKER"},
        ),
        EntityRecord(
            canonical_id="policy:student_stipend_internal", entity_type="POLICY", canonical_name="Student Internal Stipend Circular",
            aliases=("Student Internal Stipend Circular", "Stipend Circular"),
            authorization_scope=("student", "superadmin"), metadata={},
        ),
        EntityRecord(
            canonical_id="committee:dean_review_board", entity_type="ADMINISTRATIVE_UNIT", canonical_name="Dean Academic Review Board",
            aliases=("Dean Academic Review Board", "DARB"),
            authorization_scope=("dean_academic", "superadmin"), metadata={"secret_marker": "DEAN_ONLY_MARKER"},
        ),
        EntityRecord(
            canonical_id="admin:superadmin_audit_vault", entity_type="POLICY", canonical_name="Superadmin Audit Vault",
            aliases=("Superadmin Audit Vault", "SAV"),
            authorization_scope=("superadmin",), metadata={"secret_marker": "SUPERADMIN_ONLY_MARKER"},
        ),
    ]
    return AuthorizedEntityIndex.from_records(records)


def build_node11_entity_index() -> AuthorizedEntityIndex:
    """Rich synthetic DAU entity index with multi-offering courses, faculty collisions, and RBAC scopes for Node 11."""
    records = [
        EntityRecord(
            canonical_id="faculty:amit_mankodi", entity_type="FACULTY", canonical_name="Amit Mankodi",
            aliases=("Prof Amit Mankodi", "Dr Amit Mankodi", "Prof. Mankodi", "AM"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT", "courses": ["IT227", "CS201"]},
        ),
        EntityRecord(
            canonical_id="faculty:arpit_mehta", entity_type="FACULTY", canonical_name="Arpit Mehta",
            aliases=("Prof Arpit Mehta", "Dr Arpit Mehta", "Prof. Mehta", "AM"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "Mathematics", "courses": ["SC205"]},
        ),
        EntityRecord(
            canonical_id="faculty:prasenjit_majumder", entity_type="FACULTY", canonical_name="Prasenjit Majumder",
            aliases=("Prof Prasenjit Majumder", "Dr Prasenjit Majumder", "PM"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT", "courses": ["IT412"]},
        ),
        EntityRecord(
            canonical_id="faculty:confidential_dean_committee", entity_type="FACULTY", canonical_name="Arjun Malhotra",
            aliases=("AM", "Dr Arjun Malhotra"),
            authorization_scope=("superadmin", "dean_academic"),
            metadata={"department": "Academic Senate", "restricted": True},
        ),
        EntityRecord(
            canonical_id="faculty:shruti_bhilare", entity_type="FACULTY", canonical_name="Shruti Bhilare",
            aliases=("Prof Shruti Bhilare", "Dr Shruti Bhilare", "SB"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT", "courses": ["IT227"]},
        ),
        EntityRecord(
            canonical_id="IT227", entity_type="COURSE", canonical_name="IT227",
            aliases=("Computer Systems", "IT-227"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"course_names": ["Computer Systems"], "offering_count": 2, "has_multiple_offerings": True},
        ),
        EntityRecord(
            canonical_id="IT227:2025-26:Winter:amit_mankodi", entity_type="COURSE_OFFERING",
            canonical_name="IT227 (Amit Mankodi / Winter / 2025-26)", aliases=("IT227",),
            authorization_scope=("public", "student", "faculty"), temporal_scope="2025-26",
            metadata={"course_code": "IT227", "instructor": "Amit Mankodi", "academic_year": "2025-26", "semester": "Winter"},
        ),
        EntityRecord(
            canonical_id="IT227:2025-26:Winter:shruti_bhilare", entity_type="COURSE_OFFERING",
            canonical_name="IT227 (Shruti Bhilare / Winter / 2025-26)", aliases=("IT227",),
            authorization_scope=("public", "student", "faculty"), temporal_scope="2025-26",
            metadata={"course_code": "IT227", "instructor": "Shruti Bhilare", "academic_year": "2025-26", "semester": "Winter"},
        ),
        EntityRecord(
            canonical_id="IT441", entity_type="COURSE", canonical_name="IT441",
            aliases=("Machine Learning", "ML"), authorization_scope=("public", "student", "faculty"),
            metadata={"course_names": ["Machine Learning"], "programme": "B.Tech ICT"},
        ),
        EntityRecord(
            canonical_id="CS612", entity_type="COURSE", canonical_name="CS612",
            aliases=("Machine Learning", "Advanced Machine Learning", "ML"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"course_names": ["Advanced Machine Learning"], "programme": "M.Tech ICT"},
        ),
        EntityRecord(canonical_id="prog:btech_ict", entity_type="PROGRAMME", canonical_name="B.Tech ICT", aliases=("BTech ICT", "B.Tech in ICT"), authorization_scope=("public", "student", "faculty")),
        EntityRecord(canonical_id="prog:mtech_ict", entity_type="PROGRAMME", canonical_name="M.Tech ICT", aliases=("MTech ICT", "M.Tech in ICT"), authorization_scope=("public", "student", "faculty")),
        EntityRecord(canonical_id="prog:msc_it", entity_type="PROGRAMME", canonical_name="M.Sc IT", aliases=("MSc IT",), authorization_scope=("public", "student", "faculty")),
        EntityRecord(
            canonical_id="policy:academic_regulations_2024", entity_type="POLICY", canonical_name="Academic Regulations 2024",
            aliases=("academic regulations", "attendance policy", "exam policy"),
            authorization_scope=("public", "student", "faculty"), temporal_scope="2024-25",
            metadata={"academic_year": "2024-25", "version": "2024"},
        ),
        EntityRecord(
            canonical_id="policy:academic_regulations_2026", entity_type="POLICY", canonical_name="Academic Regulations 2026",
            aliases=("academic regulations", "attendance policy", "exam policy"),
            authorization_scope=("public", "student", "faculty"), temporal_scope="2025-26",
            metadata={"academic_year": "2025-26", "version": "2026"},
        ),
    ]
    return AuthorizedEntityIndex.from_records(records)
