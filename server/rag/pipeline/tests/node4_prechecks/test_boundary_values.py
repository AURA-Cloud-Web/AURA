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
