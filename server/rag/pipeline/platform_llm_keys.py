"""Shared provider keys that admins manage from the dashboard.

These keys answer guests and signed-in users who have not saved their own key. They
sit in the same encrypted table as user keys, under the reserved owner PLATFORM_OWNER,
so labels, pausing, priority, daily token limits and usage counts work the same way.

The router asks for these keys on every model call, so each worker keeps a snapshot.
An admin's change applies at once in the worker that served it and within
REFRESH_SECONDS in the others. A refresh runs in the background, and a failed one
keeps the previous snapshot, so a slow or unavailable database never delays a
question or empties the pool.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

from cryptography.fernet import InvalidToken

from pipeline import user_llm_keys as vault

logger = logging.getLogger(__name__)

PLATFORM_OWNER = "__platform__"
REFRESH_SECONDS = 30.0


@dataclass(frozen=True)
class PlatformKey:
    key_id: str
    provider: str
    api_key: str = field(repr=False)
    # Reached the daily token limit an admin set. Still counted as part of the pool
    # (see rate_limiter.platform_daily_cap) but not used until the day ends.
    over_budget: bool = False


_lock = threading.Lock()
_snapshot: tuple[PlatformKey, ...] | None = None
_loaded_at = 0.0
_refreshing = False


def _load() -> tuple[PlatformKey, ...]:
    rows = vault.db_conn.query(
        """
        SELECT id, provider, key_cipher, today_tokens, today_date, daily_token_limit
        FROM user_llm_key_entries
        WHERE erp_id = %s AND is_active = TRUE
        ORDER BY priority ASC, created_at ASC
        """,
        (PLATFORM_OWNER,),
    )
    if not rows:
        return ()
    fernet = vault._vault()
    keys = []
    for row in rows:
        try:
            api_key = fernet.decrypt(row["key_cipher"].encode()).decode()
        except (InvalidToken, ValueError):
            logger.warning("platform %s key %s could not be decrypted; ignoring it", row["provider"], row["id"])
            continue
        keys.append(PlatformKey(
            key_id=str(row["id"]), provider=str(row["provider"]), api_key=api_key,
            over_budget=vault.over_token_budget(row),
        ))
    return tuple(keys)


def reload() -> None:
    """Refresh this worker's snapshot now."""
    global _snapshot, _loaded_at, _refreshing
    try:
        fresh = _load() if vault.vault_configured() else ()
    except Exception as exc:
        logger.warning("platform LLM keys could not be refreshed (%s)", type(exc).__name__)
        fresh = None
    with _lock:
        if fresh is not None:
            _snapshot = fresh
        elif _snapshot is None:
            _snapshot = ()
        _loaded_at = time.monotonic()
        _refreshing = False


def platform_keys(provider: str) -> tuple[PlatformKey, ...]:
    """Active admin-managed keys for a provider, highest priority first."""
    global _refreshing
    with _lock:
        snapshot = _snapshot
        stale = snapshot is not None and time.monotonic() - _loaded_at >= REFRESH_SECONDS
        start_refresh = stale and not _refreshing
        if start_refresh:
            _refreshing = True
    if snapshot is None:
        reload()
        snapshot = _snapshot or ()
    elif start_refresh:
        threading.Thread(target=reload, name="platform-llm-keys", daemon=True).start()
    return tuple(key for key in snapshot if key.provider == provider)


def reset_for_tests() -> None:
    global _snapshot, _loaded_at, _refreshing
    with _lock:
        _snapshot, _loaded_at, _refreshing = None, 0.0, False
