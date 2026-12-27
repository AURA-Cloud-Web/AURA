"""Bounded per-account memory, durable across backend workers and restarts."""
from __future__ import annotations

import logging
import os

from db.connection import as_person, get_conn
from pipeline.memory.user_memory import (
    DEFAULT_USER_MEMORY_TTL_SECONDS, _delete_memory, _display_from_storage,
    _identity_key, _merge_memory,
)

logger = logging.getLogger(__name__)


class PostgresUserMemoryStore:
    def __init__(self, ttl: int | None = None) -> None:
        self.ttl = ttl if ttl is not None else int(os.getenv(
            "AURA_MEMORY_TTL_SECONDS", str(DEFAULT_USER_MEMORY_TTL_SECONDS)))
        if self.ttl <= 0:
            raise ValueError("Memory TTL must be positive")

    def get(self, identity: dict, exclude_thread: str | None = None) -> str:
        account = _identity_key(identity)
        if account is None:
            return ""
        try:
            with as_person(account), get_conn() as conn, conn.cursor() as cur:
                cur.execute("SELECT content FROM user_memories WHERE account = %s "
                            "AND expires_at > now()", (account,))
                row = cur.fetchone()
            return _display_from_storage(row["content"] if row else "", exclude_thread)
        except Exception as exc:
            logger.warning("Postgres memory read unavailable (%s)", type(exc).__name__)
            return ""

    def _write(self, identity: dict, operation: str, thread: str | None = None,
               block: str = "") -> str | bool:
        account = _identity_key(identity)
        if account is None:
            return "" if operation == "merge" else False
        with as_person(account), get_conn() as conn, conn.cursor() as cur:
            # Row locks alone cannot serialize two first writes to a missing row.
            # This account lock also orders deletes with merges across workers.
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        ("aura:user-memory:" + account,))
            cur.execute("SELECT content, expires_at > now() AS active "
                        "FROM user_memories WHERE account = %s", (account,))
            row = cur.fetchone()
            raw = row["content"] if row and row["active"] else ""
            if operation == "merge":
                remaining = _merge_memory(raw, block, thread)
                result = remaining
            elif operation == "delete":
                remaining, result = _delete_memory(raw, thread)
            else:
                remaining, result = "", bool(row)
            if remaining:
                if operation == "merge":
                    cur.execute("""
                        INSERT INTO user_memories(account, content, expires_at)
                        VALUES (%s, %s, now() + %s * interval '1 second')
                        ON CONFLICT(account) DO UPDATE SET content = excluded.content,
                            expires_at = excluded.expires_at
                    """, (account, remaining, self.ttl))
                else:
                    cur.execute("UPDATE user_memories SET content = %s WHERE account = %s",
                                (remaining, account))
            else:
                cur.execute("DELETE FROM user_memories WHERE account = %s", (account,))
        return result

    def merge(self, identity: dict, block: str, thread_id: str | None = None) -> str:
        if not block.strip():
            return ""
        try:
            return str(self._write(identity, "merge", thread_id, block))
        except Exception as exc:
            logger.warning("Postgres memory write unavailable (%s)", type(exc).__name__)
            return ""

    def delete(self, identity: dict, thread_id: str) -> bool:
        if not thread_id:
            return False
        return bool(self._write(identity, "delete", thread_id))

    def delete_all(self, identity: dict) -> bool:
        return bool(self._write(identity, "delete_all"))
