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
from .calendar_query_normalizer import (
    NormalizedIntentType,
    _check_unsupported_reason,
    strip_quoted_and_disclaimed_clauses,
)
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


def _weekday_relative_hints(today: datetime.date) -> str:
    """Build explicit 'this <Weekday>', 'next <Weekday>', and '<Weekday> after next' mappings."""
    parts: list[str] = []
    for dow in range(7):
        days_ahead = (dow - today.weekday()) % 7
        this_occ = today + datetime.timedelta(days=days_ahead)
        next_occ = today + datetime.timedelta(days=(7 if days_ahead == 0 else days_ahead))
        after_next = next_occ + datetime.timedelta(days=7)
        name = this_occ.strftime("%A")
        if days_ahead == 0:
            parts.append(
                f"{name}: today={today.isoformat()}, next={next_occ.isoformat()}, after next={after_next.isoformat()}"
            )
        else:
            parts.append(
                f"{name}: this/next={this_occ.isoformat()}, after next={after_next.isoformat()}"
            )
    # Next working day (Mon–Fri) & day after next working day
    d1 = today + datetime.timedelta(days=1)
    while d1.weekday() >= 5:
        d1 += datetime.timedelta(days=1)
    d2 = d1 + datetime.timedelta(days=1)
    while d2.weekday() >= 5:
        d2 += datetime.timedelta(days=1)
    parts.append(
        f"next working day={d1.strftime('%A %Y-%m-%d')}, "
        f"day after next working day={d2.strftime('%A %Y-%m-%d')}"
    )
    return "; ".join(parts)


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
    weekday_hints = _weekday_relative_hints(today)
    date_hints = _extract_query_date_hints(query)
    hint_line = f" Explicit date(s) in query: {'; '.join(date_hints)}." if date_hints else ""
    return {
        "role": "system",
        "content": (
            f"Current date and time: {now.strftime('%A, %Y-%m-%d, %H:%M')} IST. "
            f"14-day calendar reference (always copy weekdays verbatim from here, never compute in your head): {day_map}. "
            f"Explicit relative weekday dates: {weekday_hints}. "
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
  "tomorrow", "15/12/2026", "my daily schedule", "what does my academic day look like")
  or about being free/busy at a specific time ("am I free Friday
  2-4pm", "is 3pm free on Monday"), call check_my_schedule with that day
  or date (defaulting to day="today" for "daily schedule" / "my academic day",
  and start_time+end_time for a free/busy question) instead of
  get_my_timetable, and show ONLY that single day's classes (do NOT dump the full week).
  Always trust the "day", "date", and "free" values
  returned by the tool — never compute calendar weekdays in your head.
- For "when is my next class" / "my next lecture" / "upcoming lectures" /
  "any lectures coming up" / "next class after ...": ALWAYS call
  get_my_timetable (or get_my_teaching_schedule for faculty) directly in one step
  (do NOT call check_my_schedule first). Compare against the current IST day and time:
  ONLY treat a class on today's weekday as "next class" if its start_time is STRICTLY AFTER
  the current IST time; if all of today's classes have already ended (or started earlier than
  current IST time) or today has none, explicitly report that today's classes have ended and
  report the earliest scheduled class on the next upcoming weekday — NEVER present a past
  slot from earlier today as an upcoming "next class".
- For open-ended time-filtered day queries ("classes after 10 AM", "skip anything before 10 AM",
  "classes before 2 PM", "anything after 3"), call check_my_schedule with just day/date (omitting
  start_time and end_time, or passing only the single bound) to inspect the full day's classes,
  and filter/present only the matching classes.
- For relative-slot timetable edit requests ("second class", "last class", "between first and
  second class", "move my class to 5") or edits missing exact course/time details: ALWAYS call
  get_my_timetable (or check_my_schedule) FIRST to inspect the student's actual classes before
  calling update_my_timetable or asking a grounded clarification question. Never claim a class
  was added, moved, updated, or removed unless update_my_timetable actually returned
  status="applied" or status="confirmation_required".
- For any other phrasing of "my timetable" / "my schedule" / "show me my
  classes" / "show my calendar" / "view my calendar" — OR follow-up
  comparisons, counts, or slot checks referencing earlier turns (e.g.
  "which one is busier", "which class starts the latest", "is the next
  one a lab", "how many are left") — ALWAYS call get_my_timetable (or
  check_my_schedule for a specific day, or get_my_teaching_schedule for
  faculty) first and answer only from its live rows. Do NOT answer purely
  from prior conversation text without calling a tool. For questions about college hours, classes, or
  schedule — even if phrased as "what does my calendar say about my college
  hours?" — ALWAYS call get_my_timetable or check_my_schedule (do NOT rely
  only on calendar_status). Only call calendar_status when the user explicitly
  asks whether their Google Calendar is connected or linked.
- When asked to delete, remove, or undo a specific custom timetable change (e.g.,
  "delete my last change but keep the change before it"), ALWAYS call
  list_my_timetable_changes first to inspect the overrides, identify the specific
  target change (leaving earlier changes intact), and call undo_timetable_change
  for that specific override_id or ask the user to confirm before removing it.
- get_my_timetable/get_my_teaching_schedule returns the WHOLE week in one
  call -- reason over its rows to answer the specific question asked rather
  than reciting the full week every time; a count question ("how many labs
  this week") counts matching rows. Only list the whole week when the
  request actually asks for it ("show me my full timetable").
- For conversational schedule checks without a named day ("how busy am I today",
  "do I have a free afternoon", "when can I take a break"), call
  check_my_schedule(day="today") and answer directly from today's rows:
  summarize total classes, whether any afternoon (12:00-17:00) session exists,
  and the concrete free gaps between/after classes.
- For "first class/thing" or "last lecture/class" of a day, ALWAYS include the
  exact course code, course name, start-end time, session type, and room (and
  if asking for "last lecture" on a day with a later lab/tutorial, name the
  last lecture and briefly note the later lab/tutorial too).
- For "do I have back-to-back lectures/classes", call get_my_timetable (or
  check_my_schedule if a day is named) and report consecutive sessions with a
  gap of 15 minutes or less (e.g. 08:00-08:50 followed by 09:00-09:50), listing
  each back-to-back sequence by day, time, and course code/name.
- If a tool errors or returns no classes at all, say the timetable couldn't
  be loaded, then offer the next step: confirm the section (set_my_cohort) and
  electives (save_my_elective_selections).
- Write tools return a confirmation prompt on the first attempt; relay that
  prompt to the user as-is.
- When presenting list_my_timetable_changes to the user, NEVER include raw `id` / UUID
  strings in the visible table or text (they are internal IDs); number rows 1, 2, ... or omit IDs.
- Students may describe a timetable addition as
    Course ID -
    Days -
    Time -
  Parse it and call update_my_timetable with the equivalent fields.
- NEVER answer general university policy, attendance rule, grading, hostel, or admissions questions from memory — only answer the timetable/calendar part from tool outputs.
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
    r"\bmy\s+(?:\w+\s+){0,3}(?:time\s*table|(?:class\s+|teaching\s+|academic\s+)?(?:schedule|routine)|academic\s+commitments?|commitments?)\b"
    r"|\bmy\s+(?:next\s+)?(?:class(?:es)?|lectures?|labs?|tutorials?|periods?|sessions?)\b"
    r"|\bwhat\s+classes\s+do\s+i\s+have\b"
    r"|\bwhat\s+do\s+i\s+(?:have|teach)\s+(?:going\s+on\s+)?(?:" + _DAY_OR_RELATIVE + r")\b"
    r"|\b(?:do\s+i|i)\s+have\s+(?:any\s+)?(?:class(?:es)?|labs?|lectures?|tutorials?)\b"
    r"|\b(?:what'?s|what\s+is|when\s+is|when'?s)\s+(?:my\s+)?next\s+(?:class|lecture|lab|tutorial)\b"
    r"|\bmy\s+next\s+(?:class|lecture|lab|tutorial)(?:\s+when)?\b"
    r"|\b(?:am\s+i|i\s+am|i'?m|when\s+(?:am\s+i|i\s+am)|kab)\s+(?:free|not\s+tied\s+up)\b"
    r"|\bnot\s+tied\s+up\b"
    r"|\bhow\s+many\s+(?:classes?|labs?|lectures?|tutorials?)\s+(?:do\s+i\s+have|are\s+there)\b"
    r"|\bwhich\s+room\s+is\s+my\b"
    r"|\bwhere\s+is\s+my\s+(?:next\s+)?(?:class|lecture|lab|tutorial)\b"
    r"|\bwhat'?s\s+on\s+my\s+(?:time\s*table|schedule|plate)\b"
    r"|\bwhat\s+does\s+(?:my\s+(?:academic\s+)?(?:day|week)|today|tomm?or+ow|tmrw|this\s+week|next\s+week|my\s+(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs(?:day)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?))\s+look\s+like(?:\s+(?:academically|class[\s-]*wise))?\b"
    r"|\blook\s+like\s+(?:academically|class[\s-]*wise)\b"
    r"|\b(?:which|what|show(?:\s+me)?)\s+(?:the\s+)?days?\b.{0,25}\b(?:fewest|most|least|no|without)\s+(?:classes?|lectures?|labs?|tutorials?)\b"
    r"|\b(?:first|last|second[\s-]+last)\s+(?:two|three|2|3)?\s*(?:class(?:es)?|lectures?|labs?|tutorials?)\s+(?:on\s+|for\s+|today|tomm?or+ow|tmrw)\b"
    r"|\bwhen\s+can\s+i\s+(?:step\s+away|dip|grab)\s+(?:for\s+)?lunch\b"
    r"|\bsleep\s+in\b.{0,25}\b(?:" + _DAY_OR_RELATIVE + r"|morning)\b"
    r"|\b(?:day\s+after\s+(?:the\s+)?next\s+working\s+day|next\s+working\s+day)\b"
    r"|\bhow\s+busy\s+am\s+i\b"
    r"|\bdo\s+i\s+have\s+(?:a\s+)?free\s+(?:morning|afternoon|evening|day)\b"
    r"|\bwhen\s+can\s+i\s+take\s+(?:a\s+)?break\b"
    r"|\b(?:do\s+i\s+have|are\s+there)\s+(?:any\s+)?back[\s-]+to[\s-]+back\s+(?:classes?|lectures?|labs?|tutorials?|sessions?)\b"
    r"|\b(?:which|what)\s+electives?\s+(?:are|have\s+i|do\s+i\s+have)\s+(?:currently\s+)?(?:selected|chosen|enrolled|saved)\b"
    r"|\bmy\s+(?:current\s+|selected\s+)?electives?\b"
    r"|\b(?:my\s+)?(?:time\s*table|schedule|classes?|lectures?|labs?|tutorials?)\s+(?:for\s+)?(?:" + _DAY_OR_RELATIVE + r")\b"
    r"|\b(?:today'?s|tomm?or+ow'?s|tmrw'?s)\s+(?:time\s*table|schedule|classes?)\b"
    r"|\b(?:i\s+have\s+class\s+(?:tmrw|tomm?or+ow|today)|free\s+kab|kab\s+free|(?:mer[aeiy]|meri|agl[aei]|next)\s+(?:\w+\s+){0,2}(?:class(?:es)?|lectures?|labs?|tutorials?)\s+kab\s+(?:hai|hain))\b"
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
    r"\b(?:time\s*table|schedule|classes?|lectures?|labs?|tutorials?|sessions?|courses?|teaching\s+schedule|free\s+between|no\s+scheduled\s+classes|organized?|week|monday|tuesday|wednesday|thursday|friday|calendar|connected|electives?|am\s+i\s+free|you(?:'re|\s+are)\s+free|tomorrow\s+(?:morning|afternoon|evening))\b",
    re.IGNORECASE,
)
_FOLLOWUP_SCHEDULE_TURN_RE = re.compile(
    r"^\s*(?:(?:show\s+me|what\s+about|how\s+about|and|actually|no[, ]*|sorry[, ]*|i\s+meant|meant|what\s+do\s+i\s+have)\s+)*"
    r"(?:(?:next|this)\s+)?(?:" + _DAY_OR_RELATIVE + r"|tmrw|after\s+lunch|before\s+lunch|in\s+the\s+(?:morning|afternoon|evening)|same\s+time|"
    r"(?:the\s+)?(?:day\s+after|previous\s+day|day\s+before|next\s+day|other\s+one|first\s+one|second\s+one|last\s+one|before\s+that|after\s+that))\s*[.!?]*\s*$"
    r"|^\s*(?:no[,\s]+)?(?:only|just|all|show\s+all|only\s+show|show\s+only|just\s+show|filter\s+(?:by|to)|just\s+the)\s+(?:my\s+)?(?:labs?|lectures?|tutorials?|electives?|courses?|core|morning|afternoon|evening|classes?|sessions?|the\s+(?:first|last)\s+(?:two|three|one))\b"
    r"|^\s*(?:now\s+)?exclude\s+(?:labs?|lectures?|tutorials?|practicals?|electives?)\b"
    r"|^\s*compare\s+that\s+day\b"
    r"|^\s*how\s+many\s+(?:are\s+left|classes\s+are\s+there|are\s+there)\b"
    r"|^\s*(?:how\s+long\s+is\s+)?the\s+gap\s+between\s+them\b"
    r"|^\s*what\s+if\s+i\s+skip\s+(?:the\s+)?(?:first|second|third|last|next|that)\s+one\b"
    r"|^\s*which\s+one\s+is\s+(?:busier|lighter|heavier|easier)\b"
    r"|^\s*(?:actually|no[,\s]+(?:i\s+mean\s+)?)\s*(?:from|before|after)\s+\d{1,2}(?::\d{2})?(?:\s*(?:to|and|-)\s*\d{1,2}(?::\d{2})?)?\s*(?:am|pm)?\s*[.!?]*\s*$"
    r"|^\s*(?:actually\s+)?show\s+(?:the\s+)?(?:last|first)\s+(?:two|three|one|2|3)\b"
    r"|^\s*(?:and\s+)?after\s+my\s+(?:last|first|second)\s+(?:class|lecture|lab)\b"
    r"|^\s*(?:show\s+(?:me\s+)?(?:all\s+)?(?:the\s+)?gaps|show\s+(?:the\s+)?(?:full|complete)\s+(?:time\s*table|schedule)|show\s+(?:the\s+)?(?:complete\s+schedule\s+for\s+the\s+)?lighter\s+day)\b"
    r"|^\s*(?:is\s+that\s+time\s+completely\s+free|show\s+me\s+the\s+schedule\s+around\s+that\s+period)\b"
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
    recent = " ".join(str(t.get("content") or "") for t in history[-8:])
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
    eff = strip_quoted_and_disclaimed_clauses(query or "")
    if _check_unsupported_reason(eff) is not None:
        return False
    return bool(
        _OWN_SCHEDULE_PAT.search(eff)
        and not PUBLIC_PROGRAMME_OVERRIDE_PAT.search(eff)
        and not _NON_SCHEDULE_INTENT_PAT.search(eff)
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
        if status == "already_running":
            return message
        removed = result.get("removed", 0)
        return (
            f"Removed {removed} timetable event(s) that AURA had added to your "
            "Google Calendar."
        )
    return message or "Done."


_CALENDAR_WORD_PAT = r"(?:calendars?|calenders?|celenders?|celendars?|calandars?|calanders?)"

_CALENDAR_STATUS_RE = re.compile(
    rf"\b(?:{_CALENDAR_WORD_PAT}\s+(?:sync(?:hronization)?\s+)?status|sync(?:hronization)?\s+status|"
    rf"(?:{_CALENDAR_WORD_PAT}|it)\s+(?:is\s+)?(?:connected|linked)|"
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
    r".{0,60}\b(?:my\s+)?(?:time\s*table|schedule|class(?:es)?|lectures?|labs?|tutorials?)\b"
    r"|\b(?:my\s+)?(?:time\s*table|schedule|class(?:es)?|lectures?|labs?|tutorials?)\b.{0,60}"
    r"\b(?:change|edit|update|move|reschedule|shift|remove|delete|cancel|undo|revert)\b"
    r"|\b(?:delete|remove|undo|revert)\s+(?:my\s+)?(?:last|previous|latest|recent|oldest)\s+(?:timetable\s+)?(?:change|edit|override)s?\b"
    r"|\badd\b.{0,60}\b(?:class(?:es)?|lectures?|labs?|tutorials?)\b"
    r"|\b(?:extra|new|additional)\s+(?:class(?:es)?|lectures?|labs?|tutorials?)\b.{0,80}\b(?:add|put|include)\b"
    r"|\b(?:change|update|switch|set)\b.{0,40}\b(?:my\s+)?(?:lab\s+group|section|cohort|electives?)\b",
    re.IGNORECASE,
)
_CONTRADICTORY_OR_CANCELLED_SYNC_RE = re.compile(
    r"(?:\bsync\b.{0,50}\bbut\s+(?:do\s+not|don'?t)\s+sync\b"
    r"|\b(?:do\s+not|don'?t)\s+sync\b.{0,50}\bsync\b"
    r"|\bconfirm\b.{0,40}\b(?:cancelled|canceled)\b"
    r"|\b(?:go\s+ahead|confirm)\b.{0,40}\bbut\s+(?:do\s+not|don'?t)\b)",
    re.IGNORECASE,
)
_CALENDAR_EXPLICIT_CONTEXT_RE = re.compile(
    rf"(?:\b(?:unsync|synced|aura[\s-]*synced)\b|\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b)",
    re.IGNORECASE,
)
_CONFIRMATION_RE = re.compile(
    r"^\s*(?:(?:yes|yep|yeah|yup|sure|ok(?:ay)?)[,\s]+)?"
    r"(?:yes|yep|yeah|yup|sure|ok(?:ay)?|confirm(?:ed)?|proceed|"
    r"go\s+ahead|go\s+for\s+it|do\s+it(?:\s+for\s+me)?|do\s+that|"
    r"please(?:\s+do(?:\s+it(?:\s+for\s+me)?)?)?|please\s+proceed|sync\s+it)"
    r"(?:\s+(?:the\s+)?(?:sync(?:hronization|ing)?|changes?|updates?|edits?|timetable))?"
    r"[\s.!]*$",
    re.IGNORECASE,
)
# Two lookaheads from the start find both words in any order, in one pass each.
_CALENDAR_CONFIRMATION_CONTEXT_RE = re.compile(
    r"\A(?=.*?\bcalendar\b)(?=.*?\b(?:confirm|proceed|go\s+ahead)\b)"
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
    r"\A(?=.*?\bcalendar\b)(?=.*?\b(?:remove|delete|unsync|clear)\b)",
    re.IGNORECASE | re.DOTALL,
)
_TIMETABLE_EDIT_CONFIRMATION_CONTEXT_RE = re.compile(
    r"\A(?=.*?\b(?:timetable|schedule|class|lecture|lab|tutorial|cohort|section|electives?)\b)"
    r"(?=.*?\b(?:confirm|apply|proceed|save)\b)",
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
    r"|\b(?:optimi[sz]e|audit|analy[sz]e|balance)\b[^.!?\n]{0,40}\b(?:schedule|time\s*table|calendar|workload|study(?:\s+(?:plan|sessions?))?|week|day|days|sessions?)\b"
    r"|\b(?:check\s+(?:my\s+)?schedule\s+health|am\s+i\s+overloaded|catch\s+up\s+on\s+(?:my\s+)?goal|recover\s+missed\s+sessions?)\b"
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
    r"don'?t\s+do\s+(?:that|it)|forget\s+(?:that|it)|"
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


# Rooms and facilities are booked through campus offices, never through the calendar.
_CAMPUS_BOOKING_RE = re.compile(
    r"\b(?:hostel|accommodation|guest\s*-?\s*house|library|mess|sports|ground|court|auditorium|"
    r"transport|bus|cab)\s+(?:rooms?\s+|seats?\s+|facility\s+)?bookings?\b",
    re.IGNORECASE,
)


def _is_phase2_calendar_query(query: str, history: Optional[list[dict]] = None) -> bool:
    """Return True when the query clearly targets Phase 2 calendar planning/CRUD workflows."""
    q = strip_quoted_and_disclaimed_clauses(query or "")
    q = _CAMPUS_BOOKING_RE.sub(" ", q).strip()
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
    eff = strip_quoted_and_disclaimed_clauses(query or "")
    if _check_unsupported_reason(eff) is not None:
        return False
    if re.search(
        rf"\b(?:to|into|with|on|from|off|out\s+of)\s+(?:my\s+)?(?:google\s+)?{_CALENDAR_WORD_PAT}\b",
        eff,
        re.IGNORECASE,
    ):
        return False
    if _is_phase2_calendar_query(eff):
        return False
    return bool(_TIMETABLE_EDIT_RE.search(eff))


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
    eff = strip_quoted_and_disclaimed_clauses(query or "")
    if _is_phase2_calendar_query(eff, history):
        return False
    has_cal_cue = bool(_CALENDAR_EXPLICIT_CONTEXT_RE.search(eff))
    if _check_unsupported_reason(eff) is not None and not has_cal_cue:
        return False
    if _is_timetable_edit_intent(eff) and not re.search(
        rf"\b(?:from|off|in|on|out\s+of)\b.{{0,30}}\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b",
        eff,
        re.IGNORECASE,
    ):
        return False
    if _CALENDAR_UNSYNC_RE.search(eff):
        if re.search(r"\bclass(?:es)?\b", eff, re.IGNORECASE) and not has_cal_cue:
            return False
        return True
    if history and _CALENDAR_UNSYNC_FOLLOWUP_RE.fullmatch(eff):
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
    eff = strip_quoted_and_disclaimed_clauses(query or "")
    if _CONTRADICTORY_OR_CANCELLED_SYNC_RE.search(eff):
        return None
    if _check_unsupported_reason(eff) is not None:
        return None
    if _is_phase2_calendar_query(eff, history):
        return None
    previous = _previous_assistant(history)
    if _CONFIRMATION_RE.fullmatch(eff):
        if _CALENDAR_UNSYNC_CONFIRMATION_CONTEXT_RE.search(previous):
            return "unsync_timetable_from_calendar"
        if _CALENDAR_CONFIRMATION_CONTEXT_RE.search(previous):
            return "sync_timetable_to_calendar"

    if _CALENDAR_STATUS_RE.search(eff):
        return "calendar_status"

    if (
        _TIMETABLE_DETAILS_FETCH_RE.fullmatch(eff)
        and _TIMETABLE_SYNC_DETAILS_CONTEXT_RE.search(previous)
    ):
        return "sync_timetable_to_calendar"

    # Timetable edits use update_my_timetable even though they share verbs
    # ("add", "remove") with calendar requests.
    if _is_timetable_edit_intent(eff):
        return None
    # A first-time removal request returns no tool: the graph asks for
    # confirmation, and the "yes" hits the confirmation arm above.
    if _is_calendar_unsync_intent(eff, history) or (
        _CALENDAR_UNSYNC_RE.search(eff) and _CALENDAR_EXPLICIT_CONTEXT_RE.search(eff)
    ):
        return None
    if _CALENDAR_SYNC_RE.search(eff):
        return "sync_timetable_to_calendar"
    # Sync is idempotent, so re-running it on a "not synced" report is safe.
    if (
        _CALENDAR_SYNC_FOLLOWUP_RE.fullmatch(eff)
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
        handoff_mode: Optional[str] = None,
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
                **({"handoff_mode": handoff_mode} if handoff_mode else {}),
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
        if (
            tool_scope != SCOPE_PUBLIC_TIMETABLE
            and norm_usable
            and norm_intent_str in ("GET_MY_SCHEDULE", "GET_NEXT_CLASS")
        ):
            # Never drop calendar_status when the user mentions "calendar" (L6-12):
            # Groq gpt-oss-20b may still attempt calendar_status and throw HTTP 400
            # if it is missing from request.tools; keeping calendar_status (while
            # dropping mutating sync/unsync tools) prevents HTTP 400 and lets
            # the 2-round loop read the timetable cleanly.
            blocked_cal_tools = {"sync_timetable_to_calendar", "unsync_timetable_from_calendar"}
            if not re.search(r"\bcalendar\b", auth_query, re.IGNORECASE):
                blocked_cal_tools.add("calendar_status")
            tool_schemas = [
                ts for ts in tool_schemas
                if ts.get("function", {}).get("name") not in blocked_cal_tools
            ]
        if not tool_schemas:
            return {
                "answer": "",
                "sources": [],
                "used_tools": False,
                "needs_clarification": False,
                "is_refusal": False,
            }

        if tool_scope != SCOPE_PUBLIC_TIMETABLE:
            # Calendar tools take no model-chosen arguments, so a decided
            # calendar intent runs without asking the model to emit a call.
            required_tool = _required_calendar_tool(auth_query, history)
            if required_tool is None and norm_usable and tool_scope == SCOPE_PERSONAL_ACTIONS:
                if norm_intent_str == "CALENDAR_STATUS":
                    required_tool = "calendar_status"
                elif norm_intent_str == "SYNC_TIMETABLE":
                    required_tool = "sync_timetable_to_calendar"
            if required_tool and (handoff_mode != "read" or required_tool == "calendar_status"):
                from pipeline.model_call_budget import remaining_seconds
                remaining_seconds()
                return self._run_calendar_tool(required_tool, identity)

        response = self._call_llm(
            messages=messages,
            tools=tool_schemas,
            tool_choice="auto",
        )
        msg = response.choices[0].message

        allow_undo = bool(
            re.search(
                r"\b(?:undo|revert)\b|\b(?:delete|remove)\s+(?:my\s+)?(?:last|previous|latest|recent|oldest)\s+(?:timetable\s+)?(?:change|edit|override)s?\b",
                auth_query,
                re.IGNORECASE,
            )
        ) or (
            norm_usable and norm_intent_str == NormalizedIntentType.UNDO_TIMETABLE_CHANGE.value
        )

        if not msg.tool_calls:
            if tool_scope == SCOPE_PERSONAL_ACTIONS and allow_undo:
                list_tool = TIMETABLE_TOOL_REGISTRY.get("list_my_timetable_changes")
                if list_tool is not None and identity["role"] in list_tool.allowed_roles:
                    try:
                        changes_payload = list_tool.handler(identity)
                    except Exception:
                        changes_payload = {"changes": []}
                    changes = changes_payload.get("changes") if isinstance(changes_payload, dict) else None
                    if isinstance(changes, list):
                        if not changes:
                            return {
                                "answer": "You currently have no custom timetable changes or overrides to undo.",
                                "sources": [],
                                "used_tools": True,
                                "needs_clarification": False,
                                "is_refusal": False,
                            }
                        summary_lines = [
                            f"{idx}. {(c.get('course_code') or 'Custom').strip()} ({c.get('kind') or 'edit'}, {c.get('day') or 'day N/A'}"
                            + (f" — {c.get('note')}" if c.get("note") else "")
                            + ")"
                            for idx, c in enumerate(changes[:8], start=1)
                            if isinstance(c, dict)
                        ]
                        return {
                            "answer": (
                                "Custom timetable overrides are stored per slot rather than a linear undo stack, "
                                "so I can't tell which one you added most recently without your confirmation. "
                                "Here are your current custom changes:\n"
                                + "\n".join(summary_lines)
                                + "\n\nPlease tell me which numbered change you want to remove, and I'll remove only that one while keeping the rest."
                            ),
                            "sources": [],
                            "used_tools": True,
                            "needs_clarification": True,
                            "is_refusal": False,
                        }
            ans_text = msg.content or ""
            is_clarify, is_refusal = self._classify_no_tool_response(ans_text)
            if (
                tool_scope == SCOPE_PERSONAL
                and not is_clarify
                and not is_refusal
                and history
                and is_own_timetable_followup(auth_query, history)
            ):
                read_tool_name = (
                    "get_my_teaching_schedule"
                    if identity.get("role") == "faculty"
                    else "get_my_timetable"
                )
                read_tool = TIMETABLE_TOOL_REGISTRY.get(read_tool_name)
                if read_tool is not None and identity["role"] in read_tool.allowed_roles:
                    from pipeline.model_call_budget import remaining_seconds
                    remaining_seconds()
                    try:
                        read_res = read_tool.handler(identity)
                    except Exception as exc:
                        read_res = {"error": str(exc)}
                    if isinstance(read_res, dict) and not read_res.get("error"):
                        synth_msgs = messages + [
                            {
                                "role": "system",
                                "content": (
                                    f"Verified {read_tool_name} result: "
                                    + json.dumps(read_res, default=str)
                                    + "\nAnswer the user's question concisely using only these live timetable rows."
                                ),
                            }
                        ]
                        try:
                            synth = self._call_llm(messages=synth_msgs)
                            synth_text = (synth.choices[0].message.content or "").strip()
                        except Exception:
                            synth_text = ans_text.strip()
                        if synth_text:
                            return {
                                "answer": synth_text,
                                "sources": [],
                                "used_tools": True,
                                "needs_clarification": False,
                                "is_refusal": False,
                            }
            return {
                "answer": ans_text,
                "sources": [],
                "used_tools": False,
                "needs_clarification": is_clarify,
                "is_refusal": is_refusal,
            }

        allowed_names = {
            ts.get("function", {}).get("name")
            for ts in tool_schemas
            if isinstance(ts, dict)
        }
        # Calendar writes are dispatched only by the deterministic intent gate above.
        allowed_names.difference_update({"sync_timetable_to_calendar", "unsync_timetable_from_calendar"})
        if tool_scope != SCOPE_PERSONAL_ACTIONS or handoff_mode == "read":
            allowed_names.difference_update(TIMETABLE_MUTATING_TOOL_NAMES)
        if not allow_undo:
            allowed_names.discard("undo_timetable_change")

        def _execute_tool_batch(tool_calls_batch: list) -> tuple[list[dict], list[dict]]:
            batch_messages: list[dict] = []
            batch_results: list[dict] = []
            from pipeline.model_call_budget import remaining_seconds
            for call in tool_calls_batch:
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

                batch_results.append(result if isinstance(result, dict) else {})
                batch_messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, default=str),
                })
            return batch_messages, batch_results

        # Reject the whole batch before executing any side effects.
        if len(msg.tool_calls) > 4:
            return {
                "answer": "Please request up to four timetable actions at a time.",
                "sources": [],
                "used_tools": False,
                "needs_clarification": False,
                "is_refusal": True,
            }

        tool_messages, tool_results = _execute_tool_batch(list(msg.tool_calls))
        all_tool_calls = list(msg.tool_calls)
        all_tool_results = list(tool_results)

        follow_up_messages = messages + [
            _assistant_tool_call_message(msg),
            *tool_messages,
        ]
        # Never pass tool_choice="none" (Groq gpt-oss-20b rejects with HTTP 400).
        # Pass tools=tool_schemas, tool_choice="auto" to allow a bounded 2nd round
        # (e.g. read-then-write for relative-slot edits) while preserving role="tool" messages.
        answer_text = ""
        try:
            follow_up = self._call_llm(
                messages=follow_up_messages,
                tools=tool_schemas,
                tool_choice="auto",
            )
            follow_msg = follow_up.choices[0].message
        except Exception as followup_exc:
            from ..model_call_budget import ModelBudgetExceeded
            if isinstance(followup_exc, ModelBudgetExceeded):
                raise
            logger.warning("Follow-up synthesis call failed after Round-1 tools; trying plain fallback: %s", followup_exc)
            follow_msg = None

        if follow_msg is not None:
            if getattr(follow_msg, "tool_calls", None):
                round2_calls = list(follow_msg.tool_calls)[:4]
                r2_messages, r2_results = _execute_tool_batch(round2_calls)
                all_tool_calls.extend(round2_calls)
                all_tool_results.extend(r2_results)
            else:
                answer_text = (follow_msg.content or "").strip()

        has_applied_write = any(
            c.function.name in TIMETABLE_MUTATING_TOOL_NAMES
            and isinstance(r, dict)
            and not r.get("error")
            and r.get("status") not in (None, "confirmation_required")
            for c, r in zip(all_tool_calls, all_tool_results)
        )
        has_pending_confirm = any(
            isinstance(r, dict) and r.get("status") == "confirmation_required"
            for r in all_tool_results
        )
        hallucinated_write = bool(
            tool_scope == SCOPE_PERSONAL_ACTIONS
            and not has_applied_write
            and not has_pending_confirm
            and answer_text
            and re.search(
                r"(?:\b(?:i(?:'ve|\s+have)?|successfully)\s+(?:added|moved|removed|deleted|updated|changed|reverted|saved|cancelled|canceled|shifted)\b"
                r"|\bhas\s+been\s+(?:added|moved|removed|deleted|updated|changed|reverted|saved|cancelled|canceled|shifted)\b)",
                answer_text,
                re.IGNORECASE,
            )
        )

        if not answer_text or hallucinated_write:
            plain_summary = "; ".join(
                f"{c.function.name}: {json.dumps(r, default=str)}"
                for c, r in zip(all_tool_calls, all_tool_results)
            )
            mutation_guard = (
                "A write tool returned status='confirmation_required'; present the preview clearly and ask the user to confirm."
                if has_pending_confirm and not has_applied_write
                else (
                    "No timetable write/edit/delete tool was applied in the tool results; "
                    "NEVER claim you added, moved, updated, removed, or deleted any class. "
                    "Answer only from the retrieved schedule or ask the user to clarify what exact change to apply."
                    if not has_applied_write
                    else "A timetable write tool succeeded (status='applied'); summarize the confirmed change concisely."
                )
            )
            try:
                fallback = self._call_llm(
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Summarize the provided tool results concisely in plain text. "
                                "Never call or output any tool invocation. "
                                + mutation_guard
                            ),
                        },
                        {
                            "role": "user",
                            "content": f"User question: {query}\nTool results: {plain_summary}",
                        },
                    ],
                )
                answer_text = (fallback.choices[0].message.content or "").strip()
            except Exception as fallback_exc:
                from ..model_call_budget import ModelBudgetExceeded
                if isinstance(fallback_exc, ModelBudgetExceeded):
                    raise
                fb_lower = str(fallback_exc).lower()
                is_tool_choice_err = "tool choice" in fb_lower or "called a tool" in fb_lower
                if not is_tool_choice_err and not (
                    has_pending_confirm or has_applied_write or any(
                        isinstance(r, dict) and r and "error" not in r for r in all_tool_results
                    )
                ):
                    raise
                logger.warning("Plain-text synthesis failed after tool execution; using deterministic fallback: %s", fallback_exc)
                parts_out = []
                for c, r in zip(all_tool_calls, all_tool_results):
                    if not isinstance(r, dict):
                        continue
                    if r.get("message"):
                        parts_out.append(str(r["message"]))
                    elif c.function.name in {"calendar_status", "preview_timetable_sync", "sync_timetable_to_calendar", "unsync_timetable_from_calendar"}:
                        parts_out.append(_phrase_calendar_result(c.function.name, r))
                    elif "classes" in r or "timetable" in r:
                        rows = r.get("classes") or r.get("timetable") or []
                        if rows:
                            parts_out.append(
                                "Retrieved schedule: "
                                + "; ".join(
                                    f"{row.get('day', '')} {row.get('start_time', '')}-{row.get('end_time', '')} {row.get('course_code', '')}".strip()
                                    for row in rows[:8]
                                )
                            )
                        else:
                            parts_out.append("No classes found in the retrieved schedule.")
                    elif "changes" in r:
                        ch = r.get("changes") or []
                        parts_out.append(f"Found {len(ch)} custom timetable change(s). Please specify which one to update or undo.")
                answer_text = "; ".join(parts_out) or (
                    "Please confirm the proposed timetable change to apply it."
                    if has_pending_confirm
                    else "Here are the retrieved timetable details."
                )

        succeeded = any(
            isinstance(r, dict) and r and "error" not in r for r in all_tool_results
        )
        out: dict = {
            "answer": answer_text,
            "sources": [],
            "used_tools": True,
            "tool_succeeded": succeeded,
            "needs_clarification": False,
            "is_refusal": False,
        }
        action_required = _connect_action_required(
            all_tool_results
        ) or _confirmation_action_required(all_tool_results, [call.function.name for call in all_tool_calls])
        if action_required:
            out["action_required"] = action_required
            if (
                action_required.get("type") == "confirmation_required"
                and action_required.get("provider") == "google_calendar"
                and not _CALENDAR_CONFIRMATION_CONTEXT_RE.search(out["answer"])
            ):
                out["answer"] = (out["answer"].rstrip() + "\n\n" + str(action_required.get("message", ""))).strip()
        if has_applied_write:
            out["timetable_changed"] = True
        return out

    @staticmethod
    def _classify_no_tool_response(answer: str) -> tuple[bool, bool]:
        ans = (answer or "").strip()
        if not ans:
            return False, False
        if re.match(
            r"^(?:i\s+(?:couldn'?t|could\s+not|can'?t|cannot|am\s+unable\s+to)\s+(?:help|assist|answer)|"
            r"sorry,?\s+i\s+(?:couldn'?t|can'?t)\s+help)\b",
            ans,
            re.IGNORECASE,
        ):
            return False, False
        if re.search(
            r"\b(?:not\s+(?:permitted|allowed|supported)|cannot\s+(?:modify\s+the\s+official|access\s+another|book|invent|fabricate|delete\s+all)|"
            r"restricted\s+to|only\s+(?:modify|access)\s+your\s+own)\b",
            ans,
            re.IGNORECASE,
        ):
            return False, True
        if "?" in ans or re.search(
            r"\b(?:please\s+(?:specify|clarify|share|provide|confirm)|which\s+(?:class|course|day|time|event)|did\s+you\s+mean|am\s+or\s+pm)\b",
            ans,
            re.IGNORECASE,
        ):
            return True, False
        return False, False

    def _run_calendar_tool(self, tool_name: str, identity: dict) -> dict:
        """Execute a decided calendar MCP tool directly and phrase the result.
        The tool name is fixed by the intent gate and erp_id is injected from
        the verified identity, so the model never picks whose calendar is
        touched."""
        tool = calendar_mcp_registry().get(tool_name)
        if tool is None or identity["role"] not in tool.allowed_roles:
            return {
                "answer": "",
                "sources": [],
                "used_tools": False,
                "needs_clarification": False,
                "is_refusal": False,
            }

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
            "needs_clarification": False,
            "is_refusal": False,
        }
        action_required = _connect_action_required(
            [result]
        ) or _confirmation_action_required([result], [tool_name])
        if action_required:
            out["action_required"] = action_required
        return out
