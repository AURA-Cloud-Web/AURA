"""Opt-in real Google Calendar API v3 + OAuth integration smoke tests (Step 4).

Self-skips automatically unless ALL live credentials are explicitly provided:
  GOOGLE_CALENDAR_CLIENT_ID
  GOOGLE_CALENDAR_CLIENT_SECRET
  GOOGLE_CALENDAR_VAULT_KEY
  GOOGLE_CALENDAR_SEMESTER_END
  AURA_TEST_GCAL_REFRESH_TOKEN
Optional:
  AURA_TEST_GCAL_CALENDAR_ID  (defaults to 'primary')
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
import pytest
import requests

import db.connection as db_conn
from pipeline.google_calendar import client as gcal_client, reader as gcal_reader, retry_queue, token_vault, writer
from pipeline.timetable import calendar_mcp_client, context_retriever, plan_executor, plan_verifier, service as timetable_service, slot_engine, task_store
from pipeline.timetable.agent import TimetableAgent
from pipeline.timetable.planning_schemas import ActionExecutionOutcome, ActionType, PlanStatus, PlannedAction
from mcp_servers import gcal_server


_REQUIRED_LIVE_VARS = (
    "GOOGLE_CALENDAR_CLIENT_ID",
    "GOOGLE_CALENDAR_CLIENT_SECRET",
    "GOOGLE_CALENDAR_VAULT_KEY",
    "GOOGLE_CALENDAR_SEMESTER_END",
    "AURA_TEST_GCAL_REFRESH_TOKEN",
)


@pytest.mark.integration
def test_real_google_calendar_roundtrip(monkeypatch, tmp_path):
    missing = [name for name in _REQUIRED_LIVE_VARS if not os.getenv(name, "").strip()]
    if missing:
        pytest.skip(f"Live Google Calendar integration skipped; missing env vars: {', '.join(missing)}")

    refresh_token = os.environ["AURA_TEST_GCAL_REFRESH_TOKEN"].strip()
    calendar_id = os.getenv("AURA_TEST_GCAL_CALENDAR_ID", "primary").strip() or "primary"
    erp_id = f"AURA_LIVE_TEST_{uuid.uuid4().hex[:8]}"
    slot_id = int(uuid.uuid4().int % 900000) + 100000

    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "live_vault.db"))

    # Store expired access token with real refresh_token so client.get_valid_access_token exercises live refresh
    expired_at = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="expired-placeholder",
        refresh_token=refresh_token,
        token_expiry=expired_at,
        scope=token_vault.SCOPE_EVENTS,
    )
    token_vault.update_preferences(erp_id, calendar_id=calendar_id, sync_policy="merge")

    slot = {
        "id": slot_id,
        "day_of_week": 0,
        "day": "Monday",
        "start_time": "08:00",
        "end_time": "08:50",
        "course_code": f"AURATEST{slot_id % 1000}",
        "course_name": "AURA Live API Smoke Class (Safe to Delete)",
        "session_type": "lecture",
        "room": "TEST-ROOM-1",
        "faculty_name": "AURA Test",
    }

    try:
        # 1. Token refresh + initial create via /batch/calendar/v3
        create_res = writer.sync_timetable(erp_id, [slot], scope="full")
        assert not create_res["errors"], f"Unexpected live sync errors: {create_res['errors']}"
        assert create_res["created"] == 1
        assert str(slot_id) in token_vault.get_synced_event_map(erp_id)

        # 2. Duplicate CREATE prevention check against live Google privateExtendedProperty query
        access_token = gcal_client.get_valid_access_token(erp_id)
        remote_found = writer._find_managed_event_by_slot_key(
            calendar_id, str(slot_id), writer._make_headers(access_token)
        )
        assert remote_found is not None
        assert remote_found["id"] == token_vault.get_synced_event_map(erp_id)[str(slot_id)][0]

        # 3. Unchanged slot skips cleanly
        skip_res = writer.sync_timetable(erp_id, [slot], scope="full")
        assert skip_res["skipped"] == 1

        # 4. Changed room PATCHes existing event + preserves/refreshes etag
        upd_res = writer.sync_timetable(erp_id, [{**slot, "room": "TEST-ROOM-2"}], scope="full")
        assert upd_res["updated"] == 1

        # 5. Live sync_policy="merge" test: simulate student manually editing event title on Google
        event_id = token_vault.get_synced_event_map(erp_id)[str(slot_id)][0]
        hdrs = writer._make_headers(access_token)
        custom_summary = f"My Custom Study Note ({slot['course_code']})"
        remote_edit = requests.patch(
            writer._EVENTS_URL.format(cal_id=calendar_id) + f"/{event_id}",
            headers=hdrs,
            json={"summary": custom_summary},
            timeout=10,
        )
        remote_edit.raise_for_status()
        merge_res = writer.sync_timetable(erp_id, [{**slot, "room": "TEST-ROOM-MERGE"}], scope="full")
        assert merge_res["updated"] == 1
        assert merge_res["merged"] == 1
        merged_remote = writer._get_calendar_event(calendar_id, event_id, hdrs)
        assert merged_remote is not None
        assert merged_remote["summary"] == custom_summary
        assert merged_remote.get("location") == "TEST-ROOM-MERGE"

        # 6. Simulate lost local mapping -> retry_queue duplicate check recovers remote event instead of creating duplicate
        token_vault.forget_synced_event(erp_id, str(slot_id))
        retry_queue.enqueue_failed_slots(
            erp_id,
            [{**slot, "room": "TEST-ROOM-3"}],
            failed_ops=[{
                "action": "create",
                "slot_key": str(slot_id),
                "slot": {**slot, "room": "TEST-ROOM-3"},
                "target_cal": calendar_id,
                "event_id": None,
            }],
        )
        with token_vault._connect() as conn:
            conn.execute("UPDATE gcal_retry_queue SET next_retry = '2020-01-01T00:00:00+00:00'")
        retry_queue._process_due_retries()
        assert token_vault.get_synced_event_map(erp_id)[str(slot_id)][0] == event_id

        # 7. Stale cleanup removes the event completely from live calendar
        clean_res = writer.sync_timetable(erp_id, [], scope="full")
        assert clean_res["removed"] == 1
        after_delete = writer._get_calendar_event(calendar_id, event_id, hdrs)
        assert after_delete is None
        assert writer._find_managed_event_by_slot_key(calendar_id, str(slot_id), hdrs) is None

        # 8. MCP tool status check on linked user
        mcp_status = gcal_server.calendar_status(erp_id)
        assert mcp_status.get("calendar_linked") is True
    finally:
        try:
            writer.unsync_all(erp_id)
        except Exception:
            pass
        token_vault.unlink_calendar(erp_id)


def _mock_batch_http_for_writer(captured_bodies: list[str], monkeypatch):
    def fake_post(url, headers=None, data=None, **_kwargs):
        body_text = data.decode() if isinstance(data, bytes) else (data or "")
        captured_bodies.append(body_text)
        boundary = "aura_live_groq_batch"
        cids = re.findall(r"Content-ID:\s*<?([^\r\n>]+)>?", body_text)
        chunks = []
        for idx, cid in enumerate(cids):
            sub_id = cid if cid.startswith("response-") else f"response-{cid}"
            payload = {"id": f"gcal-mock-ev-{idx}", "etag": f'"etag-groq-{idx}"'}
            chunks.append(
                f"--{boundary}\r\n"
                f"Content-Type: application/http\r\n"
                f"Content-ID: <{sub_id}>\r\n\r\n"
                f"HTTP/1.1 200 OK\r\n"
                f"Content-Type: application/json\r\n\r\n"
                f"{json.dumps(payload)}\r\n"
            )
        resp = Mock(spec=requests.Response)
        resp.status_code = 200
        resp.ok = True
        resp.headers = {"Content-Type": f"multipart/mixed; boundary={boundary}; charset=UTF-8"}
        resp.text = "".join(chunks) + f"--{boundary}--"
        resp.json = Mock(return_value={})
        resp.raise_for_status = Mock()
        return resp

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(gcal_client, "get_valid_access_token", lambda _erp_id: "mock-live-access-token")


@pytest.mark.integration
def test_live_groq_agent_postgres_mcp_end_to_end(monkeypatch):
    """Exercise live Groq LLM tool calling -> TimetableAgent -> FastMCP -> Postgres 18.0."""
    groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
    pg_dsn = (os.getenv("AURA_TEST_POSTGRES_DSN") or "").strip()
    if not groq_key or "test" in groq_key.lower():
        pytest.skip("Live Groq integration skipped; real GROQ_API_KEY required")
    if not pg_dsn:
        pytest.skip("Live Postgres + Groq integration skipped; AURA_TEST_POSTGRES_DSN required")

    monkeypatch.setenv("AUTH_DB_URL", pg_dsn)
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-01-01")
    if not os.getenv("GOOGLE_CALENDAR_VAULT_KEY"):
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    calendar_mcp_client.reset_discovery_cache()

    erp_id = f"GROQLIVE{uuid.uuid4().hex[:8].upper()}"
    email = f"{erp_id.lower()}@dau.ac.in"
    sec = f"Z{uuid.uuid4().hex[:4].upper()}"
    sem_label = timetable_service.CURRENT_SEMESTER_LABEL or None

    with db_conn.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO user_identity_map
               (email, erp_id, role, dept, is_active, full_name, current_year, current_sem, current_sec, current_lab_group)
               VALUES (%s, %s, 'student', 'ICT', TRUE, 'Live Test Student', 4, 8, %s, 'G2')""",
            (email, erp_id, sec),
        )
        cur.execute(
            """INSERT INTO timetable_master
               (year, sem, sec, lab_group, semester_label, course_type, day_of_week, start_time, end_time, course_code, course_name, session_type, room, faculty_name)
               VALUES
               (4, 8, %s, NULL, %s, 'core', 0, '09:00', '10:00', 'IT401', 'Cloud Architecture', 'lecture', 'LT-3', 'Prof. Cloud'),
               (4, 8, %s, 'G1', %s, 'core', 1, '14:00', '16:00', 'IT402', 'Distributed Systems Lab G1', 'lab', 'G1-LAB-ALPHA', 'Prof. Sys'),
               (4, 8, %s, 'G2', %s, 'core', 1, '14:00', '16:00', 'IT402', 'Distributed Systems Lab G2', 'lab', 'G2-LAB-BETA', 'Prof. Sys')""",
            (sec, sem_label, sec, sem_label, sec, sem_label),
        )
        cur.execute(
            """INSERT INTO timetable_master
               (year, sem, sec, lab_group, semester_label, course_type, day_of_week, start_time, end_time, course_code, course_name, session_type, room, faculty_name)
               VALUES
               (0, 0, '', NULL, %s, 'elective', 2, '11:00', '12:00', 'EL401', 'Quantum Computing', 'lecture', 'LT-4', 'Prof. Q')
               RETURNING id""",
            (sem_label,),
        )
        elective_id = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO student_elective_selections (erp_id, master_id) VALUES (%s, %s)",
            (erp_id, elective_id),
        )

    captured_batches: list[str] = []
    _mock_batch_http_for_writer(captured_batches, monkeypatch)

    try:
        agent = TimetableAgent()
        identity = {
            "role": "student",
            "erp_id": erp_id,
            "dept": "ICT",
            "current_year": 4,
            "current_sem": 8,
            "current_sec": sec,
            "current_lab_group": "G2",
        }

        # 1. Live Groq LLM reads student timetable -> Postgres must return G2 lab (G2-LAB-BETA), not G1 (G1-LAB-ALPHA)
        read_res = agent.run(
            query="What classes and labs do I have this week? Include the room names.",
            identity=identity,
            tool_scope="personal",
        )
        assert read_res["used_tools"] is True
        answer_text = read_res["answer"].replace("\u2011", "-")
        assert "IT401" in answer_text and "G2-LAB-BETA" in answer_text
        assert "G1-LAB-ALPHA" not in answer_text

        # 2. Live Groq LLM edits only lab_group -> confirmation prompt -> "confirm" commits to Postgres
        cohort_preview = agent.run(
            query="Update my lab group to G1.",
            identity={"role": "student", "erp_id": erp_id},
            tool_scope="personal_actions",
        )
        assert cohort_preview["used_tools"] is True
        assert cohort_preview.get("action_required", {}).get("type") == "confirmation_required"
        assert cohort_preview["action_required"].get("action") == "edit_timetable"

        cohort_commit = agent.run(
            query="confirm",
            identity={"role": "student", "erp_id": erp_id},
            history=[
                {"role": "user", "content": "Update my lab group to G1."},
                {"role": "assistant", "content": cohort_preview["answer"]},
            ],
            tool_scope="personal_actions",
        )
        assert cohort_commit["used_tools"] is True
        assert cohort_commit.get("timetable_changed") is True
        rows = db_conn.query("SELECT current_lab_group FROM user_identity_map WHERE erp_id = %s", (erp_id,))
        assert rows and rows[0]["current_lab_group"] == "G1"

        # 3. Link Google Calendar in Postgres vault -> preview via live Groq LLM + FastMCP -> confirm deterministic sync
        token_vault.store_tokens(
            erp_id,
            "access-placeholder",
            "refresh-placeholder",
            "2030-01-01T00:00:00+00:00",
            token_vault.SCOPE_EVENTS,
        )
        token_vault.update_preferences(erp_id, sync_policy="merge")

        refreshed_identity = {"role": "student", "erp_id": erp_id}
        preview_res = agent.run(
            query="First show me a preview of which events would be affected before making any changes.",
            identity=refreshed_identity,
            history=[
                {"role": "user", "content": "How can I send my classes to Google Calendar?"},
                {"role": "assistant", "content": "I can preview your events before writing anything."},
            ],
            tool_scope="personal_actions",
        )
        assert preview_res["used_tools"] is True
        assert preview_res.get("action_required", {}).get("type") == "confirmation_required"
        assert preview_res["action_required"].get("event_count") == 3

        sync_res = agent.run(
            query="yes",
            identity=refreshed_identity,
            history=[{"role": "assistant", "content": preview_res["answer"]}],
            tool_scope="personal_actions",
        )
        assert sync_res["used_tools"] is True
        assert "3 created" in sync_res["answer"]
        joined_batch = "\n".join(captured_batches)
        assert "IT401" in joined_batch
        assert "EL401" in joined_batch
        assert "G1-LAB-ALPHA" in joined_batch
        assert "G2-LAB-BETA" not in joined_batch
        assert token_vault.get_synced_event_etags(erp_id)
    finally:
        token_vault.unlink_calendar(erp_id)
        with db_conn.get_conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM student_elective_selections WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM timetable_overrides WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM timetable_master WHERE course_code = 'EL401' AND year = 0 AND sem = 0")
            cur.execute("DELETE FROM timetable_master WHERE year = 4 AND sem = 8 AND sec = %s", (sec,))
            cur.execute("DELETE FROM user_identity_map WHERE erp_id = %s", (erp_id,))


