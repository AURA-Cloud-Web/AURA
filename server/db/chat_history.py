"""The chats of an account in PostgreSQL, merged from all of its devices."""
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


def save(subject: str, threads: list[dict], sync_at: float | None = None) -> None:
    """Add a device's chats to the account's.

    Each chat is taken on its own, and the version used last stays. So a device that has
    not heard of a chat yet, or answers late, cannot remove what another one saved.
    Deletions have their own list, see change_deleted(). `sync_at` is only noted: devices
    do not agree on the time, so it decides nothing.
    """
    threads = json.loads(json.dumps(threads))
    now = time.time() * 1000
    for thread in threads:
        # A clock that runs ahead must not make a chat the newest for days.
        if thread.get("updatedAt"):
            thread["updatedAt"] = min(thread["updatedAt"], now)
        for message in thread.get("messages", []):
            if message.get("is_personal_data"):
                message["content"] = "[Personal data — not stored]"
                message.pop("citations", None)
                message.pop("calendar_action", None)
    with _locked(subject) as (cur, row):
        merged: dict = {}
        for thread in [*row["threads"], *threads]:
            stored = merged.get(thread.get("id"))
            if stored is None or (thread.get("updatedAt") or 0) >= min(stored.get("updatedAt") or 0, now):
                merged[thread.get("id")] = thread
        # A device that has not heard of a deletion yet still sends the chat.
        kept = _kept(list(merged.values()), row["deleted_ids"], row["cleared_at"])
        kept.sort(key=lambda t: t.get("updatedAt") or 0, reverse=True)
        cur.execute("UPDATE chat_history SET threads = %s, sync_at = %s WHERE subject = %s",
                    (Json(kept[:MAX_THREADS]), min(sync_at or now, now), subject.lower()))


def change_deleted(subject: str, deleted: list[str] = (), restored: list[str] = (), cleared_at: float | None = None) -> None:
    """Delete chats on every device, or take a deletion back.

    `cleared_at` deletes everything last used up to then, known here or not.
    """
    with _locked(subject) as (cur, row):
        back = set(restored)
        ids = [i for i in dict.fromkeys([*row["deleted_ids"], *deleted]) if i not in back][-MAX_DELETED_IDS:]
        # A clock that runs ahead must not delete chats that are still to come.
        until = max(row["cleared_at"], min(cleared_at or 0, time.time() * 1000))
        cur.execute("UPDATE chat_history SET threads = %s, deleted_ids = %s, cleared_at = %s WHERE subject = %s",
                    (Json(_kept(row["threads"], ids, until)), Json(ids), until, subject.lower()))
