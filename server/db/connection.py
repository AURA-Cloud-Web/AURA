# Shared PostgreSQL connection pool for the AURA Auth DB.
# Import `get_conn` anywhere that needs a DB connection.
# AUTH_DB_URL=postgresql://aura_app:<password>@localhost:5432/aura_auth

import logging
import os
import time
import threading
import psycopg2
import psycopg2.errors
import psycopg2.extensions
import psycopg2.pool
import psycopg2.extras
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_pool: Optional[psycopg2.pool.ThreadedConnectionPool] = None
# Fix LOAD-3: _init_pool had no lock, so concurrent first callers could each
# pass `if _pool is None` before either finished constructing a pool —
# racing to open several ThreadedConnectionPools (each eagerly opening
# `minconn` live connections) against the same DB at once. Double-checked
# locking, same pattern as api/deps.py::get_aura(). Pool size is now
# env-tunable so it can be scaled with traffic without
# a code change, consistent with every other capacity knob in this codebase.
_pool_lock = threading.Lock()
AUTH_DB_POOL_MIN = int(os.environ.get("AUTH_DB_POOL_MIN", "1"))
AUTH_DB_POOL_MAX = int(os.environ.get("AUTH_DB_POOL_MAX", "8"))
_checkout_slots = threading.BoundedSemaphore(AUTH_DB_POOL_MAX)
_POOL_WAIT_SECONDS = 10


def _env_seconds(name: str, default: int) -> int:
    try:
        value = int((os.environ.get(name) or "").strip() or default)
    except ValueError:
        return default
    return value if value >= 0 else default


def _timeout_kwargs() -> dict:
    """libpq settings that bound the wait for a database that stopped answering.

    Without them a connection attempt waits for the kernel (over two minutes) and
    a query on a connection the network dropped waits even longer, each holding
    one of the few pool slots.
    """
    return {
        "connect_timeout": _env_seconds("AUTH_DB_CONNECT_TIMEOUT_S", 5),
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
    }


def connection_options(url: str) -> dict:
    """Transport settings shared by pooled connections and the migration runner."""
    kwargs = _timeout_kwargs()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host and "host=" in url.lower():
        for part in url.split():
            if part.lower().startswith("host="):
                host = part.split("=", 1)[1].strip("'\"").lower()
                break
    explicit_sslmode = os.environ.get("AUTH_DB_SSLMODE", "").strip().lower()
    if "sslmode=" not in url.lower():
        if explicit_sslmode:
            kwargs["sslmode"] = explicit_sslmode
        elif (
            host not in ("", "localhost", "127.0.0.1", "::1")
            and "." in host
            and not host.endswith((".local", ".internal"))
        ):
            kwargs["sslmode"] = "require"
    return kwargs


