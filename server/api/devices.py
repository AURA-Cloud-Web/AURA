"""Where a person is signed in, and signing those browsers out (Settings > Security).

A session is a cookie that Next.js signs, so nothing on the server can take it back. Instead
Next.js names each sign-in with a random id and mentions it when it re-checks the person
(/internal/resolve-identity, about once a minute). An id that was signed out here is answered
like an account that is gone, which ends that session.

Cookies from before this existed have no id. They share one name per person, legacy_id(), so
"sign out everywhere else" reaches them too.
"""
from __future__ import annotations

import logging

import db.connection as db_conn

logger = logging.getLogger(__name__)

# The cookie lives 30 days after it was last renewed (aura/lib/auth/options.ts).
KEEP_DAYS = 31


def legacy_id(erp_id: str) -> str:
    return f"legacy:{erp_id}"


def seen(erp_id: str, session_id: str, device: str | None) -> bool:
    """Notes that a session is in use. False if it was signed out.

    Never the reason that somebody can't get in: if the database can't say, the session goes on.
    """
    session_id = session_id or legacy_id(erp_id)
    try:
        rows = db_conn.query(
            """SELECT erp_id, ended_at IS NOT NULL AS ended,
                      last_seen_at < now() - interval '1 hour' AS stale
               FROM user_sessions WHERE session_id = %s""",
            (session_id,),
        )
        if rows:
            if rows[0]["erp_id"] != erp_id:
                return True
            if rows[0]["ended"]:
                return False
            if rows[0]["stale"]:
                db_conn.execute(
                    "UPDATE user_sessions SET last_seen_at = now() WHERE session_id = %s", (session_id,))
        elif session_id != legacy_id(erp_id):
            _forget_expired(erp_id)
            db_conn.execute(
                """INSERT INTO user_sessions (session_id, erp_id, device) VALUES (%s, %s, %s)
                   ON CONFLICT (session_id) DO NOTHING""",
                (session_id, erp_id, device or "Unknown browser"),
            )
    except Exception as exc:
        logger.warning("[devices] session check skipped (%s)", type(exc).__name__)
    return True


def _forget_expired(erp_id: str) -> None:
    db_conn.execute(
        """DELETE FROM user_sessions
           WHERE erp_id = %s AND COALESCE(ended_at, last_seen_at) < now() - make_interval(days => %s)""",
        (erp_id, KEEP_DAYS),
    )


def listing(erp_id: str, current: str) -> list[dict]:
    rows = db_conn.query(
        """SELECT session_id, device, signed_in_at, last_seen_at FROM user_sessions
           WHERE erp_id = %s AND ended_at IS NULL
             AND last_seen_at >= now() - make_interval(days => %s)
           ORDER BY session_id = %s DESC, last_seen_at DESC""",
        (erp_id, KEEP_DAYS, current),
    )
    return [
        {
            "id": row["session_id"], "device": row["device"], "current": row["session_id"] == current,
            "signed_in_at": row["signed_in_at"], "last_seen_at": row["last_seen_at"],
        }
        for row in rows
    ]


def sign_out(erp_id: str, session_id: str) -> bool:
    """Ends one of the person's own sessions. False if they have no such session."""
    with db_conn.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE user_sessions SET ended_at = now() WHERE session_id = %s AND erp_id = %s AND ended_at IS NULL",
            (session_id, erp_id),
        )
        return cur.rowcount == 1


def sign_out_others(erp_id: str, current: str) -> int:
    """Ends every session of the person but this one, also those that have no name yet."""
    with db_conn.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE user_sessions SET ended_at = now() WHERE erp_id = %s AND session_id <> %s AND ended_at IS NULL",
            (erp_id, current),
        )
        ended = cur.rowcount
        cur.execute(
            """INSERT INTO user_sessions (session_id, erp_id, device, ended_at) VALUES (%s, %s, '', now())
               ON CONFLICT (session_id) DO UPDATE SET ended_at = now()""",
            (legacy_id(erp_id), erp_id),
        )
    return ended
