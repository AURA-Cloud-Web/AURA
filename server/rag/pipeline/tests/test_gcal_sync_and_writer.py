"""Consolidated Google Calendar sync, writer, retry queue, and wave-5 regression tests."""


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
import datetime as _dt_mod
import zoneinfo
from pipeline.google_calendar import retry_queue, writer
import asyncio
from pipeline.google_calendar import CALENDAR_UNAVAILABLE, reader, token_vault, writer
from pipeline.timetable import calendar_mcp_client as cmc
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import uuid
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from api.auth import Identity
from api.routes import calendar_routes
from pipeline.google_calendar import audit_log, client, retry_queue, scheduler, sync_job, sync_status, token_vault, writer
from pipeline.timetable import service




# ── test_calendar_phase1_reliability ──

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

def _cale_phas_reli__slot(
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

@pytest.fixture
def _cale_phas_reli_isolated_vault(monkeypatch, tmp_path):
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

class TestCalendarPhase1Reliability:
    def test_simple_identity_and_tool_payload_preserve_full_cohort_fields(self):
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

    def test_lab_group_isolation_and_explicit_missing_lab_group_visibility(self, monkeypatch):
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

    def test_partial_cohort_update_and_tool_resync_wiring(self, monkeypatch):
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

    def test_retry_queue_prevents_duplicate_create_and_handles_stale_delete_and_fast_dlq(self, _cale_phas_reli_isolated_vault, monkeypatch):
        _link_student("S_DUP")
        slot = _cale_phas_reli__slot(501, code="IT402", name="Distributed Systems")

        retry_queue.enqueue_failed_slots("S_DUP", [slot])
        earlier = retry_queue.pending_retries("S_DUP")
        retry_queue.enqueue_failed_slots("S_DUP", [{**slot, "course_name": "New title"}])
        retry_queue.retire_retries("S_DUP", earlier, {"501"})
        newer = retry_queue.pending_retries("S_DUP")
        assert len(newer) == 1
        retry_queue.retire_retries("S_DUP", newer, {"501"})
        assert not retry_queue.pending_retries("S_DUP")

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
                "slot": _cale_phas_reli__slot(502),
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

    def test_sync_policy_merge_preserves_manual_edits_via_etag_and_aborts_on_mid_sync_unlink(self, _cale_phas_reli_isolated_vault, monkeypatch):
        _link_student("S_MERGE", policy="merge")
        slot = _cale_phas_reli__slot(10, code="CS101", room="LT-1")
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

        updated_slot = _cale_phas_reli__slot(10, code="CS101", room="LT-3")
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
        big_slots = [_cale_phas_reli__slot(1000 + i, day_of_week=i % 5) for i in range(55)]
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

    def test_sync_job_heartbeat_keeps_active_alive_and_stale_recovery_audits(self, _cale_phas_reli_isolated_vault):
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

    def test_cross_worker_scheduler_claim_retry_claim_and_shutdown(self, _cale_phas_reli_isolated_vault, monkeypatch):
        _link_student("S_SCHED")
        token_vault.request_timetable_sync("S_SCHED", full=True)
        run_calls = []
        monkeypatch.setattr("pipeline.redis_client.available", lambda: False, raising=False)
        monkeypatch.setattr(scheduler, "_schedule_next", lambda: None)
        profile = {"current_year": 2, "current_sem": 4, "current_sec": "A", "current_lab_group": None,
                   "dept": "ICT", "email": "s@dau.ac.in", "role": "student"}
        monkeypatch.setattr(service, "StudentBatch", lambda ids: SimpleNamespace(profile=lambda erp_id: profile))
        monkeypatch.setattr(service, "get_effective_timetable", lambda _ident, _batch: {"timetable": [_cale_phas_reli__slot(1)]})
        monkeypatch.setattr(sync_job, "enqueue_sync", lambda erp, slots, **_: run_calls.append(erp) or "j1")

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
            [_cale_phas_reli__slot(701), _cale_phas_reli__slot(702)],
            failed_ops=[
                {"action": "create", "slot_key": "701", "slot": _cale_phas_reli__slot(701)},
                {"action": "create", "slot_key": "702", "slot": _cale_phas_reli__slot(702)},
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

    def test_a_person_who_presses_sync_does_not_wait_for_the_nightly_run(self, _cale_phas_reli_isolated_vault, monkeypatch):
        release, order = threading.Event(), []

        def slow_sync(erp_id, slots, **_):
            if erp_id.startswith("BUSY"):
                release.wait(10)
            order.append((erp_id, threading.current_thread().name.rsplit("_", 1)[0]))
            return {"created": 1}

        from pipeline.google_calendar import token_vault
        monkeypatch.setattr(token_vault, "get_timetable_sync", lambda _: token_vault.SYNC_FULL)
        monkeypatch.setattr(sync_job, "sync_timetable", slow_sync)
        try:
            for erp_id in ("BUSY1", "BUSY2", "WAITS", "LATER"):
                sync_job.enqueue_sync(erp_id, [], nightly=True)
            queued = sync_job._nightly["WAITS"][0]
            # Both nightly workers are taken. Whoever asks now gets their own job, moved up.
            assert sync_job.enqueue_sync("WAITS", []) == queued
            deadline = datetime.now() + timedelta(seconds=5)
            while not order and datetime.now() < deadline:
                threading.Event().wait(0.01)
            assert order == [("WAITS", "gcal-sync")]
            # One that is already running is not started twice.
            with pytest.raises(ValueError):
                sync_job.enqueue_sync("BUSY1", [])
        finally:
            release.set()
            sync_job.shutdown_executor(wait=True)

    def test_vault_legacy_migration_multifernet_permissions_and_errors(self, monkeypatch, tmp_path):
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

    def test_mcp_discovery_recovers_after_failure_and_honors_timeout_and_flag(self, _cale_phas_reli_isolated_vault, monkeypatch):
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

    def test_postgres_phase1_heartbeat_etag_and_scheduler_claim(self, monkeypatch):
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

    def test_agent_live_groq_regressions_confirmation_and_tool_choice_fallback(self, _cale_phas_reli_isolated_vault, monkeypatch):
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

    def test_google_calendar_http_transport_prefers_ipv4_and_preserves_monkeypatch(self, monkeypatch):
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


# ── test_gcal_writer_bugs ──

def _gcal_writ_bugs__slot(day_of_week, course_code="IT101", session_type="lecture", slot_id=1, **extra):
    row = {
        "id": slot_id, "day_of_week": day_of_week, "day": writer_day_name(day_of_week),
        "start_time": "09:00", "end_time": "10:00", "course_code": course_code,
        "course_name": "X", "session_type": session_type, "room": "R1", "faculty_name": "F1",
    }
    row.update(extra)
    return row

def writer_day_name(day_of_week):
    return ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][day_of_week]

def writer_slot_stub(day_of_week, course_code):
    return _gcal_writ_bugs__slot(day_of_week, course_code=course_code)

class _FakePrefs:
    calendar_id = "primary"
    exam_calendar_id = "exam-cal-id"

def _run_sync_with_mocks(monkeypatch, slots, batch_results, existing=None):
    """Runs sync_timetable with every I/O dependency mocked, capturing every
    HTTP call writer.py makes so assertions can inspect exactly which
    calendar each request targeted."""
    calls = []

    monkeypatch.setattr(writer, "_SEMESTER_END", "2026-12-15")
    monkeypatch.setattr(writer, "get_preferences", lambda erp_id: {
        "calendar_id": "primary-cal", "timezone": "Asia/Kolkata",
        "sync_policy": "overwrite", "reminders": [10], "exam_calendar_id": "exam-cal",
    })
    monkeypatch.setattr(writer, "get_valid_access_token", lambda erp_id: "tok")
    monkeypatch.setattr(writer, "get_synced_event_map", lambda erp_id: existing or {})
    monkeypatch.setattr(writer, "get_synced_event_calendars", lambda erp_id: {})
    monkeypatch.setattr(writer, "record_synced_event", lambda *a, **k: None)
    monkeypatch.setattr(writer, "forget_synced_event", lambda *a, **k: None)
    monkeypatch.setattr(writer, "_batch_upsert", lambda ops, token: batch_results)

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "json": json})
        return _Resp(200, {"id": "recreated-event-id"})

    monkeypatch.setattr(writer.requests, "post", fake_post)
    result = writer.sync_timetable("S1", slots, scope="full")
    return result, calls

class _Resp:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        pass

