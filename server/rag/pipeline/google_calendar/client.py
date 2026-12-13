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

import datetime
import os
import socket
import threading

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPSConnection
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.util import connection as urllib3_cn

from .retry import with_backoff
from .token_vault import get_tokens, store_tokens, SCOPE_READONLY

GOOGLE_TOKEN_URL    = "https://oauth2.googleapis.com/token"
GOOGLE_EVENTS_URL   = "https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events"
GOOGLE_FREEBUSY_URL = "https://www.googleapis.com/calendar/v3/freeBusy"

# Bounded (connect, read) timeouts so broken IPv6 routes fail over fast instead
# of stalling multi-attempt retries past 60s (BUG-01).
GOOGLE_HTTP_TIMEOUT: tuple[float, float] = (3.0, 10.0)
GOOGLE_BATCH_TIMEOUT: tuple[float, float] = (3.0, 30.0)

_ORIG_REQUESTS_METHODS = {
    name: getattr(requests, name)
    for name in ("get", "post", "put", "patch", "delete")
}
_SESSION_LOCK = threading.Lock()
_IPV4_SESSION: requests.Session | None = None


def _force_ipv4_only() -> bool:
    return os.environ.get("GOOGLE_CALENDAR_FORCE_IPV4", "").strip().lower() in ("1", "true", "yes")


class _IPv4FirstHTTPSConnection(HTTPSConnection):
    """Prefer IPv4 (AF_INET) addresses before IPv6 (AF_INET6) when connecting."""

    def _new_conn(self) -> socket.socket:
        host = self._dns_host
        if host.startswith("["):
            host = host.strip("[]")
        family = socket.AF_INET if _force_ipv4_only() else socket.AF_UNSPEC
        try:
            records = socket.getaddrinfo(host, self.port, family, socket.SOCK_STREAM)
        except socket.gaierror as exc:
            from urllib3.exceptions import NameResolutionError

            raise NameResolutionError(self.host, self, exc) from exc

        ipv4 = [r for r in records if r[0] == socket.AF_INET]
        other = [r for r in records if r[0] != socket.AF_INET]
        ordered = ipv4 if _force_ipv4_only() else (ipv4 + other)

        err: OSError | None = None
        for af, socktype, proto, _canon, sa in ordered:
            sock = None
            try:
                sock = socket.socket(af, socktype, proto)
                urllib3_cn._set_socket_options(sock, self.socket_options)
                if self.timeout is not urllib3_cn._DEFAULT_TIMEOUT:
                    sock.settimeout(self.timeout)
                if self.source_address:
                    sock.bind(self.source_address)
                sock.connect(sa)
                return sock
            except OSError as exc:
                err = exc
                if sock is not None:
                    sock.close()

        if err is not None:
            from urllib3.exceptions import ConnectTimeoutError, NewConnectionError

            if isinstance(err, socket.timeout):
                raise ConnectTimeoutError(
                    self,
                    f"Connection to {self.host} timed out. (connect timeout={self.timeout})",
                ) from err
            raise NewConnectionError(self, f"Failed to establish a new connection: {err}") from err
        raise OSError("getaddrinfo returns an empty list")


class _IPv4FirstHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _IPv4FirstHTTPSConnection


class _IPv4FirstHTTPAdapter(HTTPAdapter):
    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            **self.poolmanager.pool_classes_by_scheme,
            "https": _IPv4FirstHTTPSConnectionPool,
        }


def _get_ipv4_session() -> requests.Session:
    global _IPV4_SESSION
    if _IPV4_SESSION is None:
        with _SESSION_LOCK:
            if _IPV4_SESSION is None:
                sess = requests.Session()
                sess.mount("https://", _IPv4FirstHTTPAdapter())
                _IPV4_SESSION = sess
    return _IPV4_SESSION


def http_transport(requests_mod=requests):
    """Return an IPv4-first requests.Session, or `requests_mod` when monkeypatched in tests."""
    for name, orig in _ORIG_REQUESTS_METHODS.items():
        if getattr(requests_mod, name, None) is not orig:
            return requests_mod
    return _get_ipv4_session()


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
    resp = http_transport(requests).post(GOOGLE_TOKEN_URL, data={
        "client_id":     client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type":    "refresh_token",
    }, timeout=GOOGLE_HTTP_TIMEOUT)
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

    resp = http_transport(requests).get(
        GOOGLE_EVENTS_URL.format(cal_id="primary"),
        headers={"Authorization": f"Bearer {access_token}"},
        params={
            "timeMin":      day_start.isoformat(),
            "timeMax":      day_end.isoformat(),
            "singleEvents": True,
            "orderBy":      "startTime",
        },
        timeout=GOOGLE_HTTP_TIMEOUT,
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
        lambda: http_transport(requests).post(
            GOOGLE_FREEBUSY_URL,
            headers=headers,
            json=payload,
            timeout=GOOGLE_HTTP_TIMEOUT,
        ),
        operation="query_free_busy",
    )
    return resp.json()
