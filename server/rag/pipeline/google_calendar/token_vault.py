"""
Encrypted per-user Google Calendar OAuth token storage.

v8 update: this now serves TWO distinct grants, both stored in the same
encrypted vault, disambiguated by the `scope` column:

  - FACULTY, read-only: `calendar.readonly` — used by `availability_service.py`
    to derive faculty availability windows for student booking. Unchanged
    from the original design: AURA never writes to a faculty calendar.

  - STUDENTS, read/write: `calendar.events` — used by timetable_sync.py
    to create/update/delete the student's own class events in their own
    Google Calendar, at their explicit request (OAuth consent screen
    names the exact scope Google grants; the student sees and approves
    "create and edit events" before anything is written). See writer.py
    for the only module in this package that performs write calls.

Every write call in writer.py is scoped to the identity.erp_id taken from
the verified internal JWT — a student can only ever hold a token for, and
sync events into, their OWN Google account, by construction (same
invariant as pipeline/timetable/service.py).

Setup checklist (IT team):
  1. Create a Google Cloud project.
  2. Enable the Google Calendar API.
  3. Create OAuth 2.0 credentials (Web application type).
  4. Add the redirect URI (must match GOOGLE_CALENDAR_REDIRECT_URI exactly):
       Production: https://aura.dau.ac.in/backend/calendar/callback
       Local:      http://localhost:8000/calendar/callback
  5. Set env vars:
       GOOGLE_CALENDAR_CLIENT_ID
       GOOGLE_CALENDAR_CLIENT_SECRET
       GOOGLE_CALENDAR_VAULT_KEY    (Fernet key — separate from ECAMPUS_VAULT_KEY)
       GOOGLE_CALENDAR_VAULT_DB     (SQLite path, default below)
       GOOGLE_CALENDAR_SEMESTER_END (YYYY-MM-DD — bounds the recurring
                                      timetable events; see timetable_sync.py)
"""


import json
import logging
import os
import random
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

logger = logging.getLogger(__name__)

# Scope constants — exported and used by client.py, calendar_routes.py.
# VAULT_KEY and DB_PATH are intentionally NOT read at module import time —
# they are read lazily inside _fernet() and _connect() so that env vars
# set after import (e.g. in tests or deferred secrets managers) are
# always picked up correctly (Bug 8 fix).
SCOPE_READONLY = "https://www.googleapis.com/auth/calendar.readonly"
SCOPE_EVENTS   = "https://www.googleapis.com/auth/calendar.events"


class CalendarNotLinked(Exception):
    pass


class CalendarAccountMismatch(RuntimeError):
    """Disconnect the previous grant before replacing its calendar identity."""


class CalendarVaultError(RuntimeError):
    """Vault key configuration or stored token decryption failed."""


DEFAULT_VAULT_DB = Path("/var/lib/aura/google_calendar_vault.db")
LEGACY_VAULT_DB = Path("/var/lib/aura/gcal_tokens.db")

_SQLITE_BUSY_RETRIES = 4
_SQLITE_BUSY_BASE_DELAY = 0.05
_init_lock = threading.Lock()
_initialized_sqlite_files: set[tuple[str, int, int]] = set()
_pg_col_lock = threading.Lock()
_pg_column_cache: dict[tuple[str, str, str], bool] = {}


def _fernet() -> MultiFernet:
    raw = (os.environ.get("GOOGLE_CALENDAR_VAULT_KEY") or "").strip()
    if not raw:
        raise CalendarVaultError("GOOGLE_CALENDAR_VAULT_KEY is not set.")
    try:
        keys = [Fernet(k.strip().encode()) for k in raw.split(",") if k.strip()]
        if not keys:
            raise CalendarVaultError("GOOGLE_CALENDAR_VAULT_KEY is not set.")
        return MultiFernet(keys)
    except (ValueError, TypeError) as exc:
        raise CalendarVaultError(
            "GOOGLE_CALENDAR_VAULT_KEY is not a valid Fernet key."
        ) from exc


def uses_postgres() -> bool:
    return bool(os.environ.get("AUTH_DB_URL", "").strip())


