"""Two-factor login, against a real PostgreSQL."""
import base64
from pathlib import Path
import time
from unittest.mock import Mock

import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import two_factor
from api.routes import admin_routes, identity_routes, two_factor_routes
from db import connection
from helpers import DEFAULT_TEST_JWT_SECRET, make_auth_headers, mint_internal_jwt

STUDENT = "202401001"


def test_code_matches_the_published_example():
    # RFC 6238, appendix B: the SHA-1 row for 59 seconds, last six digits.
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert two_factor.code_at(secret, 59 // 30) == "287082"


@pytest.fixture
def clock(monkeypatch):
    now = [time.time()]
    monkeypatch.setattr(two_factor.time, "time", lambda: now[0])
    return now


@pytest.fixture
def client(postgres_db, monkeypatch, clock):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", DEFAULT_TEST_JWT_SECRET)
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", Fernet.generate_key().decode())
    migration = Path(connection.__file__).parent / "migrations/030_user_two_factor.sql"
    connection.execute(migration.read_text(encoding="utf-8"))
    app = FastAPI()
    app.include_router(two_factor_routes.router)
    return TestClient(app)


def signed_in(minutes_ago, who=STUDENT, role="student"):
    """What Next.js sends for someone who went through Google that long ago (None: not known)."""
    claims = jwt.decode(mint_internal_jwt(erp_id=who, role=role, secret=DEFAULT_TEST_JWT_SECRET),
                        options={"verify_signature": False})
    if minutes_ago is not None:
        claims["signedInAt"] = int(two_factor.time.time()) - minutes_ago * 60
    return {"Authorization": f"Bearer {jwt.encode(claims, DEFAULT_TEST_JWT_SECRET, 'HS256')}"}


def post(client, action, code=None, who=STUDENT, role="student"):
    headers = signed_in(1, who, role)
    return client.post(f"/user/two-factor/{action}", json={"code": code} if code else None, headers=headers)


def newest(secret):
    return two_factor.code_at(secret, int(two_factor.time.time()) // two_factor.STEP_SECONDS)


@pytest.fixture
def enrolled(client, clock):
    """Someone who has set it up, 30 seconds after the code that turned it on."""
    secret = post(client, "setup").json()["secret"]
    answer = post(client, "enable", newest(secret)).json()
    clock[0] += two_factor.STEP_SECONDS
    return {"secret": secret, **answer}


def test_nothing_changes_until_the_app_has_shown_a_working_code(client):
    started = post(client, "setup").json()
    assert started["uri"].startswith("otpauth://totp/AURA%3A202401001?secret=" + started["secret"])
    assert two_factor.status(STUDENT)["enabled"] is False
    assert post(client, "enable", "000000").status_code == 400
    assert post(client, "verify", newest(started["secret"])).status_code == 409

    turned_on = post(client, "enable", newest(started["secret"]))
    assert len(set(turned_on.json()["recovery_codes"])) == two_factor.RECOVERY_CODES
    assert two_factor.status(STUDENT) == {"available": True, "enabled": True, "recovery_codes_left": 10}


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr(two_factor_routes, "notify_user", lambda erp_id, **notice: sent.append((erp_id, notice["title"])))
    return sent


@pytest.mark.parametrize("minutes_ago, answer", [(1, 200), (9, 200), (11, 403), (60 * 24, 403), (None, 403)])
def test_setting_it_up_needs_a_recent_google_sign_in(client, minutes_ago, answer):
    headers = signed_in(minutes_ago)
    assert client.get("/user/two-factor", headers=headers).json()["just_signed_in"] is (answer == 200)
    assert client.post("/user/two-factor/setup", headers=headers).status_code == answer


def test_the_owner_hears_about_it(client, notices, clock):
    secret = post(client, "setup").json()["secret"]
    post(client, "enable", "000000")
    assert notices == []
    post(client, "enable", newest(secret))
    assert notices == [(STUDENT, "Two-factor login is on")]


def test_it_turns_on_even_when_the_notice_fails(client, monkeypatch):
    monkeypatch.setattr(two_factor_routes, "notify_user", Mock(side_effect=RuntimeError("no table")))
    secret = post(client, "setup").json()["secret"]
    assert post(client, "enable", newest(secret)).status_code == 200


def test_an_admin_resets_it_for_someone_locked_out(client, enrolled, notices):
    for name in ("001_auth_schema", "035_admin_changes"):
        connection.execute((Path(connection.__file__).parent / f"migrations/{name}.sql").read_text(encoding="utf-8"))
    connection.execute("""INSERT INTO user_identity_map (email, erp_id, role) VALUES
        ('202401001@dau.ac.in', %s, 'student'), ('adm1@dau.ac.in', 'ADM1', 'admin'), ('boss@dau.ac.in', 'BOSS', 'admin')""",
        (STUDENT,))
    connection.execute("""INSERT INTO role_bindings (erp_id, binding, granted_by)
        VALUES ('ADM1', 'admin_staff', 'test'), ('BOSS', 'superadmin', 'test'), ('ADM1', 'registrar', 'test')""")
    client.app.include_router(admin_routes.router)

    def reset(email, by="ADM1", role="admin"):
        return client.post("/admin/users/two-factor/reset", json={"email": email},
                           headers=make_auth_headers(erp_id=by, role=role, secret=DEFAULT_TEST_JWT_SECRET)).status_code

    assert reset("202401001@dau.ac.in", by="202401002", role="student") == 403
    assert two_factor.status(STUDENT)["enabled"]
    assert reset("202401001@dau.ac.in") == 200
    assert not two_factor.status(STUDENT)["enabled"]
    assert reset("202401001@dau.ac.in") == 404
    assert notices == [(STUDENT, "Two-factor login was reset")]
    changes = connection.query("SELECT actor, action, target FROM admin_changes")
    assert [tuple(row.values()) for row in changes] == [("ADM1", "reset two-factor login", "202401001@dau.ac.in")]

    # Another admin's only by a superadmin, and nobody's own.
    for who in ("ADM1", "BOSS"):
        secret = post(client, "setup", who=who, role="admin").json()["secret"]
        post(client, "enable", newest(secret), who=who, role="admin")
    assert reset("boss@dau.ac.in") == 403
    assert reset("boss@dau.ac.in", by="BOSS") == 400
    assert reset("adm1@dau.ac.in", by="BOSS") == 200


def test_a_code_works_once(client, enrolled):
    code = newest(enrolled["secret"])
    assert post(client, "verify", code).json() == {"enrolment": enrolled["enrolment"]}
    assert post(client, "verify", code).status_code == 400


def test_a_recovery_code_works_once_in_any_case(client, enrolled):
    code = enrolled["recovery_codes"][3]
    assert post(client, "verify", code.lower().replace("-", " ")).status_code == 200
    assert post(client, "verify", code).status_code == 400
    assert two_factor.status(STUDENT)["recovery_codes_left"] == 9


def test_five_wrong_codes_lock_out_the_right_one_too(client, enrolled):
    assert [post(client, "verify", "000000").status_code for _ in range(5)] == [400] * 4 + [429]
    assert post(client, "verify", newest(enrolled["secret"])).status_code == 429
    connection.execute("UPDATE user_two_factor SET locked_until = now() - interval '1 second'")
    assert post(client, "verify", newest(enrolled["secret"])).status_code == 200


def test_only_a_code_turns_it_off_and_only_for_its_owner(client, enrolled):
    assert post(client, "setup").status_code == 409
    assert post(client, "disable", "000000").status_code == 400
    assert post(client, "disable", newest(enrolled["secret"]), who="202401002").status_code == 409
    assert post(client, "disable", newest(enrolled["secret"])).json() == {"enabled": False}
    assert two_factor.status(STUDENT)["enabled"] is False


def test_the_table_alone_reveals_nothing(client, enrolled):
    row = str(connection.query("SELECT * FROM user_two_factor"))
    assert enrolled["secret"] not in row
    assert not any(code in row for code in enrolled["recovery_codes"])


def test_guests_and_servers_without_a_vault_key_are_refused(client, monkeypatch):
    assert post(client, "setup", role="guest").status_code == 403
    monkeypatch.delenv("LLM_KEY_VAULT_KEY")
    assert post(client, "setup").status_code == 503


def test_sign_in_is_told_which_enrolment_to_ask_for(client, enrolled, monkeypatch):
    connection.execute(
        """CREATE TABLE role_bindings (erp_id TEXT, binding TEXT, revoked BOOLEAN, expires_at TIMESTAMPTZ);
           CREATE TABLE user_identity_map AS
           SELECT %s AS email, %s AS erp_id, 'student' AS role, 'ICT' AS dept, NULL AS full_name,
                  3 AS current_year, 5 AS current_sem, 'A' AS current_sec, NULL AS current_lab_group, NULL AS cohort_term,
                  NULL AS faculty_initials, TRUE AS is_active""",
        (f"{STUDENT}@dau.ac.in", STUDENT),
    )

    def resolve():
        return identity_routes._resolve_identity(f"{STUDENT}@dau.ac.in", refresh=True)["two_factor"]

    assert resolve() == enrolled["enrolment"]
    monkeypatch.setenv("AURA_TWO_FACTOR", "false")
    assert resolve() is None
