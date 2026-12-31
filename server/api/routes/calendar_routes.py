# Google Calendar OAuth + timetable sync routes.
#
# New endpoints added in this revision:
#   POST /calendar/timetable/sync         — async sync, returns job_id (202)
#   GET  /calendar/timetable/sync/status  — poll job status
#   DELETE /calendar/timetable/sync       — unsync (with ?keep_events=true option)
#   GET  /calendar/preferences            — get per-user preferences
#   PATCH /calendar/preferences           — update preferences (calendar, tz, policy, reminders)
#   GET  /calendar/calendars              — list user's Google Calendars
#   GET  /calendar/audit                  — sync audit log for this user
#   POST /calendar/timetable/sync/preview — preview what sync would create/update/delete

import asyncio
import base64
import datetime
import hashlib
import hmac
import json
import logging
import os
import secrets
import urllib.parse
from typing import Any, Literal

import jwt
from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

from api.calendar_body import checked_body, checked_optional_body
from api.auth import (
    ALGORITHM,
    GCAL_OAUTH_STATE_AUDIENCE,
    GCAL_OAUTH_STATE_ISSUER,
    GCAL_OAUTH_STATE_TYP,
    Identity,
    get_internal_jwt_secret,
    require_identity,
)
from pipeline.google_calendar.token_vault import (
    CalendarAccountMismatch, store_tokens, unlink_calendar, is_linked, has_write_scope, get_scope, CalendarNotLinked,
    CalendarVaultError, SCOPE_READONLY, SCOPE_EVENTS, get_preferences, update_preferences,
    get_status_summary, _ORIG_IS_LINKED, _ORIG_GET_SCOPE, _ORIG_HAS_WRITE_SCOPE,
)
from pipeline import redis_client
from pipeline.google_calendar import timetable_sync
from pipeline.google_calendar.writer import unsync_all
from pipeline.google_calendar.revoke import revoke_oauth_token
from pipeline.google_calendar.sync_status import get_job, get_latest_job
from pipeline.google_calendar.audit_log import log_action, get_history

from pipeline.google_calendar import CALENDAR_UNAVAILABLE, calendar_sync_enabled
from pipeline.timetable import (
    availability_service,
    booking_service,
    booking_store,
    directory_service,
    goal_store,
    notification_coordinator,
    planner_orchestrator,
    shared_events_service,
    task_store,
)
from pipeline.timetable.booking_schemas import (
    AppointmentRecord,
    BookingPolicy,
    BookingStatus,
    FacultyAvailabilityRule,
    SharedEventRecord,
    UnifiedNotificationRecord,
)
from pipeline.timetable.booking_service import BookingExecutionError
from pipeline.timetable.booking_store import (
    BookingConflictError,
    BookingForbiddenError,
    BookingNotFoundError,
    BookingStateError,
    BookingStoreError,
)
from pipeline.timetable.directory_service import (
    AmbiguousParticipantError,
    DirectoryError,
    ParticipantNotFoundError,
)
from pipeline.timetable.goal_engine import GoalValidationError
from pipeline.timetable.goal_schemas import GoalStatus
from pipeline.timetable.goal_store import (
    GoalExpiredError,
    GoalLimitExceededError,
    GoalNotFoundError,
    GoalRevisionMismatchError,
    GoalStateError,
)
from pipeline.timetable.preference_service import AutomationPolicyError
from pipeline.timetable.task_store import (
    TaskExpiredError,
    TaskNotFoundError,
    TaskRevisionMismatchError,
    TaskStateError,
)

router = APIRouter(prefix="/calendar", tags=["calendar"])

GOOGLE_AUTH_URL   = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL  = "https://oauth2.googleapis.com/token"
# Default matches nginx: FastAPI is mounted under /backend/ in production.
_DEFAULT_REDIRECT_URI = "https://aura.dau.ac.in/backend/calendar/callback"
CALENDAR_SCOPE_READONLY = "https://www.googleapis.com/auth/calendar.readonly"
CALENDAR_SCOPE_EVENTS   = "https://www.googleapis.com/auth/calendar.events"


def _google_client_id() -> str:
    # Lazy — same Bug-8 pattern as token_vault: env may be loaded after import.
    return os.environ.get("GOOGLE_CALENDAR_CLIENT_ID", "").strip()


def _google_client_secret() -> str:
    return os.environ.get("GOOGLE_CALENDAR_CLIENT_SECRET", "").strip()


def _google_redirect_uri() -> str:
    """OAuth redirect URI for the FastAPI /calendar/callback route.

    Production (nginx): https://aura.dau.ac.in/backend/calendar/callback
    Local dev:          http://localhost:8000/calendar/callback

    A common misconfig is https://aura.dau.ac.in/calendar/callback (missing
    /backend/) — Google then redirects to the Next.js front door, which has
    no callback handler, and token exchange fails as an auth error.
    """
    uri = os.environ.get("GOOGLE_CALENDAR_REDIRECT_URI", _DEFAULT_REDIRECT_URI).strip()
    if (
        uri.endswith("/calendar/callback")
        and "/backend/calendar/callback" not in uri
        and "localhost" not in uri
        and "127.0.0.1" not in uri
    ):
        logger.warning(
            "GOOGLE_CALENDAR_REDIRECT_URI=%r is missing the /backend/ proxy "
            "prefix; OAuth callbacks will 404 on the frontend. Expected "
            "something like %r (must also match the Google Cloud authorized "
            "redirect URI).",
            uri,
            _DEFAULT_REDIRECT_URI,
        )
    return uri or _DEFAULT_REDIRECT_URI


def _frontend_origin() -> str:
    return os.environ.get("PROD_FRONTEND_ORIGIN", "http://localhost:3000").rstrip("/")


# ── Pydantic request/response models ────────────────────────────────────────

class SyncRequest(BaseModel):
    scope:        str = Field(default="full", pattern="^(full|today|this_week|subject)$")
    subject_code: str | None = None

class PreferenceUpdate(BaseModel):
    calendar_id:      str | None = None
    timezone:         str | None = None
    sync_policy:      str | None = Field(
        default=None,
        pattern="^(overwrite|merge|skip)$",
    )
    reminder_minutes: str | None = None   # e.g. "30,10,5"
    exam_calendar_id: str | None = None

    @field_validator("reminder_minutes")
    @classmethod
    def reminders(cls, value):
        from pipeline.google_calendar.token_vault import parse_reminders
        return ",".join(map(str, parse_reminders(value))) if value is not None else None

    @field_validator("timezone")
    @classmethod
    def zone(cls, value):
        from pipeline.timetable.booking_schemas import _validate_tz
        return _validate_tz(value) if value is not None else None


def _require_calendar_sync():
    if not calendar_sync_enabled():
        raise HTTPException(503, CALENDAR_UNAVAILABLE)


sync_router = APIRouter(dependencies=[Depends(_require_calendar_sync)])


# ── OAuth connect / callback / disconnect / status ──────────────────────────

# SEC-05 fix: return_to used to be accepted as any string, lstrip("/")'d,
# and echoed back into a redirect after the OAuth callback. lstrip("/")
# blocks an absolute "//evil.com"-style open redirect, but path traversal
# ("../") or query-string injection ("?token=...") were never rejected, and
# the value was never checked against what the frontend actually has routes
# for before being signed into the JWT. Only known-safe paths are allowed now.
ALLOWED_RETURN_TO_PATHS = {"/", "/dashboard", "/settings/calendar"}


def _validate_return_to(value: str) -> str:
    if value in ALLOWED_RETURN_TO_PATHS:
        return value
    return "/dashboard"


_LINK_STATE_MINUTES = 10