def _is_sqlite_busy_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _maybe_migrate_legacy_vault_db(canonical: Path, legacy: Path) -> None:
    """Non-destructively copy-migrate legacy gcal_tokens.db to canonical path."""
    try:
        if canonical.exists() and canonical.stat().st_size > 0:
            return
        if not legacy.is_file() or legacy.stat().st_size == 0:
            return
    except OSError:
        return

    with _init_lock:
        try:
            if canonical.exists() and canonical.stat().st_size > 0:
                return
            if not legacy.is_file() or legacy.stat().st_size == 0:
                return
            canonical.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                os.chmod(canonical.parent, 0o700)
            except OSError:
                pass
            tmp_dst = canonical.with_name(f"{canonical.name}.migrating")
            src = sqlite3.connect(legacy, timeout=15)
            dst = sqlite3.connect(tmp_dst, timeout=15)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            try:
                os.chmod(tmp_dst, 0o600)
            except OSError:
                pass
            os.replace(tmp_dst, canonical)
            try:
                os.chmod(canonical, 0o600)
            except OSError:
                pass
            logger.warning(
                "Migrated legacy Google Calendar vault DB from %s to canonical path %s (legacy file preserved).",
                legacy,
                canonical,
            )
        except Exception:
            logger.warning(
                "Could not migrate legacy Google Calendar vault DB %s to %s",
                legacy,
                canonical,
                exc_info=True,
            )
            try:
                tmp_dst = canonical.with_name(f"{canonical.name}.migrating")
                if tmp_dst.exists():
                    tmp_dst.unlink()
            except OSError:
                pass


def resolve_vault_db_path() -> Path:
    """Return configured SQLite vault path, migrating legacy DB if needed."""
    configured = os.environ.get("GOOGLE_CALENDAR_VAULT_DB", "").strip()
    if configured:
        return Path(configured).expanduser()
    _maybe_migrate_legacy_vault_db(DEFAULT_VAULT_DB, LEGACY_VAULT_DB)
    return DEFAULT_VAULT_DB


def _open_sqlite_connection(path: Path, *, immediate: bool = False) -> sqlite3.Connection:
    last_err: sqlite3.OperationalError | None = None
    for attempt in range(_SQLITE_BUSY_RETRIES + 1):
        conn = sqlite3.connect(path, timeout=15)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 15000")

            file_key: tuple[str, int, int] | None = None
            if path.exists():
                st = path.stat()
                file_key = (str(path.resolve()), st.st_dev, st.st_ino)
            if file_key is None or file_key not in _initialized_sqlite_files:
                with _init_lock:
                    file_key = None
                    if path.exists():
                        st = path.stat()
                        file_key = (str(path.resolve()), st.st_dev, st.st_ino)
                    if file_key is None or file_key not in _initialized_sqlite_files:
                        conn.execute("PRAGMA journal_mode=WAL")
                        conn.execute("BEGIN IMMEDIATE")
                        _init_sqlite(conn, path)
                        conn.commit()
                        st = path.stat()
                        _initialized_sqlite_files.add((str(path.resolve()), st.st_dev, st.st_ino))

            if immediate:
                conn.execute("BEGIN IMMEDIATE")
            return conn
        except sqlite3.OperationalError as exc:
            conn.close()
            last_err = exc
            if _is_sqlite_busy_error(exc) and attempt < _SQLITE_BUSY_RETRIES:
                delay = _SQLITE_BUSY_BASE_DELAY * (2 ** attempt) + random.uniform(0.0, 0.02)
                time.sleep(delay)
                continue
            raise
        except Exception:
            conn.close()
            raise
    assert last_err is not None  # pragma: no cover
    raise last_err


class _PostgresConnection:
    """Expose the same execute-and-fetch interface as sqlite3.Connection."""

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, statement, params=()):
        self._cursor.execute(statement.replace("?", "%s"), params)
        return self._cursor


