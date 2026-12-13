"""
Read-only Google Calendar range query helpers for Phase 2 planning & verification.

STRICTLY READ-ONLY MODULE:
  test_write_tool_removal.py enforces via AST inspection that NO file in
  pipeline/google_calendar/ contains un-allowlisted attribute calls matching
  post/put/patch/delete/insert/update/write (including dict.update()).
  Keep this module purely read-only.
"""

from __future__ import annotations

import datetime
import logging
import zoneinfo
from typing import Any

import requests

from . import client as gcal_client
from .client import GOOGLE_EVENTS_URL, get_valid_access_token
from .retry import MaxRetriesExceeded, with_backoff
from .token_vault import (
    CalendarNotLinked,
    CalendarVaultError,
    get_preferences,
    is_linked,
)

logger = logging.getLogger("aura.gcal.reader")

_MAX_PAGES = 10
_PAGE_SIZE = 250
_DEFAULT_TZ = "Asia/Kolkata"


def _extract_meet_link(item: dict[str, Any]) -> str | None:
    if item.get("hangoutLink"):
        return str(item["hangoutLink"])
    conf = item.get("conferenceData")
    if isinstance(conf, dict):
        for entry in conf.get("entryPoints") or []:
            if isinstance(entry, dict) and entry.get("entryPointType") == "video" and entry.get("uri"):
                return str(entry["uri"])
    return None


def _normalize_attendees(raw_attendees: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_attendees, list):
        return []
    out: list[dict[str, Any]] = []
    for att in raw_attendees:
        if not isinstance(att, dict):
            continue
        email = str(att.get("email") or "").strip().lower()
        if not email:
            continue
        out.append({
            "email": email,
            "display_name": att.get("displayName") or att.get("display_name"),
            "response_status": att.get("responseStatus") or att.get("response_status") or "needsAction",
            "optional": bool(att.get("optional", False)),
            "self": bool(att.get("self", False)),
            "organizer": bool(att.get("organizer", False)),
        })
    return out


def _normalize_event(item: dict[str, Any], calendar_id: str) -> dict[str, Any]:
    """Normalize a Google Calendar v3 Event resource for deterministic planning."""
    priv = (item.get("extendedProperties") or {}).get("private") or {}
    start_obj = item.get("start") or {}
    end_obj = item.get("end") or {}
    all_day = "date" in start_obj and "dateTime" not in start_obj
    start_val = start_obj.get("dateTime") or start_obj.get("date")
    end_val = end_obj.get("dateTime") or end_obj.get("date")
    raw_org = item.get("organizer")
    organizer = (
        {
            "email": str(raw_org.get("email") or "").strip().lower() or None,
            "display_name": raw_org.get("displayName"),
            "self": bool(raw_org.get("self", False)),
        }
        if isinstance(raw_org, dict)
        else None
    )
    return {
        "id": item.get("id"),
        "calendar_id": calendar_id,
        "etag": item.get("etag"),
        "status": item.get("status") or "confirmed",
        "summary": item.get("summary") or "(No title)",
        "description": item.get("description") or "",
        "location": item.get("location") or "",
        "start": start_val,
        "end": end_val,
        "all_day": all_day,
        "transparency": item.get("transparency") or "opaque",
        "attendees": _normalize_attendees(item.get("attendees")),
        "organizer": organizer,
        "hangout_link": _extract_meet_link(item),
        "html_link": item.get("htmlLink"),
        "conference_data": item.get("conferenceData") if isinstance(item.get("conferenceData"), dict) else None,
        "aura_managed": str(priv.get("aura_managed", "")).lower() == "true",
        "aura_slot_key": priv.get("aura_slot_key"),
        "aura_task_id": priv.get("aura_task_id"),
        "aura_action_id": priv.get("aura_action_id"),
        "aura_kind": priv.get("aura_kind"),
    }


