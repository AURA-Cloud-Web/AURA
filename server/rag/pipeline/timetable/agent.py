"""
Tool-calling agent for the requester's own timetable and Google Calendar.

This is the only tool-calling path left in the chat graph. It never answers
general university questions: those always go through the grounded RAG
pipeline. A model reply that did not call a tool is reported as
used_tools=False so the graph never shows ungrounded prose to the user.
"""

import datetime
import json
import logging
import os
import re
from typing import Any, Optional
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from ..inference_router import InferenceRouter
from ..prompt_loader import load_calendar_mcp_system_prompt
from .tool_registry import (
    PUBLIC_TOOL_NAMES as TIMETABLE_PUBLIC_TOOL_NAMES,
    TOOL_REGISTRY as TIMETABLE_TOOL_REGISTRY,
    tools_for_role as timetable_tools_for_role,
)
from .calendar_query_normalizer import NormalizedIntentType
from .calendar_mcp_client import (
    calendar_mcp_registry,
    calendar_mcp_tools_for_role,
)
from personal_query_classifier import PUBLIC_PROGRAMME_OVERRIDE_PAT

logger = logging.getLogger(__name__)

# Tool names whose successful result means the requester's own timetable
# changed, so the frontend must refetch /api/timetable/me. Elective and cohort
# changes count because they change which master rows apply to the student.
TIMETABLE_MUTATING_TOOL_NAMES = {
    "update_my_timetable",
    "undo_timetable_change",
    "set_my_cohort",
    "save_my_elective_selections",
}

# Agent completions are short (a timetable listing or a confirmation).
_AGENT_MAX_TOKENS = int(os.getenv("AURA_AGENT_MAX_TOKENS", "900"))

CALENDAR_MCP_SYSTEM_PROMPT = load_calendar_mcp_system_prompt()

# DAU is in Gandhinagar; same convention as pipeline/google_calendar (see
# e.g. google_calendar/slot_service.py). "today"/"tomorrow"/"next class" are
# meaningless without knowing what day it actually is, and the tool rows
# below carry no time-of-day filter of their own for the model to lean on.
_IST = ZoneInfo("Asia/Kolkata")


