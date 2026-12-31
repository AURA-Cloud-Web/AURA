"""Searching and moving bug reports, on a real database."""
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import bug_report_routes
from db import connection
from db.connection import get_conn
from helpers import make_auth_headers

SECRET = "test-internal-secret-for-bug-report-search"
MIGRATIONS = Path(connection.__file__).parent / "migrations"
LIST, MOVE = "/bug-report/admin/list", "/bug-report/admin/move"


def headers(erp_id="ADMIN001", role="admin"):
    return make_auth_headers(erp_id=erp_id, role=role, secret=SECRET)


@pytest.fixture
def client(postgres_db, monkeypatch):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", SECRET)
    monkeypatch.setattr(
        "access_control._fetch_bindings", lambda erp_id, db: {"admin_staff"} if erp_id == "ADMIN001" else set(),
    )
    connection.execute("CREATE TABLE user_identity_map (erp_id TEXT PRIMARY KEY)")
    for name in ("009_bug_reports.sql", "012_bug_reports_admin.sql"):
        connection.execute((MIGRATIONS / name).read_text(encoding="utf-8"))
    app = FastAPI()
    app.include_router(bug_report_routes.router)
    return TestClient(app)


@pytest.fixture
def ids(client):
    rows = [
        ("202401001", "student", "The timetable is empty", "timetable", "open", 0),
        ("202401002", "student", "Loading stuck at 100%", "performance", "open", 3),
        ("202401003", "student", "Loading stuck at 100 or so", "performance", "open", 40),
        ("FAC001", "faculty", "Calendar shows C:\\temp", "calendar", "resolved", 3),
    ]
    with get_conn() as conn, conn.cursor() as cur:
        made = []
        for erp_id, role, text, category, status, age in rows:
            cur.execute("INSERT INTO user_identity_map VALUES (%s)", (erp_id,))
            cur.execute(
                """INSERT INTO bug_reports (erp_id, role, query_text, category, status, created_at, resolved_by)
                   VALUES (%s, %s, %s, %s, %s, now() - make_interval(days => %s), %s) RETURNING id""",
                (erp_id, role, text, category, status, age, "ADMIN009" if status == "resolved" else None),
            )
            made.append(cur.fetchone()["id"])
    return made


def found(client, **params):
    body = client.get(LIST, params=params, headers=headers()).json()
    assert body["total"] == len(body["reports"])
    return {r["id"] for r in body["reports"]}


def test_search_and_filters(client, ids):
    timetable, percent, old, faculty = ids
    assert found(client, q="TIMETABLE") == {timetable}
    assert found(client, q="202401") == {timetable, percent, old}
    assert found(client, q="  ") == set(ids)
    assert found(client, role="faculty") == {faculty}
    assert found(client, days=7) == {timetable, percent, faculty}
    assert found(client, days=7, status="open", q="loading") == {percent}


def test_wildcards_are_plain_letters(client, ids):
    _, percent, _, faculty = ids
    assert found(client, q="100%") == {percent}
    assert found(client, q="_") == set()
    assert found(client, q="C:\\t") == {faculty}


@pytest.mark.parametrize("params", [{"days": 0}, {"q": "x" * 201}])
def test_bad_filters_are_refused(client, params):
    assert client.get(LIST, params=params, headers=headers()).status_code == 422


def test_move_several_at_once(client, ids):
    timetable, percent, old, faculty = ids
    moved = client.post(
        MOVE, json={"ids": [timetable, percent, faculty, 999999999], "status": "resolved"}, headers=headers())
    assert moved.json() == {"moved": sorted([timetable, percent])}
    by_id = {r["id"]: r for r in client.get(LIST, headers=headers()).json()["reports"]}
    assert by_id[timetable]["resolved_by"] == "ADMIN001" and by_id[timetable]["resolved_at"]
    assert by_id[faculty]["resolved_by"] == "ADMIN009"  # resolved earlier, by someone else
    assert by_id[old]["status"] == "open"

    client.post(MOVE, json={"ids": [timetable], "status": "open"}, headers=headers())
    back = next(r for r in client.get(LIST, headers=headers()).json()["reports"] if r["id"] == timetable)
    assert (back["status"], back["resolved_by"], back["resolved_at"]) == ("open", None, None)


def test_a_report_waits_for_the_database_in_a_thread_of_its_own(client, monkeypatch):
    seen = {}
    monkeypatch.setattr(bug_report_routes, "get_conn", lambda: seen.update(report=threading.get_ident()) or get_conn())

    @client.app.get("/loop")
    async def loop():
        seen["loop"] = threading.get_ident()

    connection.execute("INSERT INTO user_identity_map VALUES ('202401009')")
    with client:
        client.get("/loop")
        sent = client.post("/bug-report", data={"query_text": "The page is empty"}, headers=headers("202401009", "student"))
    assert sent.status_code == 200, sent.text
    assert seen["report"] != seen["loop"]


def test_only_admins_and_only_sensible_requests(client, ids):
    body = {"ids": ids[:1], "status": "resolved"}
    assert client.post(MOVE, json=body, headers=headers("202401001", "student")).status_code == 403
    assert client.post(MOVE, json=body).status_code == 401
    for bad in ({"ids": [], "status": "open"}, {"ids": list(range(101)), "status": "open"}, {"ids": [1], "status": "gone"}):
        assert client.post(MOVE, json=bad, headers=headers()).status_code == 422
