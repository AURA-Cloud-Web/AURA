import asyncio
import hashlib
import json
import os
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
import psycopg2
from fastapi import HTTPException
from psycopg2.extras import RealDictCursor
from redis.exceptions import ConnectionError

from api.auth import Identity
from api.routes import admin_routes, chat_routes, timetable_routes
from api.schemas import ChatRequest
from pipeline import query_logger, speech
from pipeline.campus_pulse import retriever
from pipeline.guardrails.query_guardrail import OFF_TOPIC_RESPONSE, SAFETY_DENIAL_RESPONSE
from pipeline.guardrails.wellness_guardrail import WELLNESS_CONTACT_BLOCK
from pipeline.memory.cache_scope import shared_cache_scope
from pipeline.retrieval import artifacts
from pipeline.timetable import service, tool_registry


def test_completed_pulse_waives_quota_and_records_trace_on_disconnect(monkeypatch):
    identity = Identity("S1", "student", email="student@example.org")
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=True))
    sequence = Mock()
    sequence.reservation.finish.return_value = 2
    monkeypatch.setattr(chat_routes, "record_query_trace_async", sequence.trace)
    monkeypatch.setattr(chat_routes, "_chat_reservation", Mock(return_value=sequence.reservation))
    monkeypatch.setattr(chat_routes, "_prepare_request", AsyncMock(
        return_value=(([], None, None, "S1", 3, {"groq": "test"}), None),
    ))

    async def start(*args, **kwargs):
        worker = asyncio.get_running_loop().create_future()
        worker.set_result({"answer": "Published anonymously.", "pulse_contribution": True, "is_personal_data": True})
        return worker, None

    monkeypatch.setattr(chat_routes, "_start_worker", start)
    result = asyncio.run(chat_routes.chat(request, ChatRequest(question="Publish the review"), identity))
    assert result.status_code == 499
    assert sequence.mock_calls[0:2] == [call.reservation.waive_identity(), call.reservation.finish(True)]
    assert sequence.trace.call_args.kwargs["is_personal_data"]


def test_cohort_entry_points_distinguish_omission_and_null(monkeypatch):
    update = Mock(side_effect=lambda *args, **kwargs: {})
    monkeypatch.setattr(service, "update_student_cohort", update)
    monkeypatch.setattr(timetable_routes.timetable_sync, "resync_if_linked", Mock())
    student = Identity("S1", "student")
    profile = {"program": "MSc", "year": 1, "semester": 2, "section": "ALL"}
    timetable_routes.post_cohort_profile(timetable_routes.SaveCohortIn(**profile), student)
    assert update.call_args.kwargs["lab_group"] is service._UNSET
    timetable_routes.post_cohort_profile(timetable_routes.SaveCohortIn(**profile, lab_group=None), student)
    assert update.call_args.kwargs["lab_group"] is None

    preview = tool_registry._handle_set_my_cohort(student, sec="B")
    assert "lab_group" not in preview["preview"]
    tool_registry._handle_set_my_cohort(student, **preview["preview"], confirm=True)
    assert update.call_args.kwargs["lab_group"] is service._UNSET


def test_missing_lab_group_uses_database_default_without_rewriting_it(monkeypatch):
    def query(sql, params):
        if "user_identity_map" in sql:
            return [{"current_lab_group": "G2"}]
        return [{"ok": 1}] if "SELECT 1 FROM timetable_master" in sql else []

    write = Mock()
    monkeypatch.setattr(service.db_conn, "query", query)
    monkeypatch.setattr(service.db_conn, "execute", write)
    identity = {"role": "student", "erp_id": "S1", "current_year": 1, "current_sem": 2, "current_sec": "A"}
    assert service._resolve_lab_group(identity) == "G2"
    service.update_student_cohort(identity, sec="B")
    assert write.call_args.args[1][3:5] == (True, "G2")
    service.update_student_cohort(identity, lab_group=None)
    assert write.call_args.args[1][3:5] == (False, None)


def test_binding_expiry_normalized_and_bad_inputs_rejected(monkeypatch):
    monkeypatch.setattr(admin_routes, "_check_erp_exists", Mock())
    write = Mock()
    monkeypatch.setattr(admin_routes.db_conn, "execute", write)
    admin = Identity("ADM", "admin")
    body = admin_routes.AddBindingRequest(binding="class_advisor:ICT:2024", expires_at="2026-12-10T00:00:00+05:30")
    result = admin_routes.add_binding("S1", body, admin)
    assert result["expires_at"] == write.call_args.args[1][-1] == "2026-12-09T18:30:00+00:00"
    with pytest.raises(HTTPException) as expiry_error:
        admin_routes.add_binding("S1", body.model_copy(update={"expires_at": "next term"}), admin)
    with pytest.raises(HTTPException) as binding_error:
        admin_routes.revoke_binding("not-a-uuid", admin)
    assert expiry_error.value.status_code == binding_error.value.status_code == 400
    write.assert_called_once()