@contextmanager
def _connect(*, immediate=False):
    if uses_postgres():
        from db.connection import get_conn

        with get_conn() as conn, conn.cursor() as cur:
            yield _PostgresConnection(cur)
        return

    path = resolve_vault_db_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    conn = _open_sqlite_connection(path, immediate=immediate)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _init_sqlite(conn: sqlite3.Connection, db_path: Path) -> None:
    # ── Core token storage ────────────────────────────────────────────────────
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gcal_tokens (
            erp_id               TEXT PRIMARY KEY,
            encrypted_blob       BLOB NOT NULL,
            scope                TEXT NOT NULL DEFAULT 'https://www.googleapis.com/auth/calendar.readonly',
            linked_at            TEXT NOT NULL,
            -- User preferences (all nullable = use server default)
            preferred_calendar_id TEXT DEFAULT 'primary',
            preferred_timezone    TEXT DEFAULT 'Asia/Kolkata',
            sync_policy          TEXT DEFAULT 'overwrite',
            reminder_minutes     TEXT DEFAULT '30,10',
            exam_calendar_id     TEXT
        )
    """)

    # Idempotent migrations for databases created before preference columns
    # were added. SQLite doesn't support IF NOT EXISTS on ADD COLUMN, so we
    # use a try/except per column — harmless if it already exists.
    _add_column_if_missing(conn, "gcal_tokens", "preferred_calendar_id", "TEXT DEFAULT 'primary'")
    _add_column_if_missing(conn, "gcal_tokens", "preferred_timezone",    "TEXT DEFAULT 'Asia/Kolkata'")
    _add_column_if_missing(conn, "gcal_tokens", "sync_policy",           "TEXT DEFAULT 'overwrite'")
    _add_column_if_missing(conn, "gcal_tokens", "reminder_minutes",      "TEXT DEFAULT '30,10'")
    _add_column_if_missing(conn, "gcal_tokens", "exam_calendar_id",      "TEXT")

    # ── Synced event tracking ─────────────────────────────────────────────────
    # Maps (erp_id, slot_key) → google_event_id so re-syncs PATCH the same
    # event rather than creating a duplicate. slot_hash enables change
    # detection — we skip PATCH if the hash matches (no content change).
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gcal_synced_events (
            erp_id          TEXT NOT NULL,
            slot_key        TEXT NOT NULL,
            google_event_id TEXT NOT NULL,
            calendar_id     TEXT DEFAULT 'primary',
            slot_hash       TEXT,
            etag            TEXT,
            updated_at      TEXT NOT NULL,
            PRIMARY KEY (erp_id, slot_key)
        )
    """)
    _add_column_if_missing(conn, "gcal_synced_events", "slot_hash", "TEXT")
    if _add_column_if_missing(conn, "gcal_tokens", "timetable_sync", "TEXT"):
        conn.execute("""UPDATE gcal_tokens SET timetable_sync = 'full'
                        WHERE erp_id IN (SELECT erp_id FROM gcal_synced_events)""")
    _add_column_if_missing(conn, "gcal_synced_events", "calendar_id", "TEXT DEFAULT 'primary'")
    _add_column_if_missing(conn, "gcal_synced_events", "etag", "TEXT")

    # ── Retry queue ───────────────────────────────────────────────────────────
    # Failed individual slot syncs are queued here for automatic retry.
    # After max_attempts the row moves to gcal_dlq.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gcal_retry_queue (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            erp_id      TEXT NOT NULL,
            slot_key    TEXT NOT NULL,
            payload     TEXT NOT NULL,
            attempt     INTEGER DEFAULT 0,
            next_retry  TEXT NOT NULL,
            last_error  TEXT,
            UNIQUE (erp_id, slot_key)
        )
    """)
    if not _sqlite_has_index(conn, "idx_gcal_retry_unique"):
        conn.execute("""DELETE FROM gcal_retry_queue WHERE id NOT IN (
            SELECT max(id) FROM gcal_retry_queue GROUP BY erp_id, slot_key
        )""")
        conn.execute("CREATE UNIQUE INDEX idx_gcal_retry_unique ON gcal_retry_queue (erp_id, slot_key)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gcal_retry_due ON gcal_retry_queue (next_retry)")

    # ── Dead Letter Queue ─────────────────────────────────────────────────────
    # Slots that failed all retry attempts land here for manual investigation.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gcal_dlq (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            erp_id      TEXT NOT NULL,
            slot_key    TEXT NOT NULL,
            payload     TEXT NOT NULL,
            attempts    INTEGER NOT NULL,
            last_error  TEXT,
            failed_at   TEXT DEFAULT (datetime('now'))
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS gcal_sync_jobs (
            job_id TEXT PRIMARY KEY, erp_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING',
            scope TEXT NOT NULL DEFAULT 'full', subject_code TEXT, triggered_at TEXT NOT NULL,
            started_at TEXT, heartbeat_at TEXT, completed_at TEXT,
            created INTEGER DEFAULT 0, updated INTEGER DEFAULT 0,
            skipped INTEGER DEFAULT 0, removed INTEGER DEFAULT 0, errors TEXT DEFAULT '[]'
        )
    """)
    _add_column_if_missing(conn, "gcal_sync_jobs", "heartbeat_at", "TEXT")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gcal_scheduler_claims (
            claim_key  TEXT PRIMARY KEY,
            claimed_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gcal_sync_jobs_erp ON gcal_sync_jobs (erp_id, triggered_at DESC)")
    if not _sqlite_has_index(conn, "idx_gcal_sync_jobs_active"):
        conn.execute("""
            UPDATE gcal_sync_jobs SET status = 'CANCELLED', completed_at = CURRENT_TIMESTAMP
            WHERE job_id IN (
                SELECT job_id FROM (
                    SELECT job_id, row_number() OVER (PARTITION BY erp_id ORDER BY triggered_at DESC, job_id DESC) AS position
                    FROM gcal_sync_jobs WHERE status IN ('PENDING', 'RUNNING')
                ) WHERE position > 1
            )
        """)
        conn.execute("""
            CREATE UNIQUE INDEX idx_gcal_sync_jobs_active ON gcal_sync_jobs (erp_id)
            WHERE status IN ('PENDING', 'RUNNING')
        """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gcal_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, erp_id TEXT NOT NULL, action TEXT NOT NULL,
            status TEXT NOT NULL, detail TEXT, ts TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gcal_audit_erp ON gcal_audit_log (erp_id, ts DESC)")

    # Restrict DB permissions (OAuth tokens are sensitive)
    try:
        os.chmod(db_path, 0o600)
    except OSError:
        pass


def _sqlite_has_index(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)).fetchone() is not None


def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, defn: str) -> bool:
    """Idempotent column migration for SQLite (no IF NOT EXISTS on ADD COLUMN)."""
    metadata = conn.execute(f"PRAGMA table_info({table})").fetchall()
    if not any(row["name"] == column for row in metadata):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {defn}")
        return True
    return False