def _code_challenge(verifier: str) -> str:
    """The S256 challenge of PKCE (RFC 7636)."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def _link_claims(state: str) -> dict[str, Any]:
    secret = get_internal_jwt_secret()
    if not secret:
        raise HTTPException(status_code=500, detail="INTERNAL_JWT_SECRET not configured.")
    try:
        claims = jwt.decode(state, secret, algorithms=[ALGORITHM],
                            audience=GCAL_OAUTH_STATE_AUDIENCE,
                            issuer=GCAL_OAUTH_STATE_ISSUER,
                            # A CSRF state token must be short-lived; without
                            # "exp" required, PyJWT would accept one forever.
                            options={"require": ["exp"]})
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=400, detail="State token expired. Please reconnect.")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=400, detail="Invalid state token. Possible CSRF attempt.")
    if claims.get("typ") != GCAL_OAUTH_STATE_TYP:
        raise HTTPException(status_code=400, detail="Invalid state token type.")
    if not claims.get("erp_id"):
        raise HTTPException(status_code=400, detail="State token missing erp_id.")
    return claims


# sync_router is defined above so /slots and /meetings also honour calendar_sync_enabled().


@sync_router.get("/connect")
def start_calendar_oauth(
    identity: Identity = Depends(require_identity),
    return_to: str = Query(default="/dashboard"),
    scope: Literal["events", "readonly"] | None = Query(default=None),
    code_challenge: str | None = Query(default=None, pattern=r"^[A-Za-z0-9_-]{43}$"),
):
    """Start Google Calendar OAuth flow. Returns JSON {"url": "..."} for frontend redirect.

    The site keeps the secret behind `code_challenge` in a cookie of the browser that starts
    the flow, and `finish_calendar_oauth` asks for it, so only that browser can finish.
    """
    if identity.role not in ("student", "faculty"):
        raise HTTPException(status_code=403, detail="Only students and faculty can connect a Google Calendar.")
    if not code_challenge:
        raise HTTPException(status_code=400, detail="Please reload AURA and connect your calendar again.")
    client_id = _google_client_id()
    if not client_id:
        raise HTTPException(status_code=500, detail="GOOGLE_CALENDAR_CLIENT_ID not configured.")
    secret = get_internal_jwt_secret()
    if not secret:
        raise HTTPException(status_code=500, detail="INTERNAL_JWT_SECRET not configured.")

    use_events = (scope == "events") if scope is not None else (identity.role == "student")
    requested_scope = "events" if use_events else "readonly"
    oauth_scope = CALENDAR_SCOPE_EVENTS if use_events else CALENDAR_SCOPE_READONLY

    state_payload = {
        "erp_id":          identity.erp_id,
        "role":            identity.role,
        "requested_scope": requested_scope,
        "return_to":       _validate_return_to(return_to),
        "challenge":       code_challenge,
        "jti":             secrets.token_urlsafe(16),
        "typ":             GCAL_OAUTH_STATE_TYP,
        "iss":             GCAL_OAUTH_STATE_ISSUER,
        "aud":             GCAL_OAUTH_STATE_AUDIENCE,
        "exp":             datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=_LINK_STATE_MINUTES),
    }
    state_token = jwt.encode(state_payload, secret, algorithm=ALGORITHM)
    params = {
        "client_id":     client_id,
        "redirect_uri":  _google_redirect_uri(),
        "response_type": "code",
        "scope":         f"openid {oauth_scope}",
        "access_type":   "offline",
        "prompt":        "consent",
        "state":         state_token,
        "code_challenge":        code_challenge,
        "code_challenge_method": "S256",
    }
    return {"url": GOOGLE_AUTH_URL + "?" + urllib.parse.urlencode(params)}


@sync_router.get("/callback")
def calendar_oauth_callback(
    state: str = Query(..., min_length=1, max_length=4096),
    code:  str | None = Query(default=None, min_length=1, max_length=2048),
    error: str | None = Query(default=None, max_length=200),
):
    """Google returns here. This host has no session, so the site finishes the link."""
    _link_claims(state)
    answer = {"state": state, "code": code} if code and not error else {"state": state, "error": "refused"}
    return RedirectResponse(url=f"{_frontend_origin()}/api/calendar/callback?{urllib.parse.urlencode(answer)}")


class CalendarLink(BaseModel):
    code: str = Field(..., min_length=1, max_length=2048)
    state: str = Field(..., min_length=1, max_length=4096)
    code_verifier: str = Field(..., pattern=r"^[A-Za-z0-9._~-]{43,128}$")


@sync_router.post("/link")
def finish_calendar_oauth(body: CalendarLink, identity: Identity = Depends(require_identity)):
    """Store the calendar for the signed-in person who started the link in this browser."""
    import requests as _req
    claims = _link_claims(body.state)
    if (claims["erp_id"] != identity.erp_id or claims.get("role") != identity.role
            or not hmac.compare_digest(str(claims.get("challenge") or ""), _code_challenge(body.code_verifier))):
        raise HTTPException(
            status_code=400, detail="This calendar link was started in another account or browser. Please connect again.")
    if not claims.get("jti") or not redis_client.set_if_not_exists(
        f"gcal-link:{claims['jti']}", _LINK_STATE_MINUTES * 60 + 60,
    ):
        raise HTTPException(status_code=400, detail="This calendar link was already used. Please connect again.")
    erp_id = identity.erp_id
    client_id = _google_client_id()
    client_secret = _google_client_secret()
    if not client_id or not client_secret:
        raise HTTPException(status_code=500, detail="Google OAuth credentials not configured.")

    redirect_uri = _google_redirect_uri()
    resp = _req.post(GOOGLE_TOKEN_URL, data={
        "code":          body.code,
        "code_verifier": body.code_verifier,
        "client_id":     client_id,
        "client_secret": client_secret,
        "redirect_uri":  redirect_uri,
        "grant_type":    "authorization_code",
    }, timeout=10)
    if not resp.ok:
        logger.warning("Google Calendar token exchange failed (status %s)", resp.status_code)
        raise HTTPException(status_code=400, detail="Google Calendar authorisation failed. Please try again.")

    data          = resp.json()
    access_token  = data.get("access_token")
    refresh_token = data.get("refresh_token")
    expires_in    = data.get("expires_in", 3600)
    expiry        = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=expires_in)).isoformat()

    if not refresh_token:
        raise HTTPException(
            status_code=400,
            detail="No refresh token returned. Ensure prompt=consent and access_type=offline.",
        )

    role  = claims.get("role", "faculty")
    req_scope = claims.get("requested_scope")
    if req_scope in ("events", "readonly"):
        scope = SCOPE_EVENTS if req_scope == "events" else SCOPE_READONLY
    else:
        scope = SCOPE_EVENTS if role == "student" else SCOPE_READONLY
    # OAuth permits an omitted scope only for an unchanged grant.
    granted = data.get("scope", scope)
    if not access_token or not isinstance(granted, str) or scope not in granted.split():
        raise HTTPException(status_code=403, detail="Please grant the requested calendar permission.")
    try:
        info = _req.get("https://openidconnect.googleapis.com/v1/userinfo",
                        headers={"Authorization": f"Bearer {access_token}"}, timeout=4)
        subject = info.json().get("sub") if info.ok else None
    except (_req.RequestException, ValueError, AttributeError):
        subject = None
    if not isinstance(subject, str) or not subject.strip():
        raise HTTPException(status_code=502, detail="Could not verify the connected calendar. Try again.")
    try:
        store_tokens(erp_id=erp_id, access_token=access_token, google_subject=subject,
                     refresh_token=refresh_token, token_expiry=expiry, scope=scope)
    except CalendarAccountMismatch as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        # Most often: GOOGLE_CALENDAR_VAULT_KEY unset — surface as config error,
        # not an opaque 500 after the user already completed Google consent.
        logger.error("Failed to persist Google Calendar tokens for %s: %s", erp_id, exc)
        raise HTTPException(
            status_code=500,
            detail="Google Calendar token storage is not configured. Set GOOGLE_CALENDAR_VAULT_KEY.",
        ) from exc

    # Auto-detect timezone from Google Calendar primary calendar
    try:
        import requests as _req2
        cal_resp = _req2.get(
            "https://www.googleapis.com/calendar/v3/calendars/primary",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
        if cal_resp.ok:
            tz = cal_resp.json().get("timeZone")
            if tz:
                update_preferences(erp_id, timezone=tz)
    except Exception:
        pass  # Non-critical — fall back to Asia/Kolkata default

    log_action(erp_id, "connect", "success", {"role": role, "scope": scope})

    return {"return_to": _validate_return_to(claims.get("return_to", "/dashboard"))}


@sync_router.delete("/disconnect")
def disconnect_calendar(identity: Identity = Depends(require_identity)):
    if identity.role not in ("student", "faculty"):
        raise HTTPException(status_code=403, detail="Only students and faculty can disconnect a calendar.")

    erp_id = identity.erp_id

    if identity.role == "student":
        # 1. Best-effort event cleanup before dropping the token — an already-revoked
        # Google token must never trap the student from disconnecting.
        try:
            unsync_all(erp_id)
        except Exception as exc:
            logger.warning("Calendar disconnect cleanup skipped for %s: %s", erp_id, exc)

    # 2. Revoke Google OAuth token (best-effort — never blocks disconnect)
    try:
        revoke_oauth_token(erp_id)
    except Exception as exc:
        logger.warning("Calendar revocation skipped for %s: %s", erp_id, exc)

    # 3. Drop local token + synced events
    unlink_calendar(erp_id)

    log_action(erp_id, "disconnect", "success", {"role": identity.role})
    return {"status": "disconnected"}


@router.get("/status")
def calendar_status(identity: Identity = Depends(require_identity)):
    if identity.role not in ("student", "faculty"):
        raise HTTPException(status_code=403, detail="Calendar status only available for students and faculty.")
    if not calendar_sync_enabled():
        return {"available": False, "linked": False, "can_write_calendar": False, "can_sync_timetable": False}
    if is_linked is _ORIG_IS_LINKED and get_scope is _ORIG_GET_SCOPE and has_write_scope is _ORIG_HAS_WRITE_SCOPE:
        linked, scope, can_write = get_status_summary(identity.erp_id)
    else:
        linked = is_linked(identity.erp_id)
        scope = get_scope(identity.erp_id) if linked else None
        can_write = bool(linked and has_write_scope(identity.erp_id))
    payload = {
        "linked": linked,
        "erp_id": identity.erp_id,
        "scope": scope,
        "can_write_calendar": can_write,
    }
    if identity.role == "student":
        payload["can_sync_timetable"] = can_write
    return payload


# ── Timetable sync ──────────────────────────────────────────────────────────

@sync_router.get("/timetable/sync/status")
def get_sync_status(
    identity: Identity = Depends(require_identity),
    job_id: str | None = Query(default=None),
):
    """
    Poll sync job status. With job_id returns that specific job;
    without job_id returns the most recent job for this student.
    """
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students can check sync status.")
    job = get_job(job_id) if job_id else get_latest_job(identity.erp_id)
    if not job:
        return {"status": "no_sync_found"}
    if job["erp_id"] != identity.erp_id:
        raise HTTPException(status_code=403, detail="Not your sync job.")
    return job


@sync_router.post("/timetable/sync/preview")
def preview_timetable_sync(
    body: SyncRequest,
    identity: Identity = Depends(require_identity),
):
    """Preview which events would be created/updated/deleted without writing anything."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students can preview timetable sync.")
    result = timetable_sync.preview(identity, scope=body.scope, subject_code=body.subject_code)
    if result["status"] in ("calendar_not_connected", "error"):
        raise HTTPException(status_code=409, detail=result.get("message"))
    log_action(identity.erp_id, "preview", "success", {"scope": body.scope})
    return result


@sync_router.post("/timetable/sync", status_code=202)
def sync_timetable_to_calendar(
    body: SyncRequest = SyncRequest(),
    identity: Identity = Depends(require_identity),
):
    """
    Enqueue a timetable → Google Calendar sync.
    Returns 202 Accepted + {"job_id": "..."} immediately.
    Poll GET /calendar/timetable/sync/status for completion.
    """
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students can sync a timetable.")
    result = timetable_sync.apply(
        identity,
        scope=body.scope,
        subject_code=body.subject_code,
        async_mode=True,
    )
    if result["status"] == "calendar_not_connected":
        raise HTTPException(status_code=409, detail=result.get("message", "Google Calendar not connected."))
    if result["status"] == "already_running":
        raise HTTPException(status_code=409, detail=result.get("message", "Sync already in progress."))
    if result["status"] == "error":
        raise HTTPException(status_code=409, detail=result.get("message", "Could not sync timetable."))
    return result


@sync_router.delete("/timetable/sync")
def unsync_timetable_from_calendar(
    identity: Identity = Depends(require_identity),
    keep_events: bool = Query(
        default=False,
        description="If true, keep existing Google Calendar events but stop managing them from AURA.",
    ),
):
    """Remove AURA-managed events from Google Calendar. Optionally keep them with keep_events=true."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students can unsync a timetable.")
    try:
        result = timetable_sync.unsync(identity, keep_events=keep_events)
    except CalendarVaultError as exc:
        logger.warning("Calendar unsync failed due to vault error for %s: %s", identity.erp_id, exc)
        raise HTTPException(
            status_code=500,
            detail="Stored Google Calendar credentials could not be read. Please reconnect your calendar.",
        ) from exc
    if result.get("status") == "already_running":
        raise HTTPException(status_code=409, detail=result["message"])
    audit_status = "skipped" if result.get("status") == "calendar_not_connected" else "success"
    log_action(identity.erp_id, "unsync", audit_status, result)
    return result


# ── Preferences ─────────────────────────────────────────────────────────────

@sync_router.get("/preferences")
def get_calendar_preferences(identity: Identity = Depends(require_identity)):
    """Return the student's stored calendar preferences."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Preferences are only available for students.")
    try:
        prefs = get_preferences(identity.erp_id)
    except CalendarNotLinked:
        raise HTTPException(status_code=409, detail="No Google Calendar linked.")
    except CalendarVaultError as exc:
        logger.warning("Calendar preference lookup failed due to vault error for %s: %s", identity.erp_id, exc)
        raise HTTPException(
            status_code=500,
            detail="Stored Google Calendar credentials could not be read. Please reconnect your calendar.",
        ) from exc
    return prefs


