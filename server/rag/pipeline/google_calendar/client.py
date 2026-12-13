"""
Google Calendar API client.

Wraps the Google Calendar API v3 token handling. Historically this module
only ever fetched events (faculty `calendar.readonly` grant, for
slot_service.py). As of v8 it also backs the student write flow in
writer.py / timetable_sync.py, which holds a `calendar.events` grant
instead — but token refresh is scope-agnostic, so `get_valid_access_token`
below is shared by both. This file itself still never calls a Calendar
API write endpoint; see writer.py for that.

Required env vars:
  GOOGLE_CALENDAR_CLIENT_ID
  GOOGLE_CALENDAR_CLIENT_SECRET
"""

import os
import datetime
import requests

from .retry import with_backoff
from .token_vault import get_tokens, store_tokens, CalendarNotLinked, SCOPE_READONLY

GOOGLE_TOKEN_URL    = "https://oauth2.googleapis.com/token"
GOOGLE_EVENTS_URL   = "https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events"
GOOGLE_FREEBUSY_URL = "https://www.googleapis.com/calendar/v3/freeBusy"


def _google_client_id() -> str:
    # Lazy — env may be injected after import (tests, dotenv after cold start).
    return os.environ.get("GOOGLE_CALENDAR_CLIENT_ID", "").strip()


def _google_client_secret() -> str:
    return os.environ.get("GOOGLE_CALENDAR_CLIENT_SECRET", "").strip()


def _refresh_access_token(erp_id: str, refresh_token: str, current_scope: str) -> str:
    # Exchange the stored refresh token for a new access token.
    # current_scope is passed in from _get_valid_access_token to avoid
    # a redundant vault read inside here (Bug 5 fix).
    client_id = _google_client_id()
    client_secret = _google_client_secret()
    if not client_id or not client_secret:
        raise RuntimeError("GOOGLE_CALENDAR_CLIENT_ID / GOOGLE_CALENDAR_CLIENT_SECRET not configured.")
    resp = requests.post(GOOGLE_TOKEN_URL, data={
        "client_id":     client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type":    "refresh_token",
    }, timeout=10)
    resp.raise_for_status()
    data       = resp.json()
    new_access = data["access_token"]
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    expiry = now_utc + datetime.timedelta(seconds=data.get("expires_in", 3600))
    # Persist the refreshed token — preserve the caller-supplied scope so a
    # student's SCOPE_EVENTS grant isn't silently downgraded to SCOPE_READONLY.
    store_tokens(erp_id, new_access, data.get("refresh_token") or refresh_token,
                 expiry.isoformat(), scope=current_scope, refresh_only=True)
    return new_access


def _get_valid_access_token(erp_id: str) -> str:
    tokens = get_tokens(erp_id)
    raw_expiry = str(tokens["token_expiry"]).replace("Z", "+00:00")
    expiry = datetime.datetime.fromisoformat(raw_expiry)
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=datetime.timezone.utc)
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if now_utc >= expiry - datetime.timedelta(minutes=5):
        return _refresh_access_token(
            erp_id,
            tokens["refresh_token"],
            tokens.get("scope", SCOPE_READONLY),
        )
    return tokens["access_token"]


# Public alias — writer.py (student write flow) uses this name; kept the
# "_"-prefixed one too since slot_service.py already imports it that way.
get_valid_access_token = _get_valid_access_token


def get_events_on_date(erp_id: str, date: datetime.date) -> list[dict]:
    # Fetches all calendar events for a faculty member on a given date.
    # Returns a list of {summary, start, end, is_busy} dicts.
    access_token = _get_valid_access_token(erp_id)
    import zoneinfo
    tz = zoneinfo.ZoneInfo("Asia/Kolkata")
    day_start = datetime.datetime.combine(date, datetime.time.min, tzinfo=tz)
    day_end = day_start + datetime.timedelta(days=1)

    resp = requests.get(
        GOOGLE_EVENTS_URL.format(cal_id="primary"),
        headers={"Authorization": f"Bearer {access_token}"},
        params={
            "timeMin":      day_start.isoformat(),
            "timeMax":      day_end.isoformat(),
            "singleEvents": True,
            "orderBy":      "startTime",
        },
        timeout=10,
    )
    resp.raise_for_status()
    items = resp.json().get("items", [])
    return [
        {
            "summary":  item.get("summary", "(No title)"),
            "start":    item.get("start", {}).get("dateTime", item.get("start", {}).get("date")),
            "end":      item.get("end",   {}).get("dateTime", item.get("end",   {}).get("date")),
            "is_busy":  item.get("transparency", "opaque") != "transparent",
        }
        for item in items
    ]


def query_free_busy(
    erp_id: str,
    time_min_iso: str,
    time_max_iso: str,
    calendar_ids: list[str] | None = None,
) -> dict:
    """Query Google Calendar v3 freeBusy API for `erp_id` across `calendar_ids`.

    Google's `POST /freeBusy` endpoint requires `calendar.readonly`,
    `calendar.freebusy`, or full `calendar` OAuth scope and returns HTTP 403
    for tokens holding only `calendar.events`. Callers supporting event-only
    tokens should invoke `reader.list_free_busy_normalized()`, which handles that
    403 cleanly by falling back to privacy-stripped `list_events_in_range()`.
    """
    access_token = _get_valid_access_token(erp_id)
    cleaned_cals: list[str] = []
    for cid in calendar_ids or ["primary"]:
        val = str(cid or "").strip()
        if val and val not in cleaned_cals:
            cleaned_cals.append(val)
    if not cleaned_cals:
        cleaned_cals = ["primary"]

    payload = {
        "timeMin": time_min_iso,
        "timeMax": time_max_iso,
        "items": [{"id": cid} for cid in cleaned_cals],
    }
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    resp = with_backoff(
        lambda: requests.post(
            GOOGLE_FREEBUSY_URL,
            headers=headers,
            json=payload,
            timeout=10,
        ),
        operation="query_free_busy",
    )
    return resp.json()
