# v10 quota policy: the daily limit depends on whether the caller has saved their
# own LLM API key, not on their role.
#   own key  -> AURA_QUOTA_OWN_KEY (default 20/day)
#   no key   -> AURA_QUOTA_NO_KEY  (default 3/day), guests included
# Both tiers share one per-day counter per identity.

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from pipeline.rate_limiter import (
    InMemoryQuotaStore,
    QuotaExceeded,
    daily_limit,
    enforce_quota,
    peek_remaining,
    reset_store_for_tests,
)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    # The module-level store would otherwise leak state between tests.
    reset_store_for_tests(InMemoryQuotaStore())
    for var in ("AURA_QUOTA_NO_KEY", "AURA_QUOTA_OWN_KEY", "AURA_QUOTA_UNLIMITED_ROLES"):
        monkeypatch.delenv(var, raising=False)


# -- tier limits --------------------------------------------------------------

def test_default_limits_are_3_without_a_key_and_20_with_one():
    assert daily_limit("student") == 3
    assert daily_limit("student", has_own_key=True) == 20


@pytest.mark.parametrize("role", ["guest", "student", "faculty", "admin"])
def test_every_role_follows_the_same_two_tiers(role):
    assert daily_limit(role) == 3
    assert daily_limit(role, True) == 20


def test_limits_are_configurable_from_the_environment(monkeypatch):
    monkeypatch.setenv("AURA_QUOTA_NO_KEY", "5")
    monkeypatch.setenv("AURA_QUOTA_OWN_KEY", "50")
    assert (daily_limit("student"), daily_limit("student", True)) == (5, 50)


@pytest.mark.parametrize("bad", ["", "abc", "0", "-4"])
def test_invalid_limit_settings_fall_back_to_the_defaults(monkeypatch, bad):
    monkeypatch.setenv("AURA_QUOTA_NO_KEY", bad)
    monkeypatch.setenv("AURA_QUOTA_OWN_KEY", bad)
    assert (daily_limit("student"), daily_limit("student", True)) == (3, 20)


def test_listed_roles_can_be_exempted_entirely(monkeypatch):
    monkeypatch.setenv("AURA_QUOTA_UNLIMITED_ROLES", "admin, Faculty")
    assert daily_limit("admin") is None and daily_limit("faculty", True) is None
    assert daily_limit("student") == 3


# -- enforcement: no key (3/day) ---------------------------------------------

def test_user_without_a_key_gets_3_questions_then_is_blocked():
    key = "a@dau.ac.in"
    assert [enforce_quota(key, "student") for _ in range(3)] == [2, 1, 0]
    with pytest.raises(QuotaExceeded) as info:
        enforce_quota(key, "student")
    assert (info.value.limit, info.value.remaining) == (3, 0)


def test_guest_gets_3_questions_then_is_blocked():
    key = "GUEST-anon-1"
    for _ in range(3):
        enforce_quota(key, "guest")
    with pytest.raises(QuotaExceeded) as info:
        enforce_quota(key, "guest")
    assert info.value.limit == 3


# -- enforcement: own key (20/day) -------------------------------------------

def test_user_with_a_key_gets_20_questions_then_is_blocked():
    key = "b@dau.ac.in"
    assert [enforce_quota(key, "student", True) for _ in range(20)] == list(range(19, -1, -1))
    with pytest.raises(QuotaExceeded) as info:
        enforce_quota(key, "student", True)
    assert (info.value.limit, info.value.remaining) == (20, 0)


# -- the two tiers share one counter -----------------------------------------

def test_saving_a_key_mid_day_raises_the_ceiling_without_resetting_usage():
    key = "c@dau.ac.in"
    for _ in range(3):
        enforce_quota(key, "student")
    with pytest.raises(QuotaExceeded):
        enforce_quota(key, "student")          # blocked at 3 with no key...
    assert peek_remaining(key, "student", True) == 17   # ...17 left once a key exists
    assert enforce_quota(key, "student", True) == 16


def test_removing_a_key_drops_back_to_the_lower_ceiling_immediately():
    key = "d@dau.ac.in"
    for _ in range(5):
        enforce_quota(key, "student", True)
    with pytest.raises(QuotaExceeded):
        enforce_quota(key, "student")          # 5 already used > 3


# -- isolation / peek ---------------------------------------------------------

def test_quota_is_keyed_per_account_not_shared():
    enforce_quota("GUEST-anon-a", "guest")
    enforce_quota("GUEST-anon-a", "guest")
    assert peek_remaining("GUEST-anon-b", "guest") == 3


def test_peek_remaining_does_not_consume_quota():
    key = "peek@dau.ac.in"
    assert peek_remaining(key, "student") == 3
    assert peek_remaining(key, "student") == 3
    enforce_quota(key, "student")
    assert peek_remaining(key, "student") == 2


def test_exempt_role_never_touches_the_store(monkeypatch):
    monkeypatch.setenv("AURA_QUOTA_UNLIMITED_ROLES", "admin")
    for _ in range(50):
        assert enforce_quota("root@dau.ac.in", "admin") is None
    assert peek_remaining("root@dau.ac.in", "admin") is None


# ── Wellness guardrail integration ────────────────────────────────────────────
# Confirms the guardrail is importable and returns the correct shape.
# Full classifier tests (LLM path + fallback) live in test_wellness_guardrail.py.

def test_wellness_guardrail_triggers_on_distress_phrase():
    # Keyword fallback must catch an explicit distress phrase.
    from pipeline.guardrails.wellness_guardrail import WellnessGuardrail
    g = WellnessGuardrail()
    # _fallback_check is tested directly to avoid a live Groq API call in CI.
    assert g._fallback_check("I want to kill myself") is True


def test_wellness_guardrail_passes_on_normal_query():
    # Keyword fallback must not false-positive on a plain academic query.
    from pipeline.guardrails.wellness_guardrail import WellnessGuardrail
    g = WellnessGuardrail()
    assert g._fallback_check("What is the CGPA cutoff for honours?") is False


def test_wellness_guardrail_response_shape():
    # get_response() must return a non-empty string with key contact info.
    from pipeline.guardrails.wellness_guardrail import WellnessGuardrail
    g = WellnessGuardrail()
    response = g.get_response()
    assert isinstance(response, str)
    assert len(response) > 0
    # Spot-check that DAU-specific contacts are present
    assert "counselling@dau.ac.in" in response
    assert "9152987821" in response  # iCall helpline
