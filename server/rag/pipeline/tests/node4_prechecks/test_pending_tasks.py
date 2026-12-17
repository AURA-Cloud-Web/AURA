"""Pending-action ownership, revision, expiry and MC/DC cases WB41-WB50."""
from dataclasses import replace
from datetime import timedelta

import pytest

from pipeline.prechecks import PendingTaskStatus, PreCheckStatus, RouteHint

from .conftest import FIXED_NOW, THREAD, assess, make_task


@pytest.mark.parametrize(
    "case_id,query,task,thread,expected_revision,expected_route,expected_status",
    [
        ("WB41", "Yes, confirm moving IT314.", make_task(), THREAD, 1, RouteHint.PENDING_ACTION, PreCheckStatus.OK),
        ("WB44", "Yes.", make_task(erp_id="student_002"), THREAD, None, RouteHint.UNKNOWN, PreCheckStatus.CLARIFICATION),
        ("WB45", "Yes.", make_task(thread_id="thread_other"), THREAD, None, RouteHint.UNKNOWN, PreCheckStatus.CLARIFICATION),
        ("WB46", "Yes.", make_task(expires_at=(FIXED_NOW - timedelta(milliseconds=1)).isoformat()), THREAD, None, RouteHint.UNKNOWN, PreCheckStatus.CLARIFICATION),
        ("WB47", "Yes.", make_task(status="COMPLETED"), THREAD, None, RouteHint.UNKNOWN, PreCheckStatus.CLARIFICATION),
        ("WB48", "Confirm.", make_task(current_revision=2), THREAD, 1, RouteHint.UNKNOWN, PreCheckStatus.CLARIFICATION),
        ("WB49", "Yes, move IT315 instead.", make_task(), THREAD, None, RouteHint.UNKNOWN, PreCheckStatus.CLARIFICATION),
        ("WB50", "Yes.", None, THREAD, None, RouteHint.UNKNOWN, PreCheckStatus.CLARIFICATION),
    ],
    ids=lambda value: value if isinstance(value, str) and value.startswith("WB") else None,
)
def test_pending_action_decision(
    case_id, query, task, thread, expected_revision, expected_route, expected_status
):
    result = assess(
        query,
        pending_task=task,
        pending_action_turn=True,
        thread_id=thread,
        expected_task_revision=expected_revision,
    )
    assert result.route_hint is expected_route, case_id
    assert result.status is expected_status, case_id
    assert (result.pending_task_ref is not None) is (expected_route is not RouteHint.UNKNOWN), case_id
    assert not result.requires_confirmation, case_id


def test_wb43_pending_yes_without_server_task_is_not_executable():
    result = assess("yes", pending_action_turn=True)
    assert result.pending_task_status is PendingTaskStatus.INVALID
    assert result.requires_clarification
    assert result.action_candidates == ()


def test_wb42_no_does_not_confirm_or_modify_pending_action():
    result = assess("No, don't move it.", pending_task=make_task(), pending_action_turn=True)
    assert result.pending_task_status is PendingTaskStatus.VALID
    assert result.action_candidates == ()
    assert not result.requires_confirmation
    assert result.route_hint is not RouteHint.CALENDAR_ACTION


@pytest.mark.parametrize("offset_ms,eligible", [(1, True), (0, False), (-1, False)], ids=["before", "exact", "after"])
def test_expiry_boundary_uses_strict_less_than(offset_ms, eligible):
    task = make_task(expires_at=(FIXED_NOW + timedelta(milliseconds=offset_ms)).isoformat())
    result = assess("yes", pending_task=task, pending_action_turn=True)
    assert (result.pending_task_ref is not None) is eligible
    assert (result.pending_task_status is PendingTaskStatus.VALID) is eligible


@pytest.mark.parametrize(
    "case_id,override,eligible",
    [
        ("M01", {}, True),
        ("M02", {"pending_task": None}, False),
        ("M03", {"pending_task": make_task(erp_id="student_002")}, False),
        ("M04", {"pending_task": make_task(thread_id="thread_other")}, False),
        ("M05", {"pending_task": make_task(status="COMPLETED")}, False),
        ("M06", {"pending_task": make_task(current_revision=2), "expected_task_revision": 1}, False),
        ("M07", {"pending_action_turn": False}, False),
    ],
    ids=lambda value: value if isinstance(value, str) and value.startswith("M") else None,
)
def test_pending_eligibility_mcdc(case_id, override, eligible):
    args = {"pending_task": make_task(), "pending_action_turn": True}
    args.update(override)
    query = "yes" if args.get("pending_action_turn", True) else "What time is it?"
    result = assess(query, **args)
    assert (result.route_hint is RouteHint.PENDING_ACTION) is eligible, case_id
