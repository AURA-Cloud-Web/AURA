"""Comprehensive Phase 1 Calendar & MCP reliability, concurrency, and security tests."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from cryptography.fernet import Fernet

from pipeline import aura_chat_graph
from pipeline.google_calendar import (
    CALENDAR_UNAVAILABLE,
    calendar_sync_enabled,
    scheduler,
    sync_job,
    sync_status,
    timetable_sync,
    token_vault,
    retry_queue,
    writer,
    validate_calendar_configuration,
)
from pipeline.timetable import calendar_mcp_client, service, tool_registry
from mcp_servers import gcal_server
import db.connection as db_conn


def _fake_response(status_code: int, payload=None, *, headers: dict | None = None, text: str = "") -> Mock:
    resp = Mock(spec=requests.Response)
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = headers or {}
    resp.text = text
    resp.json = Mock(return_value={} if payload is None else payload)
    if status_code >= 400:
        err = requests.HTTPError(f"HTTP {status_code}", response=resp)
        resp.raise_for_status = Mock(side_effect=err)
    else:
        resp.raise_for_status = Mock()
    return resp


def _batch_response(items: dict[str, tuple[int, dict]]) -> Mock:
    boundary = "aura_test_boundary"
    chunks = []
    for content_id, (status, body) in items.items():
        chunks.append(
            f"--{boundary}\r\n"
            f"Content-Type: application/http\r\n"
            f"Content-ID: <response-{content_id}>\r\n\r\n"
            f"HTTP/1.1 {status} OK\r\n"
            f"Content-Type: application/json\r\n\r\n"
            f"{json.dumps(body)}\r\n"
        )
    text = "".join(chunks) + f"--{boundary}--"
    return _fake_response(
        200,
        headers={"Content-Type": f"multipart/mixed; boundary={boundary}; charset=UTF-8"},
        text=text,
    )


def _slot(
    slot_id: int = 101,
    *,
    code: str = "CS301",
    name: str = "Operating Systems",
    day_of_week: int = 0,
    start: str = "09:00",
    end: str = "10:00",
    session_type: str = "lecture",
    room: str = "LT-1",
    faculty: str = "Prof. A",
) -> dict:
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    return {
        "id": slot_id,
        "day_of_week": day_of_week,
        "day": days[day_of_week],
        "start_time": start,
        "end_time": end,
        "course_code": code,
        "course_name": name,
        "session_type": session_type,
        "room": room,
        "faculty_name": faculty,
    }


@pytest.fixture
def isolated_vault(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("AURA_ENV", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-12-31")
    calendar_mcp_client.reset_discovery_cache()
    yield tmp_path
    scheduler.stop_scheduler()
    retry_queue.stop_retry_worker()
    sync_job.shutdown_executor(wait=True)
    calendar_mcp_client.reset_discovery_cache()


def _link_student(erp_id: str = "STU100", *, policy: str = "overwrite", exam_cal: str | None = None) -> None:
    expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="access-tok-123",
        refresh_token="refresh-tok-456",
        token_expiry=expiry,
        scope=token_vault.SCOPE_EVENTS,
    )
    if policy != "overwrite" or exam_cal is not None:
        token_vault.update_preferences(erp_id, sync_policy=policy, exam_calendar_id=exam_cal)


# ── A. Identity Propagation & Lab-Group Isolation ────────────────────────────

def test_simple_identity_and_tool_payload_preserve_full_cohort_fields():
    raw_dict = {
        "erpId": "202401001",
        "role": "student",
        "department": "ICT",
        "email": "202401001@dau.ac.in",
        "fullName": "Asha Patel",
        "currentYear": 2,
        "currentSem": 4,
        "currentSec": "B",
        "currentLabGroup": "G2",
        "facultyInitials": None,
    }
    ident_from_dict = aura_chat_graph.SimpleIdentity(raw_dict)
    payload_a = aura_chat_graph._build_tool_identity_payload(ident_from_dict, role="student")
    assert payload_a["current_year"] == 2
    assert payload_a["current_sem"] == 4
    assert payload_a["current_sec"] == "B"
    assert payload_a["current_lab_group"] == "G2"
    assert payload_a["email"] == "202401001@dau.ac.in"

    obj_ident = SimpleNamespace(
        erp_id="FAC10",
        role="faculty",
        dept="ICT",
        email="fac10@dau.ac.in",
        full_name="Dr. Rao",
        roll_number="FAC10",
        program=None,
        branch="ICT",
        current_year=None,
        current_sem=None,
        current_sec=None,
        current_lab_group=None,
        faculty_initials="DR",
    )
    ident_from_obj = aura_chat_graph.SimpleIdentity(obj_ident)
    payload_b = aura_chat_graph._build_tool_identity_payload(ident_from_obj, role="faculty")
    assert payload_b["faculty_initials"] == "DR"


def test_lab_group_isolation_and_explicit_missing_lab_group_visibility(monkeypatch):
    master = [
        {"id": 1, "year": 2, "sem": 4, "sec": "A", "day_of_week": 0, "start_time": "09:00",
         "end_time": "10:00", "course_code": "IT201", "course_name": "DSA", "session_type": "lecture",
         "room": "LT1", "faculty_name": "Prof X", "course_type": "core", "branch": "ICT", "program": "BTech", "lab_group": None},
        {"id": 2, "year": 2, "sem": 4, "sec": "A", "day_of_week": 1, "start_time": "14:00",
         "end_time": "16:00", "course_code": "IT201L", "course_name": "DSA Lab", "session_type": "lab",
         "room": "Lab1", "faculty_name": "Prof X", "course_type": "core", "branch": "ICT", "program": "BTech", "lab_group": "G1"},
        {"id": 3, "year": 2, "sem": 4, "sec": "A", "day_of_week": 2, "start_time": "14:00",
         "end_time": "16:00", "course_code": "IT201L", "course_name": "DSA Lab", "session_type": "lab",
         "room": "Lab2", "faculty_name": "Prof Y", "course_type": "core", "branch": "ICT", "program": "BTech", "lab_group": "G2"},
    ]
    users = {
        "S_G1": {"current_year": 2, "current_sem": 4, "current_sec": "A", "current_lab_group": "G1", "email": "s1@dau.ac.in"},
        "S_G2": {"current_year": 2, "current_sem": 4, "current_sec": "A", "current_lab_group": "G2", "email": "s2@dau.ac.in"},
        "S_NONE": {"current_year": 2, "current_sem": 4, "current_sec": "A", "current_lab_group": None, "email": "s3@dau.ac.in"},
    }

    def fake_query(sql, params=()):
        if "FROM user_identity_map" in sql:
            row = users.get(params[0])
            return [row] if row else []
        if "SELECT DISTINCT lab_group" in sql:
            return [{"lab_group": r["lab_group"], "branch": r["branch"], "program": r["program"]} for r in master if r["lab_group"]]
        if "FROM timetable_master" in sql and "elective" in sql.lower():
            return []
        if "FROM timetable_master" in sql:
            lg = params[3]
            return [r for r in master if not r["lab_group"] or r["lab_group"] == lg]
        return []

    monkeypatch.setattr(db_conn, "query", fake_query)

    tt_g1 = service.get_effective_timetable({"role": "student", "erp_id": "S_G1", "dept": "ICT"})
    tt_g2 = service.get_effective_timetable({"role": "student", "erp_id": "S_G2", "dept": "ICT"})
    tt_none = service.get_effective_timetable({"role": "student", "erp_id": "S_NONE", "dept": "ICT"})

    assert {s["id"] for s in tt_g1["timetable"]} == {"1", "2"}
    assert {s["id"] for s in tt_g2["timetable"]} == {"1", "3"}
    assert {s["id"] for s in tt_none["timetable"]} == {"1"}
    assert tt_g1["lab_group_configured"] is True
    assert tt_none["lab_group_configured"] is False
    assert tt_none["lab_groups_available"] == ["G1", "G2"]
    assert tt_none["needs_configuration"] is True


def test_partial_cohort_update_and_tool_resync_wiring(monkeypatch):
    updated_calls = []

    user_state = {
        "202401009": {"current_year": 2, "current_sem": 4, "current_sec": "A", "current_lab_group": "G1", "email": "s9@dau.ac.in"},
    }

    def fake_query(sql, params=()):
        if "FROM user_identity_map" in sql:
            row = user_state.get(params[0])
            return [row] if row else []
        if "SELECT 1 FROM timetable_master" in sql:
            return [{"?column?": 1}]
        return []

    def fake_execute(sql, params=()):
        updated_calls.append((sql, params))
        if "UPDATE user_identity_map" in sql:
            erp = params[-1]
            if erp in user_state:
                user_state[erp]["current_year"] = params[0]
                user_state[erp]["current_sem"] = params[1]
                user_state[erp]["current_sec"] = params[2]
                if not params[3]:
                    user_state[erp]["current_lab_group"] = params[4]

    monkeypatch.setattr(db_conn, "query", fake_query)
    monkeypatch.setattr(db_conn, "execute", fake_execute)
    monkeypatch.setattr(service, "get_effective_timetable", lambda identity: {"timetable": []})

    # Partial update works when identity omits year/sem/sec if DB has them
    res = service.update_student_cohort({"role": "student", "erp_id": "202401009"}, sec="B")
    assert res["cohort"] == {"year": 2, "sem": 4, "sec": "B"}

    # Still raises TimetableError when neither identity nor DB has cohort
    with pytest.raises(service.TimetableError):
        service.update_student_cohort({"role": "student", "erp_id": "UNSET_STUDENT"}, sec="B")

    # Tool registry previews resolve DB fallback cohort & confirmation triggers resync_if_linked
    resync_calls = []
    monkeypatch.setattr(timetable_sync, "resync_if_linked", lambda ident: resync_calls.append(ident["erp_id"]) or {"status": "synced"})
    monkeypatch.setattr(service, "save_elective_selections", lambda ident, codes: {"status": "saved", "timetable": {"timetable": []}})

    preview = tool_registry._handle_update_my_timetable({"role": "student", "erp_id": "202401009"}, action="add", confirm=False)
    assert preview["cohort"] == {"year": 2, "sem": 4, "sec": "B"}

    tool_registry._handle_save_my_elective_selections({"role": "student", "erp_id": "202401009"}, course_codes=["CS401"], confirm=True)
    tool_registry._handle_set_my_cohort({"role": "student", "erp_id": "202401009"}, sec="B", confirm=True)
    assert resync_calls == ["202401009", "202401009"]


# ── B. Writer, Retry Queue, Duplicate Recovery & Sync Policy ─────────────────

def test_retry_queue_prevents_duplicate_create_and_handles_stale_delete_and_fast_dlq(isolated_vault, monkeypatch):
    _link_student("S_DUP")
    slot = _slot(501, code="IT402", name="Distributed Systems")

    # Case 1: unmapped CREATE failed earlier -> remote event ALREADY exists under aura_slot_key
    retry_queue.enqueue_failed_slots(
        "S_DUP",
        [slot],
        failed_ops=[{
            "action": "create",
            "slot_key": "501",
            "slot": slot,
            "target_cal": "primary",
            "event_id": None,
        }],
    )
    with token_vault._connect() as conn:
        conn.execute("UPDATE gcal_retry_queue SET next_retry = '2020-01-01T00:00:00+00:00'")

    monkeypatch.setattr(
        writer.requests,
        "get",
        Mock(return_value=_fake_response(200, {
            "items": [{
                "id": "existing-remote-evt-501",
                "etag": '"etag-remote-1"',
                "extendedProperties": {"private": {"aura_managed": "true", "aura_slot_key": "501"}},
            }],
        })),
    )
    patch_mock = Mock(return_value=_fake_response(200, {"id": "existing-remote-evt-501", "etag": '"etag-patched-2"'}))
    post_mock = Mock(side_effect=AssertionError("Must not POST duplicate when aura_slot_key exists remotely"))
    monkeypatch.setattr(retry_queue.requests, "patch", patch_mock)
    monkeypatch.setattr(retry_queue.requests, "post", post_mock)

    retry_queue._process_due_retries()
    assert patch_mock.call_count == 1
    assert token_vault.get_synced_event_map("S_DUP")["501"][0] == "existing-remote-evt-501"
    assert token_vault.get_synced_event_etags("S_DUP")["501"] == '"etag-patched-2"'

    # Case 2: failed stale DELETE op enqueued and replayed (404 idempotently forgets)
    token_vault.record_synced_event("S_DUP", "999", "stale-evt-999", "h1", calendar_id="exam-cal")
    retry_queue.enqueue_failed_slots(
        "S_DUP",
        [],
        failed_ops=[{
            "action": "delete",
            "slot_key": "999",
            "target_cal": "exam-cal",
            "event_id": "stale-evt-999",
        }],
    )
    with token_vault._connect() as conn:
        conn.execute("UPDATE gcal_retry_queue SET next_retry = '2020-01-01T00:00:00+00:00'")
    monkeypatch.setattr(writer.requests, "delete", Mock(return_value=_fake_response(404)))

    retry_queue._process_due_retries()
    assert "999" not in token_vault.get_synced_event_map("S_DUP")

    # Case 3: permanent 401 goes straight to DLQ without burning all attempts
    retry_queue.enqueue_failed_slots(
        "S_DUP",
        [],
        failed_ops=[{
            "action": "create",
            "slot_key": "502",
            "slot": _slot(502),
            "target_cal": "primary",
            "event_id": None,
        }],
    )
    with token_vault._connect() as conn:
        conn.execute("UPDATE gcal_retry_queue SET next_retry = '2020-01-01T00:00:00+00:00'")
    monkeypatch.setattr(writer.requests, "get", Mock(return_value=_fake_response(200, {"items": []})))
    monkeypatch.setattr(retry_queue.requests, "post", Mock(return_value=_fake_response(401, {"error": "invalid_token"})))

    retry_queue._process_due_retries()
    with token_vault._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM gcal_retry_queue WHERE erp_id = 'S_DUP'").fetchone()[0] == 0
        dlq = conn.execute("SELECT * FROM gcal_dlq WHERE erp_id = 'S_DUP'").fetchall()
    assert len(dlq) == 1
    assert dlq[0]["attempts"] == 1
    assert dlq[0]["slot_key"] == "502"


def test_sync_policy_merge_preserves_manual_edits_via_etag_and_aborts_on_mid_sync_unlink(isolated_vault, monkeypatch):
    _link_student("S_MERGE", policy="merge")
    slot = _slot(10, code="CS101", room="LT-1")
    token_vault.record_synced_event("S_MERGE", "10", "evt-10", "old-hash", calendar_id="primary", etag='"v1"')

    seen_ops = []

    def fake_batch(ops, _token):
        seen_ops.extend(ops)
        if ops[0]["content_id"].startswith("merge_"):
            return {ops[0]["content_id"]: {"status": 200, "body": {"id": "evt-10", "etag": '"v3"'}}}
        # Simulate HTTP 412 Precondition Failed because student edited event on Google Calendar
        return {ops[0]["content_id"]: {"status": 412, "body": {"error": {"code": 412}}}}

    monkeypatch.setattr(writer, "_batch_upsert", fake_batch)
    monkeypatch.setattr(
        writer.requests,
        "get",
        Mock(return_value=_fake_response(200, {
            "id": "evt-10",
            "etag": '"v2"',
            "summary": "My Custom OS Study Group",
            "description": "Bring lab notebook!",
            "colorId": "9",
        })),
    )

    updated_slot = _slot(10, code="CS101", room="LT-3")
    res = writer.sync_timetable("S_MERGE", [updated_slot])
    assert res["updated"] == 1
    assert res["merged"] == 1
    assert seen_ops[0]["headers"]["If-Match"] == '"v1"'
    merge_patch_op = seen_ops[1]
    assert merge_patch_op["headers"]["If-Match"] == '"v2"'
    assert merge_patch_op["body"]["summary"] == "My Custom OS Study Group"
    assert merge_patch_op["body"]["description"] == "Bring lab notebook!"
    assert merge_patch_op["body"]["location"] == "LT-3"
    assert token_vault.get_synced_event_etags("S_MERGE")["10"] == '"v3"'

    # Mid-sync unlink stops second batch chunk immediately
    _link_student("S_UNLINK")
    big_slots = [_slot(1000 + i, day_of_week=i % 5) for i in range(55)]
    chunk_calls = []

    def batch_unlinking(ops, _token):
        chunk_calls.append(len(ops))
        token_vault.unlink_calendar("S_UNLINK")
        return {op["content_id"]: {"status": 201, "body": {"id": f"e-{i}"}} for i, op in enumerate(ops)}

    monkeypatch.setattr(writer, "_batch_upsert", batch_unlinking)
    res_abort = writer.sync_timetable("S_UNLINK", big_slots)
    assert len(chunk_calls) == 1  # chunk 2 aborted cleanly
    assert res_abort["created"] == 50

    # Deleted events returned by Google Calendar API as status='cancelled' (HTTP 200) return None
    monkeypatch.setattr(writer.requests, "get", Mock(return_value=_fake_response(200, {"id": "evt-10", "status": "cancelled"})))
    assert writer._get_calendar_event("primary", "evt-10", {"Authorization": "Bearer x"}) is None


# ── C & D. Heartbeat, Stale Recovery, Cross-Worker Locks & Shutdown ──────────

def test_sync_job_heartbeat_keeps_active_alive_and_stale_recovery_audits(isolated_vault):
    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=25)).isoformat()
    active_job = sync_status.acquire_job("S_HB")
    assert sync_status.mark_running(active_job)
    with token_vault._connect() as conn:
        conn.execute("UPDATE gcal_sync_jobs SET triggered_at = ? WHERE job_id = ?", (old_ts, active_job))

    # Refresh heartbeat -> job must NOT be reaped even though triggered_at is old
    assert sync_status.touch_job(active_job)
    assert sync_status.get_job(active_job)["status"] == "RUNNING"
    assert sync_status.recover_stale_jobs() == 0

    # Backdate heartbeat past timeout -> startup/status recovery marks FAILED + writes audit entry
    with token_vault._connect() as conn:
        conn.execute("UPDATE gcal_sync_jobs SET heartbeat_at = ? WHERE job_id = ?", (old_ts, active_job))

    polled = sync_status.get_job(active_job)
    assert polled["status"] == "FAILED"
    with token_vault._connect() as conn:
        audits = conn.execute(
            "SELECT * FROM gcal_audit_log WHERE erp_id = 'S_HB' AND action = 'sync' AND status = 'failed'"
        ).fetchall()
    assert len(audits) == 1
    assert "stale_timeout" in audits[0]["detail"]


def test_cross_worker_scheduler_claim_retry_claim_and_shutdown(isolated_vault, monkeypatch):
    _link_student("S_SCHED")
    run_calls = []
    monkeypatch.setattr("pipeline.redis_client.available", lambda: False, raising=False)
    monkeypatch.setattr(scheduler, "_schedule_next", lambda: None)
    monkeypatch.setattr(
        db_conn,
        "query",
        lambda sql, params=(): [{"current_year": 2, "current_sem": 4, "current_sec": "A", "current_lab_group": None, "dept": "ICT", "email": "s@dau.ac.in"}],
    )
    monkeypatch.setattr(service, "get_effective_timetable", lambda _ident: {"timetable": [_slot(1)]})
    monkeypatch.setattr(sync_job, "enqueue_sync", lambda erp, slots, scope="full": run_calls.append(erp) or "j1")

    barrier = threading.Barrier(2)

    def worker():
        barrier.wait()
        scheduler._run_nightly_sync()

    threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert len(run_calls) == 1

    # Concurrent retry queue claim never hands the same row to two workers
    retry_queue.enqueue_failed_slots(
        "S_SCHED",
        [_slot(701), _slot(702)],
        failed_ops=[
            {"action": "create", "slot_key": "701", "slot": _slot(701)},
            {"action": "create", "slot_key": "702", "slot": _slot(702)},
        ],
    )
    with token_vault._connect() as conn:
        conn.execute("UPDATE gcal_retry_queue SET next_retry = '2020-01-01T00:00:00+00:00'")

    claimed_keys = []
    claim_lock = threading.Lock()
    b2 = threading.Barrier(2)

    def claim_worker():
        b2.wait()
        while True:
            row, _ = retry_queue._claim_due_retry()
            if row is None:
                break
            with claim_lock:
                claimed_keys.append(row["slot_key"])

    t1, t2 = threading.Thread(target=claim_worker), threading.Thread(target=claim_worker)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert sorted(claimed_keys) == ["701", "702"]

    # Scheduler enable/disable and clean shutdown + restartability
    monkeypatch.setenv("AURA_SCHEDULER_ENABLED", "false")
    assert scheduler.scheduler_enabled() is False
    monkeypatch.setenv("AURA_SCHEDULER_ENABLED", "true")
    scheduler.start_scheduler()
    assert scheduler._scheduler_started is True
    scheduler.stop_scheduler()
    assert scheduler._scheduler_started is False
    sync_job.shutdown_executor(wait=True)
    # Executor recreates cleanly after shutdown
    assert sync_job._get_executor() is not None


# ── E. Vault Path, MultiFernet, Permissions & Validation ─────────────────────

def test_vault_legacy_migration_multifernet_permissions_and_errors(monkeypatch, tmp_path):
    legacy = tmp_path / "gcal_tokens.db"
    canonical = tmp_path / "sub" / "google_calendar_vault.db"
    key_a = Fernet.generate_key().decode()
    key_b = Fernet.generate_key().decode()

    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("AURA_ENV", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(legacy))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", key_a)
    _link_student("S_MIG")

    # Migrate non-destructively to canonical path
    token_vault._maybe_migrate_legacy_vault_db(canonical, legacy)
    assert canonical.exists()
    assert legacy.exists()
    if os.name != "nt":
        assert stat.S_IMODE(canonical.stat().st_mode) == 0o600
        assert stat.S_IMODE(canonical.parent.stat().st_mode) == 0o700

    # MultiFernet key rotation: B,A decrypts key A tokens
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(canonical))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", f"{key_b},{key_a}")
    assert token_vault.get_tokens("S_MIG")["access_token"] == "access-tok-123"

    # Wrong key raises CalendarVaultError cleanly (subclass of RuntimeError, zero key leak)
    key_c = Fernet.generate_key().decode()
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", key_c)
    with pytest.raises(token_vault.CalendarVaultError) as exc_info:
        token_vault.get_tokens("S_MIG")
    assert isinstance(exc_info.value, RuntimeError)
    assert key_c not in str(exc_info.value)

    # Config diagnostics catch invalid semester date without crashing
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", key_b)
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "not-a-date")
    diag = validate_calendar_configuration()
    assert diag["enabled"] is True
    assert any("YYYY-MM-DD" in e for e in diag["errors"])


# ── F. MCP Discovery Recovery, Timeout & Security Boundary ──────────────────

def test_mcp_discovery_recovers_after_failure_and_honors_timeout_and_flag(isolated_vault, monkeypatch):
    calls = {"count": 0}
    fake_tool = SimpleNamespace(
        name="sync_timetable_to_calendar",
        description="Sync timetable",
        inputSchema={"type": "object", "properties": {"erp_id": {"type": "string"}}, "required": ["erp_id"]},
    )

    async def flaky_list_tools():
        calls["count"] += 1
        if calls["count"] == 1:
            raise ConnectionError("MCP server starting up")
        return [fake_tool]

    monkeypatch.setattr(calendar_mcp_client, "_list_mcp_tools", flaky_list_tools)

    # First call fails transiently -> returns [] cleanly, MUST NOT lock cache
    assert calendar_mcp_client.calendar_mcp_tools() == []
    assert calendar_mcp_client._discovered is None

    # Second call recovers automatically
    tools = calendar_mcp_client.calendar_mcp_tools()
    assert [t.name for t in tools] == ["sync_timetable_to_calendar"]
    assert "erp_id" not in tools[0].parameters["properties"]

    # Verified erp_id injection overrides model-supplied erp_id
    captured = []

    async def fake_call_tool(name, args):
        captured.append((name, args))
        return {"status": "synced"}

    monkeypatch.setattr(calendar_mcp_client, "_call_mcp_tool", fake_call_tool)
    res = tools[0].handler({"role": "student", "erp_id": "REAL_STUDENT"}, erp_id="VICTIM")
    assert res == {"status": "synced"}
    assert captured == [("sync_timetable_to_calendar", {"erp_id": "REAL_STUDENT"})]

    # Timeout returns safe soft error
    monkeypatch.setattr(calendar_mcp_client, "_MCP_CALL_TIMEOUT_SECONDS", 0.05)

    async def hanging_tool(_name, _args):
        await __import__("asyncio").sleep(0.5)
        return {"status": "synced"}

    monkeypatch.setattr(calendar_mcp_client, "_call_mcp_tool", hanging_tool)
    timeout_res = tools[0].handler({"role": "student", "erp_id": "REAL_STUDENT"})
    assert "timed out" in timeout_res["error"].lower()

    # gcal_server tools honor disabled flag
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "false")
    assert gcal_server.calendar_status("REAL_STUDENT")["status"] == "unavailable"
    assert gcal_server.preview_timetable_sync("REAL_STUDENT")["message"] == CALENDAR_UNAVAILABLE


def test_postgres_phase1_heartbeat_etag_and_scheduler_claim(monkeypatch):
    dsn = os.environ.get("AURA_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Requires an initialized disposable Postgres database (AURA_TEST_POSTGRES_DSN)")
    monkeypatch.setenv("AUTH_DB_URL", dsn)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    erp_id = f"pg-phase1-{time.time_ns()}"
    run_key = f"pg-phase1-run-{time.time_ns()}"

    assert token_vault._supports_etag_column() is True
    assert token_vault._supports_heartbeat_column() is True

    token_vault.store_tokens(
        erp_id,
        "pg-access",
        "pg-refresh",
        "2030-01-01T00:00:00+00:00",
        token_vault.SCOPE_EVENTS,
    )
    try:
        token_vault.record_synced_event(
            erp_id,
            "slot-pg-1",
            "gcal-ev-pg-1",
            "hash-1",
            calendar_id="primary",
            etag='"etag-pg-1"',
        )
        assert token_vault.get_synced_event_etags(erp_id) == {"slot-pg-1": '"etag-pg-1"'}

        job_id = sync_status.acquire_job(erp_id, scope="full")
        assert job_id is not None
        assert sync_status.mark_running(job_id) is True

        # Make triggered_at old, then refresh heartbeat_at via touch_job -> job must stay alive
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
        with token_vault._connect() as conn:
            conn.execute("UPDATE gcal_sync_jobs SET triggered_at = ? WHERE job_id = ?", (old_ts, job_id))
        assert sync_status.touch_job(job_id) is True
        assert sync_status.recover_stale_jobs(stale_minutes=10) == 0
        assert sync_status.get_job(job_id)["status"] == "RUNNING"

        # Now expire heartbeat_at -> stale recovery marks FAILED and audits cleanly
        with token_vault._connect() as conn:
            conn.execute("UPDATE gcal_sync_jobs SET heartbeat_at = ? WHERE job_id = ?", (old_ts, job_id))
        assert sync_status.recover_stale_jobs(stale_minutes=10) >= 1
        timed_out = sync_status.get_job(job_id)
        assert timed_out["status"] == "FAILED"
        assert timed_out["errors"] == ["Sync job timed out"]

        # Nightly scheduler claim uses JSONB (detail->>'run') without LIKE operator errors
        monkeypatch.setattr("pipeline.redis_client.available", lambda: False, raising=False)
        assert scheduler._claim_nightly_sync_run(run_key) is True
        assert scheduler._claim_nightly_sync_run(run_key) is False
    finally:
        token_vault.unlink_calendar(erp_id)
        with token_vault._connect() as conn:
            conn.execute(
                "DELETE FROM gcal_audit_log WHERE erp_id = ? AND detail->>'run' = ?",
                ("__scheduler__", f"nightly:{run_key}"),
            )


def test_agent_live_groq_regressions_confirmation_and_tool_choice_fallback(isolated_vault, monkeypatch):
    from pipeline.timetable.agent import (
        TimetableAgent,
        _is_timetable_edit_confirmation,
        _required_calendar_tool,
    )
    from pipeline.google_calendar import timetable_sync

    # 1. Paraphrased lab-group / cohort / elective prompts still authorize confirmation turn
    assert _is_timetable_edit_confirmation(
        "confirm",
        [{"role": "assistant", "content": "I've prepared to update your profile to Lab Group G1. Would you like me to save this change?"}],
    )
    assert _required_calendar_tool(
        "yes",
        [{"role": "assistant", "content": "Preview ready for your calendar. Should I go ahead?"}],
    ) == "sync_timetable_to_calendar"

    # 2. If Groq drops "Google Calendar ... Confirm to proceed" in preview prose, agent preserves valid confirmation context
    class FakeCall:
        id = "call_prev_1"
        type = "function"
        function = SimpleNamespace(name="preview_timetable_sync", arguments="{}")

        def model_dump(self, exclude_none=False):
            return {"id": self.id, "type": self.type, "function": {"name": self.function.name, "arguments": self.function.arguments}}

    monkeypatch.setattr(
        timetable_sync,
        "preview",
        lambda _identity, **_k: {
            "status": "confirmation_required",
            "class_count": 3,
            "message": "This will create or update 3 recurring weekly events on your Google Calendar. Confirm to proceed.",
        },
    )

    agent = TimetableAgent()
    call_seq = {"n": 0}

    def fake_llm_paraphrase(messages, tools=None, tool_choice=None):
        call_seq["n"] += 1
        if call_seq["n"] == 1:
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[FakeCall()]))])
        if call_seq["n"] == 2:
            # First follow-up triggers Groq "Tool choice is none" error -> fallback retries cleanly with plain summary prompt
            raise RuntimeError("Inference request failed with unretryable status 400: Error code: 400 - Tool choice is none, but model called a tool")
        # Plain fallback omits original PERSONAL_SYSTEM_PROMPT ("Use the available tools")
        assert all("Use the available tools" not in str(m.get("content", "")) for m in messages)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Here are 3 classes to review."))])

    monkeypatch.setattr(agent, "_call_llm", fake_llm_paraphrase)
    res = agent.run(
        query="show preview first",
        identity={"role": "student", "erp_id": "S_GROQ"},
        tool_scope="personal_actions",
    )
    assert res["action_required"]["type"] == "confirmation_required"
    assert "Google Calendar" in res["answer"] and "Confirm to proceed." in res["answer"]

    # 3. Even if fallback follow-up also hits "Tool choice is none", degrade cleanly to deterministic message
    call_seq["n"] = 0

    def fake_llm_always_tool_on_followup(messages, tools=None, tool_choice=None):
        call_seq["n"] += 1
        if call_seq["n"] == 1:
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[FakeCall()]))])
        raise RuntimeError("Error code: 400 - Tool choice is none, but model called a tool")

    monkeypatch.setattr(agent, "_call_llm", fake_llm_always_tool_on_followup)
    res2 = agent.run(
        query="show preview first",
        identity={"role": "student", "erp_id": "S_GROQ"},
        tool_scope="personal_actions",
    )
    assert res2["used_tools"] is True
    assert "Confirm to proceed." in res2["answer"]


def test_google_calendar_http_transport_prefers_ipv4_and_preserves_monkeypatch(monkeypatch):
    import socket as _socket
    from pipeline.google_calendar import client as gcal_client

    # 1. Unpatched requests resolves to the IPv4-first session with bounded (connect, read) timeout
    assert isinstance(gcal_client.http_transport(requests), requests.Session)
    assert gcal_client.GOOGLE_HTTP_TIMEOUT == (3.0, 10.0)

    # 2. Monkeypatched requests.* passes through directly so unit test mocks continue to work
    monkeypatch.setattr(requests, "get", Mock())
    assert gcal_client.http_transport(requests) is requests

    # 3. _IPv4FirstHTTPSConnection tries AF_INET before AF_INET6 even if DNS returns AAAA first
    attempted: list[tuple[int, str]] = []

    class FakeSock:
        def settimeout(self, _t):
            pass

        def setsockopt(self, *_args):
            pass

        def connect(self, sa):
            attempted.append((self._af, sa[0]))

        def close(self):
            pass

    def fake_getaddrinfo(_host, _port, _family, _type):
        return [
            (_socket.AF_INET6, _socket.SOCK_STREAM, 6, "", ("2404:6800:4009:820::200a", 443, 0, 0)),
            (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("142.250.193.10", 443)),
        ]

    def fake_socket(af, _socktype, _proto):
        s = FakeSock()
        s._af = af
        return s

    monkeypatch.setattr(gcal_client.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(gcal_client.socket, "socket", fake_socket)
    conn = gcal_client._IPv4FirstHTTPSConnection("www.googleapis.com", 443, timeout=3.0)
    conn._new_conn()
    assert attempted == [(_socket.AF_INET, "142.250.193.10")]