def _classify_http_status(exc: Exception) -> tuple[str, str]:
    """Map Google HTTP / retry exceptions to safe status + sanitized message."""
    inner = getattr(exc, "last_exc", exc)
    if isinstance(inner, requests.HTTPError) and inner.response is not None:
        code = inner.response.status_code
        if code == 401:
            return "token_expired", "Google Calendar authorization expired. Please reconnect your calendar."
        if code == 400:
            try:
                err_code = str(inner.response.json().get("error", ""))
            except Exception:
                err_code = ""
            if "invalid_grant" in err_code.lower():
                return "token_expired", "Google Calendar authorization expired. Please reconnect your calendar."
            return "fetch_failed", "Google Calendar rejected the event list request (HTTP 400)."
        if code == 403:
            try:
                reason = inner.response.json().get("error", {}).get("errors", [{}])[0].get("reason", "")
            except Exception:
                reason = ""
            if reason in {"rateLimitExceeded", "userRateLimitExceeded"}:
                return "rate_limited", "Google Calendar rate limit reached. Please try again shortly."
            return "fetch_failed", "Google Calendar permission denied (HTTP 403)."
        if code == 429:
            return "rate_limited", "Google Calendar rate limit reached. Please try again shortly."
        if code in (404, 410):
            return "not_found", f"Calendar not found (HTTP {code})."
        return "fetch_failed", f"Google Calendar request failed (HTTP {code})."
    if isinstance(inner, requests.RequestException):
        return "fetch_failed", "Could not reach Google Calendar right now."
    if isinstance(exc, MaxRetriesExceeded):
        return "rate_limited", "Google Calendar is temporarily unavailable after retries."
    return "fetch_failed", "Could not fetch Google Calendar events right now."


def _ensure_aware(dt: datetime.datetime, tz_name: str) -> datetime.datetime:
    if dt.tzinfo is not None:
        return dt
    try:
        tz = zoneinfo.ZoneInfo(tz_name)
    except Exception:
        tz = zoneinfo.ZoneInfo(_DEFAULT_TZ)
    return dt.replace(tzinfo=tz)


