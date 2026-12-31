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
    assert quota == {"limit": 3, "remaining": 2, "ownKey": False, "limits": {"noKey": 3, "ownKey": 20, "nextKey": 20}}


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


# -- multi-key entries, daily token budget & usage tracking ------------------

class MultiKeyFakeDB(FakeDB):
    """Fake DB supporting both user_llm_keys and user_llm_key_entries."""

    supports_key_entries = True

    def __init__(self):
        super().__init__()
        self.entries: dict[str, dict] = {}

    def execute(self, sql, params=()):
        if self.fail:
            raise RuntimeError("db down")
        s = " ".join(sql.split())
        if "INTO user_llm_key_entries" in s:
            if len(params) == 8:
                entry_id, erp, provider, label, cipher, hint, priority, limit_val = params
            elif len(params) == 7:
                entry_id, erp, provider, label, cipher, hint, limit_val = params
                priority = 0
            else:
                entry_id, erp, provider, label, cipher, hint = params
                priority, limit_val = 0, None
            now = datetime.now(timezone.utc)
            self.entries[entry_id] = {
                "id": entry_id, "erp_id": erp, "provider": provider,
                "label": label, "key_cipher": cipher, "key_hint": hint,
                "is_active": True, "priority": priority,
                "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                "request_count": 0, "today_tokens": 0, "today_requests": 0,
                "today_date": now.date(), "daily_token_limit": limit_val,
                "last_used_at": None, "last_error": None,
                "created_at": now, "updated_at": now,
            }
        elif s.startswith("UPDATE user_llm_key_entries SET priority = priority + 1"):
            erp, provider, keep_id = params
            for row in self.entries.values():
                if row["erp_id"] == erp and row["provider"] == provider and row["id"] != keep_id:
                    row["priority"] += 1
        elif s.startswith("UPDATE user_llm_key_entries SET priority = 0, is_active = TRUE"):
            key_id, erp = params
            if key_id in self.entries and self.entries[key_id]["erp_id"] == erp:
                self.entries[key_id]["priority"] = 0
                self.entries[key_id]["is_active"] = True
        elif s.startswith("UPDATE user_llm_key_entries SET prompt_tokens"):
            p_tok, c_tok, t_tok, _, _, key_id = params
            if key_id in self.entries:
                row = self.entries[key_id]
                today = datetime.now(timezone.utc).date()
                row["prompt_tokens"] += p_tok
                row["completion_tokens"] += c_tok
                row["total_tokens"] += t_tok
                row["request_count"] += 1
                row["today_tokens"] = (row["today_tokens"] + t_tok) if row["today_date"] == today else t_tok
                row["today_requests"] = (row["today_requests"] + 1) if row["today_date"] == today else 1
                row["today_date"] = today
                row["last_used_at"] = datetime.now(timezone.utc)
                row["last_error"] = None
        elif s.startswith("UPDATE user_llm_key_entries SET last_error"):
            clean, key_id = params
            if key_id in self.entries:
                self.entries[key_id]["last_error"] = clean
        elif s.startswith("UPDATE user_llm_key_entries SET"):
            set_part, where_part = s.split(" WHERE ", 1)
            assignments = [a.strip() for a in set_part.replace("UPDATE user_llm_key_entries SET ", "").split(",")]
            if "AND provider = %s" in where_part:
                key_id, erp, provider = params[-3:]
                arg_iter = iter(params[:-3])
                targets = [r for r in self.entries.values() if r["id"] == key_id and r["erp_id"] == erp and r["provider"] == provider]
            else:
                key_id, erp = params[-2:]
                arg_iter = iter(params[:-2])
                targets = [r for r in self.entries.values() if r["id"] == key_id and r["erp_id"] == erp]
            for assign in assignments:
                col, val_expr = [x.strip() for x in assign.split("=", 1)]
                val = next(arg_iter) if val_expr == "%s" else (None if val_expr == "NULL" else datetime.now(timezone.utc) if val_expr == "now()" else True)
                for row in targets:
                    row[col] = val
        elif s.startswith("DELETE FROM user_llm_key_entries"):
            if len(params) == 3:
                key_id, erp, provider = params
                self.entries = {k: v for k, v in self.entries.items() if not (k == key_id and v["erp_id"] == erp and v["provider"] == provider)}
            else:
                erp, provider = params
                self.entries = {k: v for k, v in self.entries.items() if not (v["erp_id"] == erp and v["provider"] == provider)}
        else:
            super().execute(sql, params)

    def query(self, sql, params=()):
        if self.fail:
            raise RuntimeError("db down")
        s = " ".join(sql.split())
        if "FROM user_llm_key_entries" not in s:
            return super().query(sql, params)
        today = datetime.now(timezone.utc).date()
        if "WHERE id = %s AND erp_id = %s AND provider = %s" in s:
            key_id, erp, provider = params
            rows = [r for r in self.entries.values() if r["id"] == key_id and r["erp_id"] == erp and r["provider"] == provider]
        elif "WHERE erp_id = %s AND provider = %s" in s:
            erp, provider = params
            rows = [r for r in self.entries.values() if r["erp_id"] == erp and r["provider"] == provider]
            if "is_active = TRUE" in s:
                rows = [r for r in rows if r["is_active"]]
        else:
            erp = params[0]
            rows = [r for r in self.entries.values() if r["erp_id"] == erp]
            if "is_active = TRUE" in s:
                rows = [r for r in rows if r["is_active"]]
            if "daily_token_limit IS NULL" in s:
                rows = [
                    r for r in rows
                    if r["daily_token_limit"] is None
                    or r["today_date"] != today
                    or r["today_tokens"] < r["daily_token_limit"]
                ]
        rows.sort(key=lambda r: (r["provider"], r["priority"], r["created_at"]))
        return [dict(r) for r in rows[:1]] if "LIMIT 1" in s else [dict(r) for r in rows]


