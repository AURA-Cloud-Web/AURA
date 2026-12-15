"""FastAPI TestClient integration + mocked end-to-end Google Calendar sync flows."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import jwt
import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
from api.app import create_app
from pipeline.google_calendar import (
    reader,
    scheduler,
    sync_job,
    timetable_sync,
    token_vault,
    writer,
)
from pipeline.timetable import directory_service, service
from pipeline.timetable.booking_schemas import DirectoryParticipant


def _sign_token(secret: str, *, erp_id: str = "202401001", role: str = "student") -> dict[str, str]:
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "erpId": erp_id,
            "role": role,
            "department": "ICT",
            "currentYear": 2,
            "currentSem": 4,
            "currentSec": "A",
            "currentLabGroup": "G1",
            "iss": INTERNAL_JWT_ISSUER,
            "aud": INTERNAL_JWT_AUDIENCE,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        secret,
        algorithm=ALGORITHM,
    )
    return {"Authorization": f"Bearer {token}"}


def _resp(status: int, payload=None, *, text: str = "", headers: dict | None = None) -> Mock:
    r = Mock(spec=requests.Response)
    r.status_code = status
    r.ok = 200 <= status < 300
    r.headers = headers or {}
    r.text = text
    r.json = Mock(return_value={} if payload is None else payload)
    if status >= 400:
        err = requests.HTTPError(f"HTTP {status}", response=r)
        r.raise_for_status = Mock(side_effect=err)
    else:
        r.raise_for_status = Mock()
    return r


def _multipart_ok(ids_by_cid: dict[str, tuple[int, dict]]) -> Mock:
    b = "batch_test_b"
    parts = []
    for cid, (code, body) in ids_by_cid.items():
        parts.append(
            f"--{b}\r\nContent-Type: application/http\r\nContent-ID: <response-{cid}>\r\n\r\n"
            f"HTTP/1.1 {code} OK\r\nContent-Type: application/json\r\n\r\n{json.dumps(body)}\r\n"
        )
    return _resp(200, headers={"Content-Type": f"multipart/mixed; boundary={b}"}, text="".join(parts) + f"--{b}--")


@pytest.fixture
def api_env(monkeypatch, tmp_path):
    secret = "test-internal-jwt-secret-key-at-least-32b"
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("AURA_WARMUP", "0")
    monkeypatch.setenv("AURA_SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("INTERNAL_JWT_SECRET", secret)
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "csec")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-12-31")
    app = create_app()
    yield app, secret
    scheduler.stop_scheduler()
    sync_job.shutdown_executor(wait=True)


def test_calendar_routes_full_e2e_lifecycle_and_security(api_env, monkeypatch):
    app, secret = api_env
    student_hdrs = _sign_token(secret, erp_id="S2024", role="student")
    other_hdrs = _sign_token(secret, erp_id="S_OTHER", role="student")
    faculty_hdrs = _sign_token(secret, erp_id="F100", role="faculty")

    expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    token_vault.store_tokens("S2024", "acc-s", "ref-s", expiry, scope=token_vault.SCOPE_EVENTS)
    token_vault.store_tokens("F100", "acc-f", "ref-f", expiry, scope=token_vault.SCOPE_READONLY)

    # Mock student timetable evolution: first 2 slots, later 1 modified + 1 removed (stale)
    slot_a = {
        "id": 1, "day_of_week": 0, "day": "Monday", "start_time": "09:00", "end_time": "10:00",
        "course_code": "IT301", "course_name": "Networks", "session_type": "lecture", "room": "LT1", "faculty_name": "Prof A",
    }
    slot_exam = {
        "id": 2, "day_of_week": 2, "day": "Wednesday", "start_time": "14:00", "end_time": "16:00",
        "course_code": "IT301E", "course_name": "Networks Exam", "session_type": "exam", "room": "Hall", "faculty_name": "Prof A",
    }
    current_slots = [slot_a, slot_exam]
    monkeypatch.setattr(service, "get_effective_timetable", lambda _ident: {"timetable": list(current_slots)})

    # Make async enqueue execute deterministically inline on submit during route test
    monkeypatch.setattr(
        sync_job,
        "_get_executor",
        lambda: Mock(submit=lambda fn, *args: fn(*args)),
    )

    with TestClient(app) as client:
        # 1. Status + preferences + exam calendar routing config
        st = client.get("/calendar/status", headers=student_hdrs)
        assert st.status_code == 200
        assert st.json()["can_sync_timetable"] is True

        pref_patch = client.patch(
            "/calendar/preferences",
            headers=student_hdrs,
            json={"sync_policy": "merge", "exam_calendar_id": "exam-cal"},
        )
        assert pref_patch.status_code == 200
        assert pref_patch.json()["preferences"]["sync_policy"] == "merge"

        # Invalid sync_policy rejected with 422
        assert client.patch("/calendar/preferences", headers=student_hdrs, json={"sync_policy": "invalid"}).status_code == 422

        # 2. Initial sync -> creates both slots (with exam routed to exam-cal)
        captured_urls = []

        def batch_create(url, headers=None, data=None, timeout=None):
            text = data.decode()
            ops_map = {}
            if "create_1" in text:
                ops_map["create_1"] = (201, {"id": "g-evt-1", "etag": '"e1"'})
            if "create_2" in text:
                assert "/calendars/exam-cal/events" in text
                ops_map["create_2"] = (201, {"id": "g-evt-2", "etag": '"e2"'})
            captured_urls.append(text)
            return _multipart_ok(ops_map)

        monkeypatch.setattr(writer.requests, "post", batch_create)
        sync_res = client.post("/calendar/timetable/sync", headers=student_hdrs, json={"scope": "full"})
        assert sync_res.status_code == 202
        job_id = sync_res.json()["job_id"]

        # Job ownership protection: another student cannot read S2024's job
        assert client.get(f"/calendar/timetable/sync/status?job_id={job_id}", headers=other_hdrs).status_code == 403

        done = client.get(f"/calendar/timetable/sync/status?job_id={job_id}", headers=student_hdrs).json()
        assert done["status"] == "COMPLETED"
        assert done["created"] == 2

        # 3. Subsequent sync with unchanged slots -> skips both (0 batch POSTs)
        monkeypatch.setattr(writer.requests, "post", Mock(side_effect=AssertionError("Unchanged slots should skip")))
        res_skip = client.post("/calendar/timetable/sync", headers=student_hdrs, json={"scope": "full"})
        assert res_skip.status_code == 202
        skip_done = client.get(f"/calendar/timetable/sync/status?job_id={res_skip.json()['job_id']}", headers=student_hdrs).json()
        assert skip_done["skipped"] == 2

        # 4. Update slot_a room & remove slot_exam -> PATCH + DELETE on exam-cal
        current_slots = [{**slot_a, "room": "LT-2"}]
        del_calls = []
        monkeypatch.setattr(writer.requests, "post", lambda url, headers=None, data=None, timeout=None: _multipart_ok({"update_1": (200, {"id": "g-evt-1", "etag": '"e1b"'})}))
        monkeypatch.setattr(writer.requests, "delete", lambda url, headers=None, timeout=None: del_calls.append(url) or _resp(204))

        res_upd = client.post("/calendar/timetable/sync", headers=student_hdrs, json={"scope": "full"})
        upd_done = client.get(f"/calendar/timetable/sync/status?job_id={res_upd.json()['job_id']}", headers=student_hdrs).json()
        assert upd_done["updated"] == 1
        assert upd_done["removed"] == 1
        assert any("/calendars/exam-cal/events/g-evt-2" in u for u in del_calls)

        # 5. GET /calendar/calendars returns clean 403 insufficient_scope without leaking raw stack/token
        monkeypatch.setattr(
            requests,
            "get",
            Mock(return_value=_resp(403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}})),
        )
        cal_list_res = client.get("/calendar/calendars", headers=student_hdrs)
        assert cal_list_res.status_code == 403
        assert cal_list_res.json()["detail"]["code"] == "insufficient_scope"

        # 6. Faculty availability authorization + sanitized upstream failures never leak raw stack strings
        import sys
        import types

        class _StubERPConnector:
            available = True

            @staticmethod
            def get_shared_courses(*_a, **_k):
                return []

            @staticmethod
            def get_btp_students(*_a, **_k):
                return []

        monkeypatch.setitem(sys.modules, "erp_connector", types.SimpleNamespace(ERPConnector=_StubERPConnector))
        monkeypatch.setattr(
            directory_service,
            "resolve_faculty",
            lambda _q, **_kw: DirectoryParticipant(erp_id="F100", role="faculty", display_name="Faculty F100", department="ICT"),
        )
        monkeypatch.setattr(reader.requests, "get", Mock(side_effect=RuntimeError("SECRET_INTERNAL_STACK")))
        monkeypatch.setattr(reader.requests, "post", Mock(side_effect=RuntimeError("SECRET_INTERNAL_STACK")))
        assert client.get("/calendar/availability/faculty/F100?date=2030-01-14", headers=student_hdrs).status_code == 403

        monkeypatch.setattr(_StubERPConnector, "get_shared_courses", Mock(return_value=["IT301"]))
        slots_res = client.get("/calendar/availability/faculty/F100?date=2030-01-14", headers=student_hdrs)
        assert slots_res.status_code == 200
        assert "SECRET_INTERNAL_STACK" not in slots_res.text

        # 7. Audit log shows sync entries; repeated disconnect is strictly idempotent
        audit = client.get("/calendar/audit", headers=student_hdrs).json()
        assert len(audit["history"]) >= 1

        monkeypatch.setattr(requests, "post", Mock(return_value=_resp(200)))
        assert client.delete("/calendar/disconnect", headers=student_hdrs).status_code == 200
        assert client.delete("/calendar/disconnect", headers=student_hdrs).status_code == 200
        # Repeated unsync after disconnect returns clean calendar_not_connected
        assert client.delete("/calendar/timetable/sync", headers=student_hdrs).json()["status"] == "calendar_not_connected"
