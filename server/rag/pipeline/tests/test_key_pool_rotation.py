"""Several keys per provider: every saved key gets its turn, for users and for the
shared keys admins manage, and adding a shared key raises the shared allowance."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openai import APIStatusError, AuthenticationError, RateLimitError

import db.connection as real_db
from api.auth import Identity, require_identity
from api.routes import admin_routes, llm_key_routes, platform_key_routes
from pipeline import platform_llm_keys, speech
from pipeline import user_llm_keys as vault
from pipeline.inference_router import GROQ, InferenceRouter, ProvidersRateLimited
from pipeline.limit_errors import classify_provider_error, retry_after_seconds
from pipeline.llm_context import UserLLMKeys, bind_user_keys, reset_user_keys
from pipeline.model_call_budget import model_call_budget
from pipeline.rate_limiter import InMemoryQuotaStore, platform_daily_cap, reset_store_for_tests
from pipeline.tests.test_user_llm_keys import MultiKeyFakeDB

KEYS = [f"gsk_pool_key_{n}_0123456789" for n in range(8)]
DAILY_LIMIT = (
    "Rate limit reached on tokens per day (TPD): Limit 200000, Used 199990, Requested 900. "
    "Please try again in 7m12.5s."
)


def refusal(status, message=DAILY_LIMIT):
    response = httpx.Response(status, request=httpx.Request("POST", "https://example.invalid"))
    kind = {429: RateLimitError, 401: AuthenticationError}.get(status, APIStatusError)
    return kind(message, response=response, body=None)


@pytest.fixture
def provider(monkeypatch):
    """Answers with any key except the ones listed in `refusing` ({key: error})."""
    InferenceRouter._reset_for_tests()
    platform_llm_keys.reset_for_tests()
    for name in ("GROQ_API_KEY", "GROQ_API_KEYS", "GEMINI_API_KEY", "GEMINI_API_KEYS",
                 "LLM_PROVIDER_ORDER", "LLM_KEY_VAULT_KEY", "AURA_PLATFORM_DAILY_CAP", "AURA_MODEL_PROFILES"):
        monkeypatch.delenv(name, raising=False)
    fake = SimpleNamespace(refusing={}, calls=[])

    def raw_client(cand):
        def create(**kwargs):
            fake.calls.append((cand.api_key, kwargs["model"]))
            if cand.api_key in fake.refusing:
                raise fake.refusing[cand.api_key]
            return SimpleNamespace(
                model=kwargs["model"],
                choices=[SimpleNamespace(message=SimpleNamespace(content=cand.api_key), finish_reason="stop")],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            )
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    monkeypatch.setattr(InferenceRouter, "_raw_client", raw_client)
    monkeypatch.setattr(vault, "record_key_usage", lambda *a: None)
    monkeypatch.setattr(vault, "record_key_error", lambda *a: None)
    yield fake
    InferenceRouter._reset_for_tests()
    platform_llm_keys.reset_for_tests()


def ask(retries=1, *, calls=3, utility=False):
    extra = {"aura_tier": "utility"} if utility else {}
    with model_call_budget(calls):
        reply = InferenceRouter.call_with_rotation(
            lambda client: client.chat.completions.create(
                model="any", messages=[{"role": "user", "content": "hi"}], max_tokens=16, extra_body=extra),
            max_retries=retries, utility=utility,
        )
    return reply.choices[0].message.content


@pytest.fixture
def as_user():
    tokens = []

    def bind(keys):
        tokens.append(bind_user_keys(UserLLMKeys(
            groq=keys[0], groq_keys=tuple((f"id-{i}", key) for i, key in enumerate(keys)))))
    yield bind
    for token in reversed(tokens):
        reset_user_keys(token)


# ── a user's own keys ────────────────────────────────────────────────────────

def test_the_real_database_module_uses_the_multi_key_table():
    # The fakes declare support themselves, which hid that production never had it:
    # "Add key" replaced the user's only key.
    assert vault.db_conn is real_db
    assert vault._supports_entries_table()


@pytest.mark.parametrize("status", [429, 401])
def test_last_good_key_answers_even_with_one_retry_and_a_small_call_budget(provider, as_user, status):
    provider.refusing = {key: refusal(status) for key in KEYS[:-1]}
    as_user(KEYS)
    assert ask(retries=1, calls=3) == KEYS[-1]
    assert [key for key, _ in provider.calls] == KEYS


def test_the_next_question_goes_straight_to_the_key_with_quota(provider, as_user):
    provider.refusing = {key: refusal(429) for key in KEYS[:3]}
    as_user(KEYS[:4])
    ask()
    provider.calls.clear()
    as_user(KEYS[:4])  # a new question loads its keys afresh
    assert ask() == KEYS[3]
    assert len(provider.calls) == 1


def test_a_key_is_used_again_after_its_limit_resets(provider, as_user, monkeypatch):
    provider.refusing = {KEYS[0]: refusal(429)}
    as_user(KEYS[:2])
    ask()
    provider.refusing = {}
    now = InferenceRouter._resting[next(iter(InferenceRouter._resting))]
    monkeypatch.setattr("pipeline.inference_router.time.monotonic", lambda: now + 1)
    as_user(KEYS[:2])
    with_budget = InferenceRouter.call_with_rotation(
        lambda client: client.chat.completions.create(model="any", messages=[], max_tokens=16), max_retries=1)
    assert with_budget.choices[0].message.content == KEYS[0]


def test_a_limit_on_one_model_does_not_rest_the_key_for_another(provider, as_user):
    provider.refusing = {KEYS[0]: refusal(429)}
    as_user(KEYS[:2])
    ask(utility=True)
    provider.refusing = {}
    as_user(KEYS[:2])
    assert ask() == KEYS[0]


def test_all_keys_exhausted_reports_a_rate_limit_after_one_try_each(provider, as_user):
    provider.refusing = {key: refusal(429) for key in KEYS}
    as_user(KEYS)
    with pytest.raises(ProvidersRateLimited):
        ask(retries=5, calls=6)
    assert sorted(key for key, _ in provider.calls) == KEYS


def test_an_outage_moves_to_the_other_provider_before_more_keys_of_the_same_one(provider, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEYS", ",".join(KEYS))
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-platform-0123456789")
    provider.refusing = {key: refusal(503, "down") for key in KEYS}
    assert ask(retries=2, calls=6) == "gemini-platform-0123456789"


def test_a_full_minute_moves_through_every_groq_key(provider, as_user):
    busy = ("Rate limit reached on tokens per minute (TPM): Limit 8000, Used 7900, Requested 900. "
            "Please try again in 11.2s.")
    provider.refusing = {key: refusal(429, busy) for key in KEYS[:-1]}
    as_user(KEYS)
    assert ask(retries=1, calls=3) == KEYS[-1]


def test_a_long_wait_is_kept_in_full(provider, as_user):
    provider.refusing = {KEYS[0]: refusal(429, DAILY_LIMIT.replace("7m12.5s", "3h20m"))}
    as_user(KEYS[:2])
    ask()
    until = next(iter(InferenceRouter._resting.values()))
    assert until - time.monotonic() == pytest.approx(12000, abs=60)


GEMINI_KEYS = [f"AIza_pool_key_{n}_0123456789" for n in range(4)]


def gemini_refusal(*quotas, delay="34.07s"):
    """A 429 as Google sends it: a list, with the reason only in the body."""
    details = [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
         "violations": [{"quotaId": name, "quotaValue": value} for name, value in quotas]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay},
    ]
    error = refusal(429, "Error code: 429")
    error.body = [{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": details}}]
    return error


DAY = ("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "20")
MINUTE = ("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "5")
TOKENS = ("GenerateContentInputTokensPerModelPerMinute-FreeTier", "250000")


@pytest.mark.parametrize(("quotas", "kind", "limit"), [
    ([DAY], "rpd", 20), ([MINUTE], "rpm", 5), ([TOKENS], "tpm", 250000), ([MINUTE, DAY], "rpd", 20),
])
def test_google_limits_are_told_apart(quotas, kind, limit):
    detail = classify_provider_error(gemini_refusal(*quotas), provider="gemini", source="user")
    assert (detail.category, detail.limit_kind, detail.limit) == ("key_limit", kind, limit)
    if kind != "rpd":
        assert detail.retry_after == "35s"


@pytest.mark.parametrize(("now", "wait"), [
    # Midnight Pacific is 08:00 UTC in winter and 07:00 UTC in summer.
    (datetime(2026, 12, 30, 19, 30, tzinfo=timezone.utc), "12h 30m"),
    (datetime(2026, 7, 1, 6, 15, tzinfo=timezone.utc), "45m"),
])
def test_a_used_up_day_waits_for_midnight_pacific(monkeypatch, now, wait):
    clock = SimpleNamespace(now=lambda tz: now.astimezone(tz))
    monkeypatch.setattr("pipeline.limit_errors.datetime", clock)
    assert classify_provider_error(gemini_refusal(DAY), provider="gemini").retry_after == wait


@pytest.mark.parametrize("body", [None, "busy", [], [None], {"error": "x"}, [{"error": {"details": [None, {"violations": 1}]}}]])
def test_an_unexpected_google_body_is_still_a_rate_limit(body):
    error = refusal(429, "Error code: 429")
    error.body = body
    assert classify_provider_error(error, provider="gemini").category == "key_limit"


def test_a_gemini_key_with_no_quota_left_today_is_not_tried_again(provider, monkeypatch):
    errors = []
    monkeypatch.setattr(vault, "record_key_error", lambda key_id, text: errors.append((key_id, text)))
    provider.refusing = {key: gemini_refusal(DAY) for key in GEMINI_KEYS[:3]}
    keys = {"gemini": GEMINI_KEYS[0], "gemini_keys": tuple((f"g-{i}", key) for i, key in enumerate(GEMINI_KEYS))}
    token = bind_user_keys(UserLLMKeys(**keys))
    try:
        assert ask() == GEMINI_KEYS[3]
        assert [key for key, _ in provider.calls] == GEMINI_KEYS
        assert errors == [(f"g-{i}", "Daily limit reached") for i in range(3)]
        # Google's own hint says 34 seconds; the day is what counts.
        later = time.monotonic() + 40
        monkeypatch.setattr("pipeline.inference_router.time.monotonic", lambda: later)
        provider.calls.clear()
        reset_user_keys(token)
        token = bind_user_keys(UserLLMKeys(**keys))
        assert ask() == GEMINI_KEYS[3]
        assert len(provider.calls) == 1
    finally:
        reset_user_keys(token)


@pytest.mark.parametrize(("text", "seconds"), [
    ("7m12.5s", 432.5), ("432s", 432), ("1h2m", 3720), ("750ms", 0.75), ("Wed, 21 Oct", None), (None, None),
])
def test_wait_hints_are_parsed(text, seconds):
    assert retry_after_seconds(text) == seconds


# ── shared keys managed by admins ────────────────────────────────────────────

@pytest.fixture
def shared(provider, monkeypatch):
    store = MultiKeyFakeDB()
    monkeypatch.setattr(vault, "db_conn", store)
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(InferenceRouter, "validate_key", classmethod(lambda cls, *a, **k: (True, "Key accepted.")))
    monkeypatch.setattr(admin_routes, "resolve_effective_role",
                        lambda identity: "admin_staff" if identity.role == "admin" else identity.role)
    llm_key_routes._attempts.clear()
    reset_store_for_tests(InMemoryQuotaStore())
    app = FastAPI()
    app.include_router(platform_key_routes.router)

    def client(role="admin"):
        app.dependency_overrides[require_identity] = lambda: Identity(
            erp_id="A1", role=role, dept=None, email="a1@dau.ac.in")
        return TestClient(app)

    return SimpleNamespace(client=client, db=store, provider=provider)


def add(client, key, **body):
    response = client.post("/admin/llm-keys/groq/entries", json={"apiKey": key, **body})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("role", ["student", "faculty", "guest"])
def test_only_admins_can_manage_shared_keys(shared, role):
    client = shared.client(role)
    path = "/admin/llm-keys/groq/entries"
    assert client.get("/admin/llm-keys").status_code == 403
    assert client.post(path, json={"apiKey": KEYS[0]}).status_code == 403
    assert client.patch(f"{path}/key_1", json={"isActive": False}).status_code == 403
    assert client.delete(f"{path}/key_1").status_code == 403
    assert not shared.db.entries


def test_guests_rotate_through_the_shared_keys_then_the_server_key(shared, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEYS[7])
    client = shared.client()
    for key in KEYS[:3]:
        add(client, key)
    assert ask() == KEYS[0]  # no restart needed
    shared.provider.refusing = {key: refusal(429) for key in KEYS[:3]}
    shared.provider.calls.clear()
    assert ask(retries=1, calls=3) == KEYS[7]
    assert [key for key, _ in shared.provider.calls] == [*KEYS[:3], KEYS[7]]


def test_shared_usage_is_counted_against_the_key_that_answered(shared, monkeypatch):
    recorded = []
    monkeypatch.setattr(vault, "record_key_usage", lambda *a: recorded.append(a))
    key_id = add(shared.client(), KEYS[0])["entryId"]
    ask()
    assert recorded == [(key_id, 10, 5, 15)]


def test_pausing_and_removing_take_effect_at_once(shared):
    client = shared.client()
    first, second = add(client, KEYS[0])["entryId"], add(client, KEYS[1])["entryId"]
    assert client.patch(f"/admin/llm-keys/groq/entries/{first}", json={"isActive": False}).status_code == 200
    assert InferenceRouter._platform_keys(GROQ) == [KEYS[1]]
    assert client.delete(f"/admin/llm-keys/groq/entries/{second}").status_code == 200
    assert InferenceRouter._platform_keys(GROQ) == []
    assert InferenceRouter.is_configured() is False


def test_each_shared_key_raises_the_shared_daily_allowance(shared, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEYS[7])
    monkeypatch.setenv("AURA_PLATFORM_DAILY_CAP", "100")
    assert platform_daily_cap() == 100
    client = shared.client()
    add(client, KEYS[0])
    info = add(client, KEYS[1], dailyTokenLimit=10)["platform"]
    assert info == {"serverKeys": {"gemini": 0, "groq": 1},
                    "dailyQuestions": {"limit": 300, "remaining": 300, "perKey": 100}}
    # A key at its own token budget is skipped, but the allowance must not shrink
    # below what has already been asked today.
    for row in shared.db.entries.values():
        row["today_tokens"] = 50
    platform_llm_keys.reload()
    assert InferenceRouter._platform_keys(GROQ) == [KEYS[0], KEYS[7]]
    assert platform_daily_cap() == 300


def test_shared_keys_are_never_returned_or_stored_in_plain_text(shared):
    client = shared.client()
    body = add(client, KEYS[0])
    assert KEYS[0] not in str(body) + client.get("/admin/llm-keys").text + str(shared.db.entries)
    assert KEYS[0] not in repr(platform_llm_keys.platform_keys("groq"))


def test_the_same_key_cannot_be_added_twice(shared):
    client = shared.client()
    add(client, KEYS[0])
    again = client.post("/admin/llm-keys/groq/entries", json={"apiKey": KEYS[0]})
    assert again.status_code == 422 and "already saved" in again.json()["detail"]


def test_a_database_failure_keeps_the_last_known_keys(shared):
    add(shared.client(), KEYS[0])
    shared.db.fail = True
    platform_llm_keys.reload()
    assert ask() == KEYS[0]


def test_shared_keys_do_not_serve_someone_with_their_own_key(shared, as_user):
    add(shared.client(), KEYS[0])
    as_user([KEYS[5]])
    shared.provider.refusing = {KEYS[5]: refusal(429)}
    with pytest.raises(ProvidersRateLimited):
        ask()
    assert {key for key, _ in shared.provider.calls} == {KEYS[5]}


def test_speech_moves_to_the_next_shared_key(shared, monkeypatch, tmp_path):
    client = shared.client()
    add(client, KEYS[0])
    add(client, KEYS[1])
    used = []

    class FakeOpenAI:
        def __init__(self, *, api_key, **_):
            def create(**_):
                used.append(api_key)
                if api_key == KEYS[0]:
                    raise refusal(429)
                return SimpleNamespace(text="library hours")
            self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=create))

    monkeypatch.setattr("openai.OpenAI", FakeOpenAI)
    clip = tmp_path / "clip.wav"
    clip.write_bytes(b"audio")
    assert speech._transcribe_with_groq(str(clip), "") == "library hours"
    assert used == KEYS[:2]
