# Tests for GET /internal/resolve-identity.
# Verifies: secret header enforcement, domain validation, found/not-found
# behaviour. Does not need a real DB — uses a mock db_conn module.

import sys, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from datetime import datetime, timezone

import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
from fastapi import FastAPI

os.environ["INTERNAL_RESOLVE_SECRET"] = "test-resolve-secret"

# Build a minimal FastAPI app with just the identity router
from api.routes.identity_routes import router
app = FastAPI()
app.include_router(router)
client = TestClient(app)

GOOD_HEADERS = {"X-Internal-Secret": "test-resolve-secret"}
BAD_HEADERS  = {"X-Internal-Secret": "wrong-secret"}


@pytest.fixture(autouse=True)
def _academic_date(monkeypatch):
    monkeypatch.setattr("api.routes.identity_routes.now_ist", lambda: datetime(2026, 3, 1))
    monkeypatch.setenv("AURA_AUTUMN_START_MONTH", "7")
    monkeypatch.setenv("AURA_WINTER_START_MONTH", "1")


def _mock_db(rows):
    mock = MagicMock()
    mock.query.return_value = rows
    def provision(sql, params=()):
        if "INSERT INTO user_identity_map" in sql and not mock.query.return_value:
            keys = ("email", "erp_id", "role", "dept", "current_year", "current_sem", "current_sec", "faculty_initials")
            mock.query.return_value = [{**dict(zip(keys, params)), "is_active": True}]
    mock.execute.side_effect = provision
    return mock


def test_missing_secret_returns_422():
    # No header at all → FastAPI returns 422 (missing required header)
    res = client.get("/internal/resolve-identity?email=test@dau.ac.in")
    assert res.status_code == 422


def test_wrong_secret_returns_403():
    with patch("api.routes.identity_routes.db_conn", _mock_db([])):
        res = client.get("/internal/resolve-identity?email=test@dau.ac.in",
                         headers=BAD_HEADERS)
    assert res.status_code == 403


def test_disallowed_domain_returns_400():
    with patch("api.routes.identity_routes.db_conn", _mock_db([])):
        res = client.get("/internal/resolve-identity?email=test@gmail.com",
                         headers=GOOD_HEADERS)
    assert res.status_code == 400
    assert "domain" in res.json()["detail"].lower()