def store_tokens(erp_id: str, access_token: str, refresh_token: str,
                  token_expiry: str, scope: str = SCOPE_READONLY, *, refresh_only: bool = False,
                  google_subject: str | None = None, prior_refresh: str | None = None) -> None:
    """Store a new OAuth grant or refresh one that is still linked."""

    vault = _fernet()
    with _connect(immediate=True) as conn:
        if google_subject or refresh_only:
            if uses_postgres():
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 4))", (erp_id,))
            row = conn.execute("SELECT encrypted_blob FROM gcal_tokens WHERE erp_id = ?", (erp_id,)).fetchone()
            if row:
                previous = json.loads(vault.decrypt(bytes(row["encrypted_blob"])))
                if refresh_only:
                    if prior_refresh is not None and previous.get("refresh_token") != prior_refresh:
                        raise CalendarNotLinked("The calendar grant changed while refreshing.")
                    google_subject = previous.get("google_subject")
                elif previous.get("google_subject") != google_subject:
                    raise CalendarAccountMismatch("Disconnect the previous calendar before switching accounts.")
        blob = json.dumps({
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_expiry": token_expiry,
            **({"google_subject": google_subject} if google_subject else {}),
        }).encode()
        encrypted = vault.encrypt(blob)
        if refresh_only:
            updated = conn.execute(
                "UPDATE gcal_tokens SET encrypted_blob = ? WHERE erp_id = ? AND scope = ?",
                (encrypted, erp_id, scope),
            )
            if updated.rowcount != 1:
                raise CalendarNotLinked("Google Calendar was disconnected while refreshing its token.")
            return
        conn.execute(
            """INSERT INTO gcal_tokens (erp_id, encrypted_blob, scope, linked_at)
               VALUES (?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(erp_id) DO UPDATE SET
                 encrypted_blob = excluded.encrypted_blob,
                 scope          = excluded.scope,
                 linked_at      = excluded.linked_at""",
            (erp_id, encrypted, scope),
        )