class _BoundedConnection(psycopg2.extensions.connection):
    """A connection whose statements the server cancels after AUTH_DB_STATEMENT_TIMEOUT_S.

    Set with SET, once per connection: poolers such as Supabase's do not pass the
    libpq `options` start-up parameter on. 0 turns the limit off.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        seconds = _env_seconds("AUTH_DB_STATEMENT_TIMEOUT_S", 20)
        try:
            with self.cursor() as cur:
                cur.execute("SET statement_timeout = %s", (seconds * 1000,))
            self.commit()
        except psycopg2.Error as exc:
            logger.warning("[db] Could not set the statement timeout (%s).", type(exc).__name__)
            self.rollback()

# Fix DB-RETRY: query()/execute() previously had zero retry tolerance — any
# transient connection-level hiccup (pool momentarily exhausted, a stale
# connection dropped by the server) raised immediately. Personal-data
# queries chain several sequential DB round trips per request
# (get_student_profile, access-gate lookups, audit_log) through this same
# small connection pool, so they hit this far more often than pure-RAG
# queries (which mostly go to Qdrant, not Postgres) — surfacing as the
# generic, unhelpful "Sorry, I encountered an error while generating a
# response" message specifically on personal questions. A couple of quick
# retries with a short backoff absorbs exactly that class of failure without
# masking genuine, persistent DB problems (which still raise after retries
# are exhausted) or ever retrying a real SQL/data error (see the isinstance
# check below — only psycopg2's own connection-level exceptions qualify).
_RETRYABLE_ERRORS = (
    psycopg2.OperationalError,
    psycopg2.pool.PoolError,
    psycopg2.InterfaceError,
)
_MAX_RETRIES = 2
_RETRY_BACKOFF_SECONDS = 0.2


def _with_retries(fn):
    last_err = None
    for attempt in range(_MAX_RETRIES + 1):
        try:
            return fn()
        except psycopg2.errors.QueryCanceled:
            raise  # it used up its time limit; running it again would double the wait
        except _RETRYABLE_ERRORS as e:
            last_err = e
            # Exhaustion is backpressure, not a broken pool. Replacing the
            # pool here opens more connections while the old borrowers live.
            if attempt < _MAX_RETRIES:
                time.sleep(_RETRY_BACKOFF_SECONDS * (attempt + 1))
                continue
            raise
    raise last_err  # pragma: no cover — unreachable, satisfies linters


# Whose rows the current code may touch. See as_person().
_person: ContextVar[Optional[str]] = ContextVar("aura_db_person", default=None)
# None until the first private query of this pool shows whether the host allows it.
_row_security: Optional[bool] = None


@contextmanager
def as_person(owner: str):
    """Run the block's queries as aura_app, limited by the database to one person's rows.

    For the tables that hold private data (migration 031). The owner is the value of
    the table's owner column: an email for chat_history, an account key for
    user_memories, an erp_id for the others. The WHERE clauses stay; this is the net
    under them. AURA_ROW_SECURITY=false turns it off.
    """
    token = _person.set(owner)
    try:
        yield
    finally:
        _person.reset(token)


def _limit_to_person(conn) -> None:
    """Step down for this transaction only. Commit and rollback both undo it."""
    global _row_security
    owner = _person.get()
    if not owner or _row_security is False:
        return
    if _row_security is None:
        _row_security = _row_security_allowed(conn)
        if not _row_security:
            return
    with conn.cursor() as cur:
        # One round trip for both.
        cur.execute("SET LOCAL ROLE aura_app; SELECT set_config('aura.person', %s, true)", (owner,))


def _row_security_allowed(conn) -> bool:
    if os.environ.get("AURA_ROW_SECURITY", "true").strip().lower() == "false":
        return False
    try:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL ROLE aura_app; "
                        "SELECT has_schema_privilege(current_schema(), 'USAGE') AS usable")
            allowed = bool(cur.fetchone()["usable"])
        conn.rollback()
    except (psycopg2.errors.InsufficientPrivilege, psycopg2.errors.InvalidParameterValue):
        conn.rollback()
        allowed = False
    if not allowed:
        # Not fatal: every query still names its owner in the WHERE clause.
        logger.error("[db] This connection may not act as aura_app, so per-person row "
                     "security is off. See docs/row-level-security.md.")
    return allowed


def _init_pool() -> psycopg2.pool.ThreadedConnectionPool:
    global AUTH_DB_POOL_MIN, AUTH_DB_POOL_MAX, _checkout_slots, _row_security
    _row_security = None
    url = os.environ.get("AUTH_DB_URL")
    if not url:
        raise RuntimeError(
            "AUTH_DB_URL environment variable is not set. "
            "Set it to a PostgreSQL connection string, e.g. "
            "postgresql://aura_app:pass@localhost:5432/aura_auth"
        )
    AUTH_DB_POOL_MIN = int(os.environ.get("AUTH_DB_POOL_MIN", str(AUTH_DB_POOL_MIN)))
    AUTH_DB_POOL_MAX = int(os.environ.get("AUTH_DB_POOL_MAX", str(AUTH_DB_POOL_MAX)))
    _checkout_slots = threading.BoundedSemaphore(AUTH_DB_POOL_MAX)
    kwargs = {
        "cursor_factory": psycopg2.extras.RealDictCursor,
        "connection_factory": _BoundedConnection,
        **connection_options(url),
    }
    return psycopg2.pool.ThreadedConnectionPool(
        minconn=AUTH_DB_POOL_MIN, maxconn=AUTH_DB_POOL_MAX, dsn=url, **kwargs,
    )


def pool() -> psycopg2.pool.ThreadedConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = _init_pool()
    return _pool


@contextmanager
def get_conn():
    # Context manager that checks out a connection from the pool,
    # commits on clean exit, rolls back on exception, returns to pool.
    p = pool()
    # psycopg2 rejects excess borrowers immediately; queue short transactions
    # so a burst of chats shares the bounded pool without opening more sockets.
    if not _checkout_slots.acquire(timeout=_POOL_WAIT_SECONDS):
        raise psycopg2.pool.PoolError("Timed out waiting for a database connection")
    try:
        conn = p.getconn()
    except Exception:
        _checkout_slots.release()
        raise
    discard = False
    try:
        _limit_to_person(conn)
        yield conn
        conn.commit()
    except psycopg2.errors.QueryCanceled:
        # A cancelled statement leaves the connection itself healthy.
        try:
            conn.rollback()
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            discard = True
        raise
    except (psycopg2.OperationalError, psycopg2.InterfaceError):
        discard = True
        raise
    except Exception:
        try:
            conn.rollback()
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            discard = True
        raise
    finally:
        try:
            if discard:
                p.putconn(conn, close=True)
            else:
                p.putconn(conn)
        finally:
            _checkout_slots.release()


def query(sql: str, params: tuple = ()) -> list[dict]:
    # One-shot query helper — use for reads.
    # Enforces SELECT-only statement execution at the code level.
    if not sql.strip().upper().startswith("SELECT"):
        raise ValueError(
            "db_conn.query only accepts SELECT statements. "
            f"Received: {sql[:40]!r}"
        )

    def _run():
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return [dict(r) for r in cur.fetchall()]

    return _with_retries(_run)


def execute(sql: str, params: tuple = ()) -> None:
    # One-shot execute helper — use for writes.
    def _run():
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)

    return _with_retries(_run)