def test_unknown_email_returns_guest():
    with patch("api.routes.identity_routes.db_conn", _mock_db([])):
        res = client.get("/internal/resolve-identity?email=unknown@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert data["role"] == "guest"
    assert data["erp_id"] == "GUEST_UNKNOWN"


def test_valid_range_student_email_resolves():
    with patch("api.routes.identity_routes.db_conn", _mock_db([])) as mock_db, \
         patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
        res = client.get("/internal/resolve-identity?email=202401475@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert data["role"] == "student"
    assert data["erp_id"] == "202401475"
    assert data["department"] == "ICTCS"  # prog code "014" → ICTCS
    # Ensure write-through cache called db_conn.execute
    assert mock_db.execute.called
    upsert.assert_called_once_with(erp_id="202401475", dept="ICTCS")


# ---------------------------------------------------------------------------
# Branch-code parsing tests (dynamic fallback path, no DB row)
# ERP ID format: YYYY PP XXXXX  (PP = 2-digit program code at index 4:6)
# ---------------------------------------------------------------------------

def _student_dept(erp_id: str) -> str:
    """Helper: fetch dept for a fresh student login (no DB row)."""
    with patch("api.routes.identity_routes.db_conn", _mock_db([])), \
         patch("api.routes.identity_routes.upsert_student_academic_scope"):
        res = client.get(f"/internal/resolve-identity?email={erp_id}@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    return res.json()["department"]


def test_branch_code_ict():
    # prog code "01" (e.g. 202401001) → ICT
    assert _student_dept("202401001") == "ICT"


def test_branch_code_ict_cs():
    # prog code "014" (e.g. 202401401) → ICTCS
    assert _student_dept("202401401") == "ICTCS"


def test_branch_code_mnc():
    # prog code "03" (e.g. 202403001) → MnC
    assert _student_dept("202403001") == "MnC"


def test_branch_code_evd():
    # prog code "04" (e.g. 202404001) → EVD
    assert _student_dept("202404001") == "EVD"


def test_branch_code_csai():
    # prog code "05" (e.g. 202605001) → CSAI
    assert _student_dept("202605001") == "CSAI"


def test_branch_code_eceai():
    # prog code "06" (e.g. 202606001) → ECEAI
    assert _student_dept("202606001") == "ECEAI"


def test_branch_code_bsms_ds():
    # prog code "31" (e.g. 202631001) → BSMSDS
    assert _student_dept("202631001") == "BSMSDS"


def test_branch_code_bsms_it():
    # prog code "32" (e.g. 202632001) → BSMSIT
    assert _student_dept("202632001") == "BSMSIT"


def test_branch_code_mtech():
    # prog code "11" (e.g. 202411001) → MTech
    assert _student_dept("202411001") == "MTech"


def test_branch_code_mscit():
    # prog code "12" (e.g. 202412001) → MScIT
    assert _student_dept("202412001") == "MScIT"


def test_branch_code_mscds():
    # prog code "18" (e.g. 202418001) → MScDS
    assert _student_dept("202418001") == "MScDS"


def test_branch_code_phd():
    # prog code "21" (e.g. 202421001) → PhD
    assert _student_dept("202421001") == "PhD"


def test_unknown_programme_has_no_academic_scope():
    with patch("api.routes.identity_routes.db_conn", _mock_db([])) as db:
        res = client.get("/internal/resolve-identity?email=202499001@dau.ac.in", headers=GOOD_HEADERS)
    assert res.json()["department"] is None
    assert res.json()["programme_unmapped"] is True
    assert res.json()["role"] == "guest"
    db.execute.assert_not_called()


def test_out_of_range_student_email_resolves_as_guest():
    with patch("api.routes.identity_routes.db_conn", _mock_db([])) as mock_db:
        res = client.get("/internal/resolve-identity?email=202101002@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert data["role"] == "guest"
    assert data["erp_id"] == "GUEST_202101002"
    # Guests should not be cached in DB
    assert not mock_db.execute.called


def test_matching_faculty_email_resolves():
    with patch("api.routes.identity_routes.db_conn", _mock_db([])) as mock_db, \
         patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
        res = client.get("/internal/resolve-identity?email=abhishek.gupta@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert data["role"] == "faculty"
    assert data["erp_id"] == "FAC_ABHISHEK.GUPTA"
    # Resolved from server/api/faculty_initials.json (Abhishek Gupta -> AG1),
    # which is what timetable_master.faculty_name is matched against.
    assert data["faculty_initials"] == "AG1"
    assert mock_db.execute.called
    # Faculty should not get academic-scope student rows
    upsert.assert_not_called()


def test_faculty_without_initials_mapping_still_resolves():
    # A known faculty email whose prefix isn't (yet) in faculty_initials.json
    # should still log in as faculty -- just with no personal schedule until
    # the mapping is extended, rather than failing to resolve at all.
    with patch("api.routes.identity_routes.db_conn", _mock_db([])), \
         patch("api.routes.identity_routes.upsert_student_academic_scope"), \
         patch("api.routes.identity_routes.FACULTY_EMAILS", {"nomapping.faculty"}), \
         patch("api.routes.identity_routes.FACULTY_INITIALS", {}):
        res = client.get("/internal/resolve-identity?email=nomapping.faculty@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert data["role"] == "faculty"
    assert data["faculty_initials"] is None


def test_non_matching_faculty_email_resolves_as_guest():
    with patch("api.routes.identity_routes.db_conn", _mock_db([])) as mock_db:
        res = client.get("/internal/resolve-identity?email=notafaculty@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert data["role"] == "guest"
    assert data["erp_id"] == "GUEST_NOTAFACULTY"
    assert not mock_db.execute.called


def test_known_student_email_returns_identity():
    fake_row = [{"erp_id": "202301234", "role": "student", "dept": "ICT"}]
    with patch("api.routes.identity_routes.db_conn", _mock_db(fake_row)), \
         patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
        res = client.get("/internal/resolve-identity?email=parth@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert data["erp_id"]     == "202301234"
    assert data["role"]        == "student"
    assert data["department"]  == "ICT"
    upsert.assert_called_once_with(erp_id="202301234", dept="ICT")


def test_known_student_email_persists_academic_scope():
    fake_row = [{
        "erp_id": "202301234",
        "role": "student",
        "dept": "ICT",
        "full_name": "Parth Agrawal",
        "current_year": 3,
        "current_sem": 5,
        "current_sec": "A",
    }]
    with patch("api.routes.identity_routes.db_conn", _mock_db(fake_row)), \
         patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
        res = client.get("/internal/resolve-identity?email=parth@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    upsert.assert_called_once_with(erp_id="202301234", dept="ICT")


def test_known_faculty_email_returns_faculty_role():
    fake_row = [{"erp_id": "FAC001", "role": "faculty", "dept": "ICT"}]
    with patch("api.routes.identity_routes.db_conn", _mock_db(fake_row)), \
         patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
        res = client.get("/internal/resolve-identity?email=prof@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    assert res.json()["role"] == "faculty"
    upsert.assert_not_called()


def test_legacy_domain_is_rejected_before_lookup():
    with patch("api.routes.identity_routes.db_conn") as db:
        res = client.get("/internal/resolve-identity?email=user@daiict.ac.in", headers=GOOD_HEADERS)
    assert res.status_code == 400
    db.query.assert_not_called()


@pytest.mark.parametrize("code,duration", [
    ("010", 4), ("014", 4), ("030", 4), ("040", 4), ("050", 4), ("060", 4),
    ("110", 2), ("120", 2), ("180", 2), ("210", 6), ("310", 5), ("320", 5),
])
def test_final_year_and_graduation_boundary(monkeypatch, code, duration):
    from api.routes import identity_routes as routes
    from pipeline.india_time import IST
    email = f"2028{code}01@dau.ac.in"
    for month, expected_sem in [(10, duration * 2 - 1), (3, duration * 2), (7, None)]:
        year = 2028 + duration - int(month == 10)
        # In July the clock is still June 30 in UTC.
        when = datetime(year, month, 1, 0, 15, tzinfo=IST).astimezone(timezone.utc)
        monkeypatch.setattr(routes, "now_ist", lambda: when.astimezone(IST))
        inferred = routes._infer_role_and_cohort(email)
        assert inferred["current_sem"] == expected_sem
        assert inferred["role"] == ("student" if expected_sem else "guest")
        assert inferred["current_sec"] is None


# ---------------------------------------------------------------------------
# Deactivated accounts must stay deactivated.
#
# resolve-identity's dynamic-classification fallback upserts with
# is_active = TRUE and overwrites role/erp_id from the email's shape. A row that
# existed but was inactive therefore matched neither the active-row SELECT nor
# any guard, fell into the fallback, and was silently reactivated (and re-roled)
# by its next login.
# ---------------------------------------------------------------------------

def _db_with_inactive_row(inactive: bool):
    """The current resolver checks active state in one query, then re-reads inserts."""
    mock = MagicMock()
    rows = [{"erp_id": "202401475", "role": "student", "is_active": False}] if inactive else []
    mock.query.side_effect = lambda sql, params=None: list(rows)
    def execute(sql, params=None):
        if "INSERT INTO user_identity_map" in sql:
            rows.append(dict(STUDENT_ROW, is_active=True))
    mock.execute.side_effect = execute
    return mock


def test_deactivated_account_is_refused_not_reactivated():
    mock_db = _db_with_inactive_row(True)
    with patch("api.routes.identity_routes.db_conn", mock_db), \
         patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
        res = client.get("/internal/resolve-identity?email=202401475@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 403
    assert "disabled" in res.json()["detail"].lower()
    mock_db.execute.assert_not_called()   # the reactivating upsert must never run
    upsert.assert_not_called()


def test_deactivated_faculty_account_is_refused_too():
    from api.routes.identity_routes import FACULTY_EMAILS
    prefix = next(iter(FACULTY_EMAILS))
    mock_db = _db_with_inactive_row(True)
    with patch("api.routes.identity_routes.db_conn", mock_db):
        res = client.get(f"/internal/resolve-identity?email={prefix}@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 403
    mock_db.execute.assert_not_called()


def test_brand_new_user_with_no_row_at_all_is_still_created():
    """The fix must not break first-time sign-in: no row (active OR inactive)
    still goes through the dynamic fallback and is inserted."""
    mock_db = _db_with_inactive_row(False)
    with patch("api.routes.identity_routes.db_conn", mock_db), \
         patch("api.routes.identity_routes.upsert_student_academic_scope"):
        res = client.get("/internal/resolve-identity?email=202401475@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    assert res.json()["role"] == "student"
    assert mock_db.execute.called


def test_active_row_is_unaffected_and_skips_the_inactive_check():
    mock = MagicMock()
    mock.query.return_value = [{
        "erp_id": "202401475", "role": "student", "dept": "ICT", "full_name": "A B",
        "current_year": 2, "current_sem": 3, "current_sec": "A",
        "current_lab_group": None, "faculty_initials": None,
    }]
    with patch("api.routes.identity_routes.db_conn", mock), \
         patch("api.routes.identity_routes.upsert_student_academic_scope"):
        res = client.get("/internal/resolve-identity?email=202401475@dau.ac.in",
                         headers=GOOD_HEADERS)
    assert res.status_code == 200
    assert mock.query.call_count == 1      # found on the first lookup; fallback never reached


def test_inactive_check_is_case_and_whitespace_normalised_like_the_insert():
    seen = {}
    mock = MagicMock()

    def query(sql, params=None):
        seen["params"] = params
        return [{"is_active": False}]

    mock.query.side_effect = query
    with patch("api.routes.identity_routes.db_conn", mock):
        client.get("/internal/resolve-identity?email=202401475%40DAU.AC.IN", headers=GOOD_HEADERS)
    assert seen["params"] == ("202401475@dau.ac.in",)


# ---------------------------------------------------------------------------
# refresh=true: read-only re-validation of an already-signed-in session.
#
# A default resolve is a LOGIN-time call with side effects (write-through
# academic scope upserts that bump identity_version/profile_version and reset
# academic_status, create-on-miss). Used on a timer for every online user,
# that would be continuous write amplification, so refresh must write nothing.
# ---------------------------------------------------------------------------

STUDENT_ROW = {
    "erp_id": "202401475", "role": "student", "dept": "ICT", "full_name": "A B",
    "current_year": 2, "current_sem": 3, "current_sec": "A",
    "current_lab_group": None, "faculty_initials": None,
}


def _refresh_get(email="202401475@dau.ac.in"):
    return client.get(f"/internal/resolve-identity?email={email}&refresh=true", headers=GOOD_HEADERS)


def test_refresh_returns_the_active_identity_without_any_write():
    mock = MagicMock()
    mock.query.return_value = [dict(STUDENT_ROW)]
    with patch("api.routes.identity_routes.db_conn", mock), \
         patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
        res = _refresh_get()
    assert res.status_code == 200
    assert res.json()["erp_id"] == "202401475" and res.json()["role"] == "student"
    upsert.assert_not_called()            # no identity_version / profile_version bump
    mock.execute.assert_not_called()


def test_login_resolve_still_persists_scope_so_refresh_is_the_only_thing_that_changed():
    mock = MagicMock()
    mock.query.return_value = [dict(STUDENT_ROW)]
    with patch("api.routes.identity_routes.db_conn", mock), \
         patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
        res = client.get("/internal/resolve-identity?email=202401475@dau.ac.in", headers=GOOD_HEADERS)
    assert res.status_code == 200
    upsert.assert_called_once()


def test_refresh_does_not_backfill_faculty_initials():
    row = dict(STUDENT_ROW, role="faculty", erp_id="FAC9", faculty_initials=None)
    mock = MagicMock()
    mock.query.return_value = [row]
    inferred = {"faculty_initials": "XY", "current_year": None, "current_sem": None,
                "current_sec": None, "dept": None, "role": "faculty", "erp_id": "FAC9"}
    with patch("api.routes.identity_routes.db_conn", mock), \
         patch("api.routes.identity_routes._infer_role_and_cohort", return_value=inferred):
        res = _refresh_get("someone@dau.ac.in")
    assert res.status_code == 200
    assert res.json()["faculty_initials"] == "XY"   # still reported, read-only
    mock.execute.assert_not_called()                # but never written back


def test_refresh_for_a_missing_account_is_404_and_never_creates_it():
    mock = MagicMock()
    mock.query.return_value = []                    # no active row, no inactive row
    with patch("api.routes.identity_routes.db_conn", mock), \
         patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
        res = _refresh_get()
    assert res.status_code == 404
    mock.execute.assert_not_called()                # the create-on-miss upsert must not run
    upsert.assert_not_called()


def test_refresh_for_a_deactivated_account_is_404():
    mock = _db_with_inactive_row(True)
    with patch("api.routes.identity_routes.db_conn", mock):
        res = _refresh_get()
    assert res.status_code == 404
    mock.execute.assert_not_called()


def test_refresh_still_requires_the_internal_secret():
    res = client.get("/internal/resolve-identity?email=202401475@dau.ac.in&refresh=true",
                     headers=BAD_HEADERS)
    assert res.status_code == 403


def test_refresh_still_enforces_the_email_domain():
    with patch("api.routes.identity_routes.db_conn", MagicMock()):
        res = client.get("/internal/resolve-identity?email=x@gmail.com&refresh=true",
                         headers=GOOD_HEADERS)
    assert res.status_code == 400