def get_tokens(erp_id: str) -> dict:
    with _connect() as conn:
        row = conn.execute(
            "SELECT encrypted_blob, scope FROM gcal_tokens WHERE erp_id = ?",
            (erp_id,),
        ).fetchone()
    if not row:
        raise CalendarNotLinked(
            f"No Google Calendar linked for {erp_id}. "
            "Ask the user to connect their calendar first."
        )
    try:
        decrypted = _fernet().decrypt(bytes(row["encrypted_blob"]))
        data = json.loads(decrypted)
    except InvalidToken as exc:
        logger.warning(
            "Failed to decrypt Google Calendar tokens for erp_id=%s (wrong key or corrupt ciphertext).",
            erp_id,
        )
        raise CalendarVaultError(
            "Stored Google Calendar credentials could not be decrypted. Please reconnect Google Calendar."
        ) from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        logger.warning("Corrupt Google Calendar token payload for erp_id=%s", erp_id)
        raise CalendarVaultError(
            "Stored Google Calendar credentials are malformed. Please reconnect Google Calendar."
        ) from exc
    data["scope"] = row["scope"]
    return data


def get_scope(erp_id: str) -> str | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT scope FROM gcal_tokens WHERE erp_id = ?", (erp_id,)
        ).fetchone()
    return row["scope"] if row else None


def get_status_summary(erp_id: str) -> tuple[bool, str | None, bool]:
    """Return `(linked, scope, can_write)` using a single vault query."""
    scope = get_scope(erp_id)
    if scope is None:
        return False, None, False
    return True, scope, scope == SCOPE_EVENTS


def has_write_scope(erp_id: str) -> bool:
    return get_scope(erp_id) == SCOPE_EVENTS


def unlink_calendar(erp_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM gcal_tokens WHERE erp_id = ?", (erp_id,))
        conn.execute("DELETE FROM gcal_synced_events WHERE erp_id = ?", (erp_id,))
        conn.execute("DELETE FROM gcal_retry_queue WHERE erp_id = ?", (erp_id,))
        conn.execute("DELETE FROM gcal_dlq WHERE erp_id = ?", (erp_id,))
        conn.execute("""
            UPDATE gcal_sync_jobs SET status = 'CANCELLED', completed_at = CURRENT_TIMESTAMP
            WHERE erp_id = ? AND status IN ('PENDING', 'RUNNING')
        """, (erp_id,))


# What a student asked for: their whole timetable in Google Calendar, some classes, or no more classes.
# NULL means that they never asked. Being allowed to write is not the same as being asked to.
SYNC_FULL, SYNC_PART, SYNC_OFF = "full", "part", "off"


def _supports_timetable_sync() -> bool:
    return not uses_postgres() or _pg_has_column("gcal_tokens", "timetable_sync")


def get_timetable_sync(erp_id: str) -> str | None:
    if not _supports_timetable_sync():
        return SYNC_FULL
    with _connect() as conn:
        row = conn.execute("SELECT timetable_sync FROM gcal_tokens WHERE erp_id = ?", (erp_id,)).fetchone()
    return row["timetable_sync"] if row else None


def request_timetable_sync(erp_id: str, *, full: bool) -> None:
    """Remember that the student pressed Sync. Some classes on top of the whole timetable change nothing."""
    if not _supports_timetable_sync():
        return
    keep = "" if full else f" AND COALESCE(timetable_sync, '') <> '{SYNC_FULL}'"
    with _connect() as conn:
        conn.execute(f"UPDATE gcal_tokens SET timetable_sync = ? WHERE erp_id = ?{keep}",
                     (SYNC_FULL if full else SYNC_PART, erp_id))


def end_timetable_sync(erp_id: str) -> None:
    """Remember that the student wants no more classes, and drop what was still waiting to be written."""
    with _connect(immediate=True) as conn:
        if _supports_timetable_sync():
            conn.execute("UPDATE gcal_tokens SET timetable_sync = ? WHERE erp_id = ?", (SYNC_OFF, erp_id))
        conn.execute("DELETE FROM gcal_retry_queue WHERE erp_id = ?", (erp_id,))
        conn.execute("DELETE FROM gcal_dlq WHERE erp_id = ?", (erp_id,))


def is_linked(erp_id: str) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM gcal_tokens WHERE erp_id = ?", (erp_id,)
        ).fetchone()
    return row is not None