def list_events_in_range(
    erp_id: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    *,
    calendar_ids: list[str] | None = None,
    include_cancelled: bool = False,
) -> dict[str, Any]:
    """
    Fetch Google Calendar events in [start_dt, end_dt) across user calendars.

    Never raises for link/vault/upstream failures; instead returns an explicit
    `status` so downstream conflict detection never treats incomplete data as
    proof that a slot is free.
    """
    if not erp_id or not str(erp_id).strip():
        return {
            "status": "fetch_failed",
            "events": [],
            "calendars_checked": [],
            "warnings": [],
            "error": "Missing erp_id.",
        }

    if not is_linked(erp_id):
        return {
            "status": "not_connected",
            "events": [],
            "calendars_checked": [],
            "warnings": [],
            "error": "Google Calendar is not connected.",
        }

    try:
        prefs = get_preferences(erp_id)
    except CalendarNotLinked:
        return {
            "status": "not_connected",
            "events": [],
            "calendars_checked": [],
            "warnings": [],
            "error": "Google Calendar is not connected.",
        }
    except CalendarVaultError:
        return {
            "status": "vault_error",
            "events": [],
            "calendars_checked": [],
            "warnings": [],
            "error": "Stored Google Calendar credentials could not be read. Please reconnect your calendar.",
        }
    except Exception as exc:
        logger.warning("Failed loading preferences for %s: %s", erp_id, type(exc).__name__)
        prefs = {"calendar_id": "primary", "timezone": _DEFAULT_TZ, "exam_calendar_id": None}

    tz_name = prefs.get("timezone") or _DEFAULT_TZ
    start_aware = _ensure_aware(start_dt, tz_name)
    end_aware = _ensure_aware(end_dt, tz_name)
    if end_aware <= start_aware:
        return {
            "status": "fetch_failed",
            "events": [],
            "calendars_checked": [],
            "warnings": [],
            "error": "end_dt must be strictly after start_dt.",
        }

    if calendar_ids is not None:
        raw_cals = calendar_ids
    else:
        raw_cals = [prefs.get("calendar_id") or "primary"]
        if prefs.get("exam_calendar_id"):
            raw_cals.append(prefs["exam_calendar_id"])

    target_cals: list[str] = []
    for cid in raw_cals:
        cleaned = str(cid or "").strip()
        if cleaned and cleaned not in target_cals:
            target_cals.append(cleaned)
    if not target_cals:
        target_cals = ["primary"]

    try:
        access_token = get_valid_access_token(erp_id)
    except CalendarNotLinked:
        return {
            "status": "not_connected",
            "events": [],
            "calendars_checked": [],
            "warnings": [],
            "error": "Google Calendar is not connected.",
        }
    except CalendarVaultError:
        return {
            "status": "vault_error",
            "events": [],
            "calendars_checked": [],
            "warnings": [],
            "error": "Stored Google Calendar credentials could not be read. Please reconnect your calendar.",
        }
    except Exception as exc:
        err_status, err_msg = _classify_http_status(exc)
        logger.warning("Failed obtaining access token for %s: %s", erp_id, type(exc).__name__)
        return {
            "status": err_status,
            "events": [],
            "calendars_checked": [],
            "warnings": [],
            "error": err_msg,
        }

    headers = {"Authorization": f"Bearer {access_token}"}
    all_events: list[dict[str, Any]] = []
    calendars_checked: list[str] = []
    warnings: list[str] = []
    failed_cals: list[tuple[str, str, str]] = []
    truncated = False

    for cal_id in target_cals:
        cal_events: list[dict[str, Any]] = []
        page_token: str | None = None
        cal_ok = True
        for page_num in range(_MAX_PAGES):
            params: dict[str, Any] = {
                "timeMin": start_aware.isoformat(),
                "timeMax": end_aware.isoformat(),
                "singleEvents": True,
                "orderBy": "startTime",
                "maxResults": _PAGE_SIZE,
            }
            if include_cancelled:
                params["showDeleted"] = "true"
            else:
                params["showDeleted"] = "false"
            if page_token:
                params["pageToken"] = page_token

            url = GOOGLE_EVENTS_URL.format(cal_id=cal_id)
            try:
                resp = with_backoff(
                    lambda u=url, p=params: gcal_client.http_transport(requests).get(
                        u, headers=headers, params=p, timeout=gcal_client.GOOGLE_HTTP_TIMEOUT
                    ),
                    operation="list_events_in_range",
                )
                payload = resp.json()
            except Exception as exc:
                err_status, err_msg = _classify_http_status(exc)
                logger.warning(
                    "Calendar read failed for %s cal=%s: %s (%s)",
                    erp_id,
                    cal_id,
                    err_status,
                    type(exc).__name__,
                )
                failed_cals.append((cal_id, err_status, err_msg))
                warnings.append(f"Calendar '{cal_id}': {err_msg}")
                cal_ok = False
                break

            items = payload.get("items") or []
            for item in items:
                if not isinstance(item, dict):
                    continue
                if not include_cancelled and item.get("status") == "cancelled":
                    continue
                cal_events.append(_normalize_event(item, cal_id))

            page_token = payload.get("nextPageToken")
            if not page_token:
                break
            if page_num == _MAX_PAGES - 1 and page_token:
                truncated = True
                warnings.append(
                    f"Calendar '{cal_id}' exceeded {_MAX_PAGES} pages; results may be incomplete."
                )

        if cal_ok:
            calendars_checked.append(cal_id)
            all_events.extend(cal_events)

    if not calendars_checked:
        # All requested calendars failed. Surface the strongest status.
        statuses = [s for _, s, _ in failed_cals]
        if "token_expired" in statuses:
            final_status = "token_expired"
        elif "rate_limited" in statuses:
            final_status = "rate_limited"
        else:
            final_status = "fetch_failed"
        first_err = failed_cals[0][2] if failed_cals else "Could not fetch Google Calendar events."
        return {
            "status": final_status,
            "events": [],
            "calendars_checked": [],
            "warnings": warnings,
            "error": first_err,
        }

    if failed_cals or truncated:
        return {
            "status": "partial",
            "events": all_events,
            "calendars_checked": calendars_checked,
            "warnings": warnings,
            "error": warnings[0] if warnings else None,
        }

    return {
        "status": "ok",
        "events": all_events,
        "calendars_checked": calendars_checked,
        "warnings": warnings,
        "error": None,
    }


