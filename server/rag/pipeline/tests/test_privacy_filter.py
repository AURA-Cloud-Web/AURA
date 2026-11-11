"""ResponsePrivacyFilter.filter_response_text had a whole-response helpline
exemption: if ANY of the (deliberately broad and common) PUBLIC_HELPLINE_TERMS
appeared anywhere in the query OR anywhere in the response, mobile-number
redaction was skipped for the ENTIRE response -- not just the sentence that
actually mentioned a helpline. A reply that named a genuine public helpline
in one sentence and an unrelated person's private mobile number in another
would leak that private number verbatim. The fix scopes the exemption to the
line that actually contains a helpline term, matching the (already correct)
pattern sanitize_retrieved_context uses for the same problem.
"""

import pytest

from privacy_filter import PUBLIC_HELPLINE_TERMS, ResponsePrivacyFilter, sanitize_response


def _filter(role="student"):
    return ResponsePrivacyFilter(user_role=role)


# ── The exploit this bug enabled, and its fix ────────────────────────────

def test_unrelated_helpline_mention_no_longer_exempts_a_private_number_elsewhere():
    """The core bug: a genuine helpline in one sentence must not un-redact a
    private number in a completely different sentence of the same reply."""
    text = (
        "You can reach the department office at 1800-000-1111 for general queries.\n"
        "Professor Mehta's personal mobile is 9876543210, call anytime."
    )
    result = _filter().filter_response_text(text, query="what is professor mehta's number")
    assert "1800-000-1111" in result          # genuine helpline line untouched
    assert "9876543210" not in result          # private number on its own line IS redacted
    assert "[REDACTED" in result


def test_helpline_word_in_the_question_no_longer_exempts_the_whole_answer():
    """The other half of the old bug: a helpline-sounding WORD in the
    question (e.g. mentioning 'security') used to exempt phone redaction
    from the entire answer, regardless of what the answer actually said."""
    text = "Prof X's personal cell number is 9123456789."
    result = _filter().filter_response_text(
        text, query="is the security desk open, and what's prof x's personal number?"
    )
    assert "9123456789" not in result
    assert "[REDACTED" in result


def test_genuine_helpline_line_is_still_preserved_unredacted():
    text = "For any emergency, call campus security at 9998887766."
    result = _filter().filter_response_text(text, query="emergency contact")
    assert "9998887766" in result  # correctly exempted: "security"/"emergency" on this line


def test_landline_and_toll_free_patterns_still_preserved():
    text = "Reception: 079-12345678\nToll free: 1800-123-4567"
    result = _filter().filter_response_text(text)
    assert "079-12345678" in result
    assert "1800-123-4567" in result


def test_private_number_alone_with_no_helpline_context_is_redacted():
    text = "Their number is 9876543210."
    result = _filter().filter_response_text(text)
    assert "9876543210" not in result


@pytest.mark.parametrize("term", sorted(PUBLIC_HELPLINE_TERMS))
def test_every_helpline_term_still_exempts_its_own_line_but_not_others(term):
    text = f"Contact {term} at 9111111111.\nA private number is 9222222222."
    result = _filter().filter_response_text(text)
    assert "9111111111" in result, f"term={term!r} should still exempt its own line"
    assert "9222222222" not in result, f"term={term!r} must not leak an unrelated number"


# ── Student ID / UUID redaction: unaffected by the fix, still unconditional ──

def test_student_id_redacted_regardless_of_helpline_mentions():
    text = "Call the helpline. Student ID: 202401001 was flagged."
    result = _filter().filter_response_text(text)
    assert "202401001" not in result
    assert "[REDACTED" in result


def test_uuid_always_redacted():
    text = "Internal ref: 550e8400-e29b-41d4-a716-446655440000"
    result = _filter().filter_response_text(text)
    assert "550e8400-e29b-41d4-a716-446655440000" not in result


# ── Authorized roles bypass the filter entirely, as before ───────────────

@pytest.mark.parametrize("role", ["admin_staff", "superadmin", "dean_students", "dean_academic", "registrar"])
def test_authorized_roles_see_unredacted_text(role):
    text = "Their number is 9876543210."
    assert _filter(role).filter_response_text(text) == text


def test_unauthorized_role_still_redacted():
    text = "Their number is 9876543210."
    assert "9876543210" not in _filter("faculty_general").filter_response_text(text)


# ── Edge cases ─────────────────────────────────────────────────────────────

def test_empty_and_none_text_pass_through():
    assert _filter().filter_response_text("") == ""
    assert _filter().filter_response_text(None) is None


def test_sanitize_response_convenience_wrapper_applies_the_same_fix():
    text = "Reception desk: 1800-000-0000\nA private cell: 9876543210"
    result = sanitize_response(text, user_role="student")
    assert "1800-000-0000" in result
    assert "9876543210" not in result
