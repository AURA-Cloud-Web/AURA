"""A record of what admins changed that can't be altered without it showing (table admin_changes).

Every row holds a hash of itself and of the row before it, made with a key that is on the
server and not in the database. Someone who edits the table, even as its owner, can't make
hashes that fit, so check() finds the first row that was changed, removed or put in.

What it can't see is the newest rows being removed from the end. Each row's number and hash
also go to the server log, where that can be looked up.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import logging
import os

from psycopg2.extras import RealDictCursor

import db.connection as db_conn

logger = logging.getLogger(__name__)

_LOCK = 791342107   # any fixed number: one row is added at a time


def _key(secret: str | None = None) -> tuple[str, bytes]:
    """The key, and a name for it that gives nothing away. A new secret starts a new name."""
    secret = secret or os.getenv("AURA_ADMIN_LOG_SECRET") or os.environ["INTERNAL_JWT_SECRET"]
    key = hashlib.sha256(b"aura-admin-log:" + secret.encode()).digest()
    return hashlib.sha256(key).hexdigest()[:8], key


def _hash(key: bytes, before: str, row: dict) -> str:
    at = row["at"].astimezone(datetime.timezone.utc).isoformat(timespec="microseconds")
    fields = [before, row["id"], at, row["actor"], row["action"], row["target"], row["detail"]]
    if row["key_name"].startswith("v2:"):
        fields.append(row["key_name"])
    text = json.dumps(fields)
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def record(actor: str, action: str, target: str, detail: str = "") -> None:
    """Notes a change that was just made. A failure is logged, and doesn't undo the change."""
    try:
        name, key = _key()
        with db_conn.get_conn() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK,))
            cur.execute("SELECT id, hash FROM admin_changes ORDER BY id DESC LIMIT 1")
            last = cur.fetchone() or {"id": 0, "hash": ""}
            row = {
                "key_name": "v2:" + name, "id": last["id"] + 1, "at": datetime.datetime.now(datetime.timezone.utc),
                "actor": actor, "action": action, "target": target, "detail": detail[:500],
            }
            row["hash"] = _hash(key, last["hash"], row)
            cur.execute(
                """INSERT INTO admin_changes (id, at, actor, action, target, detail, key_name, hash)
                   VALUES (%(id)s, %(at)s, %(actor)s, %(action)s, %(target)s, %(detail)s, %(key_name)s, %(hash)s)""",
                row,
            )
        logger.info("[admin-log] #%d %s %s %s %s", row["id"], actor, action, target, row["hash"])
    except Exception as exc:
        logger.error("[admin-log] NOT RECORDED: %s %s %s %s (%s)", actor, action, target, detail, type(exc).__name__)


def recent(before: int | None = None, limit: int = 30) -> list[dict]:
    return db_conn.query(
        """SELECT id, at, actor, action, target, detail FROM admin_changes
           WHERE %s::bigint IS NULL OR id < %s ORDER BY id DESC LIMIT %s""",
        (before, before, limit),
    )


def check() -> dict:
    """Whether every row still fits. `broken_at` is the first that doesn't."""
    name, key = _key()
    # Verify old rows only with explicitly available keys. An unknown
    # key cannot justify skipping verification of a changed record.
    keys = {name: key}
    for secret in (os.getenv("INTERNAL_JWT_SECRET"), os.getenv("AURA_ADMIN_LOG_PREVIOUS_SECRET")):
        if secret:
            old_name, old_key = _key(secret)
            keys[old_name] = old_key
    previous, count, unknown = "", 0, 0
    for row in db_conn.query("SELECT * FROM admin_changes ORDER BY id"):
        count += 1
        if row["id"] != count:
            return {"intact": False, "broken_at": count, "total": count - 1, "unchecked": unknown}
        row_key = keys.get(row["key_name"].removeprefix("v2:"))
        if row_key is None:
            return {"intact": False, "broken_at": count, "total": count, "unchecked": 1}
        if not hmac.compare_digest(row["hash"], _hash(row_key, previous, row)):
            return {"intact": False, "broken_at": row["id"], "total": count, "unchecked": unknown}
        previous = row["hash"]
    return {"intact": True, "broken_at": None, "total": count, "unchecked": unknown}
