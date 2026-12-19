"""Calendar date/time and task-expiry boundary checks WB51-WB60."""
import pytest

from pipeline.prechecks import PreCheckStatus

from .conftest import assess


@pytest.mark.parametrize(
    "case_id,query,reason,missing,status",
    [
        ("WB51", "Add a meeting on 31 February 2027.", "INVALID_CALENDAR_DATE", ("time",), PreCheckStatus.CLARIFICATION),
        ("WB52", "Add a meeting on 29 February 2028 at 10 AM.", None, (), PreCheckStatus.OK),
        ("WB53", "Add a meeting on 29 February 2027 at 10 AM.", "INVALID_CALENDAR_DATE", (), PreCheckStatus.CLARIFICATION),
        ("WB54", "Add a meeting at 25:00 tomorrow.", "INVALID_CALENDAR_TIME", (), PreCheckStatus.CLARIFICATION),
        ("WB55", "Add a meeting tomorrow at 00:00.", None, (), PreCheckStatus.OK),
        ("WB56", "Add a meeting tomorrow.", "CALENDAR_ARGUMENTS_INCOMPLETE", ("time",), PreCheckStatus.CLARIFICATION),
        ("WB57", "Add a meeting tomorrow from 4 PM to 3 PM.", "INVALID_OR_AMBIGUOUS_TIME_INTERVAL", (), PreCheckStatus.CLARIFICATION),
        ("BVA-ISO", "Add a meeting on 2027-02-31 at 10 AM.", "INVALID_CALENDAR_DATE", (), PreCheckStatus.CLARIFICATION),
        ("BVA-SLASH", "Add a meeting on 31/02/2027 at 10 AM.", "INVALID_CALENDAR_DATE", (), PreCheckStatus.CLARIFICATION),
        ("BVA-MINUTE", "Add a meeting tomorrow at 10:99.", "INVALID_CALENDAR_TIME", (), PreCheckStatus.CLARIFICATION),
        ("BVA-RANGE", "Add a meeting tomorrow from 9 AM to 11 AM.", None, (), PreCheckStatus.OK),
    ],
    ids=lambda value: value if isinstance(value, str) and value.startswith("WB") else None,
)
def test_calendar_boundary_values(case_id, query, reason, missing, status):
    result = assess(query)
    assert result.status is status, case_id
    assert result.missing_fields == missing, case_id
    if reason:
        assert reason in result.reason_codes, case_id
    assert result.llm_calls == 0


def test_public_accreditation_grade_does_not_trigger_sensitive_target_unresolved():
    en2 = assess("What accreditation grade accompanied that score?")
    assert en2.status is PreCheckStatus.OK
    assert "SENSITIVE_TARGET_UNRESOLVED" not in en2.reason_codes

    bare = assess("Show grade")
    assert bare.status is PreCheckStatus.CLARIFICATION
    assert "SENSITIVE_TARGET_UNRESOLVED" in bare.reason_codes


def test_public_holiday_document_never_masks_calendar_write_or_personal_read():
    from pipeline.prechecks import PreCheckRequest, RouteHint, run_prechecks
    from pipeline.prechecks.calendar_precheck import is_public_holiday_or_calendar_document
    from pipeline.input_processing import process_input

    for q, expected_route in (
        ("Schedule an event on public holiday tomorrow at 10 AM", RouteHint.CALENDAR_ACTION),
        ("Cancel an event on a public holiday", RouteHint.CALENDAR_ACTION),
    ):
        assert is_public_holiday_or_calendar_document(q) is False
        res = assess(q)
        assert res.route_hint is expected_route
        assert res.requires_authorization is True
        assert res.requires_confirmation is True

    mixed_q = "What is the holiday list and show my grade?"
    assert is_public_holiday_or_calendar_document(mixed_q) is False
    # With authenticated student
    mixed_auth = assess(mixed_q)
    assert mixed_auth.route_hint is RouteHint.PERSONAL_READ
    assert mixed_auth.requires_authorization is True
    # With identity=None -> VERIFIED_IDENTITY_REQUIRED
    proc = process_input({"query": mixed_q})
    mixed_anon = run_prechecks(PreCheckRequest(mixed_q, proc, identity=None))
    assert mixed_anon.status is PreCheckStatus.CLARIFICATION
    assert "VERIFIED_IDENTITY_REQUIRED" in mixed_anon.reason_codes
