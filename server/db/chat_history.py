"""Account-owned PostgreSQL snapshots with an atomic stale-write watermark."""
import json
import time
from contextlib import contextmanager

from psycopg2.extras import Json

from db.connection import as_person, get_conn

MAX_THREADS = 10
# Enough for every device to hear of a deletion before the oldest ones are dropped.
MAX_DELETED_IDS = 500


def load_state(subject: str) -> dict:
    """The saved chats, and which chats other devices have to drop."""
    with as_person(subject.lower()), get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT threads, deleted_ids, cleared_at FROM chat_history WHERE subject = %s", (subject.lower(),))
        row = cur.fetchone()
    return dict(row) if row else {"threads": [], "deleted_ids": [], "cleared_at": 0}


def load(subject: str) -> list[dict]:
    return load_state(subject)["threads"]


def _kept(threads: list[dict], deleted_ids: list[str], cleared_at: float) -> list[dict]:
    gone = set(deleted_ids)
    return [t for t in threads if t.get("id") not in gone and not (cleared_at and (t.get("updatedAt") or 0) <= cleared_at)]


@contextmanager
def _locked(subject: str):
    """This account's row, held until the block ends."""
    subject = subject.lower()
    with as_person(subject), get_conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO chat_history(subject, threads, sync_at) VALUES (%s, '[]', 0) "
                    "ON CONFLICT (subject) DO NOTHING", (subject,))
        cur.execute("SELECT threads, sync_at, deleted_ids, cleared_at FROM chat_history WHERE subject = %s FOR UPDATE",
                    (subject,))
        yield cur, cur.fetchone()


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
    with _locked(subject) as (cur, row):
        if watermark < row["sync_at"]:
            return False
        # A device that has not heard of a deletion yet still sends the chat.
        kept = _kept(threads, row["deleted_ids"], row["cleared_at"])
        cur.execute("UPDATE chat_history SET threads = %s, sync_at = %s WHERE subject = %s",
                    (Json(kept[:MAX_THREADS]), watermark, subject.lower()))
    return True


def change_deleted(subject: str, deleted: list[str] = (), restored: list[str] = (), cleared_at: float | None = None) -> None:
    """Delete chats on every device, or take a deletion back.

    Unlike save(), this never counts as stale: a device whose clock is behind may still delete.
    `cleared_at` deletes everything last used up to then, known here or not.
    """
    with _locked(subject) as (cur, row):
        back = set(restored)
        ids = [i for i in dict.fromkeys([*row["deleted_ids"], *deleted]) if i not in back][-MAX_DELETED_IDS:]
        # A clock that runs ahead must not delete chats that are still to come.
        until = max(row["cleared_at"], min(cleared_at or 0, time.time() * 1000))
        cur.execute("UPDATE chat_history SET threads = %s, deleted_ids = %s, cleared_at = %s WHERE subject = %s",
                    (Json(_kept(row["threads"], ids, until)), Json(ids), until, subject.lower()))