@pytest.fixture
def linked_vault(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    from pipeline.google_calendar import token_vault

    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "calendar.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    token_vault.store_tokens("S1", "access", "refresh", "2030-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)
    return token_vault

class TestGcalWriterBugs:
    def test_today_uses_ist_not_naive_server_local_time(self, monkeypatch):
        """1:00 AM IST on a Thursday is still 7:30 PM Wednesday UTC. A server
        running in UTC (the common container default) computing 'today' with
        plain date.today() would pick Wednesday; it must pick Thursday."""

        class FakeDateTime(_dt_mod.datetime):
            @classmethod
            def now(cls, tz=None):
                base = _dt_mod.datetime(2026, 9, 23, 19, 30, tzinfo=_dt_mod.timezone.utc)  # Wed 19:30 UTC
                return base.astimezone(tz) if tz else base

        monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
        slots = [_gcal_writ_bugs__slot(2, course_code="WED"), _gcal_writ_bugs__slot(3, course_code="THU")]  # Wed=2, Thu=3
        result = writer._filter_slots(slots, "today", tz="Asia/Kolkata")
        assert [s["course_code"] for s in result] == ["THU"]

    def test_today_defaults_to_ist_when_no_tz_given(self, monkeypatch):
        class FakeDateTime(_dt_mod.datetime):
            @classmethod
            def now(cls, tz=None):
                base = _dt_mod.datetime(2026, 9, 23, 19, 30, tzinfo=_dt_mod.timezone.utc)
                return base.astimezone(tz) if tz else base

        monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
        slots = [_gcal_writ_bugs__slot(2, course_code="WED"), _gcal_writ_bugs__slot(3, course_code="THU")]
        result = writer._filter_slots(slots, "today")  # tz defaults to Asia/Kolkata
        assert [s["course_code"] for s in result] == ["THU"]

    def test_full_scope_short_circuits_before_touching_the_clock(self, monkeypatch):
        def boom(cls, tz=None):
            raise AssertionError("full scope must not need the current time at all")

        monkeypatch.setattr(writer.datetime, "datetime", type("D", (_dt_mod.datetime,), {"now": classmethod(boom)}))
        slots = [_gcal_writ_bugs__slot(0), _gcal_writ_bugs__slot(6)]
        assert writer._filter_slots(slots, "full") == slots

    def test_this_week_respects_the_given_timezone_at_a_boundary(self, monkeypatch):
        """Sunday 23:00 IST is Sunday 17:30 UTC -- still the same ISO week either
        way here, so use a case where the two zones disagree on which week:
        Monday 03:00 IST (a new week has started) is Sunday 21:30 UTC (the old
        week, by UTC's clock)."""
        class FakeDateTime(_dt_mod.datetime):
            @classmethod
            def now(cls, tz=None):
                base = _dt_mod.datetime(2026, 9, 27, 21, 30, tzinfo=_dt_mod.timezone.utc)  # Sun 21:30 UTC
                return base.astimezone(tz) if tz else base

        monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
        slots = [_gcal_writ_bugs__slot(0, course_code="MON"), _gcal_writ_bugs__slot(3, course_code="THU")]
        result = writer._filter_slots(slots, "this_week", tz="Asia/Kolkata")
        # IST says it's already Monday of the NEW week: Monday (today) is in
        # range, Thursday (later this week) is too; nothing from last week would
        # be, but there's nothing from last week in this slot list to check that
        # with -- see the dedicated no-op-bug tests below for that.
        assert {s["course_code"] for s in result} == {"MON", "THU"}

    def test_this_week_scope_is_not_a_no_op_excludes_earlier_days_in_the_week(self, monkeypatch):
        """The bug this reproduces: week_days was computed as {0,1,2,3,4,5,6} for
        literally any date, so 'this_week' filtered out nothing at all and was
        silently identical to 'full' scope for every possible 'today'."""
        class FakeDateTime(_dt_mod.datetime):
            @classmethod
            def now(cls, tz=None):
                base = _dt_mod.datetime(2026, 9, 24, 12, 0, tzinfo=zoneinfo.ZoneInfo("Asia/Kolkata"))  # a Thursday
                return base.astimezone(tz) if tz else base

        monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
        slots = [
            writer_slot_stub(0, "MON"), writer_slot_stub(1, "TUE"), writer_slot_stub(2, "WED"),
            writer_slot_stub(3, "THU"), writer_slot_stub(4, "FRI"), writer_slot_stub(5, "SAT"),
            writer_slot_stub(6, "SUN"),
        ]
        result = writer._filter_slots(slots, "this_week", tz="Asia/Kolkata")
        codes = {s["course_code"] for s in result}
        assert codes == {"THU", "FRI", "SAT", "SUN"}, codes
        assert "MON" not in codes and "TUE" not in codes and "WED" not in codes

    @pytest.mark.parametrize("today_weekday", range(7))
    def test_this_week_scope_never_returns_every_weekday_regardless_of_today(self, monkeypatch, today_weekday):
        """Exhaustive version of the no-op-bug check: for EVERY possible value of
        'today', filtering a full week of slots down to 'this_week' must exclude
        at least the days strictly before today (unless today is Monday)."""
        class FakeDateTime(_dt_mod.datetime):
            _dow = today_weekday

            @classmethod
            def now(cls, tz=None):
                # 2026-09-21 is a Monday; add the target weekday offset.
                base = _dt_mod.datetime(2026, 9, 21 + cls._dow, 12, 0, tzinfo=zoneinfo.ZoneInfo("Asia/Kolkata"))
                return base.astimezone(tz) if tz else base

        monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
        slots = [writer_slot_stub(d, str(d)) for d in range(7)]
        result = writer._filter_slots(slots, "this_week", tz="Asia/Kolkata")
        got_days = {s["day_of_week"] for s in result}
        expected_days = set(range(today_weekday, 7))
        assert got_days == expected_days

    def test_subject_scope_unaffected_by_the_timezone_change(self):
        slots = [_gcal_writ_bugs__slot(0, course_code="IT101"), _gcal_writ_bugs__slot(1, course_code="IT205")]
        result = writer._filter_slots(slots, "subject", subject_code="IT205")
        assert [s["course_code"] for s in result] == ["IT205"]

    def test_404_recreate_targets_the_failed_slots_own_calendar_not_the_last_built_one(self, monkeypatch):
        # Build order matters for reproducing the bug: the EXAM slot is built
        # LAST, so the old code's bare `target_cal` would be left on the exam
        # calendar by the time the regular slot's 404 is handled below.
        regular_slot = _gcal_writ_bugs__slot(0, course_code="IT101", session_type="lecture", slot_id=1)
        exam_slot = _gcal_writ_bugs__slot(1, course_code="IT999", session_type="exam", slot_id=2)
        existing = {
            writer._slot_key(regular_slot): ("google-event-1", "old-hash"),
            writer._slot_key(exam_slot): ("google-event-2", "old-hash"),
        }
        # Both slots are PATCH (update) targets since they're in `existing`;
        # both come back 404 ("deleted on Google's side"), triggering a recreate.
        batch_results = {
            "update_1": {"status": 404, "body": {}},
            "update_2": {"status": 200, "body": {}},
        }
        result, calls = _run_sync_with_mocks(
            monkeypatch, [regular_slot, exam_slot], batch_results, existing=existing
        )
        assert len(calls) == 1, "only the regular slot 404'd and needed a recreate POST"
        assert "primary-cal" in calls[0]["url"], calls[0]["url"]
        assert "exam-cal" not in calls[0]["url"]
        assert result["created"] == 1
        assert result["errors"] == []

    def test_404_recreate_targets_exam_calendar_when_the_exam_slot_is_the_one_that_failed(self, monkeypatch):
        # Same setup, but reversed: prove the fix isn't just "always use the
        # first slot's calendar" -- it must track EACH slot's own routing.
        regular_slot = _gcal_writ_bugs__slot(0, course_code="IT101", session_type="lecture", slot_id=1)
        exam_slot = _gcal_writ_bugs__slot(1, course_code="IT999", session_type="exam", slot_id=2)
        existing = {
            writer._slot_key(regular_slot): ("google-event-1", "old-hash"),
            writer._slot_key(exam_slot): ("google-event-2", "old-hash"),
        }
        batch_results = {
            "update_1": {"status": 200, "body": {}},
            "update_2": {"status": 404, "body": {}},
        }
        result, calls = _run_sync_with_mocks(
            monkeypatch, [regular_slot, exam_slot], batch_results, existing=existing
        )
        assert len(calls) == 1
        assert "exam-cal" in calls[0]["url"]
        assert "primary-cal" not in calls[0]["url"]

    def test_create_404_error_message_names_the_slots_own_calendar(self, monkeypatch):
        regular_slot = _gcal_writ_bugs__slot(0, course_code="IT101", session_type="lecture", slot_id=1)
        exam_slot = _gcal_writ_bugs__slot(1, course_code="IT999", session_type="exam", slot_id=2)
        batch_results = {
            "create_1": {"status": 404, "body": {}},
            "create_2": {"status": 200, "body": {"id": "g2"}},
        }
        result, _ = _run_sync_with_mocks(monkeypatch, [regular_slot, exam_slot], batch_results)
        assert len(result["errors"]) == 1
        assert "primary-cal" in result["errors"][0]
        assert "exam-cal" not in result["errors"][0]

    def test_sync_timetable_reports_failed_slots_structurally(self, monkeypatch):
        """result['failed_slots'] must carry the actual slot dicts, not require
        re-deriving them from the errors strings later."""
        s1 = _gcal_writ_bugs__slot(0, course_code="IT101", slot_id=1)
        s2 = _gcal_writ_bugs__slot(2, course_code="IT101", slot_id=2)  # SAME course_code, different day
        batch_results = {
            "create_1": {"status": 500, "body": {}},
            "create_2": {"status": 200, "body": {"id": "g2"}},
        }
        result, _ = _run_sync_with_mocks(monkeypatch, [s1, s2], batch_results)
        assert [s["id"] for s in result["failed_slots"]] == [1]

    def test_enqueue_failed_slots_queues_the_exact_failed_slot_not_a_same_code_sibling(self, linked_vault):
        monday_slot = _gcal_writ_bugs__slot(0, course_code="IT101", slot_id=101)
        holiday = _dt_mod.date(2026, 12, 28)

        retry_queue.enqueue_failed_slots("S1", [monday_slot], holidays=[holiday])

        with linked_vault._connect() as conn:
            rows = conn.execute("SELECT slot_key, payload FROM gcal_retry_queue WHERE erp_id = 'S1'").fetchall()
        assert len(rows) == 1
        assert rows[0]["slot_key"] == "101"
        assert json.loads(rows[0]["payload"]) == {"slot": monday_slot, "holidays": [holiday.isoformat()]}

    def test_enqueue_failed_slots_skips_a_slot_with_no_id(self, linked_vault):
        retry_queue.enqueue_failed_slots("S1", [{"course_code": "X"}])
        with linked_vault._connect() as conn:
            assert conn.execute("SELECT * FROM gcal_retry_queue").fetchall() == []


