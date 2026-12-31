"""Collects errors from the backend, the site and the browser into one table.

The backend's come from logging: every record at ERROR, unhandled exceptions
included. The site and the browser post theirs to /internal/errors.

Nothing here keeps what a person asked or who they are. A backend error is kept as the
log's template, the exception's type and the lines of code, without the values that were
filled in; the request id leads to the full line in the host's log. Text from the browser
has addresses, numbers and long quotes taken out.

    AURA_ERROR_TRACKING   "true" or "false". Unset, it is on in production only.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import db.connection as db_conn
from api.log_redaction import redact_text
from pipeline.request_context import current_request_id

logger = logging.getLogger(__name__)

SERVER_DIR = str(Path(__file__).resolve().parents[1]) + os.sep
FLUSH_SECONDS = 15
MAX_WAITING = 100       # kinds of error held between two writes
MAX_ROWS = 500
KEEP_DAYS = 30
MAX_POSTS_A_MINUTE = 120

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_ADDRESS = re.compile(r"\b(?:https?|wss?)://\S+")
_NUMBER = re.compile(r"\d{3,}")
_QUOTED = re.compile(r"(['\"`])(?:(?!\1).){40,}\1", re.S)


@dataclass
class Report:
    source: str
    kind: str
    message: str
    location: str
    stack: str
    request_id: Optional[str]
    occurrences: int = 1


def scrub(text: str) -> str:
    text = redact_text(text)
    for pattern, stand_in in ((_ADDRESS, "<url>"), (_EMAIL, "<email>"), (_QUOTED, "'…'"), (_NUMBER, "<n>")):
        text = pattern.sub(stand_in, text)
    return text


class ErrorTracker(logging.Handler):
    """Holds errors in memory and writes them together, so a failing request never waits for this."""

    def __init__(self, flush_seconds: float = FLUSH_SECONDS) -> None:
        super().__init__(logging.ERROR)
        self._flush_seconds = flush_seconds
        self._waiting: dict[str, Report] = {}
        self._guard = threading.Lock()
        self._timer: Optional[threading.Timer] = None
        self._minute = 0
        self._posts: dict[str, int] = {}

    # ── In ───────────────────────────────────────────────────────────────

    def emit(self, record: logging.LogRecord) -> None:
        if record.name == logger.name:
            return
        try:
            kind, location, stack = _describe(record)
            # msg is the template. Its arguments can hold a question or an address.
            template = record.msg if isinstance(record.msg, str) else type(record.msg).__name__
            self.add("server", kind, scrub(template), location, stack, current_request_id())
        except Exception:
            self.handleError(record)

    def accept_post(self, source: str, kind: str, message: str, location: str, stack: str) -> bool:
        """An error from outside this process. False when too many arrive."""
        minute = int(time.monotonic() // 60)
        with self._guard:
            if minute != self._minute:
                self._minute, self._posts = minute, {}
            self._posts[source] = self._posts.get(source, 0) + 1
            if self._posts[source] > MAX_POSTS_A_MINUTE:
                return False
        self.add(source, scrub(kind), scrub(message), scrub(location), _scrub_stack(stack), None)
        return True

    def add(self, source, kind, message, location, stack, request_id) -> None:
        # Not the line number or the stack: both change with every deploy.
        fingerprint = hashlib.sha256("\n".join((source, kind, message, location)).encode()).hexdigest()[:24]
        with self._guard:
            known = self._waiting.get(fingerprint)
            if known:
                known.occurrences += 1
                known.stack, known.request_id = stack, request_id
            elif sum(r.source == source for r in self._waiting.values()) < MAX_WAITING:
                self._waiting[fingerprint] = Report(
                    source, kind[:200], message[:500], location[:300], stack[:4000], request_id)
            if self._timer is None and self._waiting:
                self._timer = threading.Timer(self._flush_seconds, self.write)
                self._timer.daemon = True
                self._timer.start()

    # ── Out ──────────────────────────────────────────────────────────────

    def write(self) -> None:
        with self._guard:
            reports, self._waiting = self._waiting, {}
            self._timer = None
        if not reports:
            return
        try:
            with db_conn.get_conn() as conn, conn.cursor() as cur:
                for fingerprint, report in reports.items():
                    cur.execute(
                        """INSERT INTO error_reports AS known
                               (fingerprint, source, kind, message, location, stack, occurrences, last_request_id)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (fingerprint) DO UPDATE SET
                               occurrences = known.occurrences + EXCLUDED.occurrences,
                               stack = EXCLUDED.stack, last_seen = now(),
                               last_request_id = EXCLUDED.last_request_id,
                               resolved_at = NULL, resolved_by = NULL""",
                        (fingerprint, report.source, report.kind, report.message, report.location,
                         report.stack, report.occurrences, report.request_id),
                    )
                cur.execute(
                    """DELETE FROM error_reports
                       WHERE last_seen < now() - make_interval(days => %s)
                          OR fingerprint IN (
                              SELECT fingerprint FROM (
                                  SELECT fingerprint, source, row_number() OVER (
                                      PARTITION BY source ORDER BY last_seen DESC, fingerprint
                                  ) AS position FROM error_reports
                              ) ranked WHERE position > CASE WHEN source = 'server' THEN %s ELSE %s END
                          )""",
                    (KEEP_DAYS, min(MAX_ROWS, 300), min(MAX_ROWS, 100)),
                )
        except Exception as exc:
            # Often the database is the very thing that is failing. The log has them too.
            logger.warning("%d kinds of error were not saved: %s", len(reports), type(exc).__name__)


def _describe(record: logging.LogRecord) -> tuple[str, str, str]:
    """What failed and where, without any of the values involved."""
    if not record.exc_info or record.exc_info[0] is None:
        path = record.pathname.removeprefix(SERVER_DIR)
        return "Logged error", f"{path} in {record.funcName}", f"{path}:{record.lineno} in {record.funcName}"
    frames = traceback.extract_tb(record.exc_info[2])
    own = [frame for frame in frames if frame.filename.startswith(SERVER_DIR)]
    shown = own[-8:]
    if frames and frames[-1] not in shown:
        shown.append(frames[-1])
    lines = [f"{_short(frame.filename)}:{frame.lineno} in {frame.name}" for frame in shown]
    place = own[-1] if own else frames[-1] if frames else None
    location = f"{_short(place.filename)} in {place.name}" if place else "unknown"
    return record.exc_info[0].__name__, location, "\n".join(lines)


def _short(path: str) -> str:
    return path.removeprefix(SERVER_DIR).rsplit("site-packages/", 1)[-1]


def _scrub_stack(stack: str) -> str:
    stack = redact_text(stack)
    # Line numbers matter here, so only addresses of pages and people go.
    lines = [re.sub(r"https?://[^/\s)]+", "", line).split("?")[0].strip() for line in stack.splitlines()[:12]]
    return _EMAIL.sub("<email>", "\n".join(lines))


tracker = ErrorTracker()


def install(production: bool) -> None:
    """Start collecting this process's own errors. Safe to call twice."""
    chosen = os.getenv("AURA_ERROR_TRACKING", "").strip().lower()
    root = logging.getLogger()
    root.removeHandler(tracker)
    if chosen == "true" if chosen else production:
        root.addHandler(tracker)


def installed() -> bool:
    return tracker in logging.getLogger().handlers


def recent(include_resolved: bool) -> list[dict]:
    return db_conn.query(
        f"""SELECT fingerprint, source, kind, message, location, stack, occurrences,
                   first_seen, last_seen, last_request_id, resolved_at, resolved_by
            FROM error_reports {'' if include_resolved else 'WHERE resolved_at IS NULL'}
            ORDER BY last_seen DESC LIMIT 100"""
    )


def resolve(fingerprint: str, by: str) -> None:
    db_conn.execute(
        "UPDATE error_reports SET resolved_at = now(), resolved_by = %s WHERE fingerprint = %s", (by, fingerprint)
    )
