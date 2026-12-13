"""Phase 2 Google Calendar reader, single-event writer, and MCP tool tests."""

from __future__ import annotations

import asyncio
import datetime
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
from cryptography.fernet import Fernet

from mcp_servers import gcal_server
from pipeline.google_calendar import CALENDAR_UNAVAILABLE, reader, token_vault, writer
from pipeline.timetable import calendar_mcp_client as cmc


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


@pytest.fixture
def isolated_vault(monkeypatch, tmp_path):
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


def _link(erp_id: str, scope: str = token_vault.SCOPE_EVENTS) -> None:
    expiry = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)).isoformat()
    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="secret-access-token",
        refresh_token="secret-refresh-token",
        token_expiry=expiry,
        scope=scope,
    )


# ── Migration sanity ─────────────────────────────────────────────────────────

def test_migration_023_defines_tables_indexes_and_grants():
    mig = Path(__file__).resolve().parents[3] / "db" / "migrations" / "023_calendar_agent_tasks.sql"
    sql = mig.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS gcal_agent_tasks" in sql
    assert "CREATE TABLE IF NOT EXISTS gcal_agent_action_receipts" in sql
    assert "confirmed_revision" in sql
    assert "confirmed_plan_hash" in sql
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON gcal_agent_tasks, gcal_agent_action_receipts TO aura_app" in sql
    assert "REVOKE ALL ON gcal_agent_tasks, gcal_agent_action_receipts FROM" in sql


# ── Reader tests ─────────────────────────────────────────────────────────────

def test_reader_unlinked_and_invalid_inputs(isolated_vault):
    start = datetime.datetime(2026, 12, 14, 0, 0)
    end = datetime.datetime(2026, 12, 15, 0, 0)

    bad_id = reader.list_events_in_range("", start, end)
    assert bad_id["status"] == "fetch_failed"

    unlinked = reader.list_events_in_range("STU_UNLINKED", start, end)
    assert unlinked["status"] == "not_connected"
    assert unlinked["events"] == []

    _link("STU_RANGE")
    bad_range = reader.list_events_in_range("STU_RANGE", end, start)
    assert bad_range["status"] == "fetch_failed"


def test_reader_vault_error_and_token_failures(isolated_vault, monkeypatch):
    _link("STU_ERR")
    start = datetime.datetime(2026, 12, 14, 0, 0, tzinfo=datetime.timezone.utc)
    end = datetime.datetime(2026, 12, 15, 0, 0, tzinfo=datetime.timezone.utc)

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
def test_reader_http_errors_never_claim_ok_or_free(
    isolated_vault, monkeypatch, status_code, payload, expected_status
):
    _link("STU_HTTP")
    start = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=datetime.timezone.utc)
    end = datetime.datetime(2026, 12, 14, 18, 0, tzinfo=datetime.timezone.utc)
    monkeypatch.setattr("pipeline.google_calendar.retry.time.sleep", lambda _s: None)
    monkeypatch.setattr(reader.requests, "get", Mock(return_value=_resp(status_code, payload)))

    res = reader.list_events_in_range("STU_HTTP", start, end)
    assert res["status"] == expected_status
    assert res["status"] != "ok"
    assert res["events"] == []
    assert "secret-access-token" not in str(res)


def test_reader_pagination_multi_calendar_and_aura_normalization(isolated_vault, monkeypatch):
    _link("STU_MULTI")
    token_vault.update_preferences("STU_MULTI", calendar_id="primary", exam_calendar_id="exam-cal")
    start = datetime.datetime(2026, 12, 14, 0, 0)
    end = datetime.datetime(2026, 12, 21, 0, 0)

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


def test_reader_partial_when_secondary_calendar_missing_or_pages_truncated(isolated_vault, monkeypatch):
    _link("STU_PARTIAL")
    token_vault.update_preferences("STU_PARTIAL", calendar_id="primary", exam_calendar_id="missing-cal")
    start = datetime.datetime(2026, 12, 14, 0, 0, tzinfo=datetime.timezone.utc)
    end = datetime.datetime(2026, 12, 15, 0, 0, tzinfo=datetime.timezone.utc)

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


# ── Writer single-event CRUD & verification tests ────────────────────────────

def test_writer_create_single_event_dedup_and_reminders(isolated_vault, monkeypatch):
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


def test_writer_patch_delete_verify_and_412_conflict(isolated_vault, monkeypatch):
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


def test_writer_blocks_faculty_readonly_scope(isolated_vault):
    _link("FAC_RO", token_vault.SCOPE_READONLY)
    with pytest.raises(writer.CalendarWriteError) as exc:
        writer.create_single_event(
            "FAC_RO",
            summary="Should block",
            start_iso="2026-12-15T10:00:00+05:30",
            end_iso="2026-12-15T11:00:00+05:30",
        )
    assert exc.value.status_code == 403


# ── MCP Server & Client tests ────────────────────────────────────────────────

def test_mcp_server_registers_all_eight_tools_and_enforces_confirm_and_scope(isolated_vault, monkeypatch):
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


def test_mcp_client_role_filtering_schema_stripping_and_phase2_dispatch(isolated_vault, monkeypatch):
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


def test_additional_reader_writer_and_mcp_error_branches(isolated_vault, monkeypatch):
    monkeypatch.setattr("pipeline.google_calendar.retry.time.sleep", lambda _s: None)
    _link("STU_EDGE", token_vault.SCOPE_EVENTS)
    start = datetime.datetime(2026, 12, 14, 9, 0)
    end = datetime.datetime(2026, 12, 14, 18, 0)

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