def _events_to_opaque_busy(events: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Project normalized Google Calendar events down to opaque free/busy/tentative spans."""
    busy: list[dict[str, str]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        status = str(ev.get("status") or "confirmed").lower()
        if status == "cancelled":
            continue
        if str(ev.get("transparency") or "opaque").lower() == "transparent":
            continue
        start_val = ev.get("start")
        end_val = ev.get("end")
        if not start_val or not end_val:
            continue
        state = "tentative" if status == "tentative" else "busy"
        busy.append({
            "start": str(start_val),
            "end": str(end_val),
            "availability_state": state,
        })
    return busy


def list_free_busy_normalized(
    erp_id: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    *,
    calendar_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Retrieve privacy-stripped busy/tentative intervals for `erp_id`.

    Prefers Google Calendar's `freeBusy` endpoint and falls back per-calendar to
    `list_events_in_range` (immediately stripping titles, descriptions,
    locations, and event IDs) only when `freeBusy` fails or reports calendar
    errors. Never treats unlinked/errored calendars as completely free.
    """
    if not erp_id or not str(erp_id).strip():
        return {
            "status": "fetch_failed",
            "busy": [],
            "completeness": "unavailable",
            "calendars_checked": [],
            "warnings": ["Missing erp_id."],
            "error": "Missing erp_id.",
        }

    if not is_linked(erp_id):
        return {
            "status": "not_connected",
            "busy": [],
            "completeness": "calendar_unlinked",
            "calendars_checked": [],
            "warnings": ["Google Calendar is not connected."],
            "error": "Google Calendar is not connected.",
        }

    try:
        prefs = get_preferences(erp_id)
    except CalendarNotLinked:
        return {
            "status": "not_connected",
            "busy": [],
            "completeness": "calendar_unlinked",
            "calendars_checked": [],
            "warnings": ["Google Calendar is not connected."],
            "error": "Google Calendar is not connected.",
        }
    except CalendarVaultError:
        return {
            "status": "vault_error",
            "busy": [],
            "completeness": "calendar_unlinked",
            "calendars_checked": [],
            "warnings": ["Stored Google Calendar credentials could not be read."],
            "error": "Stored Google Calendar credentials could not be read. Please reconnect your calendar.",
        }
    except Exception as exc:
        logger.warning("Failed loading preferences for %s: %s", erp_id, type(exc).__name__)
        prefs = {"calendar_id": "primary", "timezone": _DEFAULT_TZ, "exam_calendar_id": None}

    tz_name = prefs.get("timezone") or _DEFAULT_TZ
    start_aware = _ensure_aware(start_dt, tz_name)
    end_aware = _ensure_aware(end_dt, tz_name)
    if end_aware <= start_aware:
        return {
            "status": "fetch_failed",
            "busy": [],
            "completeness": "unavailable",
            "calendars_checked": [],
            "warnings": ["end_dt must be strictly after start_dt."],
            "error": "end_dt must be strictly after start_dt.",
        }

    if calendar_ids is not None:
        raw_cals = calendar_ids
    else:
        raw_cals = [prefs.get("calendar_id") or "primary"]
        if prefs.get("exam_calendar_id"):
            raw_cals.append(prefs["exam_calendar_id"])

    target_cals: list[str] = []
    for cid in raw_cals:
        cleaned = str(cid or "").strip()
        if cleaned and cleaned not in target_cals:
            target_cals.append(cleaned)
    if not target_cals:
        target_cals = ["primary"]

    try:
        fb_payload = gcal_client.query_free_busy(
            erp_id,
            start_aware.isoformat(),
            end_aware.isoformat(),
            calendar_ids=target_cals,
        )
    except CalendarNotLinked:
        return {
            "status": "not_connected",
            "busy": [],
            "completeness": "calendar_unlinked",
            "calendars_checked": [],
            "warnings": ["Google Calendar is not connected."],
            "error": "Google Calendar is not connected.",
        }
    except CalendarVaultError:
        return {
            "status": "vault_error",
            "busy": [],
            "completeness": "calendar_unlinked",
            "calendars_checked": [],
            "warnings": ["Stored Google Calendar credentials could not be read."],
            "error": "Stored Google Calendar credentials could not be read. Please reconnect your calendar.",
        }
    except Exception as exc:
        fb_status, fb_msg = _classify_http_status(exc)
        if fb_status == "token_expired":
            return {
                "status": "token_expired",
                "busy": [],
                "completeness": "calendar_unlinked",
                "calendars_checked": [],
                "warnings": [fb_msg],
                "error": fb_msg,
            }
        # Fallback to events.list projected strictly to opaque intervals.
        ev_res = list_events_in_range(
            erp_id,
            start_aware,
            end_aware,
            calendar_ids=target_cals,
        )
        ev_status = str(ev_res.get("status") or "fetch_failed")
        busy_fallback = _events_to_opaque_busy(ev_res.get("events") or [])
        if ev_status == "ok":
            completeness = "complete"
        elif ev_status == "partial":
            completeness = "partial"
        elif ev_status in ("not_connected", "token_expired", "vault_error"):
            completeness = "calendar_unlinked"
        else:
            completeness = "unavailable"
        return {
            "status": ev_status,
            "busy": busy_fallback,
            "completeness": completeness,
            "calendars_checked": list(ev_res.get("calendars_checked") or []),
            "warnings": list(ev_res.get("warnings") or []),
            "error": ev_res.get("error"),
        }

    cal_map = fb_payload.get("calendars") if isinstance(fb_payload, dict) else None
    if not isinstance(cal_map, dict):
        return {
            "status": "fetch_failed",
            "busy": [],
            "completeness": "unavailable",
            "calendars_checked": [],
            "warnings": ["Google Calendar freeBusy returned an unexpected payload."],
            "error": "Google Calendar freeBusy returned an unexpected payload.",
        }

    busy_spans: list[dict[str, str]] = []
    calendars_checked: list[str] = []
    warnings: list[str] = []
    failed_cals: list[str] = []

    for cal_id in target_cals:
        cal_info = cal_map.get(cal_id)
        if not isinstance(cal_info, dict) or cal_info.get("errors"):
            # Per-calendar fallback to opaque events.list if freeBusy failed for one calendar.
            fb_res = list_events_in_range(
                erp_id,
                start_aware,
                end_aware,
                calendar_ids=[cal_id],
            )
            if fb_res.get("status") == "ok":
                calendars_checked.append(cal_id)
                busy_spans.extend(_events_to_opaque_busy(fb_res.get("events") or []))
            else:
                failed_cals.append(cal_id)
                err_txt = fb_res.get("error") or f"Calendar '{cal_id}' freeBusy unavailable."
                warnings.append(str(err_txt))
            continue

        calendars_checked.append(cal_id)
        for span in cal_info.get("busy") or []:
            if not isinstance(span, dict):
                continue
            s_val = span.get("start")
            e_val = span.get("end")
            if s_val and e_val:
                busy_spans.append({
                    "start": str(s_val),
                    "end": str(e_val),
                    "availability_state": "busy",
                })

    if not calendars_checked:
        return {
            "status": "fetch_failed",
            "busy": [],
            "completeness": "unavailable",
            "calendars_checked": [],
            "warnings": warnings,
            "error": warnings[0] if warnings else "Could not retrieve calendar free/busy.",
        }

    if failed_cals:
        return {
            "status": "partial",
            "busy": busy_spans,
            "completeness": "partial",
            "calendars_checked": calendars_checked,
            "warnings": warnings,
            "error": warnings[0] if warnings else None,
        }

    return {
        "status": "ok",
        "busy": busy_spans,
        "completeness": "complete",
        "calendars_checked": calendars_checked,
        "warnings": warnings,
        "error": None,
    }
