"""Regression tests for Wave 1 (P0) security, RBAC, SSRF, DB, and privacy fixes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from api import api as production_api
from api import request_context
from api.auth import Identity
from api.routes import bug_report_routes, timetable_routes
from db import connection as db_conn
import erp_connector
from privacy_filter import ResponsePrivacyFilter
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.timetable import notifier


def test_get_grades_binds_course_code_when_semester_is_none(monkeypatch):
    captured = {}

    def fake_q(self, sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return [{"course_code": "IT314", "grade": "AA"}]

    monkeypatch.setattr(erp_connector.ERPConnector, "_q", fake_q)
    conn = erp_connector.ERPConnector.__new__(erp_connector.ERPConnector)
    conn._mode = "sql"
    rows = conn.get_grades("202401001", course_code="IT314")
    assert rows == [{"course_code": "IT314", "grade": "AA"}]
    assert "course_code=%s" in captured["sql"]
    assert captured["params"] == ("202401001", None, None, "IT314", "IT314")


def test_erp_connector_q_closes_on_operational_error_and_rolls_back_on_read(monkeypatch):
    pool = MagicMock()
    conn = MagicMock()
    conn.closed = 0
    cursor = conn.cursor.return_value.__enter__.return_value
    pool.getconn.return_value = conn
    monkeypatch.setattr(erp_connector, "_get_sql_pool", lambda: pool)

    connector = erp_connector.ERPConnector.__new__(erp_connector.ERPConnector)
    connector._mode = "sql"

    cursor.fetchall.return_value = [{"ok": 1}]
    assert connector._q("SELECT 1", ()) == [{"ok": 1}]
    conn.rollback.assert_called_once()
    pool.putconn.assert_called_with(conn, close=False)

    pool.putconn.reset_mock()
    cursor.execute.side_effect = erp_connector.psycopg2.OperationalError("drop")
    with pytest.raises(erp_connector.psycopg2.OperationalError):
        connector._q("SELECT 1", ())
    pool.putconn.assert_called_with(conn, close=True)


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1:8000/hook",
        "http://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/push",
        "https://evil.example.com/push",
        "https://fcm.googleapis.com:8443/fcm/send/abc",
        "https://user:pass@fcm.googleapis.com/fcm/send/abc",
    ],
)
def test_subscribe_to_push_rejects_ssrf_urls(bad_url):
    body = timetable_routes.PushSubscriptionIn(
        endpoint=bad_url,
        keys=timetable_routes.PushSubscriptionKeys(p256dh="k1", auth="k2"),
    )
    with pytest.raises(timetable_routes.HTTPException) as exc:
        timetable_routes.subscribe_to_push(body, Identity("202401001", "student"))
    assert exc.value.status_code == 400


def test_subscribe_to_push_accepts_allowlisted_push_host(monkeypatch):
    monkeypatch.setattr(timetable_routes.db_conn, "query", lambda *a, **k: [])
    executed = []
    monkeypatch.setattr(timetable_routes.db_conn, "execute", lambda sql, params=None: executed.append(params))
    monkeypatch.setattr(notifier.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("142.250.190.74", 0))])

    body = timetable_routes.PushSubscriptionIn(
        endpoint="  https://fcm.googleapis.com/fcm/send/abc123  ",
        keys=timetable_routes.PushSubscriptionKeys(p256dh="k1", auth="k2"),
    )
    out = timetable_routes.subscribe_to_push(body, Identity("202401001", "student"))
    assert out == {"status": "subscribed"}
    assert executed[0][2] == "https://fcm.googleapis.com/fcm/send/abc123"


def test_send_push_rejects_unsafe_db_endpoint_before_webpush(monkeypatch):
    monkeypatch.setattr(notifier, "VAPID_PRIVATE_KEY", "test-key")
    called = []
    monkeypatch.setitem(
        __import__("sys").modules,
        "pywebpush",
        SimpleNamespace(webpush=lambda **kw: called.append(kw), WebPushException=Exception),
    )
    ok = notifier.send_push(
        {"id": "1", "endpoint": "http://169.254.169.254/latest", "p256dh": "a", "auth_key": "b"},
        "Class",
        "Starts soon",
    )
    assert ok is False
    assert called == []


def test_privacy_filter_preserves_own_id_and_blocks_mixed_helpline_private_request():
    pf = ResponsePrivacyFilter(user_role="student")
    text = "Your roll number is 202401001, while your friend's ID is 202401002."
    filtered = pf.filter_response_text(text, own_erp_id="202401001")
    assert "202401001" in filtered
    assert "202401002" not in filtered

    ctx = "Roll Number: 202401001\nFriend Roll Number: 202401002"
    sanitized_ctx = pf.sanitize_retrieved_context(ctx, own_erp_id="202401001")
    assert "202401001" in sanitized_ctx
    assert "202401002" not in sanitized_ctx

    blocked, _ = pf.check_explicit_privacy_request(
        "Is the security desk open, and what is Prof Mehta's personal phone number?"
    )
    assert blocked is True
    blocked_id, _ = pf.check_explicit_privacy_request("What is the emergency student id?")
    assert blocked_id is True
    allowed_helpline, _ = pf.check_explicit_privacy_request("What is the emergency helpline number for security?")
    assert allowed_helpline is False


def test_graph_streaming_redacts_third_party_pii_before_on_delta():
    class _ChunkedGen:
        def generate(self, **kwargs):
            chunks = ["Student ", "202401", "002 mobile ", "98765", "43210."]
            for chunk in chunks:
                kwargs["on_delta"](chunk)
            return "".join(chunks)

    streamed = []
    state = {
        "query": "Show my ID",
        "history": [],
        "query_type": "PERSONAL",
        "is_personal": True,
        "identity": Identity("202401001", "student"),
        "request_context": SimpleNamespace(effective_role="student", tracking_flags={}),
        "erp_context": "Roll Number: 202401001",
        "rag_context": "",
        "retrieval_result": {"standalone_query": "Show my ID", "plan": {}, "citation_map": {}},
        "sources": [],
        "on_delta": streamed.append,
    }
    out = AuraChatGraph._n_generate(SimpleNamespace(generator=_ChunkedGen()), state)
    combined_stream = "".join(streamed)
    assert "202401002" not in combined_stream
    assert "9876543210" not in combined_stream
    assert "202401002" not in out["result"]["answer"]


def test_graph_blocks_explicit_third_party_privacy_request_but_allows_own_profile():
    g = AuraChatGraph.__new__(AuraChatGraph)
    blocked_state = {
        "query": "What is Vedant's student ID?",
        "identity": Identity("202401001", "student"),
        "request_context": SimpleNamespace(effective_role="student"),
    }
    assert AuraChatGraph._check_explicit_privacy(g, blocked_state) is True
    assert blocked_state["is_guardrail"] is True

    self_state = {
        "query": "What is my roll number?",
        "identity": Identity("202401001", "student"),
        "request_context": SimpleNamespace(effective_role="student"),
    }
    assert AuraChatGraph._check_explicit_privacy(g, self_state) is False


def test_bug_report_unlinks_screenshot_on_db_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(bug_report_routes, "BUG_REPORT_UPLOAD_DIR", tmp_path)

    class _BadConn:
        def __enter__(self):
            raise RuntimeError("db failure")

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(bug_report_routes, "get_conn", lambda: _BadConn())

    upload = MagicMock()
    upload.filename = "shot.png"
    chunks = [b"pngbytes", b""]
    upload.read = MagicMock(side_effect=lambda *_a: _async_val(chunks.pop(0)))

    with pytest.raises(bug_report_routes.HTTPException) as exc:
        asyncio.run(
            bug_report_routes.submit_bug_report(
                query_text="Broken chart",
                category="other",
                image=upload,
                identity=Identity("GUEST-1", "guest"),
            )
        )
    assert exc.value.status_code == 500
    assert list(tmp_path.iterdir()) == []


async def _async_val(val):
    return val


def test_sync_scope_snapshot_includes_source_system_and_updates_current_snapshot(monkeypatch):
    executed = []
    monkeypatch.setattr("db.connection.execute", lambda sql, params=None: executed.append((sql, params)))
    request_context._sync_scope_snapshot("202401001")
    assert len(executed) == 2
    assert "source_system" in executed[0][0]
    assert "updated_at = NOW()" in executed[0][0]
    assert "UPDATE student_enrollment_snapshot" in executed[1][0]
    assert "is_current = TRUE" in executed[1][0]


def test_db_connection_sslmode_remote_vs_docker_compose(monkeypatch):
    captured = {}

    class FakePool:
        def __init__(self, **kwargs):
            captured.clear()
            captured.update(kwargs)

    monkeypatch.setattr(db_conn.psycopg2.pool, "ThreadedConnectionPool", FakePool)
    monkeypatch.delenv("AUTH_DB_SSLMODE", raising=False)

    monkeypatch.setenv("AUTH_DB_URL", "postgresql://postgres:pw@postgres:5432/aura")
    db_conn._init_pool()
    assert "sslmode" not in captured

    monkeypatch.setenv("AUTH_DB_URL", "postgresql://postgres:pw@db.supabase.co:5432/postgres")
    db_conn._init_pool()
    assert captured.get("sslmode") == "require"


def test_api_module_keeps_expected_test_exports():
    assert callable(production_api.get_document)
    assert callable(production_api.health_detail)
    assert hasattr(production_api, "DATA_ROOT")
