"""Account-owned PostgreSQL snapshots with an atomic stale-write watermark."""
import json
import time

from psycopg2.extras import Json

from db.connection import as_person, get_conn


def load(subject: str) -> list[dict]:
    with as_person(subject.lower()), get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT threads FROM chat_history WHERE subject = %s", (subject.lower(),))
        row = cur.fetchone()
    return row["threads"] if row else []


def save(subject: str, threads: list[dict], sync_at: float | None = None) -> bool:
    """Return False only for a stale snapshot; database errors propagate."""
    threads = json.loads(json.dumps(threads))
    for thread in threads:
        for message in thread.get("messages", []):
            if message.get("is_personal_data"):
                message["content"] = "[Personal data — not stored]"
                message.pop("citations", None)
                message.pop("calendar_action", None)
    threads.sort(key=lambda t: t.get("updatedAt") or 0, reverse=True)
    watermark = sync_at if sync_at is not None else time.time() * 1000
    with as_person(subject.lower()), get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO chat_history(subject, threads, sync_at) VALUES (%s, %s, %s)
            ON CONFLICT(subject) DO UPDATE SET threads = excluded.threads, sync_at = excluded.sync_at
            WHERE excluded.sync_at >= chat_history.sync_at
        """, (subject.lower(), Json(threads[:10]), watermark))
        accepted = cur.rowcount == 1
    return accepted