@sync_router.patch("/preferences")
def update_calendar_preferences(
    body: PreferenceUpdate,
    identity: Identity = Depends(require_identity),
):
    """Update one or more calendar preferences."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Preferences are only available for students.")
    if not is_linked(identity.erp_id):
        raise HTTPException(status_code=409, detail="No Google Calendar linked.")

    kwargs = {k: v for k, v in body.model_dump(exclude_unset=True).items()
              if v is not None or k == "exam_calendar_id"}
    try:
        update_preferences(identity.erp_id, **kwargs)
        prefs = get_preferences(identity.erp_id)
    except CalendarNotLinked:
        raise HTTPException(status_code=409, detail="No Google Calendar linked.")
    except CalendarVaultError as exc:
        logger.warning("Calendar preference update failed due to vault error for %s: %s", identity.erp_id, exc)
        raise HTTPException(
            status_code=500,
            detail="Stored Google Calendar credentials could not be read. Please reconnect your calendar.",
        ) from exc
    log_action(identity.erp_id, "preferences_update", "success", kwargs)
    return {"status": "updated", "preferences": prefs}


# ── Google Calendar list ─────────────────────────────────────────────────────

@sync_router.get("/calendars")
def list_google_calendars(identity: Identity = Depends(require_identity)):
    """
    Fetch the student's list of Google Calendars so they can choose which
    one to sync into (multi-calendar support, Issue #13).
    """
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students can list calendars.")
    if not is_linked(identity.erp_id) or not has_write_scope(identity.erp_id):
        raise HTTPException(status_code=409, detail="Google Calendar not connected with write scope.")

    import requests as _req
    from pipeline.google_calendar.client import get_valid_access_token
    try:
        token = get_valid_access_token(identity.erp_id)
        resp  = _req.get(
            "https://www.googleapis.com/calendar/v3/users/me/calendarList",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        resp.raise_for_status()
        items = resp.json().get("items", [])
        return {
            "calendars": [
                {
                    "id":      c.get("id"),
                    "summary": c.get("summary"),
                    "primary": c.get("primary", False),
                }
                for c in items
            ]
        }
    except CalendarNotLinked as exc:
        raise HTTPException(status_code=409, detail="No Google Calendar linked.") from exc
    except CalendarVaultError as exc:
        logger.warning("Calendar list failed due to vault error for %s: %s", identity.erp_id, exc)
        raise HTTPException(
            status_code=500,
            detail="Stored Google Calendar credentials could not be read. Please reconnect your calendar.",
        ) from exc
    except _req.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 403:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "insufficient_scope",
                    "message": (
                        "Listing multiple Google Calendars requires broader read permissions beyond "
                        "event-only consent. Primary calendar sync remains active."
                    ),
                },
            ) from exc
        if status_code == 401:
            raise HTTPException(
                status_code=409,
                detail="Google Calendar authorization expired. Please reconnect your calendar.",
            ) from exc
        logger.warning("Google Calendar list upstream error (%s) for %s: %s", status_code, identity.erp_id, exc)
        raise HTTPException(status_code=502, detail="Could not fetch Google Calendar list. Please try again later.") from exc
    except Exception as exc:
        logger.warning("Could not fetch calendar list for %s: %s", identity.erp_id, exc)
        raise HTTPException(status_code=502, detail="Could not fetch Google Calendar list. Please try again later.") from exc


# ── Audit log ────────────────────────────────────────────────────────────────

@sync_router.get("/audit")
def get_calendar_audit_log(
    identity: Identity = Depends(require_identity),
    limit: int = Query(default=50, ge=1, le=200),
):
    """Return the student's calendar sync audit history (newest first)."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Audit log is only available for students.")
    return {"history": get_history(identity.erp_id, limit=limit)}


# ── Phase 2 stateful planning tasks ──────────────────────────────────────────

class TaskConfirmRequest(BaseModel):
    planRevision: int | None = Field(default=None, ge=0)
    plan_revision: int | None = Field(default=None, ge=0)
    planHash: str | None = Field(default=None, max_length=128)
    plan_hash: str | None = Field(default=None, max_length=128)


@router.get("/tasks/{task_id}")
def get_calendar_task(
    task_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    """Return an `erp_id`-scoped Phase 2 calendar planning task."""
    if identity.role not in ("student", "faculty") or not identity.erp_id:
        raise HTTPException(status_code=403, detail="Signed-in student or faculty account required.")
    try:
        return planner_orchestrator.get_task_view_for_user(task_id, identity.erp_id)
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TaskExpiredError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/confirm")
def confirm_calendar_task(
    task_id: str = Path(..., min_length=1, max_length=128),
    body: TaskConfirmRequest | None = None,
    identity: Identity = Depends(require_identity),
):
    """Confirm and execute an `erp_id`-scoped Phase 2/4 calendar task revision."""
    if identity.role not in ("student", "faculty", "admin") or not identity.erp_id:
        raise HTTPException(status_code=403, detail="Signed-in student or faculty account required.")
    if identity.role != "student":
        task = task_store.get_task(task_id, identity.erp_id, include_expired=True)
        if task is None or task.intent not in planner_orchestrator._PHASE4_INTENTS:
            raise HTTPException(
                status_code=403,
                detail="Only students can confirm personal study/calendar plan changes.",
            )
    expected_revision = None
    expected_hash = None
    if body is not None:
        expected_revision = body.planRevision if body.planRevision is not None else body.plan_revision
        expected_hash = body.planHash if body.planHash is not None else body.plan_hash
    try:
        res = planner_orchestrator.confirm_task_for_user(
            task_id,
            identity,
            expected_revision=expected_revision,
            expected_plan_hash=expected_hash,
        )
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TaskExpiredError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    except (TaskRevisionMismatchError, TaskStateError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    action_req = res.get("action_required")
    if isinstance(action_req, dict) and action_req.get("type") == "connect_required":
        raise HTTPException(
            status_code=409,
            detail={"message": res.get("answer"), "action_required": action_req},
        )
    return {
        "answer": res.get("answer"),
        "task": action_req,
        "timetable_changed": bool(res.get("timetable_changed")),
    }


@router.post("/tasks/{task_id}/cancel")
def cancel_calendar_task(
    task_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    """Cancel an `erp_id`-scoped Phase 2/4 calendar task."""
    if identity.role not in ("student", "faculty", "admin") or not identity.erp_id:
        raise HTTPException(status_code=403, detail="Signed-in student or faculty account required.")
    if identity.role != "student":
        task = task_store.get_task(task_id, identity.erp_id, include_expired=True)
        if task is None or task.intent not in planner_orchestrator._PHASE4_INTENTS:
            raise HTTPException(
                status_code=403,
                detail="Only students can cancel calendar plan changes.",
            )
    try:
        res = planner_orchestrator.cancel_task_for_user(task_id, identity.erp_id)
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TaskExpiredError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    except TaskStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "answer": res.get("answer"),
        "task": res.get("action_required"),
    }


# ── Phase 3 scheduling preferences, automation policy & goals ─────────────────

def _require_calendar_user(identity: Identity) -> None:
    if identity.role not in ("student", "faculty") or not identity.erp_id:
        raise HTTPException(status_code=403, detail="Signed-in student or faculty account required.")


def _require_student_user(identity: Identity) -> None:
    if identity.role != "student" or not identity.erp_id:
        raise HTTPException(status_code=403, detail="Only students can modify scheduling goals or automation.")


class AutomationPolicyPutRequest(BaseModel):
    automation_level: int = Field(..., ge=0, le=3)
    automation_disabled: bool | None = None


class GoalActionBody(BaseModel):
    revision: int | None = Field(default=None, ge=0)
    reason: str | None = Field(default=None, max_length=1000)


@router.get("/scheduling-preferences")
def get_scheduling_preferences(identity: Identity = Depends(require_identity)):
    _require_calendar_user(identity)
    return planner_orchestrator.get_preferences_view_for_user(identity.erp_id)


@router.put("/scheduling-preferences")
def put_scheduling_preferences(
    body: dict[str, Any] = Body(...),
    identity: Identity = Depends(require_identity),
):
    _require_calendar_user(identity)
    try:
        res = planner_orchestrator.update_preferences_for_user(identity.erp_id, body)
        planner_orchestrator.invalidate_goals_optimization_cache(identity.erp_id)
        return res
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc


@router.delete("/scheduling-preferences")
def delete_scheduling_preferences(identity: Identity = Depends(require_identity)):
    _require_calendar_user(identity)
    res = planner_orchestrator.reset_preferences_for_user(identity.erp_id)
    planner_orchestrator.invalidate_goals_optimization_cache(identity.erp_id)
    return res


@router.post("/scheduling-preferences/reset-learned")
def reset_learned_scheduling_preferences(identity: Identity = Depends(require_identity)):
    _require_calendar_user(identity)
    res = planner_orchestrator.reset_learned_preferences_for_user(identity.erp_id)
    planner_orchestrator.invalidate_goals_optimization_cache(identity.erp_id)
    return res


@router.get("/automation-policy")
def get_automation_policy(identity: Identity = Depends(require_identity)):
    _require_calendar_user(identity)
    return planner_orchestrator.get_automation_policy_view_for_user(identity.erp_id)


@router.put("/automation-policy")
def put_automation_policy(
    body: AutomationPolicyPutRequest,
    identity: Identity = Depends(require_identity),
):
    _require_student_user(identity)
    try:
        res = planner_orchestrator.update_automation_policy_for_user(
            identity.erp_id,
            body.automation_level,
            body.automation_disabled,
        )
        planner_orchestrator.invalidate_goals_optimization_cache(identity.erp_id)
        return res
    except AutomationPolicyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc


@router.post("/automation-policy/disable")
def disable_automation_policy(identity: Identity = Depends(require_identity)):
    _require_calendar_user(identity)
    res = planner_orchestrator.disable_automation_for_user(identity.erp_id)
    planner_orchestrator.invalidate_goals_optimization_cache(identity.erp_id)
    return res


@router.get("/goals")
def list_scheduling_goals(
    status: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    identity: Identity = Depends(require_identity),
):
    _require_calendar_user(identity)
    status_filter: GoalStatus | None = None
    if status and status.upper() != "ALL":
        try:
            status_filter = GoalStatus(status.upper())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid goal status '{status}'.") from exc
    return planner_orchestrator.get_goals_dashboard_for_user(
        identity.erp_id,
        status_filter=status_filter,
        role=identity.role,
        include_calendar=refresh,
    )


@router.post("/goals", status_code=201)
def create_scheduling_goal(
    body: dict[str, Any] = Body(...),
    identity: Identity = Depends(require_identity),
):
    _require_student_user(identity)
    try:
        return planner_orchestrator.create_goal_for_user(identity, body)
    except AutomationPolicyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GoalLimitExceededError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GoalValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except GoalStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/goals/events")
async def stream_goal_events(
    request: Request,
    once: bool = Query(default=False),
    identity: Identity = Depends(require_identity),
):
    """Stream per-user Phase 3 goal lifecycle events without holding DB connections across sleeps."""
    _require_calendar_user(identity)
    erp_id = str(identity.erp_id)

    def _snapshot() -> tuple[dict[str, tuple[str, int]], set[str]]:
        goals = goal_store.list_goals(erp_id)
        notifs = goal_store.list_notifications(erp_id, unread_only=True, limit=25)
        g_map = {g.goal_id: (g.status.value, int(g.current_revision)) for g in goals}
        n_set = {n.notification_id for n in notifs}
        return g_map, n_set

    def _format_sse(event_name: str, data: dict[str, Any]) -> str:
        return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"

    async def event_generator():
        try:
            prev_goals, prev_notifs = await run_in_threadpool(_snapshot)
            yield _format_sse(
                "goal_progress_updated",
                {
                    "type": "goal_progress_updated",
                    "snapshot": True,
                    "goal_count": len(prev_goals),
                    "unread_notifications": len(prev_notifs),
                },
            )
            if once:
                return
            idle_ticks = 0
            while True:
                if await request.is_disconnected():
                    break
                await asyncio.sleep(15.0)
                if await request.is_disconnected():
                    break
                cur_goals, cur_notifs = await run_in_threadpool(_snapshot)
                changed = False
                for gid, state in cur_goals.items():
                    if gid not in prev_goals:
                        changed = True
                        yield _format_sse("goal_created", {"goal_id": gid, "status": state[0], "revision": state[1]})
                    elif prev_goals[gid] != state:
                        changed = True
                        ev = "replanning" if state[1] > prev_goals[gid][1] else "goal_progress_updated"
                        yield _format_sse(ev, {"goal_id": gid, "status": state[0], "revision": state[1]})
                if cur_notifs - prev_notifs:
                    changed = True
                    yield _format_sse(
                        "approval_required",
                        {"new_notifications": sorted(cur_notifs - prev_notifs)},
                    )
                prev_goals, prev_notifs = cur_goals, cur_notifs
                if changed:
                    idle_ticks = 0
                else:
                    idle_ticks += 1
                    if idle_ticks >= 2:
                        idle_ticks = 0
                        yield ": keepalive\n\n"
        except asyncio.CancelledError:
            return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/goals/notifications")
def list_goal_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    identity: Identity = Depends(require_identity),
):
    _require_calendar_user(identity)
    return planner_orchestrator.list_goal_notifications_for_user(
        identity.erp_id,
        unread_only=unread_only,
        limit=limit,
    )


@router.post("/goals/notifications/{notification_id}/read")
def mark_goal_notification_read(
    notification_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    _require_calendar_user(identity)
    try:
        return planner_orchestrator.mark_goal_notification_read_for_user(notification_id, identity.erp_id)
    except GoalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/goals/{goal_id}")
def get_scheduling_goal(
    goal_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    _require_calendar_user(identity)
    try:
        return planner_orchestrator.get_goal_detail_for_user(goal_id, identity.erp_id)
    except GoalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/goals/{goal_id}/progress")
def get_scheduling_goal_progress(
    goal_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    _require_calendar_user(identity)
    try:
        return planner_orchestrator.get_goal_progress_for_user(goal_id, identity.erp_id)
    except GoalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/goals/{goal_id}/recommendations")
def get_scheduling_goal_recommendations(
    goal_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    _require_calendar_user(identity)
    try:
        return planner_orchestrator.get_goal_recommendations_for_user(goal_id, identity)
    except GoalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/goals/{goal_id}/pending-approval")
def get_scheduling_goal_pending_approval(
    goal_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    _require_calendar_user(identity)
    try:
        return planner_orchestrator.get_goal_pending_approval_for_user(goal_id, identity.erp_id)
    except GoalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/goals/{goal_id}/history")
def get_scheduling_goal_history(
    goal_id: str = Path(..., min_length=1, max_length=128),
    limit: int = Query(default=30, ge=1, le=200),
    identity: Identity = Depends(require_identity),
):
    _require_calendar_user(identity)
    try:
        return planner_orchestrator.get_goal_history_for_user(goal_id, identity.erp_id, limit=limit)
    except GoalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/goals/{goal_id}")
def patch_scheduling_goal(
    goal_id: str = Path(..., min_length=1, max_length=128),
    body: dict[str, Any] = Body(...),
    identity: Identity = Depends(require_identity),
):
    _require_student_user(identity)
    try:
        return planner_orchestrator.update_goal_for_user(goal_id, identity.erp_id, body)
    except GoalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AutomationPolicyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GoalExpiredError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    except GoalValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (GoalStateError, GoalRevisionMismatchError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/goals/{goal_id}/{action}")
def run_scheduling_goal_action(
    goal_id: str = Path(..., min_length=1, max_length=128),
    action: Literal["pause", "resume", "cancel", "evaluate", "replan", "approve", "reject"] = Path(...),
    body: GoalActionBody | None = None,
    identity: Identity = Depends(require_identity),
):
    _require_student_user(identity)
    try:
        return planner_orchestrator.run_goal_action_for_user(
            goal_id,
            identity,
            action,
            revision=body.revision if body else None,
            reason=body.reason if body else None,
        )
    except (GoalNotFoundError, TaskNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (GoalExpiredError, TaskExpiredError) as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    except AutomationPolicyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (GoalRevisionMismatchError, GoalStateError, TaskRevisionMismatchError, TaskStateError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# ── Phase 4 Directory, Availability, Policies, Bookings, Shared Events & SSE ─

_DAY_INT_TO_NAME = {
    0: "Monday", 1: "Tuesday", 2: "Wednesday", 3: "Thursday",
    4: "Friday", 5: "Saturday", 6: "Sunday",
}
_DAY_NAME_TO_INT = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}


def _validation_detail(exc: ValidationError) -> str:
    """Format Pydantic ValidationError cleanly without exposing internal model class names."""
    parts: list[str] = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(x) for x in (err.get("loc") or ()) if x is not None)
        msg = str(err.get("msg") or "Invalid value").removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) if parts else "Invalid request payload."


def _require_phase4_user(identity: Identity) -> None:
    if identity.role not in ("student", "faculty", "admin") or not identity.erp_id:
        raise HTTPException(status_code=403, detail="Signed-in student, faculty, or admin account required.")


def _booking_exc_to_http(exc: Exception) -> HTTPException:
    if isinstance(exc, BookingExecutionError):
        return HTTPException(status_code=exc.status_code, detail=str(exc))
    if isinstance(exc, BookingForbiddenError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, BookingNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (BookingConflictError, BookingStateError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (AmbiguousParticipantError,)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ParticipantNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, DirectoryError):
        return HTTPException(status_code=exc.status_code, detail=str(exc))
    if isinstance(exc, ValidationError):
        return HTTPException(status_code=422, detail=_validation_detail(exc))
    if isinstance(exc, (BookingStoreError, ValueError)):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=500, detail="Internal booking error.")


def _encode_rule_note(label: Any, meeting_link: Any) -> str | None:
    lbl = str(label).strip() if label is not None and str(label).strip() else None
    lnk = str(meeting_link).strip() if meeting_link is not None and str(meeting_link).strip() else None
    if lnk:
        return json.dumps({"label": lbl, "meeting_link": lnk})
    return lbl


def _decode_rule_note(note: str | None) -> tuple[str | None, str | None]:
    if not note:
        return None, None
    s = note.strip()
    if s.startswith("{"):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict) and ("label" in parsed or "meeting_link" in parsed):
                return parsed.get("label"), parsed.get("meeting_link")
        except Exception:
            pass
    return s, None


def _serialize_rule(rule: FacultyAvailabilityRule) -> dict[str, Any]:
    r_type = "unavailable" if rule.rule_kind == "unavailable_block" else rule.rule_kind
    label, meeting_link = _decode_rule_note(rule.note)
    day_name = _DAY_INT_TO_NAME.get(rule.day_of_week) if rule.day_of_week is not None else None
    return {
        "rule_id": rule.rule_id,
        "faculty_erp_id": rule.faculty_erp_id,
        "rule_type": r_type,
        "rule_kind": rule.rule_kind,
        "day_of_week": rule.day_of_week,
        "day": day_name,
        "date": rule.specific_date,
        "specific_date": rule.specific_date,
        "start_time": rule.start_time,
        "end_time": rule.end_time,
        "timezone": rule.timezone,
        "slot_duration_minutes": rule.slot_duration_minutes,
        "buffer_minutes": rule.buffer_minutes or 0,
        "location": rule.location,
        "meeting_link": meeting_link,
        "meeting_mode": rule.meeting_mode,
        "auto_confirm_office_hours": rule.auto_confirm_office_hours,
        "label": label,
        "note": label,
        "is_active": rule.is_active,
    }


def _normalize_rule_input(raw: dict[str, Any]) -> dict[str, Any]:
    raw_kind = str(raw.get("rule_kind") or raw.get("rule_type") or "recurring_office_hours").strip()
    if raw_kind == "unavailable":
        raw_kind = "unavailable_block"
    dow = raw.get("day_of_week")
    if dow is None and raw.get("day") is not None:
        d_raw = raw["day"]
        dow = d_raw if isinstance(d_raw, int) else _DAY_NAME_TO_INT.get(str(d_raw).strip().lower())
    spec_date = raw.get("specific_date") or raw.get("date")
    note_val = _encode_rule_note(raw.get("label") or raw.get("note"), raw.get("meeting_link"))
    out: dict[str, Any] = {
        "rule_kind": raw_kind,
        "day_of_week": dow,
        "specific_date": spec_date,
        "start_time": raw.get("start_time"),
        "end_time": raw.get("end_time"),
        "timezone": raw.get("timezone") or "Asia/Kolkata",
        "location": raw.get("location"),
        "meeting_mode": raw.get("meeting_mode") or ("online" if raw.get("meeting_link") else "either"),
        "slot_duration_minutes": int(raw.get("slot_duration_minutes") or 30),
        "buffer_minutes": raw.get("buffer_minutes"),
        "auto_confirm_office_hours": bool(raw.get("auto_confirm_office_hours", False)),
        "note": note_val,
        "is_active": bool(raw.get("is_active", True)),
    }
    if raw.get("rule_id"):
        out["rule_id"] = raw["rule_id"]
    if raw.get("min_notice_minutes") is not None:
        out["min_notice_minutes"] = raw["min_notice_minutes"]
    if raw.get("max_horizon_days") is not None:
        out["max_horizon_days"] = raw["max_horizon_days"]
    return out


def _serialize_policy(policy: BookingPolicy) -> dict[str, Any]:
    return {
        "policy_id": policy.policy_scope,
        "policy_scope": policy.policy_scope,
        "scope": policy.scope_type,
        "scope_type": policy.scope_type,
        "scope_id": policy.scope_id,
        "department": policy.scope_id if policy.scope_type == "department" else None,
        "working_days": list(policy.working_days),
        "working_hours_start": policy.work_start_hhmm,
        "working_hours_end": policy.work_end_hhmm,
        "work_start_hhmm": policy.work_start_hhmm,
        "work_end_hhmm": policy.work_end_hhmm,
        "timezone": policy.timezone,
        "min_duration_minutes": policy.min_duration_minutes,
        "max_duration_minutes": policy.max_duration_minutes,
        "default_duration_minutes": policy.default_duration_minutes,
        "slot_step_minutes": policy.slot_step_minutes,
        "min_notice_minutes": policy.min_notice_minutes,
        "max_horizon_days": policy.max_horizon_days,
        "buffer_minutes": policy.buffer_minutes,
        "cancellation_deadline_minutes": policy.cancellation_cutoff_minutes,
        "cancellation_cutoff_minutes": policy.cancellation_cutoff_minutes,
        "require_faculty_approval": policy.require_faculty_approval,
        "auto_confirm_office_hours": policy.auto_confirm_office_hours,
        "allowed_booking_types": list(policy.allowed_booking_types),
        "allowed_departments": list(policy.allowed_departments),
        "updated_at": policy.updated_at,
    }


def _normalize_policy_patch(raw: dict[str, Any]) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    key_map = {
        "working_days": "working_days",
        "working_hours_start": "work_start_hhmm",
        "work_start_hhmm": "work_start_hhmm",
        "working_hours_end": "work_end_hhmm",
        "work_end_hhmm": "work_end_hhmm",
        "timezone": "timezone",
        "min_duration_minutes": "min_duration_minutes",
        "max_duration_minutes": "max_duration_minutes",
        "default_duration_minutes": "default_duration_minutes",
        "slot_step_minutes": "slot_step_minutes",
        "min_notice_minutes": "min_notice_minutes",
        "max_horizon_days": "max_horizon_days",
        "buffer_minutes": "buffer_minutes",
        "cancellation_deadline_minutes": "cancellation_cutoff_minutes",
        "cancellation_cutoff_minutes": "cancellation_cutoff_minutes",
        "require_faculty_approval": "require_faculty_approval",
        "auto_confirm_office_hours": "auto_confirm_office_hours",
        "allowed_booking_types": "allowed_booking_types",
        "allowed_departments": "allowed_departments",
    }
    for src, dst in key_map.items():
        if src in raw and raw[src] is not None:
            patch[dst] = raw[src]
    return patch


def _serialize_booking(appt: AppointmentRecord, viewer: Identity | None = None) -> dict[str, Any]:
    meta = appt.metadata if isinstance(appt.metadata, dict) else {}
    st_dt = planner_orchestrator._to_ist(planner_orchestrator._safe_parse_iso(appt.start_at))
    en_dt = planner_orchestrator._to_ist(planner_orchestrator._safe_parse_iso(appt.end_at))
    st_l = st_dt
    en_l = en_dt
    dur_min = int((en_dt - st_dt).total_seconds() // 60) if (st_dt and en_dt) else 30

    parts = []
    host_name = meta.get("host_name")
    org_name = meta.get("organizer_name")
    for p in appt.participants:
        if p.participant_erp_id == appt.host_erp_id and not host_name:
            host_name = p.display_name
        if p.participant_erp_id == appt.organizer_erp_id and not org_name:
            org_name = p.display_name
        parts.append({
            "erp_id": p.participant_erp_id,
            "full_name": p.display_name or p.participant_erp_id,
            "display_name": p.display_name or p.participant_erp_id,
            "email": p.participant_email,
            "role": "faculty" if p.participant_role == "host" else "student",
            "participant_role": p.participant_role,
            "required": bool(p.is_required),
            "rsvp_status": p.rsvp_status,
        })

    cal_link = meta.get("google_html_link") or meta.get("html_link")
    if not cal_link and appt.google_event_id:
        cal_link = f"https://calendar.google.com/calendar/event?eid={appt.google_event_id}"

    return {
        "booking_id": appt.booking_id,
        "booking_type": appt.booking_type.value,
        "title": appt.title,
        "description": appt.description,
        "status": appt.status.value.lower(),
        "revision": int(appt.revision),
        "organizer_erp_id": appt.organizer_erp_id,
        "organizer_name": org_name or appt.organizer_erp_id,
        "host_erp_id": appt.host_erp_id,
        "host_name": host_name or appt.host_erp_id,
        "faculty_name": host_name,
        "start_at": appt.start_at,
        "end_at": appt.end_at,
        "date": st_l.date().isoformat() if st_l else appt.start_at[:10],
        "start_time": st_l.strftime("%H:%M") if st_l else appt.start_at[11:16],
        "end_time": en_l.strftime("%H:%M") if en_l else appt.end_at[11:16],
        "duration_minutes": max(5, dur_min),
        "timezone": appt.timezone,
        "location": appt.location,
        "meeting_link": appt.meeting_link,
        "calendar_link": cal_link,
        "google_event_id": appt.google_event_id,
        "verification_status": appt.verification_status,
        "completeness": meta.get("completeness") or "complete",
        "warnings": list(appt.warnings or []),
        "participants": parts,
        **({"actions": booking_service.actions_for(appt, str(viewer.erp_id))} if viewer else {}),
        "created_at": appt.created_at,
        "updated_at": appt.updated_at,
    }


_SHARED_CAT_TO_UI = {"academic_event": "academic", "committee_meeting": "committee"}
_SHARED_CAT_FROM_UI = {"academic": "academic_event", "committee": "committee_meeting"}


def _serialize_shared_event(ev: SharedEventRecord, *, viewer_erp_id: str, role: str) -> dict[str, Any]:
    st_dt = planner_orchestrator._to_ist(planner_orchestrator._safe_parse_iso(ev.start_at))
    en_dt = planner_orchestrator._to_ist(planner_orchestrator._safe_parse_iso(ev.end_at))
    st_l = st_dt
    en_l = en_dt
    ui_cat = _SHARED_CAT_TO_UI.get(ev.event_type, ev.event_type)
    ui_status = "cancelled" if str(ev.status).upper() == "CANCELLED" else "scheduled"
    return {
        "event_id": ev.event_id,
        "title": ev.title,
        "description": ev.description,
        "category": ui_cat,
        "event_type": ev.event_type,
        "visibility": ev.visibility_scope,
        "visibility_scope": ev.visibility_scope,
        "department": ev.department,
        "organizer_erp_id": ev.organizer_erp_id,
        "organizer_name": ev.organizer_name or ev.organizer_erp_id,
        "start_at": ev.start_at,
        "end_at": ev.end_at,
        "date": st_l.date().isoformat() if st_l else ev.start_at[:10],
        "start_time": st_l.strftime("%H:%M") if st_l else ev.start_at[11:16],
        "end_time": en_l.strftime("%H:%M") if en_l else ev.end_at[11:16],
        "location": ev.location,
        "meeting_link": ev.meeting_link,
        "status": ui_status,
        "participant_count": int(ev.going_count),
        "going_count": int(ev.going_count),
        "interested_count": int(ev.interested_count),
        "max_participants": ev.max_participants,
        "my_rsvp": ev.my_rsvp,
        "has_conflict": bool(ev.conflict_detected),
        "conflict_detected": bool(ev.conflict_detected),
        "conflict_summary": ev.conflict_summary,
        "can_edit": (ev.organizer_erp_id == viewer_erp_id or role == "admin"),
        "created_at": ev.created_at,
        "updated_at": ev.updated_at,
    }


def _serialize_notification(n: UnifiedNotificationRecord) -> dict[str, Any]:
    source = (
        "booking"
        if n.booking_id
        else ("shared_event" if n.shared_event_id else ("goal" if n.goal_id else "system"))
    )
    return {
        "notification_id": n.notification_id,
        "source": source,
        "kind": n.kind,
        "severity": n.severity,
        "title": n.title,
        "body": n.body,
        "booking_id": n.booking_id,
        "goal_id": n.goal_id,
        "event_id": n.shared_event_id,
        "shared_event_id": n.shared_event_id,
        "action_url": notification_coordinator.resolve_notification_url(n),
        "delivery_status": n.delivery_status,
        "read": bool(n.read_at),
        "read_at": n.read_at,
        "created_at": n.created_at,
        "payload": dict(n.payload or {}),
    }


@router.get("/directory/search")
def search_calendar_directory(
    q: str = Query(default="", max_length=120),
    role: Literal["faculty", "student", "all"] = Query(default="all"),
    limit: int = Query(default=15, ge=1, le=50),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    if identity.role == "student" and role == "student":
        raise HTTPException(status_code=403, detail="Students cannot enumerate peer student directory accounts.")
    try:
        items = directory_service.search_directory(identity, q, role=role, limit=limit)
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    is_student = identity.role == "student"
    serialized = [
        {
            "erp_id": p.erp_id,
            "full_name": p.display_name,
            "display_name": p.display_name,
            "email": p.email if (p.role == "faculty" or not is_student) else None,
            "role": p.role,
            "department": p.department,
            "faculty_initials": p.faculty_initials,
            "courses": list(p.courses_taught),
            "courses_taught": list(p.courses_taught),
            **({} if is_student else {
                "calendar_linked": bool(p.calendar_linked),
                "has_write_scope": bool(p.has_write_scope),
            }),
            "has_office_hours": bool(p.has_office_hours),
        }
        for p in items
    ]
    return {"results": serialized, "participants": serialized}


@router.get("/availability/rules")
def list_faculty_availability_rules(
    faculty_erp_id: str | None = Query(default=None, max_length=64),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    if identity.role not in ("faculty", "admin"):
        raise HTTPException(status_code=403, detail="Only faculty or admins can manage availability rules.")
    target_fid = (
        str(faculty_erp_id).strip()
        if (faculty_erp_id and identity.role == "admin")
        else str(identity.erp_id)
    )
    rules = booking_store.list_faculty_rules(target_fid, active_only=False)
    return {"faculty_erp_id": target_fid, "rules": [_serialize_rule(r) for r in rules]}


@router.put("/availability/rules")
def update_faculty_availability_rules(
    body: Any = Body(...),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    if identity.role not in ("faculty", "admin"):
        raise HTTPException(status_code=403, detail="Only faculty members can update availability rules.")
    target_fid = str(identity.erp_id)
    if isinstance(body, dict) and body.get("faculty_erp_id") and identity.role == "admin":
        target_fid = str(body["faculty_erp_id"]).strip()

    try:
        if isinstance(body, list) or (isinstance(body, dict) and "rules" in body):
            raw_list = body if isinstance(body, list) else list(body.get("rules") or [])
            norm = [_normalize_rule_input(item) for item in raw_list if isinstance(item, dict)]
            saved = booking_store.replace_faculty_rules(target_fid, norm)
            ser = [_serialize_rule(r) for r in saved]
            return {"faculty_erp_id": target_fid, "rules": ser}
        if isinstance(body, dict):
            saved_one = booking_store.upsert_faculty_rule(target_fid, _normalize_rule_input(body))
            all_rules = booking_store.list_faculty_rules(target_fid, active_only=False)
            return {
                "faculty_erp_id": target_fid,
                "rule": _serialize_rule(saved_one),
                "rules": [_serialize_rule(r) for r in all_rules],
            }
        raise ValueError("Invalid availability rules payload.")
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc


@router.delete("/availability/rules/{rule_id}")
def delete_faculty_availability_rule(
    rule_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    if identity.role not in ("faculty", "admin"):
        raise HTTPException(status_code=403, detail="Only faculty members can delete availability rules.")
    try:
        deleted = booking_store.delete_faculty_rule(str(identity.erp_id), rule_id)
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    return {"status": "deleted" if deleted else "not_found", "rule_id": rule_id}


@router.get("/availability/faculty/{faculty_id}")
def get_faculty_availability_endpoint(
    faculty_id: str = Path(..., min_length=1, max_length=64),
    date: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    duration_minutes: int | None = Query(default=None, ge=5, le=240),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    allowed, reason = directory_service.verify_relationship_or_availability_access(identity, faculty_id)
    if not allowed:
        raise HTTPException(status_code=403, detail=reason)
    s_date = start_date or date or datetime.date.today().isoformat()
    try:
        res = availability_service.get_faculty_availability(
            faculty_id,
            s_date,
            end_date=end_date,
            duration_minutes=duration_minutes,
            requester_identity=identity,
            include_google_calendar=True,
        )
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    raw_slots = list(res.get("available_slots") or res.get("slots") or [])
    norm_slots = []
    ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    for raw in raw_slots:
        s = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else dict(raw)
        st_iso = str(s.get("start_iso") or s.get("start_at") or "")
        en_iso = str(s.get("end_iso") or s.get("end_at") or "")
        st_dt = planner_orchestrator._safe_parse_iso(st_iso)
        en_dt = planner_orchestrator._safe_parse_iso(en_iso)
        oh_aligned = bool(s.get("office_hours_aligned", False))
        norm_slots.append({
            "date": s.get("date") or st_iso[:10],
            "start_time": s.get("start_time") or (st_dt.astimezone(ist).strftime("%H:%M") if st_dt else st_iso[11:16]),
            "end_time": s.get("end_time") or (en_dt.astimezone(ist).strftime("%H:%M") if en_dt else en_iso[11:16]),
            "start_at": st_iso,
            "end_at": en_iso,
            "start_iso": st_iso,
            "end_iso": en_iso,
            "duration_minutes": int(s.get("duration_minutes") or duration_minutes or 30),
            "source": s.get("source") or ("office_hours" if oh_aligned else "working_hours"),
            "location": s.get("location"),
            "meeting_link": s.get("meeting_link"),
            "availability_state": s.get("availability_state") or "available",
            "conflict_status": s.get("conflict_status") or "clear",
        })
    fac_info = res.get("faculty") or {
        "erp_id": res.get("faculty_erp_id") or faculty_id,
        "full_name": res.get("display_name") or faculty_id,
        "display_name": res.get("display_name") or faculty_id,
        "department": res.get("department"),
        "faculty_initials": res.get("faculty_initials"),
        "calendar_linked": bool(res.get("calendar_linked", False)),
    }
    return {
        "faculty": fac_info,
        "slots": norm_slots,
        "available_slots": [x for x in norm_slots if x["availability_state"] == "available"],
        "completeness": res.get("completeness") or "complete",
        "warnings": list(res.get("warnings") or []),
        "policy": _serialize_policy(booking_store.get_effective_policy(faculty_erp_id=faculty_id)),
        "office_hours_configured": bool(res.get("office_hours_configured", False)),
    }


@router.post("/availability/common-slots")
def find_common_availability_slots(
    body: dict[str, Any] = Depends(checked_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    req_ids = [str(x).strip() for x in (body.get("participant_erp_ids") or []) if str(x).strip()]
    opt_ids = [str(x).strip() for x in (body.get("optional_erp_ids") or []) if str(x).strip()]
    if identity.erp_id not in req_ids and identity.erp_id not in opt_ids:
        req_ids = [str(identity.erp_id), *req_ids]
    if len(req_ids) + len(opt_ids) > 30:
        raise HTTPException(status_code=422, detail="Choose at most 30 participants.")
    if not req_ids and not opt_ids:
        raise HTTPException(status_code=422, detail="At least one participant is required.")

    duration = int(body.get("duration_minutes") or 30)
    pref_period = str(body.get("preferred_period") or "any").lower()
    limit = max(1, min(int(body.get("limit") or 8), 20))
    include_gcal = bool(body.get("include_google_calendar", True))
    ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

    try:
        req_parts = directory_service.resolve_participants(identity, req_ids) if req_ids else []
        opt_parts = directory_service.resolve_participants(identity, opt_ids) if opt_ids else []
        directory_service.require_free_time_access(identity, [*req_parts, *opt_parts])
        if body.get("start_at") and body.get("end_at"):
            s_dt = planner_orchestrator._safe_parse_iso(body["start_at"])
            e_dt = planner_orchestrator._safe_parse_iso(body["end_at"])
            if s_dt is None or e_dt is None:
                raise ValueError("Invalid start_at/end_at ISO timestamps.")
            if s_dt >= e_dt:
                raise ValueError("start_at must be strictly before end_at.")
        else:
            raw_start = body.get("start_date") if body.get("start_date") is not None else (body.get("date_start") if body.get("date_start") is not None else body.get("date"))
            raw_end = body.get("end_date") if body.get("end_date") is not None else body.get("date_end")
            if raw_start is not None:
                try:
                    s_d = datetime.date.fromisoformat(str(raw_start).strip())
                except ValueError as exc:
                    raise ValueError(f"Invalid start_date '{raw_start}'.") from exc
            else:
                s_d = datetime.date.today()
            if raw_end is not None:
                try:
                    e_d = datetime.date.fromisoformat(str(raw_end).strip())
                except ValueError as exc:
                    raise ValueError(f"Invalid end_date '{raw_end}'.") from exc
            else:
                e_d = s_d
            if e_d < s_d:
                raise ValueError("end_date must be on or after start_date.")
            s_dt = datetime.datetime.combine(s_d, datetime.time(0, 0), tzinfo=ist)
            e_dt = datetime.datetime.combine(e_d + datetime.timedelta(days=1), datetime.time(0, 0), tzinfo=ist)

        if e_dt - s_dt > datetime.timedelta(days=31):
            raise ValueError("Availability searches cover at most 31 days.")
        all_parts = list({p.erp_id: p for p in [*req_parts, *opt_parts]}.values())
        avails = [
            availability_service.get_participant_availability(p, s_dt, e_dt, include_google_calendar=include_gcal)
            for p in all_parts
        ]
        fac_hosts = [p for p in all_parts if p.role == "faculty"]
        eff_policy = (
            booking_store.get_effective_policy(faculty_erp_id=fac_hosts[0].erp_id, department=fac_hosts[0].department)
            if len(fac_hosts) == 1
            else booking_store.get_effective_policy()
        )
        res = availability_service.find_common_meeting_slots(
            avails,
            start_dt=s_dt,
            end_dt=e_dt,
            duration_minutes=duration,
            required_erp_ids=[p.erp_id for p in req_parts],
            optional_erp_ids=[p.erp_id for p in opt_parts],
            policy=eff_policy,
            display_names={p.erp_id: p.display_name for p in all_parts},
            max_candidates=limit * 3 if pref_period != "any" else limit,
        )
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc

    cands = []
    min_h, max_h = planner_orchestrator._slot_period_bounds(pref_period)
    name_map = {p.erp_id: p.display_name for p in all_parts}
    for raw in (res.get("candidates") or []):
        c = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else dict(raw)
        st_iso = str(c.get("start_iso") or c.get("start_at") or "")
        en_iso = str(c.get("end_iso") or c.get("end_at") or "")
        st_dt = planner_orchestrator._safe_parse_iso(st_iso)
        en_dt = planner_orchestrator._safe_parse_iso(en_iso)
        st_l = st_dt.astimezone(ist) if st_dt else None
        en_l = en_dt.astimezone(ist) if en_dt else None
        if pref_period != "any" and st_l is not None and not (min_h <= st_l.hour < max_h):
            continue
        p_avail = []
        raw_ps = c.get("participant_states") or c.get("participant_availability") or {}
        if isinstance(raw_ps, dict):
            for pid, pstate in raw_ps.items():
                disp_name = pstate.get("display_name") or pstate.get("name") if isinstance(pstate, dict) else name_map.get(pid, pid)
                st_val = pstate.get("state") or pstate.get("availability_state") if isinstance(pstate, dict) else str(pstate)
                p_avail.append({
                    "erp_id": pid,
                    "name": disp_name or pid,
                    "display_name": disp_name or pid,
                    "availability_state": st_val or "unknown",
                    "state": st_val or "unknown",
                })
        elif isinstance(raw_ps, list):
            for item in raw_ps:
                if not isinstance(item, dict):
                    continue
                pid = str(item.get("erp_id") or "")
                disp_name = item.get("name") or item.get("display_name") or name_map.get(pid, pid)
                st_val = item.get("availability_state") or item.get("state") or "unknown"
                p_avail.append({
                    **item,
                    "name": disp_name,
                    "display_name": disp_name,
                    "availability_state": st_val,
                    "state": st_val,
                })
        if identity.role == "student":
            # Whether someone else can come, not what kind of plan they have.
            for entry in p_avail:
                if entry["erp_id"] != str(identity.erp_id) and entry["state"] == "tentative":
                    entry["state"] = entry["availability_state"] = "busy"
        reasons = list(c.get("reason_codes") or c.get("rank_reasons") or [])
        if c.get("explanation") and not reasons:
            reasons = [str(c["explanation"])]
        cands.append({
            "slot_index": len(cands),
            "date": st_l.date().isoformat() if st_l else st_iso[:10],
            "start_time": c.get("start_time") or (st_l.strftime("%H:%M") if st_l else st_iso[11:16]),
            "end_time": c.get("end_time") or (en_l.strftime("%H:%M") if en_l else en_iso[11:16]),
            "start_at": st_iso,
            "end_at": en_iso,
            "start_iso": st_iso,
            "end_iso": en_iso,
            "duration_minutes": int(c.get("duration_minutes") or duration),
            "score": float(c.get("score") or 0.0),
            "available_count": int(c.get("available_participant_count") or c.get("available_count") or 0),
            "total_count": int(c.get("total_participant_count") or c.get("total_count") or len(all_parts)),
            "required_available": bool(c.get("all_required_available", c.get("required_available", True))),
            "completeness": c.get("completeness") or res.get("completeness") or "complete",
            "rank_reasons": reasons,
            "participant_availability": p_avail,
        })
        if len(cands) >= limit:
            break
    raw_warnings = list(res.get("warnings") or [])
    if identity.role == "student":
        sanitized_warnings: list[str] = []
        added_generic = False
        for w in raw_warnings:
            if "Google Calendar" in w:
                if not added_generic:
                    sanitized_warnings.append(
                        "External Google Calendar availability could not be verified for all participants; timetable and AURA bookings were still checked."
                    )
                    added_generic = True
            else:
                sanitized_warnings.append(w)
        out_warnings = sanitized_warnings
    else:
        out_warnings = raw_warnings
    return {
        "candidates": cands,
        "slots": cands,
        "completeness": res.get("completeness") or "complete",
        "warnings": out_warnings,
    }


@router.get("/policies")
def get_calendar_booking_policy(
    faculty_erp_id: str | None = Query(default=None, max_length=64),
    department: str | None = Query(default=None, max_length=64),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    target_fac = faculty_erp_id or (identity.erp_id if identity.role == "faculty" else None)
    if department is None and target_fac == identity.erp_id:
        department = identity.dept
    policy = booking_store.get_effective_policy(faculty_erp_id=target_fac, department=department)
    return _serialize_policy(policy)


@router.put("/policies")
def put_calendar_booking_policy(
    body: dict[str, Any] = Depends(checked_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    if identity.role not in ("faculty", "admin"):
        raise HTTPException(status_code=403, detail="Students cannot modify booking policies.")
    if identity.role == "faculty":
        scope_type, scope_id = "faculty", str(identity.erp_id)
    else:
        raw_scope = str(body.get("scope") or body.get("scope_type") or "university").strip().lower()
        if raw_scope == "department" and body.get("department"):
            scope_type, scope_id = "department", str(body["department"]).strip().upper()
        elif raw_scope == "faculty" and body.get("scope_id"):
            scope_type, scope_id = "faculty", str(body["scope_id"]).strip()
        else:
            scope_type, scope_id = "university", "default"
    try:
        saved = booking_store.upsert_booking_policy(
            scope_type=scope_type,
            scope_id=scope_id,
            patch=_normalize_policy_patch(body),
            updated_by_erp_id=str(identity.erp_id),
            department=identity.dept if identity.role == "faculty" else None,
        )
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    return _serialize_policy(saved)


@router.get("/bookings")
def list_calendar_bookings(
    status: str | None = Query(default=None),
    booking_type: str | None = Query(default=None),
    from_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    to_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    identity: Identity = Depends(require_identity),
):
    """Bookings, upcoming first. `next_offset` starts the next page and is null on the last one."""
    _require_phase4_user(identity)
    status_filter: BookingStatus | None = None
    if status and status.lower() != "all":
        try:
            status_filter = BookingStatus(status.upper())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid booking status '{status}'.") from exc
    ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

    def _day_start(value: str, name: str) -> datetime.datetime:
        try:
            return datetime.datetime.combine(datetime.date.fromisoformat(value), datetime.time.min, tzinfo=ist)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid {name} '{value}'.") from exc

    items = booking_service.list_bookings_for_user(
        identity,
        status=status_filter,
        booking_type=booking_type.lower() if booking_type and booking_type.lower() != "all" else None,
        starts_from=_day_start(from_date, "from_date") if from_date else None,
        starts_before=_day_start(to_date, "to_date") + datetime.timedelta(days=1) if to_date else None,
        limit=limit + 1,
        offset=offset,
    )
    return {
        "bookings": [_serialize_booking(b, identity) for b in items[:limit]],
        "next_offset": offset + limit if len(items) > limit else None,
    }


@router.post("/bookings", status_code=201)
def create_calendar_booking(
    body: dict[str, Any] = Depends(checked_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    start_at = str(body.get("start_at") or "").strip()
    end_at = str(body.get("end_at") or "").strip()
    if not start_at:
        raise HTTPException(status_code=422, detail="start_at is required.")
    if not end_at:
        st_dt = planner_orchestrator._safe_parse_iso(start_at)
        if st_dt is None:
            raise HTTPException(status_code=422, detail="Invalid start_at ISO timestamp.")
        dur = int(body.get("duration_minutes") or 30)
        end_at = (st_dt + datetime.timedelta(minutes=max(5, dur))).isoformat()

    p_ids = list(body.get("participant_erp_ids") or [])
    opt_ids = list(body.get("optional_erp_ids") or [])
    parts_payload: list[Any] = [*p_ids]
    for oid in opt_ids:
        parts_payload.append({"participant_erp_id": oid, "participant_role": "optional", "is_required": False})

    b_type = str(body.get("booking_type") or "faculty_appointment")
    host_q = body.get("host_erp_id") or body.get("host_query") or None

    try:
        from pipeline.google_calendar import writer

        explicit_sync = body.get("sync_to_google")
        do_sync = (
            bool(writer.authorize_booking_write_owner(str(identity.erp_id), host_erp_id=str(host_q or "") or None).get("authorized"))
            if explicit_sync is None
            else bool(explicit_sync)
        )
        appt = booking_service.propose_booking(
            identity,
            booking_type=b_type,
            title=str(body.get("title") or "Meeting"),
            start_at_iso=start_at,
            end_at_iso=end_at,
            host_query=host_q,
            participants=parts_payload or None,
            timezone_str=str(body.get("timezone") or "Asia/Kolkata"),
            description=body.get("description"),
            location=body.get("location"),
            create_meet_link=bool(body.get("create_meet_link", do_sync)),
            idempotency_key=body.get("idempotency_key"),
            proposal_only=bool(body.get("proposal_only", False)),
            sync_to_google_if_auto_confirmed=do_sync,
        )
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    serialized = _serialize_booking(appt, identity)
    return {"booking": serialized, **serialized}


@router.get("/bookings/{booking_id}")
def get_calendar_booking_detail(
    booking_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    try:
        appt = booking_service.get_booking_detail(identity, booking_id)
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    serialized = _serialize_booking(appt, identity)
    return {"booking": serialized, **serialized}


def _resolve_patch_participants(identity: Identity, raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            query, required = item.strip(), True
        elif isinstance(item, dict) and str(item.get("erp_id") or "").strip():
            query, required = str(item["erp_id"]).strip(), bool(item.get("required", True))
        else:
            continue
        p = directory_service.resolve_participant(query, requester_identity=identity)
        needs_acceptance = identity.role == "student" and p.role == "faculty"
        if needs_acceptance:
            allowed, message = directory_service.verify_relationship_or_availability_access(identity, p.erp_id)
            if not allowed:
                raise booking_store.BookingForbiddenError(message)
        out.append({"erp_id": p.erp_id, "email": p.email, "display_name": p.display_name, "required": required,
                    "needs_acceptance": needs_acceptance})
    return out


@router.patch("/bookings/{booking_id}")
def patch_calendar_booking(
    booking_id: str = Path(..., min_length=1, max_length=128),
    body: dict[str, Any] = Depends(checked_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    exp_rev = body.get("revision") if body.get("revision") is not None else body.get("expected_revision")
    try:
        from pipeline.google_calendar import writer

        curr = booking_store.get_appointment(booking_id, str(identity.erp_id))
        explicit_sync = body.get("sync_to_google")
        do_sync = (
            bool(writer.authorize_booking_write_owner(curr.organizer_erp_id, host_erp_id=curr.host_erp_id).get("authorized"))
            if explicit_sync is None
            else bool(explicit_sync)
        )
        raw_add_parts = body.get("add_participants") if body.get("add_participants") is not None else body.get("add_participant_erp_ids")
        raw_rm_parts = body.get("remove_participants") if body.get("remove_participants") is not None else body.get("remove_participant_erp_ids")
        has_detail_edits = any(
            k in body and body[k] is not None
            for k in (
                "title",
                "description",
                "location",
                "add_participants",
                "add_participant_erp_ids",
                "remove_participants",
                "remove_participant_erp_ids",
            )
        )
        if body.get("start_at"):
            start_at = str(body["start_at"])
            end_at = str(body.get("end_at") or "").strip()
            if not end_at:
                st_dt = planner_orchestrator._safe_parse_iso(start_at)
                if st_dt is None:
                    raise ValueError("Invalid start_at ISO timestamp.")
                orig_st = planner_orchestrator._safe_parse_iso(curr.start_at)
                orig_en = planner_orchestrator._safe_parse_iso(curr.end_at)
                dur_mins = int(body.get("duration_minutes") or (
                    int((orig_en - orig_st).total_seconds() // 60)
                    if (orig_st and orig_en and orig_en > orig_st)
                    else 30
                ))
                end_at = (st_dt + datetime.timedelta(minutes=max(5, dur_mins))).isoformat()
            appt = booking_service.reschedule_booking(
                identity,
                booking_id,
                new_start_at_iso=start_at,
                new_end_at_iso=end_at,
                expected_revision=exp_rev,
                location=body.get("location"),
                notes=body.get("notes"),
                reason=body.get("reason"),
                sync_to_google=do_sync,
            )
            if any(
                k in body and body[k] is not None
                for k in (
                    "title",
                    "description",
                    "add_participants",
                    "add_participant_erp_ids",
                    "remove_participants",
                    "remove_participant_erp_ids",
                )
            ):
                add_parts = _resolve_patch_participants(identity, raw_add_parts)
                appt = booking_store.update_appointment_details(
                    booking_id,
                    str(identity.erp_id),
                    expected_revision=appt.revision,
                    title=body.get("title"),
                    description=body.get("description"),
                    add_participants=add_parts,
                    remove_participants=raw_rm_parts,
                )
        elif has_detail_edits:
            add_parts = _resolve_patch_participants(identity, raw_add_parts)
            appt = booking_store.update_appointment_details(
                booking_id,
                str(identity.erp_id),
                expected_revision=exp_rev,
                title=body.get("title"),
                description=body.get("description"),
                location=body.get("location"),
                add_participants=add_parts,
                remove_participants=raw_rm_parts,
            )
        elif str(body.get("status") or "").lower() == "confirmed":
            appt = booking_service.confirm_booking(
                identity,
                booking_id,
                expected_revision=exp_rev,
                sync_to_google=do_sync,
                create_meet_link=body.get("create_meet_link"),
                location=body.get("location"),
                notes=body.get("notes"),
            )
        elif str(body.get("status") or "").lower() == "cancelled":
            appt = booking_service.cancel_booking(
                identity,
                booking_id,
                expected_revision=exp_rev,
                reason=body.get("reason"),
                sync_to_google=do_sync,
            )
        else:
            raise ValueError("Unsupported booking update payload.")
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    serialized = _serialize_booking(appt, identity)
    return {"booking": serialized, **serialized}


@router.post("/bookings/{booking_id}/confirm")
def confirm_calendar_booking(
    booking_id: str = Path(..., min_length=1, max_length=128),
    body: dict[str, Any] = Depends(checked_optional_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    exp_rev = body.get("revision") if body.get("revision") is not None else body.get("expected_revision")
    try:
        from pipeline.google_calendar import writer

        curr = booking_store.get_appointment(booking_id, str(identity.erp_id))
        explicit_sync = body.get("sync_to_google")
        do_sync = (
            bool(writer.authorize_booking_write_owner(curr.organizer_erp_id, host_erp_id=curr.host_erp_id).get("authorized"))
            if explicit_sync is None
            else bool(explicit_sync)
        )
        appt = booking_service.confirm_booking(
            identity,
            booking_id,
            expected_revision=exp_rev,
            sync_to_google=do_sync,
            create_meet_link=body.get("create_meet_link"),
            location=body.get("location"),
            notes=body.get("notes"),
        )
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    serialized = _serialize_booking(appt, identity)
    return {"booking": serialized, **serialized}


@router.post("/bookings/{booking_id}/reschedule")
def reschedule_calendar_booking(
    booking_id: str = Path(..., min_length=1, max_length=128),
    body: dict[str, Any] = Depends(checked_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    start_at = str(body.get("start_at") or body.get("new_start_at") or "").strip()
    end_at = str(body.get("end_at") or body.get("new_end_at") or "").strip()
    if not start_at:
        raise HTTPException(status_code=422, detail="start_at is required to reschedule.")
    if not end_at:
        st_dt = planner_orchestrator._safe_parse_iso(start_at)
        if st_dt is None:
            raise HTTPException(status_code=422, detail="Invalid start_at ISO timestamp.")
        end_at = (st_dt + datetime.timedelta(minutes=int(body.get("duration_minutes") or 30))).isoformat()
    exp_rev = body.get("revision") if body.get("revision") is not None else body.get("expected_revision")
    try:
        from pipeline.google_calendar import writer

        curr = booking_store.get_appointment(booking_id, str(identity.erp_id))
        explicit_sync = body.get("sync_to_google")
        do_sync = (
            bool(writer.authorize_booking_write_owner(curr.organizer_erp_id, host_erp_id=curr.host_erp_id).get("authorized"))
            if explicit_sync is None
            else bool(explicit_sync)
        )
        appt = booking_service.reschedule_booking(
            identity,
            booking_id,
            new_start_at_iso=start_at,
            new_end_at_iso=end_at,
            expected_revision=exp_rev,
            location=body.get("location"),
            notes=body.get("notes"),
            reason=body.get("reason"),
            sync_to_google=do_sync,
        )
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    serialized = _serialize_booking(appt, identity)
    return {"booking": serialized, **serialized}


@router.post("/bookings/{booking_id}/cancel")
def cancel_calendar_booking(
    booking_id: str = Path(..., min_length=1, max_length=128),
    body: dict[str, Any] = Depends(checked_optional_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    exp_rev = body.get("revision") if body.get("revision") is not None else body.get("expected_revision")
    try:
        from pipeline.google_calendar import writer

        curr = booking_store.get_appointment(booking_id, str(identity.erp_id))
        explicit_sync = body.get("sync_to_google")
        do_sync = (
            bool(writer.authorize_booking_write_owner(curr.organizer_erp_id, host_erp_id=curr.host_erp_id).get("authorized"))
            if explicit_sync is None
            else bool(explicit_sync)
        )
        appt = booking_service.cancel_booking(
            identity,
            booking_id,
            expected_revision=exp_rev,
            reason=body.get("reason"),
            sync_to_google=do_sync,
        )
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    serialized = _serialize_booking(appt, identity)
    return {"booking": serialized, **serialized}


@router.post("/bookings/{booking_id}/decline")
def decline_calendar_booking(
    booking_id: str = Path(..., min_length=1, max_length=128),
    body: dict[str, Any] = Depends(checked_optional_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    try:
        appt = booking_service.decline_booking(identity, booking_id, reason=body.get("reason"))
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    serialized = _serialize_booking(appt, identity)
    return {"booking": serialized, **serialized}


@router.get("/bookings/{booking_id}/audit")
def get_calendar_booking_audit(
    booking_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    try:
        entries = booking_store.list_booking_audit_log(booking_id, str(identity.erp_id))
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    return {"booking_id": booking_id, "audit_log": entries, "history": entries, "entries": entries}


@router.get("/shared-events")
def list_shared_events_endpoint(
    include_cancelled: bool = Query(default=False),
    visibility: str | None = Query(default=None),
    category: str | None = Query(default=None),
    from_date: str | None = Query(default=None),
    to_date: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    evs, next_offset = shared_events_service.page_shared_events(
        identity,
        include_cancelled=include_cancelled,
        check_conflicts=True,
        limit=limit,
        offset=offset,
    )
    if visibility:
        v_low = visibility.strip().lower()
        evs = [e for e in evs if e.visibility_scope.lower() == v_low]
    if category:
        c_raw = category.strip().lower()
        c_mapped = _SHARED_CAT_FROM_UI.get(c_raw, c_raw)
        evs = [e for e in evs if e.event_type.lower() in (c_raw, c_mapped)]
    if from_date:
        f_d = from_date.strip()[:10]
        evs = [e for e in evs if e.start_at[:10] >= f_d]
    if to_date:
        t_d = to_date.strip()[:10]
        evs = [e for e in evs if e.start_at[:10] <= t_d]
    return {
        "events": [_serialize_shared_event(e, viewer_erp_id=str(identity.erp_id), role=identity.role) for e in evs],
        "can_create": identity.role in ("faculty", "admin"),
        "next_offset": next_offset,
    }


@router.post("/shared-events", status_code=201)
def create_shared_event_endpoint(
    body: dict[str, Any] = Depends(checked_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    if identity.role not in ("faculty", "admin"):
        raise HTTPException(status_code=403, detail="Only faculty and admins can publish shared campus events.")
    raw_cat = str(body.get("event_type") or body.get("category") or "seminar").strip()
    ev_type = _SHARED_CAT_FROM_UI.get(raw_cat, raw_cat)
    vis = str(body.get("visibility_scope") or body.get("visibility") or "university").strip()
    try:
        ev = shared_events_service.create_shared_event(
            identity,
            title=str(body.get("title") or "").strip(),
            start_at_iso=str(body.get("start_at") or "").strip(),
            end_at_iso=str(body.get("end_at") or "").strip(),
            event_type=ev_type,  # type: ignore[arg-type]
            visibility_scope=vis,  # type: ignore[arg-type]
            description=body.get("description"),
            department=body.get("department"),
            target_year=body.get("target_year"),
            target_sem=body.get("target_sem"),
            target_sec=body.get("target_sec"),
            location=body.get("location"),
            meeting_link=body.get("meeting_link"),
            timezone_str=str(body.get("timezone") or "Asia/Kolkata"),
            max_participants=body.get("max_participants"),
            invited_erp_ids=body.get("invited_erp_ids") or body.get("invitee_erp_ids"),
        )
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    ser = _serialize_shared_event(ev, viewer_erp_id=str(identity.erp_id), role=identity.role)
    return {"event": ser, **ser}


@router.patch("/shared-events/{event_id}")
def patch_shared_event_endpoint(
    event_id: str = Path(..., min_length=1, max_length=128),
    body: dict[str, Any] = Depends(checked_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    updates = dict(body)
    if "category" in updates:
        raw_cat = str(updates.pop("category"))
        if "event_type" not in updates:
            updates["event_type"] = _SHARED_CAT_FROM_UI.get(raw_cat, raw_cat)
    if "visibility" in updates:
        raw_vis = str(updates.pop("visibility"))
        if "visibility_scope" not in updates:
            updates["visibility_scope"] = raw_vis
    try:
        ev = shared_events_service.update_shared_event(identity, event_id, updates)
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    ser = _serialize_shared_event(ev, viewer_erp_id=str(identity.erp_id), role=identity.role)
    return {"event": ser, **ser}


@router.delete("/shared-events/{event_id}")
def delete_shared_event_endpoint(
    event_id: str = Path(..., min_length=1, max_length=128),
    reason: str | None = Query(default=None),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    try:
        ev = shared_events_service.cancel_shared_event(identity, event_id, reason=reason)
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    ser = _serialize_shared_event(ev, viewer_erp_id=str(identity.erp_id), role=identity.role)
    return {"event": ser, **ser}


@router.post("/shared-events/{event_id}/rsvp")
def rsvp_shared_event_endpoint(
    event_id: str = Path(..., min_length=1, max_length=128),
    body: dict[str, Any] = Depends(checked_body),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    rsvp_val = str(body.get("status") or body.get("rsvp_status") or "going").lower()
    sync_gcal = bool(body.get("sync_to_google", body.get("sync_to_calendar", False)))
    try:
        rsvp = shared_events_service.rsvp_shared_event(identity, event_id, rsvp_val, sync_to_google=sync_gcal)
        ev = shared_events_service.get_shared_event(identity, event_id)
    except Exception as exc:
        raise _booking_exc_to_http(exc) from exc
    ser = _serialize_shared_event(ev, viewer_erp_id=str(identity.erp_id), role=identity.role)
    return {"rsvp": rsvp.model_dump(mode="json"), "event": ser, **ser}


@router.get("/notifications")
def list_calendar_notifications_endpoint(
    kind: str | None = Query(default=None),
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    items = notification_coordinator.list_notifications(
        str(identity.erp_id),
        unread_only=unread_only,
        limit=limit,
    )
    if kind:
        items = [n for n in items if n.kind == kind]
    unread_cnt = sum(1 for n in items if not n.read_at)
    return {"notifications": [_serialize_notification(n) for n in items], "unread_count": unread_cnt}


@router.post("/notifications/{notification_id}/read")
def mark_calendar_notification_read_endpoint(
    notification_id: str = Path(..., min_length=1, max_length=128),
    identity: Identity = Depends(require_identity),
):
    _require_phase4_user(identity)
    if notification_id == "all":
        cnt = notification_coordinator.mark_all_read(str(identity.erp_id))
        return {"status": "read", "marked": cnt}
    updated = notification_coordinator.mark_read(notification_id, str(identity.erp_id))
    if updated is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return {"status": "read", "notification": _serialize_notification(updated)}


@router.get("/events")
async def stream_phase4_calendar_events(
    request: Request,
    once: bool = Query(default=False),
    identity: Identity = Depends(require_identity),
):
    """Unified Phase 4 SSE stream for booking lifecycle & notification updates without holding DB connections across sleeps."""
    _require_phase4_user(identity)
    erp_id = str(identity.erp_id)

    def _snapshot() -> tuple[dict[str, tuple[str, int]], set[str]]:
        bookings = booking_store.list_appointments_for_user(erp_id, limit=50)
        notifs = notification_coordinator.list_notifications(erp_id, unread_only=True, limit=25)
        b_map = {b.booking_id: (b.status.value, int(b.revision)) for b in bookings}
        n_set = {n.notification_id for n in notifs}
        return b_map, n_set

    def _format_sse(event_name: str, data: dict[str, Any]) -> str:
        return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"

    _status_to_event = {
        "proposed": "booking_proposed",
        "pending_confirmation": "booking_proposed",
        "confirmed": "booking_confirmed",
        "rescheduled": "booking_rescheduled",
        "cancelled": "booking_cancelled",
    }

    async def event_generator():
        try:
            prev_bookings, prev_notifs = await run_in_threadpool(_snapshot)
            yield _format_sse(
                "calendar_snapshot",
                {
                    "type": "calendar_snapshot",
                    "booking_count": len(prev_bookings),
                    "unread_notifications": len(prev_notifs),
                },
            )
            if once:
                return
            idle_ticks = 0
            while True:
                if await request.is_disconnected():
                    break
                await asyncio.sleep(15.0)
                if await request.is_disconnected():
                    break
                cur_bookings, cur_notifs = await run_in_threadpool(_snapshot)
                changed = False
                for bid, st_tuple in cur_bookings.items():
                    if bid not in prev_bookings or prev_bookings[bid] != st_tuple:
                        changed = True
                        ev_name = _status_to_event.get(str(st_tuple[0]).lower(), "booking_proposed")
                        yield _format_sse(ev_name, {"booking_id": bid, "status": st_tuple[0], "revision": st_tuple[1]})
                new_notifs = sorted(cur_notifs - prev_notifs)
                if new_notifs:
                    changed = True
                    yield _format_sse("notification_created", {"notification_ids": new_notifs})
                prev_bookings, prev_notifs = cur_bookings, cur_notifs
                if changed:
                    idle_ticks = 0
                else:
                    idle_ticks += 1
                    if idle_ticks >= 2:
                        idle_ticks = 0
                        yield ": keepalive\n\n"
        except asyncio.CancelledError:
            return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


router.include_router(sync_router)