def test_tracking_flags_import_and_merge_in_postgres(tmp_path, monkeypatch):
    from db import connection
    from pipeline.personal_data import tracking_store

    dsn = os.getenv("AURA_TEST_POSTGRES_DSN", "")
    if not dsn:
        pytest.skip("Requires an initialized disposable Postgres database")
    monkeypatch.setenv("AUTH_DB_URL", dsn)
    path = tmp_path / "tracking_flags.json"
    path.write_text('{"TRACKING-TEST": {"interest": "robotics", "city": "Gandhinagar"}}', encoding="utf-8")
    monkeypatch.setattr(tracking_store, "_STORE_PATH", str(path))

    @contextmanager
    def connect():
        conn = psycopg2.connect(dsn, cursor_factory=RealDictCursor)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    monkeypatch.setattr(connection, "get_conn", connect)
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO user_identity_map (erp_id, email, role) VALUES (%s, %s, 'student')",
            ("TRACKING-TEST", "tracking-test@example.org"),
        )
    try:
        assert tracking_store.get_tracking_flags("TRACKING-TEST") == {"interest": "robotics", "city": "Gandhinagar"}
        assert tracking_store.update_tracking_flags("TRACKING-TEST", {"city": None, "topic": ["labs"]}) == {
            "interest": "robotics", "topic": ["labs"],
        }
        assert tracking_store.update_tracking_flags("TRACKING-TEST", {"interest": None}) == {"topic": ["labs"]}
        assert tracking_store.get_tracking_flags("TRACKING-TEST") == {"topic": ["labs"]}
    finally:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM user_identity_map WHERE erp_id = %s", ("TRACKING-TEST",))


def test_pulse_versions_cache_has_postgres_fallback(monkeypatch):
    from pipeline import redis_client

    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "true")
    redis = Mock()
    redis.get.side_effect = ConnectionError()
    monkeypatch.setattr(redis_client, "_get_redis", lambda: redis)
    versions = Mock(return_value={"food": 2})
    monkeypatch.setattr(retriever, "versions", versions)
    request, guest = ChatRequest(question="What are the food reviews?"), Identity("GUEST", "guest")
    assert shared_cache_scope(request, guest) == {"campus_pulse": {"food": 2}}
    redis.get.side_effect = None
    redis.get.return_value = '{"food": 2}'
    assert shared_cache_scope(request, guest) == {"campus_pulse": {"food": 2}}
    versions.assert_called_once()


def test_bundle_hashes_are_reused_until_a_file_is_replaced(tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    digests = {}
    for name in ("metadata.json", "entity_index.json"):
        (tmp_path / name).write_bytes(b"{}")
        digests[name] = hashlib.sha256(b"{}").hexdigest()
    (tmp_path / "manifest.json").write_text(json.dumps({"sha256": digests}), encoding="utf-8")
    spy = Mock(wraps=hashlib.file_digest)
    monkeypatch.setattr(hashlib, "file_digest", spy)
    assert artifacts.require_bundle() == artifacts.require_bundle()
    assert spy.call_count == 2
    replacement = tmp_path / "incoming"
    replacement.write_bytes(b"[]")
    replacement.replace(tmp_path / "metadata.json")
    with pytest.raises(ValueError, match="checksum mismatch"):
        artifacts.require_bundle()


def test_groq_client_tracks_key_rotation_and_speech_has_a_default_prompt(monkeypatch, tmp_path):
    from openai import OpenAI

    create = Mock(return_value=SimpleNamespace(text="library hours"))
    factory = Mock(spec=OpenAI, return_value=SimpleNamespace(audio=SimpleNamespace(
        transcriptions=SimpleNamespace(create=create),
    )))
    monkeypatch.setattr("openai.OpenAI", factory)
    monkeypatch.setattr(speech, "CONFIG_PATH", str(tmp_path / "missing-config.json"))
    monkeypatch.setenv("SPEECH_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-first")
    audio = tmp_path / "clip.wav"
    audio.write_bytes(b"audio")
    assert speech.transcribe_audio(str(audio)) == "library hours"
    speech.transcribe_audio(str(audio))
    factory.assert_called_once()
    assert create.call_args.kwargs["prompt"] == speech.UNIVERSITY_PROMPT
    monkeypatch.setenv("GROQ_API_KEY", "test-second")
    speech.transcribe_audio(str(audio))
    assert [item.kwargs["api_key"] for item in factory.call_args_list] == ["test-first", "test-second"]


@pytest.mark.parametrize(("answer", "stage", "reason"), [
    (OFF_TOPIC_RESPONSE, "safety_guardrail", "OFF_TOPIC"),
    (SAFETY_DENIAL_RESPONSE, "safety_guardrail", "UNSAFE_QUERY"),
    (WELLNESS_CONTACT_BLOCK, "wellness_guardrail", "WELLNESS_CRISIS"),
    ("The library closes at 9 p.m.\n\n" + OFF_TOPIC_RESPONSE, "none", None),
])
def test_trace_classification_respects_partial_answers(answer, stage, reason):
    assert query_logger.classify_query_outcome({"answer": answer}) == (
        "passed" if stage == "none" else "flagged", stage, reason,
    )