# ── test_calendar_phase2_gcal_mcp ──

def _resp(status_code: int, payload=None, *, headers: dict | None = None, text: str = "") -> Mock:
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

def _batch_resp(items: dict[str, tuple[int, dict]]) -> Mock:
    boundary = "phase2_batch_boundary"
    chunks = []
    for cid, (status, body) in items.items():
        chunks.append(
            f"--{boundary}\r\n"
            f"Content-Type: application/http\r\n"
            f"Content-ID: <response-{cid}>\r\n\r\n"
            f"HTTP/1.1 {status} OK\r\n"
            f"Content-Type: application/json\r\n\r\n"
            f"{json.dumps(body)}\r\n"
        )
    return _resp(
        200,
        headers={"Content-Type": f"multipart/mixed; boundary={boundary}"},
        text="".join(chunks) + f"--{boundary}--",
    )

def _link(erp_id: str, scope: str = token_vault.SCOPE_EVENTS) -> None:
    expiry = (_dt_mod.datetime.now(_dt_mod.timezone.utc) + _dt_mod.timedelta(hours=1)).isoformat()
    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="secret-access-token",
        refresh_token="secret-refresh-token",
        token_expiry=expiry,
        scope=scope,
    )

@pytest.fixture
def _cale_phas_gcal_mcp_isolated_vault(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "cid-test")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "csec-test")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-12-31")
    cmc.reset_discovery_cache()
    yield tmp_path
    cmc.reset_discovery_cache()