# --- synced-event tracking (student write flow only) -----------------------

def get_synced_event_map(erp_id: str) -> dict[str, tuple[str, str | None]]:
    """Returns {slot_key: (google_event_id, slot_hash)} for backwards compatibility."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT slot_key, google_event_id, slot_hash FROM gcal_synced_events WHERE erp_id = ?",
            (erp_id,),
        ).fetchall()
    return {row["slot_key"]: (row["google_event_id"], row["slot_hash"]) for row in rows}


def get_synced_event_calendars(erp_id: str) -> dict[str, str]:
    """Returns {slot_key: calendar_id} so exam-calendar events clean up properly."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT slot_key, calendar_id FROM gcal_synced_events WHERE erp_id = ?",
            (erp_id,),
        ).fetchall()
    return {row["slot_key"]: (row["calendar_id"] or "primary") for row in rows}


def _supports_etag_column() -> bool:
    return not uses_postgres() or _pg_has_column("gcal_synced_events", "etag")


def _supports_heartbeat_column() -> bool:
    return not uses_postgres() or _pg_has_column("gcal_sync_jobs", "heartbeat_at")


def _pg_has_column(table: str, column: str) -> bool:
    dsn_key = os.environ.get("AUTH_DB_URL", "").strip()
    cache_key = (dsn_key, table, column)
    with _pg_col_lock:
        if cache_key in _pg_column_cache:
            return _pg_column_cache[cache_key]

    from db.connection import get_conn

    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = %s AND column_name = %s",
                (table, column),
            )
            exists = cur.fetchone() is not None
        if exists:
            with _pg_col_lock:
                _pg_column_cache[cache_key] = True
        return exists
    except Exception:
        return False


def get_synced_event_etags(erp_id: str) -> dict[str, str | None]:
    """Returns {slot_key: etag} for sync_policy='merge' conflict checks."""
    if not _supports_etag_column():
        return {}
    with _connect() as conn:
        rows = conn.execute(
            "SELECT slot_key, etag FROM gcal_synced_events WHERE erp_id = ?",
            (erp_id,),
        ).fetchall()
    return {row["slot_key"]: row["etag"] for row in rows}


def record_synced_event(
    erp_id: str,
    slot_key: str,
    google_event_id: str,
    slot_hash: str | None = None,
    calendar_id: str = "primary",
    etag: str | None = None,
) -> None:
    has_etag = _supports_etag_column()
    with _connect() as conn:
        if has_etag:
            conn.execute(
                """INSERT INTO gcal_synced_events
                     (erp_id, slot_key, google_event_id, calendar_id, slot_hash, etag, updated_at)
                   SELECT ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP
                   WHERE EXISTS (SELECT 1 FROM gcal_tokens WHERE erp_id = ?)
                   ON CONFLICT(erp_id, slot_key) DO UPDATE SET
                     google_event_id = excluded.google_event_id,
                     calendar_id     = excluded.calendar_id,
                     slot_hash       = excluded.slot_hash,
                     etag            = excluded.etag,
                     updated_at      = excluded.updated_at""",
                (erp_id, slot_key, google_event_id, calendar_id or "primary", slot_hash, etag, erp_id),
            )
        else:
            conn.execute(
                """INSERT INTO gcal_synced_events
                     (erp_id, slot_key, google_event_id, calendar_id, slot_hash, updated_at)
                   SELECT ?, ?, ?, ?, ?, CURRENT_TIMESTAMP
                   WHERE EXISTS (SELECT 1 FROM gcal_tokens WHERE erp_id = ?)
                   ON CONFLICT(erp_id, slot_key) DO UPDATE SET
                     google_event_id = excluded.google_event_id,
                     calendar_id     = excluded.calendar_id,
                     slot_hash       = excluded.slot_hash,
                     updated_at      = excluded.updated_at""",
                (erp_id, slot_key, google_event_id, calendar_id or "primary", slot_hash, erp_id),
            )


