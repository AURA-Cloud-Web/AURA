"""What the chat has no action for is answered with the page where it is done."""

import datetime

import pytest

from pipeline.timetable import intent_extractor, planner_orchestrator
from pipeline.timetable.planning_schemas import CalendarIntentType, ExtractedIntent

STUDENT = {"erp_id": "202401030", "role": "student", "email": "202401030@dau.ac.in"}


@pytest.fixture
def ask(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTH_DB_URL", "")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))

    def run(text, intent, mode="proposal", **fields):
        monkeypatch.setattr(intent_extractor, "extract_calendar_intent", lambda *_, **__: ExtractedIntent(
            intent=intent, objective=text, **fields))
        return planner_orchestrator.run_phase2_calendar_turn(
            text, STUDENT, raw_query=text, thread_id="thread-a", handoff_mode=mode,
            now_ist=datetime.datetime(2026, 9, 1, 10, tzinfo=datetime.timezone.utc))
    return run


@pytest.mark.parametrize("text", [
    "Remove my Monday 09:00 SC407 class from my timetable",
    "Add a lecture CT999 Robotics on Friday 15:00 to 16:00 in my timetable",
])
@pytest.mark.parametrize("mode", ["proposal", None])
def test_a_timetable_edit_gets_the_editor_and_not_a_question(ask, text, mode):
    out = ask(text, CalendarIntentType.UPDATE_TIMETABLE, mode)
    assert "(/dashboard)" in out["answer"] and "Nothing has changed yet" in out["answer"]
    assert "?" not in out["answer"] and not out.get("needs_clarification") and not out.get("action_required")
    assert out["timetable_changed"] is False


@pytest.mark.parametrize(("text", "link"), [
    ("Remove my Monday 09:00 SC407 class from my timetable", "(/dashboard)"),
    ("Change my lab group to G2", "(/dashboard?setup=timetable)"),
])
def test_an_edit_is_recognised_when_the_reading_of_it_is_unsure(ask, text, link):
    assert link in ask(text, CalendarIntentType.CLARIFICATION_REQUIRED)["answer"]


@pytest.mark.parametrize("text", [
    "Add a study session before my lab in my timetable",
    "Add my lab class to Google Calendar from my timetable",
    "Remove the class reminder on Monday",
])
def test_calendar_requests_are_not_sent_to_the_editor(text):
    assert not planner_orchestrator._NAMED_CLASS_EDIT.search(text)


@pytest.mark.parametrize(("intent", "link"), [
    (CalendarIntentType.CREATE_GOAL, "(/dashboard?tab=goals)"),
    (CalendarIntentType.MANAGE_GOAL, "(/dashboard?tab=goals)"),
    (CalendarIntentType.MANAGE_PREFERENCES, "(/settings/calendar)"),
    (CalendarIntentType.CONFIGURE_AUTOMATION, "(/settings/calendar)"),
])
@pytest.mark.parametrize("mode", ["proposal", "read"])
def test_goals_and_preferences_get_their_page(ask, intent, link, mode):
    out = ask("Finish 10 hours of ML before Friday", intent, mode)
    assert link in out["answer"] and not out["needs_clarification"]


def test_other_requests_are_still_asked_about(ask):
    out = ask("Open my office hours", CalendarIntentType.MANAGE_FACULTY_AVAILABILITY)
    assert out["needs_clarification"] and out["answer"].startswith("Please specify")
