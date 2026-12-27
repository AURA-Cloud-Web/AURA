"""Verified cache scopes and artifact-driven invalidation without Redis/network."""
import json
from types import SimpleNamespace as NS

import pytest

from api.auth import Identity
from api.request_context import AcademicScope, RequestContext
from api.schemas import ChatRequest
from pipeline.ingestion.build_retrieval_bundle import seal
from pipeline.memory.cache_scope import shared_cache_scope
from pipeline.memory.response_cache import ResponseCache, _cache_version
from pipeline.tests.helpers_nodes.fakes import FakeAnswerRedis


def academic_scope(programme="btech-ict", year=2025):
    return AcademicScope(erp_id="student-one", identity_version=1, admission_year=year,
        programme_id=programme, branch_id=None, department_id="ict", degree_level="ug",
        profile_version=1, academic_status="active", expected_graduation_year=2029,
        curriculum_version=None, regulation_version=None, enrollment_snapshot_id=None,
        current_semester=3, registered_course_codes=(), elective_course_codes=(),
        profile_stale=False, enrollment_stale=False)


def test_verified_roles_programmes_and_cohorts_produce_different_namespaces(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    body = ChatRequest(question="What are the fees?")
    guest = shared_cache_scope(body, Identity("guest-one", "guest"))
    scopes = [guest]
    for role, scope in [("student", academic_scope()), ("student", academic_scope("btech-cs")),
                        ("student", academic_scope(year=2024)), ("faculty", None), ("admin", None)]:
        identity = Identity("student-one", role, dept="ict")
        context = RequestContext(identity, role, scope)
        scopes.append(shared_cache_scope(body, identity, context))
    cache = ResponseCache()
    cache._r = FakeAnswerRedis()
    for index, scope in enumerate(scopes):
        cache.set(body.question, {"answer": f"answer-{index}", "sources": ["public-source"]}, scope=scope)
    assert len(cache._r.values) == len(scopes)
    for index, scope in enumerate(scopes):
        assert cache.get(body.question, scope=scope)["answer"] == f"answer-{index}"


@pytest.mark.parametrize("change", ["summary", "history", "profile", "tracked", "memory", "personal", "missing_scope"])
def test_contextual_and_personal_requests_bypass_cache(monkeypatch, change):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    identity = Identity("student-one", "student")
    context = RequestContext(identity, "student", academic_scope(), {"private": True} if change == "tracked" else {})
    kwargs = {"question": "What are the fees?"}
    if change == "summary":
        kwargs["summary"] = "earlier conversation"
    elif change == "history":
        kwargs["history"] = [{"role": "user", "content": "earlier"}]
    elif change == "profile":
        kwargs["userProfile"] = {"name": "Alice"}
    elif change == "memory":
        monkeypatch.setenv("AURA_INJECT_USER_MEMORY", "true")
    elif change == "personal":
        kwargs["question"] = "Show my timetable"
    elif change == "missing_scope":
        context = RequestContext(identity, "student", None)
    assert shared_cache_scope(ChatRequest(**kwargs), identity, context) is None


def test_sealed_bundle_changes_keys_in_an_existing_cache_and_corruption_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    rows = [{"chunk_id": "one", "text": "Hostel fees: 50000", "authorization": ["public"]}]
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(rows))
    first_manifest = seal(tmp_path, {})
    cache = ResponseCache()
    first_key = cache._key("Hostel fees?")
    assert seal(tmp_path)["corpus_version"] == first_manifest["corpus_version"]
    assert cache._key("Hostel fees?") == first_key
    rows[0]["text"] = "Hostel fees: 60000"
    path.write_text(json.dumps(rows))
    assert seal(tmp_path)["corpus_version"] != first_manifest["corpus_version"]
    assert cache._key("Hostel fees?") != first_key
    (tmp_path / "entity_index.json").write_text('{"invalid": 1}')
    cache._r = NS(eval=lambda *args: '{"answer": "stale", "sources": ["old"]}')
    assert cache.get("Hostel fees?") is None


def test_response_cache_version_respects_campus_pulse_unified_planning(monkeypatch):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "false")
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "true")
    assert "folder-v2" in _cache_version()