@pytest.mark.integration
def test_live_groq_phase2_planning_and_execution_e2e(monkeypatch):
    """Live Groq LLM -> Phase 2 planner -> Postgres task/receipt store -> verify -> idempotent replay."""
    groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
    pg_dsn = (os.getenv("AURA_TEST_POSTGRES_DSN") or os.getenv("AUTH_DB_URL") or "").strip()
    if not groq_key or "test" in groq_key.lower():
        pytest.skip("Live Groq Phase 2 integration skipped; real GROQ_API_KEY required")
    if not pg_dsn:
        pytest.skip("Live Postgres + Groq Phase 2 integration skipped; AURA_TEST_POSTGRES_DSN or AUTH_DB_URL required")

    monkeypatch.setenv("AUTH_DB_URL", pg_dsn)
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-01-01")
    if not os.getenv("GOOGLE_CALENDAR_VAULT_KEY"):
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    calendar_mcp_client.reset_discovery_cache()

    erp_id = f"P2GROQ{uuid.uuid4().hex[:8].upper()}"
    email = f"{erp_id.lower()}@dau.ac.in"
    sec = f"P{uuid.uuid4().hex[:4].upper()}"
    sem_label = timetable_service.CURRENT_SEMESTER_LABEL or None
    thread_id = f"live-p2-{uuid.uuid4().hex[:8]}"

    with db_conn.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO user_identity_map
               (email, erp_id, role, dept, is_active, full_name, current_year, current_sem, current_sec, current_lab_group)
               VALUES (%s, %s, 'student', 'ICT', TRUE, 'Live Phase 2 Student', 3, 6, %s, 'G1')""",
            (email, erp_id, sec),
        )
        cur.execute(
            """INSERT INTO timetable_master
               (year, sem, sec, lab_group, semester_label, course_type, day_of_week, start_time, end_time, course_code, course_name, session_type, room, faculty_name)
               VALUES
               (3, 6, %s, NULL, %s, 'core', 0, '09:00', '11:00', 'CS301', 'Algorithms', 'lecture', 'LT-1', 'Prof. Algo')""",
            (sec, sem_label),
        )

    token_vault.store_tokens(
        erp_id,
        access_token="live-p2-access",
        refresh_token="live-p2-refresh",
        token_expiry="2030-01-01T00:00:00+00:00",
        scope=token_vault.SCOPE_EVENTS,
    )

    events_store: dict[str, dict] = {}
    create_calls: list[str] = []

    def _fake_list_events(target_erp: str, start_dt, end_dt) -> dict:
        evs = [dict(v) for v in events_store.values() if v.get("_erp_id") == target_erp]
        return {"status": "ok", "events": evs, "calendars_checked": ["primary"], "warnings": []}

    def _fake_create_single(
        target_erp: str,
        *,
        calendar_id: str = "primary",
        summary: str,
        start_iso: str,
        end_iso: str,
        timezone_str: str = "Asia/Kolkata",
        description: str | None = None,
        location: str | None = None,
        reminder_minutes=None,
        aura_task_id: str | None = None,
        aura_action_id: str | None = None,
        aura_kind: str = "study_session",
    ) -> dict:
        create_calls.append(f"{summary}:{aura_action_id}")
        ev_id = f"pg_ev_{len(create_calls)}"
        rec = {
            "id": ev_id,
            "_erp_id": target_erp,
            "calendar_id": calendar_id,
            "summary": summary,
            "start": start_iso,
            "end": end_iso,
            "status": "confirmed",
            "etag": f'"etag-{len(create_calls)}"',
            "htmlLink": f"https://calendar.google.com/event?eid={ev_id}",
            "aura_managed": True,
            "aura_kind": aura_kind,
        }
        events_store[ev_id] = rec
        return {
            "status": "created",
            "calendar_id": calendar_id,
            "event_id": ev_id,
            "etag": rec["etag"],
            "html_link": rec["htmlLink"],
            "summary": summary,
            "start_iso": start_iso,
            "end_iso": end_iso,
        }

    def _fake_verify_single(target_erp: str, *, calendar_id: str = "primary", event_id: str):
        ev = events_store.get(event_id)
        return dict(ev) if ev and ev.get("_erp_id") == target_erp else None

    monkeypatch.setattr(gcal_reader, "list_events_in_range", _fake_list_events)
    monkeypatch.setattr(writer, "create_single_event", _fake_create_single)
    monkeypatch.setattr(writer, "verify_single_event", _fake_verify_single)

    try:
        agent = TimetableAgent()
        identity = {
            "role": "student",
            "erp_id": erp_id,
            "dept": "ICT",
            "current_year": 3,
            "current_sem": 6,
            "current_sec": sec,
            "current_lab_group": "G1",
        }

        # 1. Live Groq LLM extracts multi-session study plan -> waiting_for_confirmation (0 external writes)
        plan_res = agent.run(
            query="Make a 2-session 1-hour Algorithms study plan over the next 5 days and add it to my Google Calendar",
            identity=identity,
            thread_id=thread_id,
            tool_scope="personal_actions",
        )
        card1 = plan_res.get("action_required") or {}
        assert card1.get("type") == "calendar_plan"
        assert card1.get("phase") == "waiting_for_confirmation", f"Unexpected card1: {card1} / {plan_res}"
        assert len(card1.get("plan_items") or []) >= 1
        assert create_calls == []

        # 2. Live Groq / modify follow-up bumps revision in Postgres and invalidates any old confirmation
        mod_res = agent.run(
            query="Make the first session 30 minutes longer",
            identity=identity,
            thread_id=thread_id,
            tool_scope="personal_actions",
            calendar_action={
                "taskId": card1["task_id"],
                "planRevision": card1["plan_revision"],
                "decision": "modify",
                "note": "Make the first session 30 minutes longer",
            },
        )
        card2 = mod_res.get("action_required") or {}
        assert card2.get("task_id") == card1["task_id"]
        assert card2.get("plan_revision") == 2
        assert card2.get("phase") == "waiting_for_confirmation"
        assert create_calls == []

        # 3. Confirm revision 2 -> plan_executor + plan_verifier -> completed in Postgres
        confirm_res = agent.run(
            query="Confirm calendar plan",
            identity=identity,
            thread_id=thread_id,
            tool_scope="personal_actions",
            calendar_action={
                "taskId": card2["task_id"],
                "planRevision": card2["plan_revision"],
                "decision": "confirm",
            },
        )
        done_card = confirm_res.get("action_required") or {}
        assert done_card.get("phase") == "completed", f"Expected completed, got: {confirm_res}"
        assert done_card.get("verification_summary", {}).get("complete") is True
        expected_writes = len(done_card.get("plan_items") or [])
        assert len(create_calls) == expected_writes

        # Verify Postgres tables captured task + idempotency receipts
        task_rows = db_conn.query(
            "SELECT status, current_revision, confirmation_status FROM gcal_agent_tasks WHERE task_id = %s AND erp_id = %s",
            (card2["task_id"], erp_id),
        )
        assert task_rows and task_rows[0]["status"] == "COMPLETED"
        assert task_rows[0]["current_revision"] == 2
        assert task_rows[0]["confirmation_status"] == "CONFIRMED"

        receipt_rows = db_conn.query(
            "SELECT idempotency_key, status, verification_status, google_event_id FROM gcal_agent_action_receipts WHERE task_id = %s AND erp_id = %s",
            (card2["task_id"], erp_id),
        )
        assert len(receipt_rows) == expected_writes
        assert all(r["status"] == "COMPLETED" and r["verification_status"] == "verified" for r in receipt_rows)

        # 4. Idempotent replay does NOT duplicate events
        replay_res = agent.run(
            query="Confirm calendar plan",
            identity=identity,
            thread_id=thread_id,
            tool_scope="personal_actions",
            calendar_action={
                "taskId": card2["task_id"],
                "planRevision": card2["plan_revision"],
                "decision": "confirm",
            },
        )
        assert len(create_calls) == expected_writes
        assert replay_res.get("action_required", {}).get("phase") == "completed"

        first_action_id = done_card["plan_items"][0]["action_id"]
        claimed, existing = task_store.claim_action_receipt(
            f"{erp_id}:{card2['task_id']}:2:{first_action_id}",
            task_id=card2["task_id"],
            erp_id=erp_id,
            action_id=first_action_id,
            action_type="create_calendar_event",
        )
        assert claimed is False and existing is not None
    finally:
        try:
            token_vault.unlink_calendar(erp_id)
        except Exception:
            pass
        with db_conn.get_conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM gcal_agent_action_receipts WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM gcal_agent_tasks WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM gcal_audit_log WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM timetable_overrides WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM timetable_master WHERE year = 3 AND sem = 6 AND sec = %s", (sec,))
            cur.execute("DELETE FROM user_identity_map WHERE erp_id = %s", (erp_id,))


@pytest.mark.integration
def test_live_google_calendar_phase2_single_event_crud_and_conflict(monkeypatch, tmp_path):
    """Live Google Calendar API v3 Phase 2 CRUD, conflict detection, etag check, and cleanup."""
    missing = [name for name in _REQUIRED_LIVE_VARS if not os.getenv(name, "").strip()]
    if missing:
        pytest.skip(f"Live Google Calendar Phase 2 skipped; missing env vars: {', '.join(missing)}")

    refresh_token = os.environ["AURA_TEST_GCAL_REFRESH_TOKEN"].strip()
    calendar_id = os.getenv("AURA_TEST_GCAL_CALENDAR_ID", "primary").strip() or "primary"
    erp_id = f"AURA_P2_LIVE_{uuid.uuid4().hex[:8]}"

    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "live_p2_vault.db"))

    expired_at = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="expired-placeholder",
        refresh_token=refresh_token,
        token_expiry=expired_at,
        scope=token_vault.SCOPE_EVENTS,
    )
    token_vault.update_preferences(erp_id, calendar_id=calendar_id, sync_policy="merge")

    ist = ZoneInfo("Asia/Kolkata")
    base_day = (datetime.now(ist) + timedelta(days=3)).date()
    start_1 = datetime.combine(base_day, datetime.min.time(), tzinfo=ist).replace(hour=18, minute=0)
    end_1 = start_1 + timedelta(hours=1)
    start_2 = start_1 + timedelta(hours=2)
    end_2 = start_2 + timedelta(hours=1)

    event_id: str | None = None
    try:
        # 1. Range reader baseline
        base_range = gcal_reader.list_events_in_range(
            erp_id,
            start_1 - timedelta(hours=2),
            end_2 + timedelta(hours=2),
            calendar_ids=[calendar_id],
        )
        assert base_range["status"] == "ok"

        # 2. Single-event creation with popup reminder
        created = writer.create_single_event(
            erp_id,
            calendar_id=calendar_id,
            summary="[AURA TEST] Phase 2 Study Session",
            start_iso=start_1.isoformat(),
            end_iso=end_1.isoformat(),
            timezone_str="Asia/Kolkata",
            description="Automated Phase 2 single-event integration smoke test (safe to delete).",
            reminder_minutes=[15],
            aura_task_id="live-p2-task",
            aura_action_id=f"live-p2-act-{uuid.uuid4().hex[:8]}",
            aura_kind="study_session",
        )
        event_id = created["event_id"]
        assert event_id

        # 3. Live range reader + slot_engine conflict detection against the created event
        after_create = gcal_reader.list_events_in_range(
            erp_id,
            start_1 - timedelta(hours=1),
            end_2 + timedelta(hours=1),
            calendar_ids=[calendar_id],
        )
        assert any(ev["id"] == event_id for ev in after_create["events"])
        ctx = context_retriever.ContextBundle(
            erp_id=erp_id,
            role="student",
            timezone="Asia/Kolkata",
            range_start_iso=(start_1 - timedelta(hours=1)).isoformat(),
            range_end_iso=(end_2 + timedelta(hours=1)).isoformat(),
            calendar_status="ok",
            calendar_complete=True,
            calendar_linked=True,
            has_write_scope=True,
            calendars_checked=[calendar_id],
            calendar_events=after_create["events"],
        )
        busy, _ = slot_engine.build_busy_intervals(ctx, start_1 - timedelta(hours=1), end_2 + timedelta(hours=1))
        conflicts = slot_engine.detect_conflicts(start_1, end_1, busy, tz_name="Asia/Kolkata")
        assert any(c.event_id == event_id for c in conflicts)

        # 4. Etag-protected reschedule + stale-etag CalendarConflictError check
        patched = writer.patch_single_event(
            erp_id,
            calendar_id=calendar_id,
            event_id=event_id,
            start_iso=start_2.isoformat(),
            end_iso=end_2.isoformat(),
            timezone_str="Asia/Kolkata",
            expected_etag=created.get("etag"),
        )
        assert patched["event_id"] == event_id

        with pytest.raises(writer.CalendarConflictError):
            writer.patch_single_event(
                erp_id,
                calendar_id=calendar_id,
                event_id=event_id,
                summary="[AURA TEST] Stale Etag Attempt",
                expected_etag='"definitely-stale-etag"',
            )

        # 5. Authoritative verification against Google Calendar API
        verified = plan_verifier.verify_action_outcome(
            PlannedAction(
                action_id="live_patch",
                action_type=ActionType.UPDATE_CALENDAR_EVENT,
                tool_name="calendar_update_event",
                description="Verify live patched study session",
                input_params={
                    "calendar_id": calendar_id,
                    "event_id": event_id,
                    "summary": "[AURA TEST] Phase 2 Study Session",
                    "start_iso": start_2.isoformat(),
                    "end_iso": end_2.isoformat(),
                },
                expected_result="Rescheduled session verified",
                verification_method="google_event_get",
            ),
            ActionExecutionOutcome(
                action_id="live_patch",
                action_type=ActionType.UPDATE_CALENDAR_EVENT,
                status=PlanStatus.COMPLETED,
                idempotency_key="live-p2-ver",
                calendar_id=calendar_id,
                google_event_id=event_id,
            ),
            {"erp_id": erp_id, "role": "student"},
        )
        assert verified.verified is True

        # 6. Delete single event + confirm absent/cancelled
        deleted = writer.delete_single_event(erp_id, calendar_id=calendar_id, event_id=event_id)
        assert deleted["event_id"] == event_id
        after_del = writer.verify_single_event(erp_id, calendar_id=calendar_id, event_id=event_id)
        assert after_del is None or after_del.get("status") == "cancelled"
        event_id = None
    finally:
        if event_id:
            try:
                writer.delete_single_event(erp_id, calendar_id=calendar_id, event_id=event_id)
            except Exception:
                pass
        try:
            token_vault.unlink_calendar(erp_id)
        except Exception:
            pass


@pytest.mark.integration
def test_real_google_calendar_phase3_goal_roundtrip(monkeypatch, tmp_path):
    """Opt-in live GCal Phase 3 goal creation -> approve write -> verify -> evaluate -> cleanup."""
    missing = [name for name in _REQUIRED_LIVE_VARS if not os.getenv(name, "").strip()]
    if missing:
        pytest.skip(f"Live Google Calendar Phase 3 integration skipped; missing env vars: {', '.join(missing)}")

    from pipeline.timetable import goal_engine, goal_store, planner_orchestrator

    refresh_token = os.environ["AURA_TEST_GCAL_REFRESH_TOKEN"].strip()
    calendar_id = os.getenv("AURA_TEST_GCAL_CALENDAR_ID", "primary").strip() or "primary"
    erp_id = f"AURA_LIVE_P3_{uuid.uuid4().hex[:8]}"

    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "live_p3_vault.db"))

    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="expired-placeholder",
        refresh_token=refresh_token,
        token_expiry=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        scope=token_vault.SCOPE_EVENTS,
    )
    token_vault.update_preferences(erp_id, calendar_id=calendar_id, sync_policy="merge")
    monkeypatch.setattr(timetable_service, "get_effective_timetable", lambda identity: {"timetable": []})
    monkeypatch.setattr(timetable_service, "list_my_changes", lambda identity: [])

    ist = ZoneInfo("Asia/Kolkata")
    now_ist = datetime.now(ist)
    deadline_iso = (now_ist + timedelta(days=3)).replace(hour=23, minute=0, second=0, microsecond=0).isoformat()
    identity = {"erp_id": erp_id, "role": "student"}
    created_goal_id = None
    try:
        goal, rev, plan = goal_engine.validate_and_create_goal(
            identity,
            {
                "title": "[AURA TEST] Phase 3 Goal Smoke",
                "target_minutes": 60,
                "constraints": {"preferred_session_minutes": 60},
                "deadline_at": deadline_iso,
                "automation_level": 1,
            },
            now_ist=now_ist,
        )
        created_goal_id = goal.goal_id
        assert rev.approval_status == "PENDING"
        assert plan.planned_actions

        approved = planner_orchestrator.run_goal_action_for_user(
            goal.goal_id,
            identity,
            "approve",
            revision=rev.revision,
        )
        assert approved["goal"]["event_refs"]
        ev_id = approved["goal"]["event_refs"][0]["google_event_id"]

        listed = gcal_reader.list_events_in_range(
            erp_id,
            now_ist - timedelta(hours=1),
            now_ist + timedelta(days=4),
            calendar_ids=[calendar_id],
        )
        assert any(ev["id"] == ev_id for ev in listed["events"])

        evaluated = planner_orchestrator.run_goal_action_for_user(goal.goal_id, identity, "evaluate")
        assert evaluated["progress"]["goal_id"] == goal.goal_id
    finally:
        if created_goal_id:
            try:
                g = goal_store.get_goal(created_goal_id, erp_id)
                for ref in (g.event_refs if g else []):
                    eid = ref.get("google_event_id")
                    if eid:
                        writer.delete_single_event(erp_id, calendar_id=calendar_id, event_id=eid)
            except Exception:
                pass
        try:
            token_vault.unlink_calendar(erp_id)
        except Exception:
            pass


@pytest.mark.integration
def test_real_groq_phase3_intent_extraction(monkeypatch):
    """Opt-in live Groq Phase 3 intent extraction smoke test."""
    groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
    if not groq_key or "test" in groq_key.lower():
        pytest.skip("Live Groq Phase 3 intent extraction skipped; real GROQ_API_KEY required")

    from pipeline.timetable import intent_extractor
    from pipeline.timetable.planning_schemas import CalendarIntentType

    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
    r_goal = intent_extractor.extract_calendar_intent(
        "Create a goal to finish 8 hours of ML revision before Friday",
        now_ist=now_ist,
        role="student",
    )
    assert r_goal.intent == CalendarIntentType.CREATE_GOAL
    assert r_goal.target_duration_minutes == 480

    r_pref = intent_extractor.extract_calendar_intent(
        "Avoid late-night study sessions after 10 PM in my scheduling preferences",
        now_ist=now_ist,
        role="student",
    )
    assert r_pref.intent == CalendarIntentType.MANAGE_PREFERENCES

    r_opt = intent_extractor.extract_calendar_intent(
        "Optimize my schedule for this week and check overloaded days",
        now_ist=now_ist,
        role="student",
    )
    assert r_opt.intent == CalendarIntentType.OPTIMIZE_SCHEDULE


@pytest.mark.integration
def test_live_groq_phase3_goal_lifecycle_and_replan_e2e(monkeypatch):
    """Live Groq LLM + PostgreSQL (024 schema) Phase 3 goal lifecycle, monitor drift replan, approve & reject E2E."""
    groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
    pg_dsn = (os.getenv("AURA_TEST_POSTGRES_DSN") or os.getenv("AUTH_DB_URL") or "").strip()
    if not groq_key or "test" in groq_key.lower():
        pytest.skip("Live Groq Phase 3 E2E skipped; real GROQ_API_KEY required")
    if not pg_dsn:
        pytest.skip("Live Postgres + Groq Phase 3 E2E skipped; AURA_TEST_POSTGRES_DSN or AUTH_DB_URL required")

    from pipeline.timetable import goal_engine, goal_monitor, goal_store, planner_orchestrator, preference_service

    monkeypatch.setenv("AUTH_DB_URL", pg_dsn)
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-01-01")
    if not os.getenv("GOOGLE_CALENDAR_VAULT_KEY"):
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    calendar_mcp_client.reset_discovery_cache()

    erp_id = f"P3GROQ{uuid.uuid4().hex[:8].upper()}"
    email = f"{erp_id.lower()}@dau.ac.in"
    sec = f"G{uuid.uuid4().hex[:4].upper()}"
    sem_label = timetable_service.CURRENT_SEMESTER_LABEL or None
    thread_id = f"live-p3-{uuid.uuid4().hex[:8]}"

    with db_conn.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO user_identity_map
               (email, erp_id, role, dept, is_active, full_name, current_year, current_sem, current_sec, current_lab_group)
               VALUES (%s, %s, 'student', 'ICT', TRUE, 'Live Phase 3 Student', 3, 6, %s, 'G1')""",
            (email, erp_id, sec),
        )
        cur.execute(
            """INSERT INTO timetable_master
               (year, sem, sec, lab_group, semester_label, course_type, day_of_week, start_time, end_time, course_code, course_name, session_type, room, faculty_name)
               VALUES
               (3, 6, %s, NULL, %s, 'core', 0, '09:00', '11:00', 'CS304', 'Operating Systems', 'lecture', 'LT-2', 'Prof. OS')""",
            (sec, sem_label),
        )

    token_vault.store_tokens(
        erp_id,
        access_token="live-p3-access",
        refresh_token="live-p3-refresh",
        token_expiry="2030-01-01T00:00:00+00:00",
        scope=token_vault.SCOPE_EVENTS,
    )

    events_store: dict[str, dict] = {
        "unrelated_lab": {
            "id": "unrelated_lab",
            "_erp_id": erp_id,
            "calendar_id": "primary",
            "summary": "Unrelated Club Meeting",
            "start": (datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=2)).replace(hour=17, minute=0, second=0, microsecond=0).isoformat(),
            "end": (datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=2)).replace(hour=18, minute=0, second=0, microsecond=0).isoformat(),
            "status": "confirmed",
        }
    }
    create_calls: list[str] = []
    delete_calls: list[str] = []

    def _fake_list_events(target_erp: str, start_dt, end_dt, *, calendar_ids=None) -> dict:
        evs = [dict(v) for v in events_store.values() if v.get("_erp_id") == target_erp and v.get("status") != "cancelled"]
        return {"status": "ok", "events": evs, "calendars_checked": ["primary"], "warnings": []}

    def _fake_create_single(
        target_erp: str,
        *,
        calendar_id: str = "primary",
        summary: str,
        start_iso: str,
        end_iso: str,
        timezone_str: str = "Asia/Kolkata",
        description: str | None = None,
        location: str | None = None,
        reminder_minutes=None,
        aura_task_id: str | None = None,
        aura_action_id: str | None = None,
        aura_kind: str = "study_session",
    ) -> dict:
        create_calls.append(f"{summary}:{aura_action_id}")
        ev_id = f"pg_p3_ev_{len(create_calls)}"
        rec = {
            "id": ev_id,
            "_erp_id": target_erp,
            "calendar_id": calendar_id,
            "summary": summary,
            "start": start_iso,
            "end": end_iso,
            "status": "confirmed",
            "etag": f'"etag-p3-{len(create_calls)}"',
            "htmlLink": f"https://calendar.google.com/event?eid={ev_id}",
            "aura_managed": True,
            "aura_kind": aura_kind,
        }
        events_store[ev_id] = rec
        return {
            "status": "created",
            "calendar_id": calendar_id,
            "event_id": ev_id,
            "etag": rec["etag"],
            "html_link": rec["htmlLink"],
            "summary": summary,
            "start_iso": start_iso,
            "end_iso": end_iso,
        }

    def _fake_delete_single(target_erp: str, *, calendar_id: str = "primary", event_id: str) -> dict:
        events_store.pop(event_id, None)
        delete_calls.append(event_id)
        return {"status": "deleted", "calendar_id": calendar_id, "event_id": event_id}

    def _fake_verify_single(target_erp: str, *, calendar_id: str = "primary", event_id: str):
        ev = events_store.get(event_id)
        return dict(ev) if ev and ev.get("_erp_id") == target_erp else None

    monkeypatch.setattr(gcal_reader, "list_events_in_range", _fake_list_events)
    monkeypatch.setattr(writer, "create_single_event", _fake_create_single)
    monkeypatch.setattr(writer, "delete_single_event", _fake_delete_single)
    monkeypatch.setattr(writer, "verify_single_event", _fake_verify_single)

    try:
        preference_service.set_automation_policy(erp_id, 1, disabled=False)
        agent = TimetableAgent()
        identity = {
            "role": "student",
            "erp_id": erp_id,
            "dept": "ICT",
            "current_year": 3,
            "current_sem": 6,
            "current_sec": sec,
            "current_lab_group": "G1",
        }

        # 1. Live Groq NL -> CREATE_GOAL (0 GCal writes until approved)
        create_res = agent.run(
            query="Create a goal to finish 2 hours of Operating Systems revision over the next 5 days",
            identity=identity,
            thread_id=thread_id,
            tool_scope="personal_actions",
        )
        card1 = create_res.get("action_required") or {}
        goal_id = card1.get("goal_id")
        assert goal_id, f"Expected goal_id in card1: {create_res}"
        assert card1.get("phase") == "approval_required"
        assert create_calls == []

        # 2. Confirm/approve initial plan -> writes to mocked GCal & syncs event_refs in PG
        approve1 = agent.run(
            query="Approve goal plan",
            identity=identity,
            thread_id=thread_id,
            tool_scope="personal_actions",
            calendar_action={
                "taskId": card1["task_id"],
                "planRevision": card1["plan_revision"],
                "decision": "approve",
                "goalId": goal_id,
                "goalRevision": card1.get("goal_revision", 1),
            },
        )
        assert approve1.get("action_required", {}).get("phase") == "completed"
        assert len(create_calls) >= 1
        goal_after_app = goal_store.get_goal(goal_id, erp_id)
        assert goal_after_app and goal_after_app.event_refs

        # 3. Inject overlapping external event on GCal & force goal evaluation due -> monitor tick replans
        first_ref = goal_after_app.event_refs[0]
        events_store["ext_conflict_live"] = {
            "id": "ext_conflict_live",
            "_erp_id": erp_id,
            "calendar_id": "primary",
            "summary": "Surprise Guest Lecture",
            "start": first_ref["start_iso"],
            "end": first_ref["end_iso"],
            "status": "confirmed",
        }
        past_eval = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        goal_store.update_goal(goal_id, erp_id, {"next_evaluation_at": past_eval, "cooldown_until": None, "last_replan_at": None})

        # Ensure single-worker run executes tick without prior redis bucket skip
        if hasattr(goal_monitor, "redis_client") and goal_monitor.redis_client is not None:
            monkeypatch.setattr(goal_monitor.redis_client, "set_if_not_exists", lambda *a, **kw: True, raising=False)
        tick_res = goal_monitor.run_monitoring_tick(batch_limit=25, now=datetime.now(timezone.utc))
        assert tick_res["processed"] >= 1

        goal_after_tick = goal_store.get_goal(goal_id, erp_id)
        assert goal_after_tick is not None
        assert goal_after_tick.current_revision >= 2

        # 4. Approve replan OR reject a pending revision cleanly (verifying Fix #1 on PG)
        revs = goal_store.list_goal_revisions(goal_id, erp_id)
        if revs and revs[0].approval_status == "PENDING":
            app2 = planner_orchestrator.run_goal_action_for_user(
                goal_id, identity, "approve", revision=goal_after_tick.current_revision
            )
            assert app2["goal"]["goal_id"] == goal_id

        # Create a fresh manual replan & test REJECT against real PG 18.0
        goal_store.update_goal(goal_id, erp_id, {"cooldown_until": None, "last_replan_at": None})
        events_store["ext_conflict_live_2"] = {
            "id": "ext_conflict_live_2",
            "_erp_id": erp_id,
            "calendar_id": "primary",
            "summary": "Extra Seminar",
            "start": goal_store.get_goal(goal_id, erp_id).event_refs[0]["start_iso"],
            "end": goal_store.get_goal(goal_id, erp_id).event_refs[0]["end_iso"],
            "status": "confirmed",
        }
        rep2 = goal_engine.replan_goal(goal_id, identity, trigger_type="manual_replan", bypass_cooldown=True)
        if rep2.replanned and rep2.revision_record and rep2.revision_record.approval_status == "PENDING":
            rej_res = planner_orchestrator.run_goal_action_for_user(
                goal_id, identity, "reject", revision=rep2.goal.current_revision, reason="Keep existing slot"
            )
            assert rej_res["goal"]["goal_id"] == goal_id
            assert rej_res["revision_record"]["approval_status"] == "rejected"

        assert "unrelated_lab" in events_store
    finally:
        try:
            token_vault.unlink_calendar(erp_id)
        except Exception:
            pass
        with db_conn.get_conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM gcal_goal_notifications WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM gcal_monitoring_jobs WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM gcal_goal_revisions WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM gcal_scheduling_goals WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM gcal_scheduling_preferences WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM gcal_agent_action_receipts WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM gcal_agent_tasks WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM gcal_audit_log WHERE erp_id = %s", (erp_id,))
            cur.execute("DELETE FROM timetable_master WHERE year = 3 AND sem = 6 AND sec = %s", (sec,))
            cur.execute("DELETE FROM user_identity_map WHERE erp_id = %s", (erp_id,))