def forget_synced_event(erp_id: str, slot_key: str) -> None:
    with _connect() as conn:
        conn.execute(
            "DELETE FROM gcal_synced_events WHERE erp_id = ? AND slot_key = ?",
            (erp_id, slot_key),
        )


# ---------------------------------------------------------------------------
# User preference getters / setters
# ---------------------------------------------------------------------------

def parse_reminders(value: str) -> list[int]:
    tokens = value.split(",")
    if len(tokens) > 5 or any(not t.strip().isascii() or not t.strip().isdigit() for t in tokens):
        raise ValueError("Provide up to five reminder times in minutes.")
    minutes = [int(t) for t in tokens]
    if any(m > 40320 for m in minutes):
        raise ValueError("Reminder minutes must be between 0 and 40320.")
    return minutes


def get_preferences(erp_id: str) -> dict:
    """Return the user's stored calendar preferences with defaults."""
    _, _, prefs = get_connection_metadata(erp_id)
    return prefs


def get_connection_metadata(erp_id: str) -> tuple[bool, bool, dict]:
    """Return `(linked, has_write_scope, preferences)` in a single query."""
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT scope, preferred_calendar_id, preferred_timezone,
                   sync_policy, reminder_minutes, exam_calendar_id
            FROM gcal_tokens WHERE erp_id = ?
            """,
            (erp_id,),
        ).fetchone()
    if not row:
        raise CalendarNotLinked(f"No calendar linked for {erp_id}")
    from pipeline.timetable.booking_schemas import _validate_tz
    try:
        reminders = parse_reminders(row["reminder_minutes"] or "30,10")
    except ValueError:
        reminders = [30, 10]
    try:
        timezone_name = _validate_tz(row["preferred_timezone"])
    except ValueError:
        timezone_name = "Asia/Kolkata"
    prefs = {
        "calendar_id":    row["preferred_calendar_id"] or "primary",
        "timezone":       timezone_name,
        "sync_policy":    row["sync_policy"] or "overwrite",
        "reminders":      reminders,
        "exam_calendar_id": row["exam_calendar_id"],
    }
    return True, row["scope"] == SCOPE_EVENTS, prefs


def update_preferences(erp_id: str, **kwargs: str | None) -> None:
    """
    Update one or more preference columns for an already-linked user.

    Accepted kwargs: calendar_id, timezone, sync_policy, reminder_minutes,
                     exam_calendar_id.
    Unknown kwargs are silently ignored for forward compatibility.
    """
    _ALLOWED = {
        "calendar_id":      "preferred_calendar_id",
        "timezone":         "preferred_timezone",
        "sync_policy":      "sync_policy",
        "reminder_minutes": "reminder_minutes",
        "exam_calendar_id": "exam_calendar_id",
    }
    updates = {_ALLOWED[k]: v for k, v in kwargs.items() if k in _ALLOWED}
    if not updates:
        return
    cols = ", ".join(f"{col} = ?" for col in updates)
    vals = list(updates.values()) + [erp_id]
    with _connect() as conn:
        conn.execute(f"UPDATE gcal_tokens SET {cols} WHERE erp_id = ?", vals)


_ORIG_IS_LINKED = is_linked
_ORIG_GET_SCOPE = get_scope
_ORIG_HAS_WRITE_SCOPE = has_write_scope
_ORIG_GET_PREFERENCES = get_preferences