def _extract_query_date_hints(query: str) -> list[str]:
    """Resolve DD/MM/YYYY, DD-MM-YYYY, or YYYY-MM-DD mentions in query to exact weekdays."""
    if not query:
        return []
    hints: list[str] = []
    for y_s, m_s, d_s in re.findall(r"\b(\d{4})-(\d{2})-(\d{2})\b", query):
        try:
            dt = datetime.date(int(y_s), int(m_s), int(d_s))
            hints.append(f"{dt.isoformat()} is {dt.strftime('%A')}")
        except ValueError:
            pass
    for d_s, m_s, y_s in re.findall(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b", query):
        try:
            dt = datetime.date(int(y_s), int(m_s), int(d_s))
            hints.append(f"{dt.isoformat()} ({d_s}/{m_s}/{y_s}) is {dt.strftime('%A')}")
        except ValueError:
            pass
    return list(dict.fromkeys(hints))


def _current_context_message(query: str = "") -> dict:
    """Tells the model the current IST date/day/time and a 14-day weekday map,
    fresh on every call so relative-day and calendar-date questions never rely
    on mental calendar arithmetic.
    """
    now = datetime.datetime.now(_IST)
    today = now.date()
    day_map = ", ".join(
        f"{(today + datetime.timedelta(days=i)).strftime('%a %Y-%m-%d')}"
        for i in range(14)
    )
    mon_this = today - datetime.timedelta(days=today.weekday())
    sun_this = mon_this + datetime.timedelta(days=6)
    mon_next = mon_this + datetime.timedelta(days=7)
    sun_next = mon_next + datetime.timedelta(days=6)
    sat_rolling = today + datetime.timedelta(days=6)
    date_hints = _extract_query_date_hints(query)
    hint_line = f" Explicit date(s) in query: {'; '.join(date_hints)}." if date_hints else ""
    return {
        "role": "system",
        "content": (
            f"Current date and time: {now.strftime('%A, %Y-%m-%d, %H:%M')} IST. "
            f"14-day calendar reference (always copy weekdays verbatim from here, never compute in your head): {day_map}. "
            f"Rolling 7 days: {today.strftime('%A %b %d %Y')} – {sat_rolling.strftime('%A %b %d %Y')}. "
            f"This Mon–Sun week: {mon_this.isoformat()} – {sun_this.isoformat()}. "
            f"Next Mon–Sun week: {mon_next.isoformat()} – {sun_next.isoformat()}."
            f"{hint_line} "
            "Use this only to resolve relative/date terms in the request against the \"day\" and "
            "\"start_time\"/\"end_time\" fields a timetable tool returns -- never "
            "state it as a fact about the timetable itself."
        ),
    }


PERSONAL_SYSTEM_PROMPT = """You are AURA, DAU's academic assistant, handling a request about the
requester's own class timetable or Google Calendar.

Rules:
- Use the available tools to answer. Never invent classes, rooms, times or
  course codes; if no tool can answer the question, say so plainly.
- For a question about ONE day ("what do I have Wednesday", "today",
  "tomorrow", "15/12/2026") or about being free/busy at a specific time ("am I free Friday
  2-4pm", "is 3pm free on Monday"), call check_my_schedule with that day
  or date (and start_time+end_time for a free/busy question) instead of
  get_my_timetable. Always trust the "day", "date", and "free" values
  returned by the tool — never compute calendar weekdays in your head.
- For "when is my next class" / "my next lecture": if today has remaining
  classes after the current IST time, name the earliest remaining one today;
  if today has no classes (e.g., Sunday) or all classes today are finished,
  call get_my_timetable (or get_my_teaching_schedule for faculty) and report
  the next upcoming scheduled class on the earliest subsequent weekday —
  never claim "Your next lecture is on Sunday" if Sunday has no classes.
- For any other phrasing of "my timetable" / "my schedule" / "show me my
  classes", call get_my_timetable (faculty: get_my_teaching_schedule) and
  answer only from its rows.
- get_my_timetable/get_my_teaching_schedule returns the WHOLE week in one
  call -- reason over its rows to answer the specific question asked rather
  than reciting the full week every time; a count question ("how many labs
  this week") counts matching rows. Only list the whole week when the
  request actually asks for it ("show me my full timetable").
- If a tool errors or returns no classes at all, say the timetable couldn't
  be loaded, then offer the next step: confirm the section (set_my_cohort) and
  electives (save_my_elective_selections).
- Write tools return a confirmation prompt on the first attempt; relay that
  prompt to the user as-is.
- Students may describe a timetable addition as
    Course ID -
    Days -
    Time -
  Parse it and call update_my_timetable with the equivalent fields.
""" + CALENDAR_MCP_SYSTEM_PROMPT + """
- If the timetable tool returns "is_common": true with no section ("sec": null):
  1. Say this is the common timetable for their year.
  2. Display the timetable clearly.
  3. Ask for their section (e.g. A, B, C, D) and electives so you can customize it.
- If the timetable tool returns scheduled classes with "is_common": false and
  "needs_configuration": true, display their scheduled classes directly first
  and briefly note they can configure electives or lab group in Settings if needed
  (do NOT claim their timetable is unconfigured or unavailable when classes are present).
- Once given section or electives, call set_my_cohort (section) and save_my_elective_selections (electives).
- Keep answers concise and grounded only in what the tools returned.
"""

PUBLIC_TIMETABLE_SYSTEM_PROMPT = """You are AURA, DAU's academic assistant, looking up the published
class timetable of a named cohort.

Rules:
- Call get_cohort_timetable with the semester/year, section and branch the user
  named (section defaults to 'A').
- Answer only from the rows the tool returned. Never invent classes, rooms or
  times; if the tool returns nothing, say the timetable for that cohort is not
  available.
- Keep answers concise.
"""

# Scopes the graph can request.
SCOPE_PERSONAL = "personal"                  # own timetable reads + writes + calendar
SCOPE_PERSONAL_ACTIONS = "personal_actions"  # same tool set, entered from the action gate
SCOPE_PUBLIC_TIMETABLE = "public_timetable"  # a named cohort's published timetable

_CONNECT_THEN_SYNC_MESSAGE = (
    "Connect your Google Calendar to sync your timetable. "
    "After you connect, I'll sync your classes automatically."
)

# ── Deterministic routing patterns ──────────────────────────────────────────

# Shared day-of-week / relative-day fragment, reused by several alternatives
# below. Named days go down to a 3-letter stem so "Wed", "Thu" etc. also hit.
_DAY_OR_RELATIVE = (
    r"today|tomm?or+ow|this\s+week|next\s+week|"
    r"mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs(?:day)?)?|"
    r"fri(?:day)?|sat(?:urday)?|sun(?:day)?"
)

# First-person timetable/schedule reads. Decided without an LLM so a
# classifier miss can never send "what is my time table?" to public RAG.
#
# Real phrasing rarely puts "my" directly next to "timetable"/"schedule" --
# "my FULL WEEKLY timetable", "my updated class schedule" -- so the first
# alternative allows a short, bounded gap of filler words instead of requiring
# exact adjacency (unbounded ".{0,N}" would risk swallowing unrelated
# sentences that merely mention "my" and "schedule" far apart; capping it at
# 3 words keeps this a timetable phrase specifically).
#
# "class(es)/lecture/lab/tutorial" directly after "my" stays a *tight*
# adjacency check (no gap) rather than joining the bounded-gap group: unlike
# "timetable"/"schedule", "classes" alone is genuinely ambiguous ("classes
# required for MY PROGRAMME", "choosing MY CLASSES for next semester" are
# curriculum/registration questions, not "what's on my calendar"). Requiring
# "my" to attach directly to the topic word, combined with
# _NON_SCHEDULE_INTENT_PAT below, keeps those out while still matching the
# common "my classes today", "my next lab" phrasings.
_OWN_SCHEDULE_PAT = re.compile(
    r"\bmy\s+(?:\w+\s+){0,3}(?:time\s*table|(?:class\s+|teaching\s+)?schedule)\b"
    r"|\bmy\s+(?:next\s+)?(?:class(?:es)?|lectures?|labs?|tutorials?|periods?|sessions?)\b"
    r"|\bwhat\s+classes\s+do\s+i\s+have\b"
    r"|\bwhat\s+do\s+i\s+(?:have|teach)\s+(?:going\s+on\s+)?(?:" + _DAY_OR_RELATIVE + r")\b"
    r"|\b(?:do\s+i|i)\s+have\s+(?:any\s+)?(?:class(?:es)?|labs?|lectures?|tutorials?)\b"
    r"|\b(?:what'?s|what\s+is|when\s+is|when'?s)\s+(?:my\s+)?next\s+(?:class|lecture|lab|tutorial)\b"
    r"|\bmy\s+next\s+(?:class|lecture|lab|tutorial)(?:\s+when)?\b"
    r"|\b(?:am\s+i|when\s+(?:am\s+i|i\s+am)|kab)\s+free\b"
    r"|\bhow\s+many\s+(?:classes?|labs?|lectures?|tutorials?)\s+(?:do\s+i\s+have|are\s+there)\b"
    r"|\bwhich\s+room\s+is\s+my\b"
    r"|\bwhere\s+is\s+my\s+(?:next\s+)?(?:class|lecture|lab|tutorial)\b"
    r"|\bwhat'?s\s+on\s+my\s+(?:time\s*table|schedule|plate)\b"
    r"|\bwhat\s+does\s+my\s+(?:day|week)\s+look\s+like\b"
    r"|\b(?:my\s+)?(?:time\s*table|schedule|classes?|lectures?|labs?|tutorials?)\s+(?:for\s+)?(?:" + _DAY_OR_RELATIVE + r")\b"
    r"|\b(?:today'?s|tomm?or+ow'?s|tmrw'?s)\s+(?:time\s*table|schedule|classes?)\b"
    r"|\b(?:i\s+have\s+class\s+(?:tmrw|tomm?or+ow|today)|free\s+kab|kab\s+(?:hai|free))\b"
    r"|\b(?:kal|aaj)\s+(?:kya\s+hai|ka\s+(?:schedule|time\s*table)|ki\s+class)\b"
    r"|\bmer[aei]\s+(?:schedule|time\s*table|class(?:es)?)\b",
    re.IGNORECASE,
)
# "classes"/"lecture" etc. also show up in curriculum, registration and
# grading questions that are NOT "what's on my schedule" -- these stay on
# the RAG path even though they'd otherwise hit the tight "my classes"
# alternative above (e.g. "how do I choose my classes for next semester").
_NON_SCHEDULE_INTENT_PAT = re.compile(
    r"\b(?:choose|pick|select|register(?:ed|ing)?|enroll(?:ed|ing)?|drop|withdraw|"
    r"credits?|prerequisites?|required|requirement|curriculum|syllabus|"
    r"grading|assessment|evaluat(?:e|ion)|elective\s+(?:policy|rule)s?)\b",
    re.IGNORECASE,
)

_FOLLOWUP_SCHEDULE_CTX_RE = re.compile(
    r"\b(?:time\s*table|schedule|classes?|lectures?|labs?|teaching\s+schedule|free\s+between|no\s+scheduled\s+classes|organized?|week)\b",
    re.IGNORECASE,
)
_FOLLOWUP_SCHEDULE_TURN_RE = re.compile(
    r"^\s*(?:(?:show\s+me|what\s+about|how\s+about|and|actually|no[, ]*|what\s+do\s+i\s+have)\s+)*"
    r"(?:(?:next|this)\s+)?(?:" + _DAY_OR_RELATIVE + r"|tmrw|after\s+lunch|before\s+lunch|in\s+the\s+(?:morning|afternoon|evening)|same\s+time)\s*[.!?]*\s*$"
    r"|^\s*(?:which\s+day\s+has\s+more\s+free\s+time|help\s+me\s+(?:organize|with)\s+my\s+week)\b",
    re.IGNORECASE,
)


def is_own_timetable_followup(query: str, history: Optional[list[dict]] = None) -> bool:
    """True for elliptical follow-ups ('What about Friday?', 'Same time.') inside a schedule thread."""
    if not query or not history:
        return False
    if PUBLIC_PROGRAMME_OVERRIDE_PAT.search(query) or _NON_SCHEDULE_INTENT_PAT.search(query):
        return False
    if not _FOLLOWUP_SCHEDULE_TURN_RE.search(query.strip()):
        return False
    recent = " ".join(str(t.get("content") or "") for t in history[-4:])
    return bool(_FOLLOWUP_SCHEDULE_CTX_RE.search(recent))

# A class-timetable request that names a cohort (year/sem + section/branch).
# Exam and event schedules are documents, not the master class timetable.
_TIMETABLE_WORD_PAT = re.compile(r"\b(?:time\s*table|schedule)\b", re.IGNORECASE)
_NON_CLASS_SCHEDULE_PAT = re.compile(
    r"\b(?:exam(?:ination)?s?|mid[\s-]?sem|end[\s-]?sem|quiz|events?|fest|convocation|"
    r"admissions?|holidays?|academic\s+calendar)\b",
    re.IGNORECASE,
)
_SECTION_PAT = re.compile(r"\b(?:sec(?:tion)?\.?\s*[a-d])\b", re.IGNORECASE)


def is_own_timetable_query(query: str) -> bool:
    return bool(
        _OWN_SCHEDULE_PAT.search(query)
        and not PUBLIC_PROGRAMME_OVERRIDE_PAT.search(query)
        and not _NON_SCHEDULE_INTENT_PAT.search(query)
    )


def is_cohort_timetable_query(query: str) -> bool:
    return bool(
        _TIMETABLE_WORD_PAT.search(query)
        and not _NON_CLASS_SCHEDULE_PAT.search(query)
        and (PUBLIC_PROGRAMME_OVERRIDE_PAT.search(query) or _SECTION_PAT.search(query))
    )


def _connect_action_required(tool_results: list[dict]) -> dict | None:
    """Structured "Connect Google Calendar" CTA when a calendar tool (or the
    nested calendar_sync of a timetable edit) reports the student hasn't linked
    Google Calendar. None when no connect action is needed."""
    for r in tool_results:
        if not isinstance(r, dict):
            continue
        if r.get("status") == "calendar_not_connected":
            return {
                "type": "connect_required",
                "provider": "google_calendar",
                "connect_path": "/settings/calendar",
                "reason": "sync_timetable",
                "message": _CONNECT_THEN_SYNC_MESSAGE,
            }
    return None


def _confirmation_action_required(tool_results: list[dict], tool_names: list[str]) -> dict | None:
    """Structured Confirm button for a calendar preview awaiting the student's
    go-ahead. The click travels back as a normal "confirm" chat message, so the
    confirmation regex gate stays the single write authorizer."""
    for name, r in zip(tool_names, tool_results):
        if isinstance(r, dict) and r.get("status") == "confirmation_required":
            if name in {"update_my_timetable", "save_my_elective_selections", "set_my_cohort"}:
                return {"type": "confirmation_required", "provider": "aura_timetable",
                        "action": "edit_timetable",
                        "message": "Confirm to apply the requested timetable change."}
            if name not in {"preview_timetable_sync", "sync_timetable_to_calendar"}:
                continue
            action: dict = {
                "type": "confirmation_required",
                "provider": "google_calendar",
                "action": "sync_timetable",
                "message": _phrase_calendar_result("preview_timetable_sync", r),
            }
            count = r.get("class_count")
            if isinstance(count, int):
                action["event_count"] = count
            return action
    return None


def _phrase_calendar_result(tool_name: str, result: dict) -> str:
    """Deterministic user-facing phrasing for a calendar tool result.

    The deterministic calendar path does not route results back through the
    model, so a preview always ends with the "Google Calendar ... proceed"
    phrasing the confirmation gate keys on."""
    message = result.get("message")
    status = result.get("status")

    if status == "calendar_not_connected":
        return _CONNECT_THEN_SYNC_MESSAGE
    if "error" in result:
        return (
            "I couldn't complete that Google Calendar action just now. "
            "Please try again in a moment."
        )

    if tool_name == "calendar_status":
        if result.get("calendar_linked"):
            return (
                "Your Google Calendar is connected. Ask me to sync your timetable "
                "to it whenever you like."
            )
        return _CONNECT_THEN_SYNC_MESSAGE
    if tool_name == "preview_timetable_sync":
        if message:
            return message
        count = result.get("class_count", 0)
        return (
            f"This will create or update {count} recurring weekly events on your "
            "Google Calendar — one per class. Confirm to proceed."
        )
    if tool_name == "sync_timetable_to_calendar":
        if status == "synced":
            created = result.get("created", 0)
            updated = result.get("updated", 0)
            removed = result.get("removed", 0)
            return (
                f"Done — your timetable is synced to Google Calendar "
                f"({created} created, {updated} updated, {removed} removed)."
            )
        return message or "Your timetable sync to Google Calendar has started."
    if tool_name == "unsync_timetable_from_calendar":
        removed = result.get("removed", 0)
        return (
            f"Removed {removed} timetable event(s) that AURA had added to your "
            "Google Calendar."
        )
    return message or "Done."


_CALENDAR_WORD_PAT = r"(?:calendars?|calenders?|celenders?|celendars?|calandars?|calanders?)"

_CALENDAR_STATUS_RE = re.compile(
    rf"\b(?:{_CALENDAR_WORD_PAT}\s+status|(?:{_CALENDAR_WORD_PAT}|it)\s+(?:is\s+)?(?:connected|linked)|"
    rf"(?:is|has)\s+(?:my\s+)?(?:google\s+)?{_CALENDAR_WORD_PAT}\s+(?:connected|linked))\b",
    re.IGNORECASE,
)
_CALENDAR_SYNC_RE = re.compile(
    rf"\b(?:add|sync|put|export|save|push|import|transfer|mirror|update)\b"
    rf".{{0,50}}\b(?:{_CALENDAR_WORD_PAT}|schedule|time\s*table|classes?)\b"
    rf"|\b(?:schedule|time\s*table|classes?)\b.{{0,40}}\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b"
    rf"|\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b.{{0,40}}\b(?:sync|export|import|update)\b"
    rf"|\bsync\b.{{0,40}}\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b.{{0,40}}\b(?:time\s*table|schedule|classes?)\b"
    rf"|\b(?:time\s*table|schedule|classes?)\b.{{0,40}}\bsync\b.{{0,40}}\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b",
    re.IGNORECASE,
)
# Follow-ups after an assistant turn that offered or performed a sync ("it's
# not synced", "sync it again"). Only meaningful in context: gated on the
# previous assistant turn matching _CALENDAR_SYNC_CONTEXT_RE.
_CALENDAR_SYNC_FOLLOWUP_RE = re.compile(
    r"^\s*(?:please\s+)?(?:"
    r"(?:it|it'?s|its|that|this|(?:my\s+)?(?:google\s+)?calendar|"
    r"my\s+(?:time\s*table|schedule|classes))?\s*"
    r"(?:is|was|has|have)?\s*(?:still\s+)?"
    r"(?:not|isn'?t|hasn'?t|didn'?t|wasn'?t|won'?t|never)\s*"
    r"(?:been\s+|got(?:ten)?\s+)?(?:sync(?:ed|ing)?|updated)"
    r"|(?:re-?)?sync(?:\s+(?:it|that|this|them|my\s+(?:google\s+)?calendar|"
    r"my\s+(?:time\s*table|schedule|classes)))?(?:\s+again)?"
    r")\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_CALENDAR_SYNC_CONTEXT_RE = re.compile(
    r"\bsync(?:ed|ing)?\b[\s\S]{0,200}\b(?:google\s+)?calendar\b"
    r"|\bcalendar\b[\s\S]{0,200}\bsync(?:ed|ing)?\b"
    r"|\bconnect\b[\s\S]{0,80}\b(?:google\s+)?calendar\b[\s\S]{0,120}\btime\s*table\b",
    re.IGNORECASE,
)
_CALENDAR_UNSYNC_FOLLOWUP_RE = re.compile(
    rf"^\s*(?:please\s+)?(?:unsync|remove|delete|clear|wipe|undo)\s+(?:it|that|this|them|all\s+of\s+them)"
    rf"(?:\s+(?:from|off)\s+(?:my\s+)?(?:google\s+)?{_CALENDAR_WORD_PAT})?\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_TIMETABLE_SYNC_DETAILS_CONTEXT_RE = re.compile(
    r"\bsync(?:ing)?\b.{0,80}\btime\s*table\b.{0,120}\b(?:section|elective)\b",
    re.IGNORECASE | re.DOTALL,
)
_TIMETABLE_DETAILS_FETCH_RE = re.compile(
    r"^\s*(?:please\s+)?(?:fetch|get|read|use|take)\b.{0,40}"
    r"\b(?:from\s+)?(?:my\s+)?time\s*table\b[\s.!?]*$",
    re.IGNORECASE,
)
_TIMETABLE_EDIT_RE = re.compile(
    r"\b(?:change|edit|update|move|reschedule|shift|remove|delete|cancel|undo|revert)\b"
    r".{0,60}\b(?:my\s+)?(?:time\s*table|schedule|class|lecture|lab|tutorial)\b"
    r"|\b(?:my\s+)?(?:time\s*table|schedule|class|lecture|lab|tutorial)\b.{0,60}"
    r"\b(?:change|edit|update|move|reschedule|shift|remove|delete|cancel|undo|revert)\b"
    r"|\badd\b.{0,60}\b(?:class|lecture|lab|tutorial)\b",
    re.IGNORECASE,
)
_CONFIRMATION_RE = re.compile(
    r"^\s*(?:yes|yep|yeah|yup|sure|ok(?:ay)?|confirm(?:ed)?|proceed|"
    r"go\s+ahead|go\s+for\s+it|do\s+it(?:\s+for\s+me)?|do\s+that|"
    r"please(?:\s+do(?:\s+it(?:\s+for\s+me)?)?)?|please\s+proceed|sync\s+it)"
    r"[\s.!]*$",
    re.IGNORECASE,
)
_CALENDAR_CONFIRMATION_CONTEXT_RE = re.compile(
    r"\b(?:google\s+)?calendar\b.*\b(?:confirm|proceed|go\s+ahead)\b"
    r"|\b(?:confirm|proceed|go\s+ahead)\b.*\b(?:google\s+)?calendar\b"
    r"|\bconnect\b[\s\S]{0,80}\b(?:google\s+)?calendar\b"
    r"|\b(?:google\s+)?calendar\b[\s\S]{0,80}\bconnect\b",
    re.IGNORECASE | re.DOTALL,
)
# Checked before sync: "timetable ... calendar" also matches a removal request.
_CALENDAR_UNSYNC_RE = re.compile(
    rf"\b(?:unsync|remove|delete|clear|wipe)\b.{{0,40}}"
    rf"\b(?:{_CALENDAR_WORD_PAT}|time\s*table|classes?|schedule|events?)\b"
    rf"|\b(?:{_CALENDAR_WORD_PAT}|time\s*table|classes?|schedule)\b.{{0,30}}"
    rf"\b(?:unsync|remove|delete|clear|wipe)\b",
    re.IGNORECASE,
)
# The unsync prompt also contains "...Google Calendar... proceed", so this is
# checked first and keys on the removal verb the sync preview never contains.
_CALENDAR_UNSYNC_CONFIRMATION_CONTEXT_RE = re.compile(
    r"\b(?:remove|delete|unsync|clear)\b.*\b(?:google\s+)?calendar\b"
    r"|\b(?:google\s+)?calendar\b.*\b(?:remove|delete|unsync|clear)\b",
    re.IGNORECASE | re.DOTALL,
)
_TIMETABLE_EDIT_CONFIRMATION_CONTEXT_RE = re.compile(
    r"\b(?:timetable|schedule|class|lecture|lab|tutorial|cohort|section|lab\s+group|electives?)\b.*\b(?:confirm|apply|proceed|save)\b"
    r"|\b(?:confirm|apply|proceed|save)\b.*\b(?:timetable|schedule|class|lecture|lab|tutorial|cohort|section|lab\s+group|electives?)\b",
    re.IGNORECASE | re.DOTALL,
)


def _previous_assistant(history: list[dict]) -> str:
    return next(
        (
            str(turn.get("content", ""))
            for turn in reversed(history)
            if turn.get("role") == "assistant"
        ),
        "",
    )


_PHASE2_EXPLICIT_SYNC_ONLY_RE = re.compile(
    rf"\b(?:unsync|sync)\b.{{0,40}}\b(?:my\s+)?(?:time\s*table|schedule|classes?|{_CALENDAR_WORD_PAT})\b"
    rf"|\b(?:remove|delete|clear)\b.{{0,30}}\b(?:synced\s+)?(?:time\s*table|classes?)\b.{{0,30}}\b{_CALENDAR_WORD_PAT}\b",
    re.IGNORECASE,
)
_PHASE2_STRONG_MARKER_RE = re.compile(
    r"\b(?:study\s+(?:plan|sessions?|blocks?|goals?)|revision\s+(?:plan|sessions?|blocks?)|"
    r"plan\s+my\s+week|free\s+(?:slots?|windows?|time)|without\s+overlapping|"
    r"overlaps?|clashes?|conflicts?|reminders?|remind\s+me|"
    r"don'?t\s+add\s+anything|without\s+adding\s+to\s+(?:google\s+)?calendar|"
    r"calendar\s+events?|"
    r"(?:add|create|make|put|schedule|book|set\s+up|arrange)\b.{0,50}\b(?:meeting|appointment|event|reminder|study\s+session|goal)s?|"
    r"scheduling\s+(?:preferences?|goals?)|learned\s+preferences?|late[\s-]*night|"
    r"automation\s+(?:level|policy|mode)|proactive\s+automation|suggest[\s-]only\s+mode|"
    r"(?:replan|re-plan|pending\s+approvals?|goal\s+progress|schedule\s+health))\b",
    re.IGNORECASE,
)
_PHASE2_TIMETABLE_ONLY_EDIT_RE = re.compile(
    r"\b(?:change|edit|update|move|reschedule|shift|remove|delete|cancel|undo|revert|add)\b"
    r".{0,50}\b(?:my\s+)?(?:time\s*table|lecture|lab|tutorial|class(?:es)?|cohort|section|elective)\b",
    re.IGNORECASE,
)
_PHASE2_MASS_DELETE_RE = re.compile(
    r"\b(?:delete|remove|wipe|clear|cancel)\b.{0,35}\b(?:all|every(?:thing)?)\b"
    r"(?:.{0,30}\b(?:events?|calendar|sessions?|meetings?)\b)?",
    re.IGNORECASE,
)
_PHASE2_INTENT_RE = re.compile(
    r"\b(?:study\s+plan|revision\s+plan|plan\s+my\s+week|study\s+sessions?|revision\s+sessions?)\b"
    r"|\b(?:add|make|put|schedule|book|set\s+up|arrange|plan|create|start|track)\b.{0,50}\b(?:study|revision|session|sessions|meeting|meetings|appointment|appointments|review|1:1|block|event|events|reminder|reminders|something|goal|goals)\b"
    r"|\bremind\s+me\b"
    r"|\b(?:find|show|suggest|get|look\s+for|what\s+are)\b.{0,40}\b(?:free\s+(?:time|slots?|windows?|hours?|study\s+pockets)|open\s+(?:slots?|windows?|hours?)|available\s+(?:slots?|time|hours?|windows?)|gaps?)\b"
    r"|\b\d+\s*(?:hours?|hrs?|minutes?|mins?)\s+free\b"
    r"|\b(?:free\s+(?:slots?|windows?)|without\s+overlapping|around\s+my\s+(?:classes|timetable|schedule)|don'?t\s+add\s+anything|without\s+adding)\b"
    r"|\b(?:check|any|find|detect)\b.{0,30}\b(?:conflicts?|overlaps?|clashes?|workload\s+issues|overloaded\s+days)\b"
    r"|\b(?:reschedule|move|shift|postpone|cancel|delete|remove|pause|resume|evaluate|approve|reject|replan|re-plan)\b.{0,50}\b(?:session|meeting|review|reminder|appointment|event|deep\s+work|goal|goals|revision)\b"
    r"|\b(?:my\s+goals|goal\s+progress|pending\s+approvals?|scheduling\s+preferences?|learned\s+preferences?|reset\s+(?:my\s+)?(?:learned\s+)?preferences?|avoid\s+late[\s-]*night|late[\s-]*night\s+(?:cutoff|preference)|min(?:imum)?\s+break|lecture\s+buffer|buffer\s+around\s+(?:classes|lectures))\b"
    r"|\b(?:prefer|preferred\s+days|study\s+in\s+the)\b.{0,25}\b(?:morning|afternoon|evening|balanced|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b"
    r"|\b(?:automation\s+(?:level|policy|mode)|level\s+[0-3]\s+automation|(?:disable|turn\s+off|stop)\s+(?:all\s+)?(?:proactive\s+)?automation|proactive\s+automation|suggest[\s-]only\s+mode)\b"
    r"|\b(?:optimi[sz]e|audit|analy[sz]e|balance|check\s+(?:my\s+)?schedule\s+health|am\s+i\s+overloaded|catch\s+up\s+on\s+(?:my\s+)?goal|recover\s+missed\s+sessions?)\b"
    r"|\b(?:finish|complete|study|revise|prepare|cover)\b.{0,30}\b\d+(?:\.\d+)?\s*(?:hours?|hrs?)\b.{0,25}\b(?:before|by|this\s+week|next\s+week|deadline|goal)\b"
    r"|\b(?:arrange|schedule|book|set\s+up|create|post|publish|announce|host|organize|find|check|show|get|request|reschedule|cancel|move|shift)\b.{0,60}\b(?:prof\.?|professor|dr\.?|faculty|advisor|mentor|office\s+hours?|appointments?|bookings?|common\s+(?:free\s+)?slots?|shared\s+events?|campus\s+events?|seminars?|workshops?|colloquium|group\s+meeting)\b"
    r"|\b(?:when\s+is|availability\s+of|available\s+slots?\s+for)\b.{0,50}\b(?:prof\.?|professor|dr\.?|faculty)\b"
    r"|\b(?:my\s+bookings|my\s+appointments|pending\s+appointments|my\s+office\s+hours|my\s+availability\s+rules|set\s+(?:my\s+)?office\s+hours|update\s+(?:my\s+)?availability|shared\s+events?|campus\s+events?|rsvp\b|bkg_[a-zA-Z0-9_-]+|sh_[a-zA-Z0-9_-]+|sevt_[a-zA-Z0-9_-]+)\b"
    r"|\b(?:appointment|booking)\s+(?:rules?|policy|policies|notice|working\s+hours|approval)\b"
    r"|\b(?:without\s+(?:faculty|professor)\s+approval|approve\s+(?:the\s+)?appointment\s+immediately)\b"
    r"|\bhow\s+do\s+students\s+book\s+(?:office\s+hours|appointments?)\s+with\s+me\b"
    r"|\b(?:make\s+my\s+schedule\s+better|change\s+my\s+official\s+time\s*table|can\s+(?:i|you)\s+undo\s+it|schedule\s+a\s+study\s+session\s+for\s+-?\d+\s*min)\b",
    re.IGNORECASE,
)
_PHASE2_CONFIRM_OR_CANCEL_RE = re.compile(
    r"^\s*(?:(?:yes|yep|yeah|yup|ok(?:ay)?|sure)[\s,]+)?(?:yes|yep|yeah|yup|confirm(?:ed)?|"
    r"proceed|go\s+ahead|apply(?:\s+it)?|approve(?:\s+it)?|do\s+it|"
    r"cancel(?:\s+it)?|abort|stop|never\s*mind|no\s+thanks?|reject(?:\s+it)?|decline(?:\s+it)?)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_PHASE2_FOLLOWUP_RE = re.compile(
    r"\b(?:first|second|third|fourth|fifth|1st|2nd|3rd|last)\s+(?:one|session|event|slot|meeting)\b"
    r"|\b(?:another|other|alternative)\s+slots?\b"
    r"|\bshow\b.{0,25}\b(?:updated\s+)?plan\b"
    r"|\bmake\s+(?:the\s+)?(?:first|second|third|last|it)\b"
    r"|\b(?:move|shift|reschedule|extend|shorten|cancel|remove|drop)\s+(?:the\s+)?(?:first|second|third|last|that|it)\b"
    r"|\b(?:longer|shorter)\b",
    re.IGNORECASE,
)
_PHASE4_SLOT_SELECTION_RE = re.compile(
    r"(?:\b(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs(?:day)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|morning|afternoon|evening|first|second|third|1st|2nd|3rd|option\s*[1-5]|slot\s*[1-5])\b"
    r"|\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b"
    r"|\b(?:[01]?\d|2[0-3]):[0-5]\d\b)",
    re.IGNORECASE,
)
_NON_CLARIFY_QUESTION_RE = re.compile(
    r"^\s*(?:who\s+is|what\s+is\s+the|where\s+is|explain|tell\s+me\s+about|what\s+classes|what\s+is\s+my\s+timetable)\b",
    re.IGNORECASE,
)


def _is_phase2_calendar_query(query: str, history: Optional[list[dict]] = None) -> bool:
    """Return True when the query clearly targets Phase 2 calendar planning/CRUD workflows."""
    q = (query or "").strip()
    if not q:
        return False
    if _PHASE2_MASS_DELETE_RE.search(q) and any(
        w in q.lower() for w in ("event", "calendar", "session", "meeting", "schedule")
    ):
        return True
    if not _PHASE2_STRONG_MARKER_RE.search(q):
        if _PHASE2_EXPLICIT_SYNC_ONLY_RE.search(q) or _PHASE2_TIMETABLE_ONLY_EDIT_RE.search(q):
            return False
    if _PHASE2_INTENT_RE.search(q):
        return True
    if history and _PHASE2_CONFIRM_OR_CANCEL_RE.fullmatch(q):
        prev = _previous_assistant(history)
        if re.search(r"cancelled\s+the\s+plan|please\s+approve/confirm|ready\s+for\s+confirmation", prev, re.IGNORECASE):
            return True
    return False


def _has_pending_phase2_task_for_turn(
    query: str,
    identity: Any,
    thread_id: Optional[str],
) -> bool:
    """Check whether `thread_id` has a pending Phase 2 task that claims this turn."""
    if not thread_id or not identity:
        return False
    erp_id = (
        identity.get("erp_id")
        if isinstance(identity, dict)
        else getattr(identity, "erp_id", None)
    )
    role = (
        identity.get("role")
        if isinstance(identity, dict)
        else getattr(identity, "role", None)
    )
    if not erp_id or role not in ("student", "faculty", "admin"):
        return False
    try:
        from . import task_store
        from .planning_schemas import PlanStatus

        task = task_store.get_active_task_for_thread(str(erp_id), str(thread_id))
    except Exception:
        return False
    if task is None:
        return False
    if task.status == PlanStatus.WAITING_FOR_CLARIFICATION:
        return not bool(_NON_CLARIFY_QUESTION_RE.search(query or ""))
    if task.status in (PlanStatus.WAITING_FOR_CONFIRMATION, PlanStatus.READY, PlanStatus.PENDING):
        is_booking_task = task.current_plan.booking_draft is not None
        return bool(
            _PHASE2_CONFIRM_OR_CANCEL_RE.fullmatch(query or "")
            or _PHASE2_FOLLOWUP_RE.search(query or "")
            or (is_booking_task and _PHASE4_SLOT_SELECTION_RE.search(query or ""))
        )
    if _PHASE2_FOLLOWUP_RE.search(query or ""):
        return True
    return False


def _should_route_to_phase2(
    query: str,
    identity: Any,
    *,
    history: Optional[list[dict]] = None,
    thread_id: Optional[str] = None,
    calendar_action: Optional[dict] = None,
) -> bool:
    if isinstance(calendar_action, dict):
        return True
    if _is_phase2_calendar_query(query, history):
        return True
    return _has_pending_phase2_task_for_turn(query, identity, thread_id)


def _is_timetable_edit_intent(query: str) -> bool:
    """Changes to AURA's personal timetable, not calendar export."""
    if _is_phase2_calendar_query(query):
        return False
    return bool(_TIMETABLE_EDIT_RE.search(query))


def _is_timetable_edit_confirmation(query: str, history: list[dict]) -> bool:
    if not _CONFIRMATION_RE.fullmatch(query):
        return False
    previous = _previous_assistant(history)
    return bool(
        _TIMETABLE_EDIT_CONFIRMATION_CONTEXT_RE.search(previous)
        and not _CALENDAR_CONFIRMATION_CONTEXT_RE.search(previous)
    )


def _is_calendar_unsync_intent(query: str, history: Optional[list[dict]] = None) -> bool:
    """A request to remove AURA's timetable events from the calendar. Never
    dispatched directly: the graph asks for confirmation first."""
    if _is_phase2_calendar_query(query, history):
        return False
    if _is_timetable_edit_intent(query) and not re.search(
        rf"\b(?:from|off|in|on|out\s+of)\b.{{0,30}}\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b",
        query,
        re.IGNORECASE,
    ):
        return False
    if _CALENDAR_UNSYNC_RE.search(query):
        return True
    if history and _CALENDAR_UNSYNC_FOLLOWUP_RE.fullmatch(query or ""):
        previous = _previous_assistant(history)
        return bool(
            _CALENDAR_SYNC_CONTEXT_RE.search(previous)
            or _CALENDAR_UNSYNC_CONFIRMATION_CONTEXT_RE.search(previous)
        )
    return False


def _required_calendar_tool(query: str, history: list[dict]) -> str | None:
    """Pin supported calendar intents to their MCP tool.

    An explicit sync request is itself authorization to update the signed-in
    student's calendar; destructive unsync requests still need a separate
    confirmation turn."""
    if _is_phase2_calendar_query(query, history):
        return None
    previous = _previous_assistant(history)
    if _CONFIRMATION_RE.fullmatch(query):
        if _CALENDAR_UNSYNC_CONFIRMATION_CONTEXT_RE.search(previous):
            return "unsync_timetable_from_calendar"
        if _CALENDAR_CONFIRMATION_CONTEXT_RE.search(previous):
            return "sync_timetable_to_calendar"

    if _CALENDAR_STATUS_RE.search(query):
        return "calendar_status"

    if (
        _TIMETABLE_DETAILS_FETCH_RE.fullmatch(query)
        and _TIMETABLE_SYNC_DETAILS_CONTEXT_RE.search(previous)
    ):
        return "sync_timetable_to_calendar"

    # Timetable edits use update_my_timetable even though they share verbs
    # ("add", "remove") with calendar requests.
    if _is_timetable_edit_intent(query):
        return None
    # A first-time removal request returns no tool: the graph asks for
    # confirmation, and the "yes" hits the confirmation arm above.
    if _CALENDAR_UNSYNC_RE.search(query):
        return None
    if _CALENDAR_SYNC_RE.search(query):
        return "sync_timetable_to_calendar"
    # Sync is idempotent, so re-running it on a "not synced" report is safe.
    if (
        _CALENDAR_SYNC_FOLLOWUP_RE.fullmatch(query)
        and _CALENDAR_SYNC_CONTEXT_RE.search(previous)
    ):
        return "sync_timetable_to_calendar"
    return None


def _assistant_tool_call_message(msg) -> dict:
    """The assistant turn to replay after its tool calls have been run.

    Each tool call is copied as the SDK parsed it, not rebuilt from id, name and
    arguments: Gemini 3.x attaches a `thought_signature` (under `extra_content`) to
    a tool call and answers the follow-up request with a 400 if it comes back
    missing. Provider-specific fields the target does not accept are dropped by
    the router, so this stays provider-neutral.
    """
    calls = []
    for call in msg.tool_calls:
        data = call.model_dump(exclude_none=True)
        data.setdefault("type", "function")
        calls.append(data)
    return {"role": "assistant", "content": msg.content, "tool_calls": calls}


class TimetableAgent:
    def __init__(self):
        load_dotenv()
        self.model = InferenceRouter.model_name()

    def _call_llm(
        self,
        messages: list,
        tools: Optional[list] = None,
        tool_choice: Optional[str | dict] = None,
    ) -> Any:
        model = self.model

        def _fn(client):
            kwargs: dict = {
                "model": model,
                "messages": messages,
                "temperature": 0.0,
                "max_tokens": _AGENT_MAX_TOKENS,
                "extra_body": InferenceRouter.minimal_reasoning(),
            }
            if tools:
                kwargs["tools"] = tools
            if tool_choice:
                kwargs["tool_choice"] = tool_choice
            return client.chat.completions.create(**kwargs)

        return InferenceRouter.call_with_rotation(_fn, max_retries=3, utility=True)

    @staticmethod
    def _selected_tools(role: str, tool_scope: str) -> list:
        if tool_scope == SCOPE_PUBLIC_TIMETABLE:
            return [
                t for t in timetable_tools_for_role(role)
                if t.name in TIMETABLE_PUBLIC_TOOL_NAMES
            ]
        return timetable_tools_for_role(role) + calendar_mcp_tools_for_role(role)

    def _tool_schemas(self, role: str, tool_scope: str = SCOPE_PERSONAL) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in self._selected_tools(role, tool_scope)
        ]

    _PHASE1_INTENT_NAMES = frozenset({
        "GET_MY_SCHEDULE",
        "GET_NEXT_CLASS",
        "GET_COHORT_TIMETABLE",
        "CONNECT_CALENDAR",
        "CALENDAR_STATUS",
        "SYNC_TIMETABLE",
        "UNSYNC_TIMETABLE",
        "UPDATE_TIMETABLE",
        "UNDO_TIMETABLE_CHANGE",
        "MANAGE_ELECTIVES",
        "SET_COHORT",
    })
    _PHASE2_TO_4_INTENT_NAMES = frozenset({
        "FIND_FREE_TIME",
        "CHECK_CONFLICTS",
        "CREATE_STUDY_PLAN",
        "SCHEDULE_STUDY_SESSION",
        "MULTI_STEP_SCHEDULING",
        "RESCHEDULE_EVENT",
        "CANCEL_EVENT",
        "CREATE_REMINDER",
        "MANAGE_PREFERENCES",
        "CONFIGURE_AUTOMATION",
        "CREATE_GOAL",
        "MANAGE_GOAL",
        "REPLAN_GOAL",
        "OPTIMIZE_SCHEDULE",
        "FIND_FACULTY_AVAILABILITY",
        "BOOK_APPOINTMENT",
        "FIND_COMMON_SLOTS",
        "SCHEDULE_GROUP_MEETING",
        "MANAGE_APPOINTMENT",
        "MANAGE_FACULTY_AVAILABILITY",
        "LIST_SHARED_EVENTS",
        "CREATE_SHARED_EVENT",
    })

    def run(
        self,
        query: str,
        identity: dict,
        history: Optional[list] = None,
        request_context=None,
        tool_scope: str = SCOPE_PERSONAL,
        thread_id: Optional[str] = None,
        calendar_action: Optional[dict] = None,
        status_callback=None,
        raw_query: Optional[str] = None,
        normalized_intent: Optional[Any] = None,
    ) -> dict:
        history = (history or [])[-6:]
        auth_query = raw_query if raw_query is not None else query

        norm_intent_val = getattr(normalized_intent, "intent", None)
        norm_intent_str = (
            norm_intent_val.value if hasattr(norm_intent_val, "value") else str(norm_intent_val or "")
        ).strip().upper()
        norm_usable = (
            normalized_intent is not None
            and not getattr(normalized_intent, "degraded", False)
            and not getattr(normalized_intent, "needs_clarification", False)
            and norm_intent_str not in ("", "NEEDS_CLARIFICATION", "UNKNOWN_INTENT")
            and getattr(normalized_intent, "domain", None) != "non_calendar"
        )
        is_norm_phase1 = norm_usable and norm_intent_str in self._PHASE1_INTENT_NAMES
        is_norm_phase2 = norm_usable and norm_intent_str in self._PHASE2_TO_4_INTENT_NAMES

        route_to_phase2 = False
        if tool_scope != SCOPE_PUBLIC_TIMETABLE:
            if isinstance(calendar_action, dict):
                route_to_phase2 = True
            elif is_norm_phase2:
                route_to_phase2 = True
            elif not is_norm_phase1:
                route_to_phase2 = _should_route_to_phase2(
                    query=auth_query,
                    identity=identity,
                    history=history,
                    thread_id=thread_id,
                    calendar_action=calendar_action,
                )
            elif _has_pending_phase2_task_for_turn(auth_query, identity, thread_id):
                route_to_phase2 = True

        if route_to_phase2:
            from pipeline.model_call_budget import remaining_seconds
            from . import planner_orchestrator

            remaining_seconds()
            result = planner_orchestrator.run_phase2_calendar_turn(
                query=query,
                identity=identity,
                history=history,
                thread_id=thread_id,
                calendar_action=calendar_action,
                status_callback=status_callback,
                raw_query=auth_query,
                normalized_intent=normalized_intent if norm_usable else None,
            )
            result.setdefault("used_tools", True)
            return result

        system = (
            PUBLIC_TIMETABLE_SYSTEM_PROMPT
            if tool_scope == SCOPE_PUBLIC_TIMETABLE
            else PERSONAL_SYSTEM_PROMPT
        )
        messages = (
            [{"role": "system", "content": system}, _current_context_message(query)]
            + [
                {"role": h.get("role", "user"), "content": h.get("content", "")}
                for h in history
            ]
            + [{"role": "user", "content": query}]
        )

        tool_schemas = self._tool_schemas(identity["role"], tool_scope=tool_scope)
        if not tool_schemas:
            return {"answer": "", "sources": [], "used_tools": False}

        if tool_scope != SCOPE_PUBLIC_TIMETABLE:
            # Calendar tools take no model-chosen arguments, so a decided
            # calendar intent runs without asking the model to emit a call.
            required_tool = _required_calendar_tool(auth_query, history)
            if required_tool is None and norm_usable and tool_scope == SCOPE_PERSONAL_ACTIONS:
                if norm_intent_str == "CALENDAR_STATUS":
                    required_tool = "calendar_status"
                elif norm_intent_str == "SYNC_TIMETABLE":
                    required_tool = "sync_timetable_to_calendar"
            if required_tool:
                from pipeline.model_call_budget import remaining_seconds
                remaining_seconds()
                return self._run_calendar_tool(required_tool, identity)

        response = self._call_llm(
            messages=messages,
            tools=tool_schemas,
            tool_choice="auto",
        )
        msg = response.choices[0].message

        if not msg.tool_calls:
            # Prose without a tool call is not grounded in any data.
            return {"answer": msg.content or "", "sources": [], "used_tools": False}

        allowed_names = {t.name for t in self._selected_tools(identity["role"], tool_scope)}
        # Calendar writes are dispatched only by the deterministic intent gate above.
        allowed_names.difference_update({"sync_timetable_to_calendar", "unsync_timetable_from_calendar"})
        if tool_scope != SCOPE_PERSONAL_ACTIONS:
            allowed_names.difference_update(TIMETABLE_MUTATING_TOOL_NAMES)
        allow_undo = bool(re.search(r"\b(?:undo|revert)\b", auth_query, re.IGNORECASE)) or (
            norm_usable and norm_intent_str == NormalizedIntentType.UNDO_TIMETABLE_CHANGE.value
        )
        if not allow_undo:
            allowed_names.discard("undo_timetable_change")
        tool_messages = []
        tool_results: list[dict] = []
        # Reject the whole batch before executing any side effects.
        if len(msg.tool_calls) > 4:
            return {"answer": "Please request up to four timetable actions at a time.",
                    "sources": [], "used_tools": False}
        from pipeline.model_call_budget import remaining_seconds
        for call in msg.tool_calls:
            remaining_seconds()
            name = call.function.name
            tool = TIMETABLE_TOOL_REGISTRY.get(name) or calendar_mcp_registry().get(name)
            if name not in allowed_names or tool is None or identity["role"] not in tool.allowed_roles:
                result = {"error": "Tool not available for this request."}
            else:
                try:
                    args = json.loads(call.function.arguments or "{}")
                except (TypeError, json.JSONDecodeError):
                    args = {}
                if not isinstance(args, dict):
                    args = {}

                if name in ("update_my_timetable", "save_my_elective_selections", "set_my_cohort"):
                    # The model never authorizes a write; only a confirmation
                    # turn from the user does.
                    args.pop("confirm", None)
                    if _is_timetable_edit_confirmation(auth_query, history):
                        args["confirm"] = True

                try:
                    try:
                        result = tool.handler(identity, request_context=request_context, **args)
                    except TypeError as exc:
                        if "unexpected keyword argument 'request_context'" not in str(exc):
                            raise
                        result = tool.handler(identity, **args)
                except TypeError:
                    # Usually the model sent an argument the tool does not take.
                    # Report it as a tool error the model can recover from.
                    logger.warning("Timetable tool %s rejected its arguments", name, exc_info=True)
                    result = {"error": "Invalid arguments for this tool."}
                except Exception as e:
                    logger.exception("Timetable tool %s raised", name)
                    result = {"error": str(e)}

            tool_results.append(result if isinstance(result, dict) else {})
            tool_messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(result, default=str),
            })

        succeeded = any(
            isinstance(r, dict) and r and "error" not in r for r in tool_results
        )

        follow_up_messages = messages + [
            _assistant_tool_call_message(msg),
            *tool_messages,
        ]
        try:
            follow_up = self._call_llm(messages=follow_up_messages)
            answer_text = follow_up.choices[0].message.content or ""
        except Exception as exc:
            err_lower = str(exc).lower()
            if "tool choice" not in err_lower and "called a tool" not in err_lower:
                raise
            logger.warning("Follow-up synthesis attempted extra tool call; falling back cleanly: %s", exc)
            plain_summary = "; ".join(json.dumps(r, default=str) for r in tool_results)
            try:
                fallback = self._call_llm(
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Summarize the provided tool result concisely in plain text. "
                                "Never call or output any tool invocation."
                            ),
                        },
                        {
                            "role": "user",
                            "content": f"User question: {query}\nTool result: {plain_summary}",
                        },
                    ],
                )
                answer_text = fallback.choices[0].message.content or ""
            except Exception as fallback_exc:
                fb_lower = str(fallback_exc).lower()
                if "tool choice" not in fb_lower and "called a tool" not in fb_lower:
                    raise
                answer_text = "; ".join(
                    str(r.get("message") or _phrase_calendar_result(c.function.name, r))
                    for c, r in zip(msg.tool_calls, tool_results)
                    if isinstance(r, dict)
                ) or "Done."
        out: dict = {
            "answer": answer_text,
            "sources": [],
            "used_tools": True,
            "tool_succeeded": succeeded,
        }
        action_required = _connect_action_required(
            tool_results
        ) or _confirmation_action_required(tool_results, [call.function.name for call in msg.tool_calls])
        if action_required:
            out["action_required"] = action_required
            if (
                action_required.get("type") == "confirmation_required"
                and action_required.get("provider") == "google_calendar"
                and not _CALENDAR_CONFIRMATION_CONTEXT_RE.search(out["answer"])
            ):
                out["answer"] = (out["answer"].rstrip() + "\n\n" + str(action_required.get("message", ""))).strip()
        if any(
            call.function.name in TIMETABLE_MUTATING_TOOL_NAMES
            and isinstance(result, dict)
            and not result.get("error")
            and result.get("status") not in (None, "confirmation_required")
            for call, result in zip(msg.tool_calls, tool_results)
        ):
            out["timetable_changed"] = True
        return out

    def _run_calendar_tool(self, tool_name: str, identity: dict) -> dict:
        """Execute a decided calendar MCP tool directly and phrase the result.
        The tool name is fixed by the intent gate and erp_id is injected from
        the verified identity, so the model never picks whose calendar is
        touched."""
        tool = calendar_mcp_registry().get(tool_name)
        if tool is None or identity["role"] not in tool.allowed_roles:
            return {"answer": "", "sources": [], "used_tools": False}

        try:
            result = tool.handler(identity)
        except Exception as e:  # noqa: BLE001 -- surfaced as a soft calendar error
            logger.exception("Calendar MCP tool %s raised", tool_name)
            result = {"error": str(e)}
        if not isinstance(result, dict):
            result = {}
        if "error" in result:
            logger.error("Calendar MCP tool %s errored: %s", tool_name, result["error"])

        out: dict = {
            "answer": _phrase_calendar_result(tool_name, result),
            "sources": [],
            "used_tools": True,
            "tool_succeeded": "error" not in result,
        }
        action_required = _connect_action_required(
            [result]
        ) or _confirmation_action_required([result], [tool_name])
        if action_required:
            out["action_required"] = action_required
        return out