@pytest.mark.integration
def test_live_google_calendar_phase4_freebusy_and_attendees(monkeypatch, tmp_path):
    """Live Google Calendar API v3 FreeBusy + attendee invite + cleanup smoke test."""
    missing = [name for name in _REQUIRED_LIVE_VARS if not os.getenv(name, "").strip()]
    if missing:
        pytest.skip(f"Live Google Calendar Phase 4 skipped; missing env vars: {', '.join(missing)}")

    refresh_token = os.environ["AURA_TEST_GCAL_REFRESH_TOKEN"].strip()
    calendar_id = os.getenv("AURA_TEST_GCAL_CALENDAR_ID", "primary").strip() or "primary"
    erp_id = f"AURA_LIVE_P4_{uuid.uuid4().hex[:8]}"

    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "live_p4_vault.db"))

    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="expired-placeholder",
        refresh_token=refresh_token,
        token_expiry=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        scope=token_vault.SCOPE_EVENTS,
    )

    ist = ZoneInfo("Asia/Kolkata")
    target_day = (datetime.now(ist) + timedelta(days=3)).date()
    day_start_dt = datetime.fromisoformat(f"{target_day.isoformat()}T00:00:00+05:30")
    day_end_dt = datetime.fromisoformat(f"{target_day.isoformat()}T23:59:59+05:30")
    start_iso = f"{target_day.isoformat()}T15:00:00+05:30"
    end_iso = f"{target_day.isoformat()}T15:30:00+05:30"
    start_dt = datetime.fromisoformat(start_iso)
    end_dt = datetime.fromisoformat(end_iso)
    resched_start_iso = f"{target_day.isoformat()}T15:30:00+05:30"
    resched_end_iso = f"{target_day.isoformat()}T16:00:00+05:30"
    created_id = None
    try:
        fb_norm = gcal_reader.list_free_busy_normalized(
            erp_id,
            day_start_dt,
            day_end_dt,
            calendar_ids=[calendar_id],
        )
        assert fb_norm.get("status") == "ok"
        assert fb_norm.get("completeness") == "complete"
        for span in fb_norm.get("busy") or []:
            assert set(span.keys()) <= {"start", "end", "availability_state"}
            assert span.get("availability_state") in ("free", "busy", "tentative")
            assert "summary" not in span and "title" not in span and "description" not in span

        ev_res = writer.create_single_event(
            erp_id,
            calendar_id=calendar_id,
            summary="[AURA TEST] Phase 4 Multi-User Booking (Safe to Delete)",
            start_iso=start_iso,
            end_iso=end_iso,
            attendees=[{"email": "aura-live-smoke@example.com"}],
            send_updates="none",
            aura_kind="appointment",
            aura_task_id=f"live_p4_{uuid.uuid4().hex[:8]}",
            aura_action_id=f"live_p4_act_{uuid.uuid4().hex[:8]}",
        )
        created_id = ev_res.get("event_id")
        assert created_id

        fb_after = gcal_reader.list_free_busy_normalized(
            erp_id,
            start_dt,
            end_dt,
            calendar_ids=[calendar_id],
        )
        assert fb_after.get("status") == "ok"
        assert fb_after.get("completeness") == "complete"
        after_spans = fb_after.get("busy") or []
        for span in after_spans:
            assert set(span.keys()) <= {"start", "end", "availability_state"}
            assert "summary" not in span and "title" not in span and "description" not in span
        assert any(
            span.get("availability_state") == "busy"
            and datetime.fromisoformat(span["start"]) < end_dt
            and datetime.fromisoformat(span["end"]) > start_dt
            for span in after_spans
        )

        verified = writer.verify_single_event(erp_id, calendar_id=calendar_id, event_id=created_id)
        assert verified is not None
        assert any(
            str(att.get("email") or "").lower() == "aura-live-smoke@example.com"
            for att in (verified.get("attendees") or [])
        )
        etag = verified.get("etag") or ev_res.get("etag")

        patched = writer.patch_single_event(
            erp_id,
            calendar_id=calendar_id,
            event_id=created_id,
            start_iso=resched_start_iso,
            end_iso=resched_end_iso,
            expected_etag=etag,
            send_updates="none",
        )
        assert patched.get("status") == "updated"

        deleted = writer.delete_single_event(
            erp_id,
            calendar_id=calendar_id,
            event_id=created_id,
            send_updates="none",
        )
        assert deleted.get("status") == "deleted"
        after_del = writer.verify_single_event(erp_id, calendar_id=calendar_id, event_id=created_id)
        assert after_del is None or str(after_del.get("status") or "").lower() == "cancelled"
        created_id = None
    finally:
        if created_id:
            try:
                writer.delete_single_event(erp_id, calendar_id=calendar_id, event_id=created_id, send_updates="none")
            except Exception:
                pass
        try:
            token_vault.unlink_calendar(erp_id)
        except Exception:
            pass