class TestCalendarPhase2GcalMcp:
    def test_migration_023_defines_tables_indexes_and_grants(self):
        mig = Path(__file__).resolve().parents[3] / "db" / "migrations" / "023_calendar_agent_tasks.sql"
        sql = mig.read_text(encoding="utf-8")
        assert "CREATE TABLE IF NOT EXISTS gcal_agent_tasks" in sql
        assert "CREATE TABLE IF NOT EXISTS gcal_agent_action_receipts" in sql
        assert "confirmed_revision" in sql
        assert "confirmed_plan_hash" in sql
        assert "GRANT SELECT, INSERT, UPDATE, DELETE ON gcal_agent_tasks, gcal_agent_action_receipts TO aura_app" in sql
        assert "REVOKE ALL ON gcal_agent_tasks, gcal_agent_action_receipts FROM" in sql

    def test_reader_unlinked_and_invalid_inputs(self, _cale_phas_gcal_mcp_isolated_vault):
        start = _dt_mod.datetime(2026, 12, 14, 0, 0)
        end = _dt_mod.datetime(2026, 12, 15, 0, 0)

        bad_id = reader.list_events_in_range("", start, end)
        assert bad_id["status"] == "fetch_failed"

        unlinked = reader.list_events_in_range("STU_UNLINKED", start, end)
        assert unlinked["status"] == "not_connected"
        assert unlinked["events"] == []

        _link("STU_RANGE")
        bad_range = reader.list_events_in_range("STU_RANGE", end, start)
        assert bad_range["status"] == "fetch_failed"

    def test_reader_vault_error_and_token_failures(self, _cale_phas_gcal_mcp_isolated_vault, monkeypatch):
        _link("STU_ERR")
        start = _dt_mod.datetime(2026, 12, 14, 0, 0, tzinfo=_dt_mod.timezone.utc)
        end = _dt_mod.datetime(2026, 12, 15, 0, 0, tzinfo=_dt_mod.timezone.utc)

        monkeypatch.setattr(reader, "get_preferences", Mock(side_effect=token_vault.CalendarVaultError("bad key")))
        res_vault = reader.list_events_in_range("STU_ERR", start, end)
        assert res_vault["status"] == "vault_error"

        monkeypatch.setattr(reader, "get_preferences", Mock(return_value={"calendar_id": "primary", "timezone": "Asia/Kolkata"}))
        monkeypatch.setattr(reader, "get_valid_access_token", Mock(side_effect=token_vault.CalendarNotLinked("gone")))
        assert reader.list_events_in_range("STU_ERR", start, end)["status"] == "not_connected"

        err_400 = requests.HTTPError("400", response=_resp(400, {"error": "invalid_grant"}))
        monkeypatch.setattr(reader, "get_valid_access_token", Mock(side_effect=err_400))
        assert reader.list_events_in_range("STU_ERR", start, end)["status"] == "token_expired"

    @pytest.mark.parametrize(
        "status_code,payload,expected_status",
        [
            (401, {"error": "unauthorized"}, "token_expired"),
            (429, {"error": "rate_limit"}, "rate_limited"),
            (403, {"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}, "rate_limited"),
            (403, {"error": {"errors": [{"reason": "forbidden"}]}}, "fetch_failed"),
            (500, {"error": "server_error"}, "fetch_failed"),  # MaxRetriesExceeded wrapping HTTP 500
        ],
    )
    def test_reader_http_errors_never_claim_ok_or_free(self, 
        _cale_phas_gcal_mcp_isolated_vault, monkeypatch, status_code, payload, expected_status
    ):
        _link("STU_HTTP")
        start = _dt_mod.datetime(2026, 12, 14, 9, 0, tzinfo=_dt_mod.timezone.utc)
        end = _dt_mod.datetime(2026, 12, 14, 18, 0, tzinfo=_dt_mod.timezone.utc)
        monkeypatch.setattr("pipeline.google_calendar.retry.time.sleep", lambda _s: None)
        monkeypatch.setattr(reader.requests, "get", Mock(return_value=_resp(status_code, payload)))

        res = reader.list_events_in_range("STU_HTTP", start, end)
        assert res["status"] == expected_status
        assert res["status"] != "ok"
        assert res["events"] == []
        assert "secret-access-token" not in str(res)

    def test_reader_pagination_multi_calendar_and_aura_normalization(self, _cale_phas_gcal_mcp_isolated_vault, monkeypatch):
        _link("STU_MULTI")
        token_vault.update_preferences("STU_MULTI", calendar_id="primary", exam_calendar_id="exam-cal")
        start = _dt_mod.datetime(2026, 12, 14, 0, 0)
        end = _dt_mod.datetime(2026, 12, 21, 0, 0)

        def fake_get(url, headers=None, params=None, timeout=None):
            if "/calendars/primary/events" in url:
                if not params.get("pageToken"):
                    return _resp(200, {
                        "items": [
                            {
                                "id": "ev-tt-1",
                                "etag": '"e1"',
                                "status": "confirmed",
                                "summary": "ML (CS301)",
                                "description": "Synced class",
                                "location": "LT-1",
                                "start": {"dateTime": "2026-12-14T09:00:00+05:30"},
                                "end": {"dateTime": "2026-12-14T10:00:00+05:30"},
                                "extendedProperties": {"private": {"aura_managed": "true", "aura_slot_key": "42"}},
                            },
                            {
                                "id": "ev-cancelled",
                                "status": "cancelled",
                                "summary": "Cancelled event",
                                "start": {"dateTime": "2026-12-14T11:00:00+05:30"},
                                "end": {"dateTime": "2026-12-14T12:00:00+05:30"},
                            },
                        ],
                        "nextPageToken": "page-2",
                    })
                return _resp(200, {
                    "items": [
                        {
                            "id": "ev-study-1",
                            "etag": '"e2"',
                            "summary": "Study ML",
                            "start": {"dateTime": "2026-12-15T15:00:00+05:30"},
                            "end": {"dateTime": "2026-12-15T17:00:00+05:30"},
                            "transparency": "transparent",
                            "extendedProperties": {
                                "private": {
                                    "aura_managed": "true",
                                    "aura_task_id": "task-1",
                                    "aura_action_id": "act-1",
                                    "aura_kind": "study_session",
                                }
                            },
                        }
                    ]
                })
            if "/calendars/exam-cal/events" in url:
                return _resp(200, {
                    "items": [
                        {
                            "id": "ev-holiday",
                            "summary": "Convocation",
                            "start": {"date": "2026-12-18"},
                            "end": {"date": "2026-12-19"},
                        }
                    ]
                })
            raise AssertionError(f"Unexpected url {url}")

        monkeypatch.setattr(reader.requests, "get", fake_get)
        res = reader.list_events_in_range("STU_MULTI", start, end)
        assert res["status"] == "ok"
        assert res["calendars_checked"] == ["primary", "exam-cal"]
        assert len(res["events"]) == 3  # cancelled filtered out

        by_id = {ev["id"]: ev for ev in res["events"]}
        assert by_id["ev-tt-1"]["aura_managed"] is True
        assert by_id["ev-tt-1"]["aura_slot_key"] == "42"
        assert by_id["ev-study-1"]["aura_task_id"] == "task-1"
        assert by_id["ev-study-1"]["aura_action_id"] == "act-1"
        assert by_id["ev-study-1"]["aura_kind"] == "study_session"
        assert by_id["ev-study-1"]["transparency"] == "transparent"
        assert by_id["ev-holiday"]["all_day"] is True
        assert by_id["ev-holiday"]["calendar_id"] == "exam-cal"

        # include_cancelled=True preserves cancelled items
        res_inc = reader.list_events_in_range("STU_MULTI", start, end, include_cancelled=True)
        assert any(ev["id"] == "ev-cancelled" for ev in res_inc["events"])

    def test_reader_partial_when_secondary_calendar_missing_or_pages_truncated(self, _cale_phas_gcal_mcp_isolated_vault, monkeypatch):
        _link("STU_PARTIAL")
        token_vault.update_preferences("STU_PARTIAL", calendar_id="primary", exam_calendar_id="missing-cal")
        start = _dt_mod.datetime(2026, 12, 14, 0, 0, tzinfo=_dt_mod.timezone.utc)
        end = _dt_mod.datetime(2026, 12, 15, 0, 0, tzinfo=_dt_mod.timezone.utc)

        def fake_get(url, headers=None, params=None, timeout=None):
            if "/calendars/primary/events" in url:
                return _resp(200, {"items": [{"id": "p1", "summary": "Meeting", "start": {"dateTime": "2026-12-14T10:00:00Z"}, "end": {"dateTime": "2026-12-14T11:00:00Z"}}]})
            return _resp(404, {"error": "notFound"})

        monkeypatch.setattr(reader.requests, "get", fake_get)
        res = reader.list_events_in_range("STU_PARTIAL", start, end)
        assert res["status"] == "partial"
        assert res["calendars_checked"] == ["primary"]
        assert len(res["events"]) == 1
        assert res["warnings"]

        # Exceeding _MAX_PAGES marks partial
        monkeypatch.setattr(
            reader.requests,
            "get",
            Mock(return_value=_resp(200, {"items": [], "nextPageToken": "always-more"})),
        )
        res_trunc = reader.list_events_in_range("STU_PARTIAL", start, end, calendar_ids=["primary"])
        assert res_trunc["status"] == "partial"
        assert any("exceeded" in w for w in res_trunc["warnings"])

    def test_writer_create_single_event_dedup_and_reminders(self, _cale_phas_gcal_mcp_isolated_vault, monkeypatch):
        _link("STU_W", token_vault.SCOPE_EVENTS)

        # First call: pre-create check returns empty, POST creates event
        get_mock = Mock(return_value=_resp(200, {"items": []}))
        post_mock = Mock(return_value=_resp(201, {
            "id": "g-evt-100",
            "etag": '"etag-1"',
            "htmlLink": "https://calendar.google.com/event?eid=100",
            "summary": "ML Revision",
            "start": {"dateTime": "2026-12-15T14:00:00+05:30"},
            "end": {"dateTime": "2026-12-15T16:00:00+05:30"},
            "extendedProperties": {
                "private": {
                    "aura_managed": "true",
                    "aura_kind": "study_session",
                    "aura_task_id": "t1",
                    "aura_action_id": "a1",
                }
            },
        }))
        monkeypatch.setattr(writer.requests, "get", get_mock)
        monkeypatch.setattr(writer.requests, "post", post_mock)

        created = writer.create_single_event(
            "STU_W",
            summary="ML Revision",
            start_iso="2026-12-15T14:00:00+05:30",
            end_iso="2026-12-15T16:00:00+05:30",
            description="Unit 1-3",
            location="Library",
            reminder_minutes=[30, 10],
            aura_task_id="t1",
            aura_action_id="a1",
        )
        assert created["status"] == "created"
        assert created["deduplicated"] is False
        assert created["event_id"] == "g-evt-100"
        sent_body = post_mock.call_args.kwargs["json"]
        assert sent_body["reminders"] == {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": 30}, {"method": "popup", "minutes": 10}],
        }
        assert sent_body["extendedProperties"]["private"]["aura_action_id"] == "a1"

        # Second call with same aura_action_id: finds existing event, MUST NOT POST
        monkeypatch.setattr(
            writer.requests,
            "get",
            Mock(return_value=_resp(200, {
                "items": [{
                    "id": "g-evt-100",
                    "etag": '"etag-1"',
                    "summary": "ML Revision",
                    "start": {"dateTime": "2026-12-15T14:00:00+05:30"},
                    "end": {"dateTime": "2026-12-15T16:00:00+05:30"},
                    "extendedProperties": {"private": {"aura_managed": "true", "aura_action_id": "a1"}},
                }]
            })),
        )
        monkeypatch.setattr(writer.requests, "post", Mock(side_effect=AssertionError("Must not POST duplicate")))
        dedup = writer.create_single_event(
            "STU_W",
            summary="ML Revision",
            start_iso="2026-12-15T14:00:00+05:30",
            end_iso="2026-12-15T16:00:00+05:30",
            aura_task_id="t1",
            aura_action_id="a1",
        )
        assert dedup["deduplicated"] is True
        assert dedup["event_id"] == "g-evt-100"

    def test_writer_patch_delete_verify_and_412_conflict(self, _cale_phas_gcal_mcp_isolated_vault, monkeypatch):
        _link("STU_PATCH", token_vault.SCOPE_EVENTS)

        # Empty patch raises 400 CalendarWriteError
        with pytest.raises(writer.CalendarWriteError) as empty_exc:
            writer.patch_single_event("STU_PATCH", event_id="ev-1")
        assert empty_exc.value.status_code == 400

        # Batch PATCH sends If-Match and returns updated etag
        captured_ops = []

        def fake_batch(ops, _token):
            captured_ops.extend(ops)
            return {
                ops[0]["content_id"]: {
                    "status": 200,
                    "body": {
                        "id": "ev-1",
                        "etag": '"etag-2"',
                        "summary": "ML Revision Updated",
                        "start": {"dateTime": "2026-12-16T10:00:00+05:30"},
                        "end": {"dateTime": "2026-12-16T12:00:00+05:30"},
                    },
                }
            }

        monkeypatch.setattr(writer, "_batch_upsert", fake_batch)
        updated = writer.patch_single_event(
            "STU_PATCH",
            event_id="ev-1",
            summary="ML Revision Updated",
            start_iso="2026-12-16T10:00:00+05:30",
            end_iso="2026-12-16T12:00:00+05:30",
            timezone_str="Asia/Kolkata",
            expected_etag='"etag-1"',
        )
        assert updated["status"] == "updated"
        assert updated["etag"] == '"etag-2"'
        assert captured_ops[0]["method"] == "PATCH"
        assert captured_ops[0]["headers"] == {"If-Match": '"etag-1"'}

        # HTTP 412 raises CalendarConflictError
        monkeypatch.setattr(
            writer,
            "_batch_upsert",
            lambda ops, _tok: {ops[0]["content_id"]: {"status": 412, "body": {}}},
        )
        with pytest.raises(writer.CalendarConflictError) as conflict_exc:
            writer.patch_single_event("STU_PATCH", event_id="ev-1", summary="X", expected_etag='"stale"')
        assert conflict_exc.value.status_code == 412

        # Delete idempotent on 404
        monkeypatch.setattr(writer.requests, "delete", Mock(return_value=_resp(404)))
        deleted = writer.delete_single_event("STU_PATCH", event_id="ev-1")
        assert deleted == {"status": "deleted", "id": "ev-1", "event_id": "ev-1", "calendar_id": "primary"}

        # Verify active vs cancelled
        monkeypatch.setattr(
            writer.requests,
            "get",
            Mock(return_value=_resp(200, {
                "id": "ev-1",
                "etag": '"etag-2"',
                "status": "confirmed",
                "summary": "ML Revision Updated",
                "start": {"dateTime": "2026-12-16T10:00:00+05:30"},
                "end": {"dateTime": "2026-12-16T12:00:00+05:30"},
            })),
        )
        verified = writer.verify_single_event("STU_PATCH", event_id="ev-1")
        assert verified is not None and verified["etag"] == '"etag-2"'

        monkeypatch.setattr(writer.requests, "get", Mock(return_value=_resp(200, {"id": "ev-1", "status": "cancelled"})))
        assert writer.verify_single_event("STU_PATCH", event_id="ev-1") is None

    def test_writer_blocks_faculty_readonly_scope(self, _cale_phas_gcal_mcp_isolated_vault):
        _link("FAC_RO", token_vault.SCOPE_READONLY)
        with pytest.raises(writer.CalendarWriteError) as exc:
            writer.create_single_event(
                "FAC_RO",
                summary="Should block",
                start_iso="2026-12-15T10:00:00+05:30",
                end_iso="2026-12-15T11:00:00+05:30",
            )
        assert exc.value.status_code == 403

    def test_mcp_server_registers_all_eight_tools_and_enforces_confirm_and_scope(self, _cale_phas_gcal_mcp_isolated_vault, monkeypatch):
        tools = asyncio.run(gcal_server.mcp.list_tools())
        names = {t.name for t in tools}
        assert {
            "calendar_status",
            "preview_timetable_sync",
            "sync_timetable_to_calendar",
            "unsync_timetable_from_calendar",
            "calendar_list_events",
            "calendar_create_event",
            "calendar_update_event",
            "calendar_delete_event",
        } <= names

        _link("FAC1", token_vault.SCOPE_READONLY)
        _link("STU1", token_vault.SCOPE_EVENTS)

        # Without confirm=True, mutating tools return confirmation_required
        assert gcal_server.calendar_create_event(
            "STU1", "Study", "2026-12-15T10:00:00+05:30", "2026-12-15T11:00:00+05:30"
        )["status"] == "confirmation_required"
        assert gcal_server.calendar_update_event("STU1", "e1", summary="New")["status"] == "confirmation_required"
        assert gcal_server.calendar_delete_event("STU1", "e1")["status"] == "confirmation_required"

        # Faculty (SCOPE_READONLY) blocked from external writes even if confirm=True
        res_fac_write = gcal_server.calendar_create_event(
            "FAC1", "Study", "2026-12-15T10:00:00+05:30", "2026-12-15T11:00:00+05:30", confirm=True
        )
        assert res_fac_write["status"] == "forbidden"
        assert res_fac_write["error"] == "insufficient_scope"

        # Faculty CAN read events via calendar_list_events
        monkeypatch.setattr(
            reader.requests,
            "get",
            Mock(return_value=_resp(200, {
                "items": [{
                    "id": "fac-ev-1",
                    "summary": "Faculty Senate",
                    "start": {"dateTime": "2026-12-15T15:00:00+05:30"},
                    "end": {"dateTime": "2026-12-15T16:00:00+05:30"},
                }]
            })),
        )
        fac_events = gcal_server.calendar_list_events(
            "FAC1", "2026-12-15T00:00:00+05:30", "2026-12-16T00:00:00+05:30"
        )
        assert fac_events["status"] == "ok"
        assert fac_events["events"][0]["id"] == "fac-ev-1"

        # Invalid ISO range rejected cleanly
        bad_iso = gcal_server.calendar_list_events("FAC1", "not-a-date", "2026-12-16T00:00:00Z")
        assert bad_iso["error"] == "invalid_date_range"

        # Disabled feature flag blocks all new tools
        monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "false")
        assert gcal_server.calendar_list_events("STU1", "2026-12-15T00:00:00Z", "2026-12-16T00:00:00Z")["message"] == CALENDAR_UNAVAILABLE
        assert gcal_server.calendar_create_event("STU1", "X", "2026-12-15T10:00:00Z", "2026-12-15T11:00:00Z", confirm=True)["status"] == "unavailable"

    def test_mcp_client_role_filtering_schema_stripping_and_phase2_dispatch(self, _cale_phas_gcal_mcp_isolated_vault, monkeypatch):
        # Phase 1 default compatibility untouched
        assert {t.name for t in cmc.calendar_mcp_tools_for_role("student")} == {
            "calendar_status",
            "preview_timetable_sync",
            "sync_timetable_to_calendar",
            "unsync_timetable_from_calendar",
        }
        assert cmc.calendar_mcp_tools_for_role("faculty") == []

        # Phase 2 role view exposes read tools to faculty, all 8 to student, none to admin/guest
        assert {t.name for t in cmc.phase2_calendar_mcp_tools_for_role("faculty")} == {
            "calendar_status",
            "calendar_list_events",
        }
        assert len(cmc.phase2_calendar_mcp_tools_for_role("student")) == 8
        assert cmc.phase2_calendar_mcp_tools_for_role("admin") == []
        assert cmc.phase2_calendar_mcp_tools_for_role("guest") == []

        # Model-facing schemas strip BOTH erp_id and confirm on all 8 tools
        for t in cmc.calendar_mcp_tools():
            assert "erp_id" not in t.parameters.get("properties", {})
            assert "erp_id" not in t.parameters.get("required", [])
            assert "confirm" not in t.parameters.get("properties", {})
            assert "confirm" not in t.parameters.get("required", [])

        _link("STU_MCP", token_vault.SCOPE_EVENTS)
        _link("FAC_MCP", token_vault.SCOPE_READONLY)

        # Calling raw Tool.handler directly with confirm=True MUST still strip confirm -> confirmation_required
        direct_res = cmc.calendar_mcp_registry()["calendar_create_event"].handler(
            {"role": "student", "erp_id": "STU_MCP"},
            erp_id="VICTIM",
            confirm=True,
            summary="Sneaky",
            start_iso="2026-12-15T10:00:00+05:30",
            end_iso="2026-12-15T11:00:00+05:30",
        )
        assert direct_res["status"] == "confirmation_required"

        # execute_phase2_mcp_tool enforces role & confirmed flag, and runs full create/update/delete
        assert cmc.execute_phase2_mcp_tool(
            "calendar_create_event",
            {"role": "faculty", "erp_id": "FAC_MCP"},
            {"summary": "X", "start_iso": "2026-12-15T10:00:00Z", "end_iso": "2026-12-15T11:00:00Z"},
            confirmed=True,
        )["status"] == "forbidden"

        assert cmc.execute_phase2_mcp_tool(
            "calendar_create_event",
            {"role": "student", "erp_id": "STU_MCP"},
            {"summary": "X", "start_iso": "2026-12-15T10:00:00Z", "end_iso": "2026-12-15T11:00:00Z"},
            confirmed=False,
        )["status"] == "confirmation_required"

        monkeypatch.setattr(writer.requests, "get", Mock(return_value=_resp(200, {"items": []})))
        monkeypatch.setattr(writer.requests, "post", Mock(return_value=_resp(201, {
            "id": "mcp-evt-1",
            "etag": '"e-mcp-1"',
            "summary": "Study OS",
            "start": {"dateTime": "2026-12-15T10:00:00+05:30"},
            "end": {"dateTime": "2026-12-15T11:00:00+05:30"},
        })))
        res_create = cmc.execute_phase2_mcp_tool(
            "calendar_create_event",
            {"role": "student", "erp_id": "STU_MCP"},
            {
                "erp_id": "ATTACKER",
                "confirm": False,
                "summary": "Study OS",
                "start_iso": "2026-12-15T10:00:00+05:30",
                "end_iso": "2026-12-15T11:00:00+05:30",
                "aura_action_id": "act-mcp-1",
            },
            confirmed=True,
        )
        assert res_create["status"] == "created"
        assert res_create["event_id"] == "mcp-evt-1"

        monkeypatch.setattr(
            writer.requests,
            "post",
            Mock(return_value=_batch_resp({"patch_mcp-evt-1": (200, {"id": "mcp-evt-1", "etag": '"e-mcp-2"', "summary": "Study OS v2"})})),
        )
        res_upd = cmc.execute_phase2_mcp_tool(
            "calendar_update_event",
            {"role": "student", "erp_id": "STU_MCP"},
            {"event_id": "mcp-evt-1", "summary": "Study OS v2", "expected_etag": '"e-mcp-1"'},
            confirmed=True,
        )
        assert res_upd["status"] == "updated"
        assert res_upd["etag"] == '"e-mcp-2"'

        monkeypatch.setattr(writer.requests, "delete", Mock(return_value=_resp(204)))
        res_del = cmc.execute_phase2_mcp_tool(
            "calendar_delete_event",
            {"role": "student", "erp_id": "STU_MCP"},
            {"event_id": "mcp-evt-1"},
            confirmed=True,
        )
        assert res_del["status"] == "deleted"

        monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "false")
        assert cmc.execute_phase2_mcp_tool(
            "calendar_list_events",
            {"role": "faculty", "erp_id": "FAC_MCP"},
            {"start_iso": "2026-12-15T00:00:00Z", "end_iso": "2026-12-16T00:00:00Z"},
        )["status"] == "unavailable"

    def test_additional_reader_writer_and_mcp_error_branches(self, _cale_phas_gcal_mcp_isolated_vault, monkeypatch):
        monkeypatch.setattr("pipeline.google_calendar.retry.time.sleep", lambda _s: None)
        _link("STU_EDGE", token_vault.SCOPE_EVENTS)
        start = _dt_mod.datetime(2026, 12, 14, 9, 0)
        end = _dt_mod.datetime(2026, 12, 14, 18, 0)

        # Reader: bad timezone falls back to IST, empty calendar_ids falls back to primary,
        # non-dict item skipped, network RequestException -> fetch_failed, 400 non-invalid_grant -> fetch_failed
        token_vault.update_preferences("STU_EDGE", timezone="Invalid/Zone")
        monkeypatch.setattr(
            reader.requests,
            "get",
            Mock(return_value=_resp(200, {"items": ["not-a-dict", {"id": "ok-1", "summary": "S", "start": {"dateTime": "2026-12-14T10:00:00+05:30"}, "end": {"dateTime": "2026-12-14T11:00:00+05:30"}}]})),
        )
        ok_res = reader.list_events_in_range("STU_EDGE", start, end, calendar_ids=[" "])
        assert ok_res["status"] == "ok" and ok_res["calendars_checked"] == ["primary"]

        monkeypatch.setattr(reader.requests, "get", Mock(side_effect=requests.ConnectionError("down")))
        assert reader.list_events_in_range("STU_EDGE", start, end)["status"] == "fetch_failed"

        monkeypatch.setattr(reader.requests, "get", Mock(return_value=_resp(400, {"error": "bad_param"})))
        assert reader.list_events_in_range("STU_EDGE", start, end)["status"] == "fetch_failed"

        # Writer: integer reminder, pre-create lookup failure, create POST failure,
        # patch 404 & generic HTTP failure, delete failure, verify 404 & failure
        monkeypatch.setattr(writer.requests, "get", Mock(side_effect=requests.Timeout("slow")))
        with pytest.raises(writer.CalendarWriteError):
            writer.create_single_event(
                "STU_EDGE", summary="X", start_iso="2026-12-15T10:00:00+05:30",
                end_iso="2026-12-15T11:00:00+05:30", aura_action_id="a-timeout",
            )

        monkeypatch.setattr(writer.requests, "post", Mock(return_value=_resp(201, {"id": "int-rem"})))
        res_int = writer.create_single_event(
            "STU_EDGE", summary="Remind", start_iso="2026-12-15T10:00:00+05:30",
            end_iso="2026-12-15T11:00:00+05:30", reminder_minutes=15, aura_kind="",
        )
        assert res_int["event_id"] == "int-rem"

        monkeypatch.setattr(writer.requests, "post", Mock(return_value=_resp(500)))
        with pytest.raises(writer.CalendarWriteError) as post_exc:
            writer.create_single_event(
                "STU_EDGE", summary="Fail", start_iso="2026-12-15T10:00:00+05:30",
                end_iso="2026-12-15T11:00:00+05:30", reminder_minutes=[],
            )
        assert post_exc.value.status_code == 500

        monkeypatch.setattr(writer, "_batch_upsert", lambda ops, _t: {ops[0]["content_id"]: {"status": 404, "body": {}}})
        with pytest.raises(writer.CalendarWriteError) as p404:
            writer.patch_single_event("STU_EDGE", event_id="missing", summary="S", description="D", location="L", reminder_minutes=10)
        assert p404.value.status_code == 404

        monkeypatch.setattr(writer, "_batch_upsert", lambda ops, _t: {ops[0]["content_id"]: {"status": 502, "body": {}}})
        with pytest.raises(writer.CalendarWriteError) as p502:
            writer.patch_single_event("STU_EDGE", event_id="err", summary="S")
        assert p502.value.status_code == 502

        monkeypatch.setattr(writer.requests, "delete", Mock(side_effect=requests.Timeout("del-timeout")))
        with pytest.raises(writer.CalendarWriteError):
            writer.delete_single_event("STU_EDGE", event_id="ev-del")

        monkeypatch.setattr(writer.requests, "get", Mock(return_value=_resp(404)))
        assert writer.verify_single_event("STU_EDGE", event_id="ev-gone") is None

        monkeypatch.setattr(writer.requests, "get", Mock(side_effect=requests.Timeout("ver-timeout")))
        with pytest.raises(writer.CalendarWriteError):
            writer.verify_single_event("STU_EDGE", event_id="ev-err")

        # gcal_server exception handlers & unlinked write gate
        assert gcal_server.calendar_delete_event("UNLINKED_USER", "e1", confirm=True)["status"] == "calendar_not_connected"

        monkeypatch.setattr(writer, "create_single_event", Mock(side_effect=token_vault.CalendarNotLinked()))
        assert gcal_server.calendar_create_event("STU_EDGE", "S", "2026-12-15T10:00:00Z", "2026-12-15T11:00:00Z", confirm=True)["status"] == "calendar_not_connected"

        monkeypatch.setattr(writer, "create_single_event", Mock(side_effect=token_vault.CalendarVaultError("corrupt")))
        assert gcal_server.calendar_create_event("STU_EDGE", "S", "2026-12-15T10:00:00Z", "2026-12-15T11:00:00Z", confirm=True)["error"] == "vault_error"

        monkeypatch.setattr(writer, "patch_single_event", Mock(side_effect=writer.CalendarConflictError("etag", status_code=412)))
        assert gcal_server.calendar_update_event("STU_EDGE", "e1", summary="S", confirm=True)["error"] == "etag_conflict"

        monkeypatch.setattr(writer, "delete_single_event", Mock(side_effect=requests.HTTPError("401", response=_resp(401))))
        assert gcal_server.calendar_delete_event("STU_EDGE", "e1", confirm=True)["error"] == "token_expired"

        monkeypatch.setattr(writer, "delete_single_event", Mock(side_effect=RuntimeError("unexpected")))
        assert gcal_server.calendar_delete_event("STU_EDGE", "e1", confirm=True)["error"] == "write_failed"

        # MCP client: unknown tool, missing erp_id, handler forbidden role, timeout, unexpected error
        assert cmc.execute_phase2_mcp_tool("no_such_tool", {"role": "student", "erp_id": "STU_EDGE"})["error"] == "unknown_tool"
        assert cmc.execute_phase2_mcp_tool("calendar_list_events", {"role": "student"})["error"] == "missing_erp_id"
        assert cmc.calendar_mcp_registry()["calendar_create_event"].handler({"role": "faculty", "erp_id": "FAC"})["status"] == "forbidden"

        monkeypatch.setattr(cmc, "_run", Mock(side_effect=TimeoutError("timed out")))
        assert cmc.execute_phase2_mcp_tool("calendar_list_events", {"role": "faculty", "erp_id": "FAC"}, {"start_iso": "2026-12-15T00:00:00Z", "end_iso": "2026-12-16T00:00:00Z"})["error"] == "timeout"

        monkeypatch.setattr(cmc, "_run", Mock(side_effect=RuntimeError("boom")))
        assert cmc.execute_phase2_mcp_tool("calendar_list_events", {"role": "faculty", "erp_id": "FAC"}, {"start_iso": "2026-12-15T00:00:00Z", "end_iso": "2026-12-16T00:00:00Z"})["error"] == "mcp_error"

        assert gcal_server.calendar_status("")["error"] == "missing_erp_id"
        assert gcal_server.preview_timetable_sync("")["error"] == "missing_erp_id"
        monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "false")
        assert gcal_server.calendar_status("STU_EDGE")["status"] == "unavailable"
        assert gcal_server.sync_timetable_to_calendar("STU_EDGE")["status"] == "unavailable"
        assert cmc.calendar_mcp_tools() == []


