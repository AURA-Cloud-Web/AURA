"""Encrypted per-user key storage and the /user/llm-keys Settings endpoints."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api.auth import Identity, require_identity
from api.routes import llm_key_routes
from pipeline import user_llm_keys as vault
from pipeline.inference_router import InferenceRouter
from pipeline.rate_limiter import InMemoryQuotaStore, enforce_quota, reset_store_for_tests

GEMINI = "AIzaSyA-fake-gemini-key-0123456789abcd"
GROQ = "gsk_fakegroqkey0123456789abcdefghij"


class FakeDB:
    """Minimal stand-in for db.connection: understands the three statements the
    vault issues, and keeps rows exactly as Postgres would."""

    def __init__(self):
        self.rows: dict[tuple[str, str], dict] = {}
        self.fail = False

    def execute(self, sql, params=()):
        if self.fail:
            raise RuntimeError("db down")
        if sql.lstrip().startswith("INSERT"):
            erp, provider, cipher, hint = params
            self.rows[(erp, provider)] = {
                "provider": provider, "key_cipher": cipher, "key_hint": hint,
                "updated_at": datetime.now(timezone.utc),
            }
        elif sql.lstrip().startswith("DELETE"):
            self.rows.pop((params[0], params[1]), None)

    def query(self, sql, params=()):
        if self.fail:
            raise RuntimeError("db down")
        return [dict(r) for (erp, _), r in self.rows.items() if erp == params[0]]


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(vault, "db_conn", fake)
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", Fernet.generate_key().decode())
    for var in ("AURA_QUOTA_NO_KEY", "AURA_QUOTA_OWN_KEY", "AURA_QUOTA_UNLIMITED_ROLES"):
        monkeypatch.delenv(var, raising=False)
    llm_key_routes._attempts.clear()
    reset_store_for_tests(InMemoryQuotaStore())
    return fake


# -- vault -------------------------------------------------------------------

def test_key_is_encrypted_at_rest_and_round_trips(db):
    vault.save_key("u1", "gemini", GEMINI)
    stored = db.rows[("u1", "gemini")]
    assert GEMINI not in stored["key_cipher"] and stored["key_hint"] == GEMINI[-4:]
    keys = vault.load_keys("u1")
    assert keys.gemini == GEMINI and keys.groq is None


def test_both_providers_can_be_stored_and_saving_again_replaces(db):
    vault.save_key("u1", "gemini", GEMINI)
    vault.save_key("u1", "groq", GROQ)
    vault.save_key("u1", "gemini", GEMINI[:-4] + "ZZZZ")
    keys = vault.load_keys("u1")
    assert keys.gemini.endswith("ZZZZ") and keys.groq == GROQ and len(db.rows) == 2


def test_status_exposes_only_a_hint_never_the_key(db):
    vault.save_key("u1", "groq", GROQ)
    status = vault.get_status("u1")
    assert status["groq"]["set"] is True and status["groq"]["hint"] == GROQ[-4:]
    assert status["gemini"] == {"set": False, "hint": None, "updatedAt": None}
    assert GROQ not in repr(status)


def test_delete_removes_the_key(db):
    vault.save_key("u1", "gemini", GEMINI)
    vault.delete_key("u1", "gemini")
    assert vault.load_keys("u1") is None and not vault.get_status("u1")["gemini"]["set"]


def test_keys_are_isolated_per_user(db):
    vault.save_key("u1", "gemini", GEMINI)
    assert vault.load_keys("u2") is None


@pytest.mark.parametrize("bad", ["", "short", "has a space in the middle of a long key", "key\nwith-newline-0123456789", "k" * 600])
def test_malformed_keys_are_rejected(db, bad):
    with pytest.raises(vault.InvalidKeyFormat):
        vault.save_key("u1", "gemini", bad)
    assert not db.rows


def test_unknown_provider_is_rejected(db):
    with pytest.raises(vault.InvalidKeyFormat):
        vault.save_key("u1", "openai", GEMINI)


def test_surrounding_whitespace_is_trimmed(db):
    vault.save_key("u1", "gemini", f"  {GEMINI}\n")
    assert vault.load_keys("u1").gemini == GEMINI


def test_saving_requires_a_vault_key(db, monkeypatch):
    monkeypatch.delenv("LLM_KEY_VAULT_KEY")
    assert vault.vault_configured() is False
    with pytest.raises(vault.VaultNotConfigured):
        vault.save_key("u1", "gemini", GEMINI)


def test_invalid_vault_key_is_treated_as_not_configured(db, monkeypatch):
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", "not-a-fernet-key")
    assert vault.vault_configured() is False


def test_vault_key_rotation_keeps_old_keys_readable(db, monkeypatch):
    old = Fernet.generate_key().decode()
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", old)
    vault.save_key("u1", "gemini", GEMINI)
    new = Fernet.generate_key().decode()
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", f"{new},{old}")
    assert vault.load_keys("u1").gemini == GEMINI
    vault.save_key("u1", "gemini", GEMINI)  # re-encrypts under the new key
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", new)
    assert vault.load_keys("u1").gemini == GEMINI


def test_load_distinguishes_unavailable_keys_from_an_empty_vault(db, monkeypatch):
    vault.save_key("u1", "gemini", GEMINI)
    db.fail = True
    assert vault.load_keys("u1").load_failed      # database down
    db.fail = False
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", Fernet.generate_key().decode())
    assert vault.load_keys("u1").load_failed      # key no longer decrypts
    monkeypatch.delenv("LLM_KEY_VAULT_KEY")
    assert vault.load_keys("u1").load_failed      # vault unconfigured
    assert vault.load_keys(None) is None and vault.load_keys("") is None


def test_one_undecryptable_key_does_not_hide_the_other(db, monkeypatch):
    vault.save_key("u1", "gemini", GEMINI)
    vault.save_key("u1", "groq", GROQ)
    db.rows[("u1", "gemini")]["key_cipher"] = "garbage"
    keys = vault.load_keys("u1")
    assert keys.gemini is None and keys.groq == GROQ


# -- HTTP endpoints ----------------------------------------------------------

def _client(role="student", erp="u1"):
    app = FastAPI()
    app.include_router(llm_key_routes.router)
    app.dependency_overrides[require_identity] = lambda: Identity(erp_id=erp, role=role, email=f"{erp}@dau.ac.in")
    return TestClient(app)


@pytest.fixture
def provider_says(monkeypatch):
    """Control what the provider answers when a key is verified."""
    state = {"result": (True, "Key accepted."), "calls": []}

    def fake(provider, key, timeout=8.0):
        state["calls"].append((provider, key))
        return state["result"]

    monkeypatch.setattr(InferenceRouter, "validate_key", staticmethod(fake))
    return state


def test_get_lists_status_and_capabilities(db, provider_says):
    out = _client().get("/user/llm-keys").json()
    assert out["keys"]["gemini"]["set"] is False and out["storageReady"] is True
    assert "platformFallback" in out


def test_put_verifies_encrypts_and_returns_status_without_the_key(db, provider_says):
    res = _client().put("/user/llm-keys/gemini", json={"apiKey": GEMINI})
    assert res.status_code == 200
    body = res.json()
    assert body["verified"] is True and body["keys"]["gemini"] == {
        "set": True, "hint": GEMINI[-4:], "updatedAt": body["keys"]["gemini"]["updatedAt"]}
    assert GEMINI not in res.text
    assert provider_says["calls"] == [("gemini", GEMINI)]
    assert vault.load_keys("u1").gemini == GEMINI


def test_put_rejects_a_key_the_provider_refuses_and_stores_nothing(db, provider_says):
    provider_says["result"] = (False, "The provider rejected this key.")
    res = _client().put("/user/llm-keys/groq", json={"apiKey": GROQ})
    assert res.status_code == 422 and not db.rows


def test_put_saves_but_flags_unverified_when_the_provider_is_unreachable(db, provider_says):
    provider_says["result"] = (None, "Could not reach the provider to verify the key.")
    body = _client().put("/user/llm-keys/groq", json={"apiKey": GROQ}).json()
    assert body["verified"] is False and body["keys"]["groq"]["set"] is True


def test_put_rejects_malformed_keys_before_calling_the_provider(db, provider_says):
    res = _client().put("/user/llm-keys/gemini", json={"apiKey": "has spaces in it, definitely not a key"})
    assert res.status_code == 422 and provider_says["calls"] == []


def test_put_returns_503_when_the_server_cannot_store_keys(db, provider_says, monkeypatch):
    monkeypatch.delenv("LLM_KEY_VAULT_KEY")
    assert _client().put("/user/llm-keys/gemini", json={"apiKey": GEMINI}).status_code == 503
    assert _client().get("/user/llm-keys").json()["storageReady"] is False


def test_unknown_provider_is_404(db, provider_says):
    assert _client().put("/user/llm-keys/openai", json={"apiKey": GEMINI}).status_code == 404
    assert _client().delete("/user/llm-keys/openai").status_code == 404


def test_guests_cannot_save_or_list_keys(db, provider_says):
    guest = _client(role="guest", erp="GUEST-anon-1")
    assert guest.get("/user/llm-keys").status_code == 403
    assert guest.put("/user/llm-keys/gemini", json={"apiKey": GEMINI}).status_code == 403
    assert guest.delete("/user/llm-keys/gemini").status_code == 403


def test_delete_removes_the_key_and_is_idempotent(db, provider_says):
    c = _client()
    c.put("/user/llm-keys/gemini", json={"apiKey": GEMINI})
    assert c.delete("/user/llm-keys/gemini").json()["keys"]["gemini"]["set"] is False
    assert c.delete("/user/llm-keys/gemini").status_code == 200


def test_key_checking_is_rate_limited_per_user(db, provider_says):
    c = _client()
    for _ in range(10):
        assert c.put("/user/llm-keys/gemini", json={"apiKey": GEMINI}).status_code == 200
    blocked = c.put("/user/llm-keys/gemini", json={"apiKey": GEMINI})
    assert blocked.status_code == 429 and "Retry-After" in blocked.headers
    assert _client(erp="someone-else").put("/user/llm-keys/gemini", json={"apiKey": GEMINI}).status_code == 200


def test_users_only_see_and_change_their_own_keys(db, provider_says):
    _client(erp="alice").put("/user/llm-keys/gemini", json={"apiKey": GEMINI})
    assert _client(erp="bob").get("/user/llm-keys").json()["keys"]["gemini"]["set"] is False
    _client(erp="bob").delete("/user/llm-keys/gemini")
    assert vault.load_keys("alice").gemini == GEMINI


# -- quota in the Settings payload -------------------------------------------

def test_status_reports_the_no_key_limit_and_what_is_left(db, provider_says):
    enforce_quota("u1@dau.ac.in", "student")
    quota = _client().get("/user/llm-keys").json()["quota"]
    assert quota == {"limit": 3, "remaining": 2, "ownKey": False, "limits": {"noKey": 3, "ownKey": 20}}


def test_saving_a_key_raises_the_reported_limit_without_resetting_usage(db, provider_says):
    for _ in range(3):
        enforce_quota("u1@dau.ac.in", "student")
    c = _client()
    assert c.get("/user/llm-keys").json()["quota"]["remaining"] == 0
    quota = c.put("/user/llm-keys/gemini", json={"apiKey": GEMINI}).json()["quota"]
    assert (quota["limit"], quota["remaining"], quota["ownKey"]) == (20, 17, True)
    after = c.delete("/user/llm-keys/gemini").json()["quota"]
    assert (after["limit"], after["remaining"], after["ownKey"]) == (3, 0, False)


def test_quota_uses_the_same_bucket_chat_charges(db, provider_says):
    # chat_routes keys signed-in users by email, so the Settings number must too.
    enforce_quota("u1@dau.ac.in", "student")
    assert _client(erp="u1").get("/user/llm-keys").json()["quota"]["remaining"] == 2
    assert _client(erp="u2").get("/user/llm-keys").json()["quota"]["remaining"] == 3


def test_a_quota_failure_does_not_break_the_key_list(db, provider_says, monkeypatch):
    monkeypatch.setattr(llm_key_routes, "peek_remaining", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("redis down")))
    out = _client().get("/user/llm-keys").json()
    assert out["quota"] is None and out["keys"]["gemini"]["set"] is False