@pytest.mark.integration
def test_live_groq_phase4_multiuser_booking_e2e(monkeypatch):
    """Live PG 18.0 + Groq LLM Phase 4 conversational booking & lifecycle E2E test."""
    db_url = os.getenv("TEST_DATABASE_URL", "").strip()
    if not db_url:
        pytest.skip("Set TEST_DATABASE_URL to run live PostgreSQL Phase 4 E2E test.")
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if not groq_key:
        pytest.skip("Set GROQ_API_KEY to run live Groq Phase 4 E2E test.")

    from pipeline.timetable import booking_service, booking_store, directory_service, planner_orchestrator, task_store

    suffix = uuid.uuid4().hex[:6]
    stu_erp = f"P4ST_{suffix}"
    fac_erp = f"P4FC_{suffix}"
    thread_id = f"p4_live_{suffix}"
    stu_identity = {"erp_id": stu_erp, "role": "student", "dept": "ICT", "email": f"{stu_erp.lower()}@dau.ac.in", "full_name": "Live P4 Student"}
    fac_identity = {"erp_id": fac_erp, "role": "faculty", "dept": "ICT", "email": f"{fac_erp.lower()}@dau.ac.in", "full_name": f"Prof. Mehta{suffix}", "faculty_initials": f"M{suffix[:2].upper()}"}

    monkeypatch.setenv("AUTH_DB_URL", db_url)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda _i, _f: (True, "published_office_hours"))

    created_booking_id = None
    try:
        with db_conn.get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO user_identity_map (erp_id, role, email, full_name, dept)
                   VALUES (%s, 'student', %s, %s, 'ICT')
                   ON CONFLICT (erp_id) DO NOTHING""",
                (stu_erp, stu_identity["email"], stu_identity["full_name"]),
            )
            cur.execute(
                """INSERT INTO user_identity_map (erp_id, role, email, full_name, dept, faculty_initials)
                   VALUES (%s, 'faculty', %s, %s, 'ICT', %s)
                   ON CONFLICT (erp_id) DO NOTHING""",
                (fac_erp, fac_identity["email"], fac_identity["full_name"], fac_identity["faculty_initials"]),
            )

        ist = ZoneInfo("Asia/Kolkata")
        now_ist = datetime.now(ist)
        days_ahead = (2 - now_ist.weekday()) % 7 or 7
        target_wed = (now_ist + timedelta(days=days_ahead)).date()
        booking_store.replace_faculty_rules(
            fac_erp,
            [{
                "rule_kind": "recurring_office_hours",
                "day_of_week": 2,
                "start_time": "14:00",
                "end_time": "16:00",
                "slot_duration_minutes": 30,
                "location": "FB-301",
                "auto_confirm_office_hours": True,
                "is_active": True,
            }],
        )

        agent = TimetableAgent()
        r1 = agent.run(
            query=f"Arrange a meeting with Prof. Mehta{suffix} on {target_wed.isoformat()}",
            identity=stu_identity,
            thread_id=thread_id,
        )
        assert r1["used_tools"] is True and len(r1["action_required"]["alternatives"]) >= 1

        r2 = agent.run(query="2 PM", identity=stu_identity, thread_id=thread_id)
        assert r2["action_required"]["phase"] == "waiting_for_confirmation"

        r3 = agent.run(query="confirm", identity=stu_identity, thread_id=thread_id)
        assert r3["action_required"]["phase"] == "completed"
        created_booking_id = r3["action_required"].get("booking_id")
        assert created_booking_id
        created_appt = booking_service.get_booking_detail(stu_identity, created_booking_id)
        if created_appt.status.value.upper() in ("PROPOSED", "PENDING_CONFIRMATION"):
            confirmed = booking_service.confirm_booking(fac_identity, created_booking_id, sync_to_google=False)
            assert confirmed.status.value.upper() == "CONFIRMED"

        resch = booking_service.reschedule_booking(
            stu_identity,
            created_booking_id,
            new_start_at_iso=f"{target_wed.isoformat()}T15:00:00+05:30",
            new_end_at_iso=f"{target_wed.isoformat()}T15:30:00+05:30",
            reason="Live test reschedule",
            sync_to_google=False,
        )
        assert resch.status.value.upper() in ("RESCHEDULED", "CONFIRMED")
        canc = booking_service.cancel_booking(stu_identity, created_booking_id, reason="Teardown", sync_to_google=False)
        assert canc.status.value.upper() == "CANCELLED"
    finally:
        with db_conn.get_conn() as conn, conn.cursor() as cur:
            if created_booking_id:
                cur.execute("DELETE FROM gcal_notifications WHERE booking_id = %s", (created_booking_id,))
                cur.execute("DELETE FROM gcal_appointment_audit_log WHERE booking_id = %s", (created_booking_id,))
                cur.execute("DELETE FROM gcal_appointment_participants WHERE booking_id = %s", (created_booking_id,))
                cur.execute("DELETE FROM gcal_appointments WHERE booking_id = %s", (created_booking_id,))
            cur.execute("DELETE FROM gcal_faculty_availability_rules WHERE faculty_erp_id = %s", (fac_erp,))
            cur.execute("DELETE FROM gcal_agent_action_receipts WHERE erp_id IN (%s, %s)", (stu_erp, fac_erp))
            cur.execute("DELETE FROM gcal_agent_tasks WHERE erp_id IN (%s, %s)", (stu_erp, fac_erp))
            cur.execute("DELETE FROM gcal_audit_log WHERE erp_id IN (%s, %s)", (stu_erp, fac_erp))
            cur.execute("DELETE FROM user_identity_map WHERE erp_id IN (%s, %s)", (stu_erp, fac_erp))
