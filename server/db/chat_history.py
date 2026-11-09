"""Transactional chat snapshots on the backend's persistent vault volume."""
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


def database_path() -> Path:
    configured = os.getenv("AURA_CHAT_HISTORY_DB")
    if configured:
        return Path(configured)
    production = any(os.getenv(name, "").lower() in {"production", "prod"} for name in ("ENV", "AURA_ENV"))
    if production:
        return Path("/var/lib/aura/chat_history.db")
    return Path(__file__).resolve().parent.parent / ".cache" / "chat_history.db"


@contextmanager
def _connection():
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.touch(mode=0o600, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    try:
        # Changing journal mode on simultaneous cold starts can return BUSY
        # immediately, even with SQLite's connection timeout. Retry only this
        # setup lock; writes still use the transaction and stale-version guard.
        deadline = time.monotonic() + 10
        while True:
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError as exc:
                if getattr(exc, "sqlite_errorcode", None) not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                    raise
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)
        conn.execute("""CREATE TABLE IF NOT EXISTS chat_history (
            subject TEXT PRIMARY KEY,
            threads TEXT NOT NULL,
            sync_at REAL NOT NULL
        )""")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def load(subject: str) -> list[dict]:
    with _connection() as conn:
        row = conn.execute("SELECT threads FROM chat_history WHERE subject = ?", (subject.lower(),)).fetchone()
    return json.loads(row[0]) if row else []


def save(subject: str, threads: list[dict], sync_at: float | None = None) -> bool:
    """Return False only for a stale snapshot; I/O errors always propagate."""
    # Do not trust callers to have applied browser-side personal-data redaction.
    threads = json.loads(json.dumps(threads))
    for thread in threads:
        for message in thread.get("messages", []):
            if message.get("is_personal_data"):
                message["content"] = "[Personal data — not stored]"
    threads.sort(key=lambda t: t.get("updatedAt") or 0, reverse=True)
    watermark = sync_at if sync_at is not None else time.time() * 1000
    with _connection() as conn:
        result = conn.execute("""
            INSERT INTO chat_history(subject, threads, sync_at) VALUES (?, ?, ?)
            ON CONFLICT(subject) DO UPDATE SET threads = excluded.threads, sync_at = excluded.sync_at
            WHERE excluded.sync_at >= chat_history.sync_at
        """, (subject.lower(), json.dumps(threads[:10]), watermark))
        accepted = result.rowcount == 1
    return accepted