# ── test_wave5_calendar_regressions ──

def _wave_cale_regr__slot(session_type="lecture"):
    return {
        "id": "class-1", "course_code": "IT101", "course_name": "Computing",
        "day_of_week": 1, "start_time": "10:00", "end_time": "11:00", "session_type": session_type,
    }

def _response(status, data=None):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(data or {}).encode()
    return response

def _make_due(erp_id):
    with token_vault._connect() as conn:
        conn.execute("UPDATE gcal_retry_queue SET next_retry = ? WHERE erp_id = ?", ("2000-01-01T00:00:00+00:00", erp_id))

@pytest.fixture(params=["sqlite", "postgres"])
def linked_student(request, monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-01-01")
    if request.param == "postgres":
        dsn = os.environ.get("AURA_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Requires an initialized disposable Postgres database")
        monkeypatch.setenv("AUTH_DB_URL", dsn)
    else:
        monkeypatch.delenv("AUTH_DB_URL", raising=False)
    erp_id = "calendar-test-" + uuid.uuid4().hex
    token_vault.store_tokens(erp_id, "test-access", "test-refresh", "2030-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)
    yield erp_id
    token_vault.unlink_calendar(erp_id)

class TestWave5CalendarRegressions:
    def test_only_one_active_job_and_stale_worker_cannot_finish(self, linked_student):
        with ThreadPoolExecutor(max_workers=4) as pool:
            observed = list(pool.map(sync_status.acquire_job, [linked_student] * 4))
        active = [job for job in observed if job is not None]
        assert len(active) == 1
        old_job = active[0]
        assert sync_status.mark_running(old_job)
        with token_vault._connect() as conn:
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=11)
            conn.execute("UPDATE gcal_sync_jobs SET triggered_at = ? WHERE job_id = ?", (cutoff.isoformat(), old_job))
        new_job = sync_status.acquire_job(linked_student, scope="today")
        assert new_job is not None and new_job != old_job
        assert sync_status.get_job(old_job)["errors"] == ["Sync job timed out"]
        assert not sync_status.mark_completed(old_job, created=5)
        token_vault.unlink_calendar(linked_student)
        assert sync_status.get_job(new_job)["status"] == "CANCELLED"
        assert not sync_status.mark_running(new_job)
        assert not sync_status.mark_failed(new_job, ["late failure"])

    def test_vault_preferences_audit_and_unlink_round_trip(self, linked_student):
        assert token_vault.get_tokens(linked_student)["access_token"] == "test-access"
        token_vault.update_preferences(linked_student, calendar_id="classes", exam_calendar_id="exams")
        assert token_vault.get_preferences(linked_student)["exam_calendar_id"] == "exams"
        token_vault.record_synced_event(linked_student, "class-1", "event-1", "hash", calendar_id="classes")
        assert token_vault.get_synced_event_map(linked_student) == {"class-1": ("event-1", "hash")}
        audit_log.log_action(linked_student, "sync", "success", {"counts": [1, 2]})
        retry_queue.enqueue_failed_slots(linked_student, [_wave_cale_regr__slot()])
        retry_queue.enqueue_failed_slots(linked_student, [_wave_cale_regr__slot()])
        with token_vault._connect() as conn:
            queued = conn.execute("SELECT count(*) AS total FROM gcal_retry_queue WHERE erp_id = ?", (linked_student,)).fetchone()
            assert queued["total"] == 1
        token_vault.unlink_calendar(linked_student)
        assert token_vault.get_synced_event_map(linked_student) == {}
        assert not token_vault.is_linked(linked_student)
        assert audit_log.get_history(linked_student)[0]["detail"] == {"counts": [1, 2]}
        with token_vault._connect() as conn:
            assert conn.execute("SELECT 1 FROM gcal_retry_queue WHERE erp_id = ?", (linked_student,)).fetchone() is None

    def test_old_sqlite_retry_rows_are_deduplicated(self, monkeypatch, tmp_path):
        path = tmp_path / "legacy.db"
        monkeypatch.delenv("AUTH_DB_URL", raising=False)
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(path))
        conn = sqlite3.connect(path)
        with conn:
            conn.execute("""CREATE TABLE gcal_retry_queue (
                id INTEGER PRIMARY KEY, erp_id TEXT, slot_key TEXT, payload TEXT, attempt INTEGER, next_retry TEXT, last_error TEXT
            )""")
            conn.executemany(
                "INSERT INTO gcal_retry_queue VALUES (?, 'S1', 'slot', '{}', ?, CURRENT_TIMESTAMP, NULL)",
                [(1, 0), (2, 1)],
            )
        conn.close()
        with token_vault._connect() as current:
            assert [row["id"] for row in current.execute("SELECT id FROM gcal_retry_queue")] == [2]
            with pytest.raises(sqlite3.IntegrityError):
                current.execute("INSERT INTO gcal_retry_queue VALUES (3, 'S1', 'slot', '{}', 0, CURRENT_TIMESTAMP, NULL)")

    def test_retry_recreates_missing_event_and_keeps_holidays(self, linked_student, monkeypatch):
        token_vault.record_synced_event(linked_student, "class-1", "old", "hash")
        holiday = date(2028, 12, 26)
        retry_queue.enqueue_failed_slots(linked_student, [_wave_cale_regr__slot()], holidays=[holiday])
        _make_due(linked_student)
        build = Mock(return_value={"recurrence": ["example"]})
        patch = Mock(return_value=_response(404))
        post = Mock(return_value=_response(200, {"id": "replacement"}))
        monkeypatch.setattr(retry_queue, "_event_body", build)
        monkeypatch.setattr(retry_queue.requests, "patch", patch)
        monkeypatch.setattr(retry_queue.requests, "post", post)
        retry_queue._process_due_retries()
        patch.assert_called_once()
        post.assert_called_once()
        assert build.call_args.kwargs["holidays"] == [holiday]
        assert token_vault.get_synced_event_map(linked_student)["class-1"][0] == "replacement"

    def test_retry_drops_a_disconnected_calendar(self, linked_student, monkeypatch):
        retry_queue.enqueue_failed_slots(linked_student, [_wave_cale_regr__slot()])
        _make_due(linked_student)
        monkeypatch.setattr(retry_queue, "get_valid_access_token", Mock(side_effect=token_vault.CalendarNotLinked))
        retry_queue._process_due_retries()
        with token_vault._connect() as conn:
            for table in ("gcal_retry_queue", "gcal_dlq"):
                assert conn.execute(f"SELECT 1 FROM {table} WHERE erp_id = ?", (linked_student,)).fetchone() is None

    def test_writer_moves_unchanged_events_when_exam_calendar_changes(self, linked_student, monkeypatch):
        slot = _wave_cale_regr__slot("exam")
        token_vault.record_synced_event(linked_student, "class-1", "old-exam", writer.slot_hash(slot), calendar_id="previous")
        token_vault.update_preferences(linked_student, exam_calendar_id="replacement")
        delete = Mock(return_value=_response(204))
        batch = Mock(return_value={"create_class-1": {"status": 201, "body": {"id": "new-exam"}}})
        monkeypatch.setattr(writer.requests, "delete", delete)
        monkeypatch.setattr(writer, "_batch_upsert", batch)
        result = writer.sync_timetable(linked_student, [slot])
        assert (result["created"], result["removed"], result["errors"]) == (1, 1, [])
        assert delete.call_args.args[0].endswith("/calendars/previous/events/old-exam")
        assert batch.call_args.args[0][0]["url"].endswith("/calendars/replacement/events")
        assert token_vault.get_synced_event_calendars(linked_student) == {"class-1": "replacement"}

    def test_unsync_with_no_events_does_not_need_a_working_token(self, monkeypatch):
        monkeypatch.setattr(writer, "get_synced_event_map", Mock(return_value={}))
        monkeypatch.setattr(writer, "get_valid_access_token", Mock(side_effect=AssertionError))
        assert writer.unsync_all("S1") == 0

    @pytest.mark.parametrize("status", [404, 410])
    def test_unsync_forgets_events_that_google_already_removed(self, status, monkeypatch):
        monkeypatch.setattr(writer, "get_synced_event_map", Mock(return_value={"slot": ("event", "hash")}))
        monkeypatch.setattr(writer, "get_synced_event_calendars", Mock(return_value={"slot": "old-exam-calendar"}))
        monkeypatch.setattr(writer, "get_preferences", Mock(return_value={"calendar_id": "primary"}))
        monkeypatch.setattr(writer, "get_valid_access_token", Mock(return_value="test-access"))
        delete = Mock(return_value=_response(status))
        forget = Mock()
        monkeypatch.setattr(writer.requests, "delete", delete)
        monkeypatch.setattr(writer, "forget_synced_event", forget)
        assert writer.unsync_all("S1") == 1
        forget.assert_called_once_with("S1", "slot")
        assert delete.call_args.args[0].endswith("/calendars/old-exam-calendar/events/event")

    def test_batch_response_accepts_quoted_boundary_before_charset(self, monkeypatch):
        response = _response(200)
        response.headers["Content-Type"] = 'multipart/mixed; boundary="reply"; charset=utf-8'
        response._content = (
            b"--reply\r\nContent-Type: application/http\r\nContent-ID: <response-create_1>\r\n\r\n"
            b"HTTP/1.1 201 Created\r\nContent-Type: application/json\r\n\r\n{\"id\": \"event\"}\r\n--reply--\r\n"
        )
        monkeypatch.setattr(writer.requests, "post", Mock(return_value=response))
        operations = [{"method": "POST", "url": "/calendar/v3/calendars/primary/events", "body": {}, "content_id": "create_1"}]
        assert writer._batch_upsert(operations, "test-access") == {"create_1": {"status": 201, "body": {"id": "event"}}}

    def test_refresh_preserves_scope_and_cannot_restore_an_unlinked_calendar(self, linked_student, monkeypatch):
        monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "test-id")
        monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "test-secret")
        token_vault.store_tokens(linked_student, "expired", "test-refresh", "2000-01-01T00:00:00", token_vault.SCOPE_EVENTS)
        monkeypatch.setattr(client.requests, "post", Mock(return_value=_response(200, {"access_token": "fresh"})))
        assert client.get_valid_access_token(linked_student) == "fresh"
        assert token_vault.has_write_scope(linked_student)
        token_vault.unlink_calendar(linked_student)
        with pytest.raises(token_vault.CalendarNotLinked):
            client._refresh_access_token(linked_student, "test-refresh", token_vault.SCOPE_EVENTS)

    def test_scheduler_only_enqueues_students_and_preserves_lab_group(self, linked_student, monkeypatch):
        monkeypatch.setattr(scheduler, "_schedule_next", Mock())
        timetable = Mock(return_value={"timetable": [_wave_cale_regr__slot()]})
        enqueue = Mock()
        monkeypatch.setattr(service, "get_effective_timetable", timetable)
        monkeypatch.setattr(sync_job, "enqueue_sync", enqueue)
        facilities = "calendar-faculty-" + uuid.uuid4().hex
        token_vault.store_tokens(facilities, "test", "test", "2030-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)
        for erp_id in (linked_student, facilities):
            token_vault.request_timetable_sync(erp_id, full=True)

        cohort = {"current_year": 3, "current_sem": 6, "current_sec": "B", "current_lab_group": "G2", "dept": "ICT"}
        profiles = {linked_student: {**cohort, "role": "student"}, facilities: {**cohort, "role": "faculty"}}
        monkeypatch.setattr(service, "StudentBatch", lambda ids: SimpleNamespace(profile=profiles.get))
        try:
            scheduler._run_nightly_sync()
            enqueue.assert_called_once_with(linked_student, [_wave_cale_regr__slot()], scope="full", nightly=True)
            assert timetable.call_args.args[0].current_lab_group == "G2"
        finally:
            token_vault.unlink_calendar(facilities)

    def test_sync_status_route_protects_other_students_jobs(self, linked_student):
        job_id = sync_status.acquire_job(linked_student)
        student = Identity(linked_student, "student")
        assert calendar_routes.get_sync_status(student, job_id)["status"] == "PENDING"
        with pytest.raises(HTTPException) as error:
            calendar_routes.get_sync_status(Identity("different-student", "student"), job_id)
        assert error.value.status_code == 403

    def test_disabled_calendar_routes_skip_the_vault(self, monkeypatch):
        monkeypatch.setattr(calendar_routes, "calendar_sync_enabled", Mock(return_value=False))
        monkeypatch.setattr(calendar_routes, "is_linked", Mock(side_effect=AssertionError))
        app = FastAPI()
        app.include_router(calendar_routes.router)
        app.dependency_overrides[calendar_routes.require_identity] = lambda: Identity("S1", "student")
        with TestClient(app) as test:
            for suffix in ("connect", "calendars"):
                assert test.get(f"/calendar/{suffix}").status_code == 503

    def test_disconnect_unlinks_when_google_token_is_already_invalid(self, monkeypatch):
        cleanup = Mock(side_effect=requests.HTTPError("invalid_grant", response=_response(400)))
        revoke = Mock(side_effect=requests.HTTPError("invalid_grant", response=_response(400)))
        unlink = Mock()
        monkeypatch.setattr(calendar_routes, "unsync_all", cleanup)
        monkeypatch.setattr(calendar_routes, "revoke_oauth_token", revoke)
        monkeypatch.setattr(calendar_routes, "unlink_calendar", unlink)
        monkeypatch.setattr(calendar_routes, "log_action", Mock())
        assert calendar_routes.disconnect_calendar(Identity("S1", "student")) == {"status": "disconnected"}
        unlink.assert_called_once_with("S1")


def test_switch_requires_disconnect_and_stale_refresh_cannot_replace_link(linked_student):
    uid = linked_student
    expiry = "2030-01-01T00:00:00+00:00"
    token_vault.unlink_calendar(uid)
    token_vault.store_tokens(uid, "first", "r1", expiry, google_subject="one")
    token_vault.record_synced_event(uid, "class-1", "first-event", "hash")
    token_vault.store_tokens(uid, "new", "r1", expiry, refresh_only=True, prior_refresh="r1")
    token_vault.store_tokens(uid, "again", "r1", expiry, google_subject="one")
    with pytest.raises(token_vault.CalendarAccountMismatch):
        token_vault.store_tokens(uid, "second", "r2", expiry, google_subject="two")
    assert token_vault.get_synced_event_map(uid)["class-1"][0] == "first-event"
    token_vault.unlink_calendar(uid)
    token_vault.store_tokens(uid, "second", "r2", expiry, google_subject="two")
    with pytest.raises(token_vault.CalendarNotLinked):
        token_vault.store_tokens(uid, "stale", "r1", expiry, refresh_only=True, prior_refresh="r1")
    assert not token_vault.get_synced_event_map(uid)
    assert token_vault.get_tokens(uid)["access_token"] == "second"