@pytest.fixture
def multi_db(monkeypatch):
    fake = MultiKeyFakeDB()
    monkeypatch.setattr(vault, "db_conn", fake)
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", Fernet.generate_key().decode())
    llm_key_routes._attempts.clear()
    reset_store_for_tests(InMemoryQuotaStore())
    return fake


def test_multi_key_failover_priority_budget_and_usage(multi_db, provider_says):
    c = _client()
    r1 = c.post("/user/llm-keys/groq/entries", json={"apiKey": GROQ, "label": "Primary", "dailyTokenLimit": 100})
    assert r1.status_code == 200
    k1 = r1.json()["entryId"]

    k2_secret = GROQ[:-4] + "9999"
    r2 = c.post("/user/llm-keys/groq/entries", json={"apiKey": k2_secret, "label": "Backup"})
    assert r2.status_code == 200
    k2 = r2.json()["entryId"]

    loaded = vault.load_keys("u1")
    assert loaded.keys_for("groq") == [(k1, GROQ), (k2, k2_secret)]

    # Exceeding k1's daily token budget causes load_keys to skip k1 and keep k2.
    vault.record_key_usage(k1, prompt_tokens=60, completion_tokens=50)
    loaded_after_budget = vault.load_keys("u1")
    assert loaded_after_budget.keys_for("groq") == [(k2, k2_secret)]

    # Clearing the limit brings k1 back, and promoting k2 makes k2 primary.
    assert c.patch(f"/user/llm-keys/groq/entries/{k1}", json={"clearDailyLimit": True}).status_code == 200
    assert c.patch(f"/user/llm-keys/groq/entries/{k2}", json={"isPrimary": True}).status_code == 200
    assert vault.load_keys("u1").keys_for("groq") == [(k2, k2_secret), (k1, GROQ)]

    # Pausing k2 removes it from active load_keys; deleting k1 leaves only k2.
    assert c.patch(f"/user/llm-keys/groq/entries/{k2}", json={"isActive": False}).status_code == 200
    assert vault.load_keys("u1").keys_for("groq") == [(k1, GROQ)]
    assert c.delete(f"/user/llm-keys/groq/entries/{k1}").status_code == 200
    assert vault.load_keys("u1") is None


def test_more_active_keys_mean_more_questions_and_a_spent_key_still_counts(multi_db, provider_says):
    c = _client()
    quota = lambda: c.get("/user/llm-keys").json()["quota"]
    assert (quota()["limit"], quota()["limits"]["nextKey"]) == (3, 20)
    ids = [
        c.post("/user/llm-keys/groq/entries", json={"apiKey": f"{GROQ}{n}", "dailyTokenLimit": 10}).json()["entryId"]
        for n in range(2)
    ]
    assert (quota()["limit"], quota()["limits"]["nextKey"]) == (40, 60)
    vault.record_key_usage(ids[0], prompt_tokens=20)
    assert len(vault.load_keys("u1").keys_for("groq")) == 1 and quota()["limit"] == 40
    vault.record_key_usage(ids[1], prompt_tokens=20)
    assert not vault.load_keys("u1") and quota()["limit"] == 40
    c.patch(f"/user/llm-keys/groq/entries/{ids[0]}", json={"isActive": False})
    assert quota()["limit"] == 20


def test_put_saves_daily_token_limit_for_first_key(multi_db, provider_says):
    c = _client()
    res = c.put("/user/llm-keys/gemini", json={"apiKey": GEMINI, "label": "Main", "dailyTokenLimit": 50000})
    assert res.status_code == 200
    entries = res.json()["entries"]
    assert len(entries) == 1
    assert entries[0]["label"] == "Main"
    assert entries[0]["dailyTokenLimit"] == 50000
