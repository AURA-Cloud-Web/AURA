"""Encrypted storage and per-key token usage tracking for user Gemini / Groq API keys.

Keys are encrypted with Fernet before they touch Postgres and are only decrypted
inside the request that uses them (see chat_routes). The API never returns a key:
callers get status records with the last four characters and real token usage stats.

    LLM_KEY_VAULT_KEY   Fernet key. Comma-separate several to rotate: the first
                        encrypts, every one is tried when decrypting.
                        Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
from __future__ import annotations

import functools
import logging
import os
import re
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

import db.connection as db_conn
from pipeline.llm_context import UserLLMKeys

logger = logging.getLogger(__name__)

PROVIDERS = ("gemini", "groq")
MAX_KEYS_PER_PROVIDER = 10

# Printable ASCII, no whitespace: a pasted key with a newline would otherwise be
# usable for header injection when it is sent as a Bearer token.
_KEY_RE = re.compile(r"^[\x21-\x7e]{16,512}$")
_KEY_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,96}$")


class VaultNotConfigured(RuntimeError):
    """LLM_KEY_VAULT_KEY is missing or invalid; saving/reading keys is disabled."""


class InvalidKeyFormat(ValueError):
    pass


class KeyLimitReached(ValueError):
    pass


class DuplicateKey(InvalidKeyFormat):
    pass


def _vault() -> MultiFernet:
    raw = (os.environ.get("LLM_KEY_VAULT_KEY") or "").strip()
    if not raw:
        raise VaultNotConfigured("LLM_KEY_VAULT_KEY is not set.")
    try:
        return MultiFernet([Fernet(k.strip().encode()) for k in raw.split(",") if k.strip()])
    except (ValueError, TypeError) as exc:
        raise VaultNotConfigured("LLM_KEY_VAULT_KEY is not a valid Fernet key.") from exc


def _own_rows(fn):
    """The database lets the function see only the keys of its first argument, erp_id."""
    @functools.wraps(fn)
    def limited(erp_id, *args, **kwargs):
        as_person = getattr(db_conn, "as_person", None)  # test doubles have none
        with as_person(erp_id) if as_person and erp_id else nullcontext():
            return fn(erp_id, *args, **kwargs)
    return limited


def vault_configured() -> bool:
    try:
        _vault()
        return True
    except VaultNotConfigured:
        return False


def normalize_key(provider: str, api_key: str) -> str:
    if provider not in PROVIDERS:
        raise InvalidKeyFormat("Unknown provider.")
    key = (api_key or "").strip()
    if not _KEY_RE.match(key):
        raise InvalidKeyFormat(
            "That doesn't look like an API key (16-512 visible characters, no spaces)."
        )
    return key


def normalize_label(label: str | None) -> str:
    cleaned = " ".join((label or "").strip().split())
    return cleaned[:48]


def _utc_today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _supports_entries_table() -> bool:
    """True when db_conn is backed by real Postgres (or a multi-key fake) rather
    than the legacy single-table FakeDB in unit tests."""
    return hasattr(db_conn, "pool") or bool(getattr(db_conn, "supports_key_entries", False))


def _sync_legacy_primary(erp_id: str, provider: str) -> None:
    """Keep legacy `user_llm_keys` in sync with the highest-priority active entry."""
    if not _supports_entries_table():
        return
    try:
        rows = db_conn.query(
            """
            SELECT key_cipher, key_hint
            FROM user_llm_key_entries
            WHERE erp_id = %s AND provider = %s AND is_active = TRUE
            ORDER BY priority ASC, created_at ASC
            LIMIT 1
            """,
            (erp_id, provider),
        )
        if rows:
            top = rows[0]
            db_conn.execute(
                """
                INSERT INTO user_llm_keys (erp_id, provider, key_cipher, key_hint, updated_at)
                VALUES (%s, %s, %s, %s, now())
                ON CONFLICT (erp_id, provider)
                DO UPDATE SET key_cipher = EXCLUDED.key_cipher,
                              key_hint   = EXCLUDED.key_hint,
                              updated_at = now()
                """,
                (erp_id, provider, top["key_cipher"], top["key_hint"]),
            )
        else:
            db_conn.execute(
                "DELETE FROM user_llm_keys WHERE erp_id = %s AND provider = %s",
                (erp_id, provider),
            )
    except Exception as exc:
        logger.debug("legacy key sync skipped (%s)", type(exc).__name__)


@_own_rows
def save_key(
    erp_id: str,
    provider: str,
    api_key: str,
    label: str | None = None,
    daily_token_limit: int | None = None,
) -> None:
    """Replace the primary key for (erp_id, provider) — backward-compatible PUT behavior."""
    key = normalize_key(provider, api_key)
    if daily_token_limit is not None and daily_token_limit < 0:
        raise InvalidKeyFormat("Daily token limit must be a positive number.")
    cipher = _vault().encrypt(key.encode()).decode()
    hint = key[-4:]
    db_conn.execute(
        """
        INSERT INTO user_llm_keys (erp_id, provider, key_cipher, key_hint, updated_at)
        VALUES (%s, %s, %s, %s, now())
        ON CONFLICT (erp_id, provider)
        DO UPDATE SET key_cipher = EXCLUDED.key_cipher,
                      key_hint   = EXCLUDED.key_hint,
                      updated_at = now()
        """,
        (erp_id, provider, cipher, hint),
    )

    if not _supports_entries_table():
        return

    existing = db_conn.query(
        """
        SELECT id FROM user_llm_key_entries
        WHERE erp_id = %s AND provider = %s
        ORDER BY is_active DESC, priority ASC, created_at ASC
        LIMIT 1
        """,
        (erp_id, provider),
    )
    clean_label = normalize_label(label)
    limit_val = daily_token_limit if daily_token_limit and daily_token_limit > 0 else None
    if existing:
        set_clauses = [
            "key_cipher = %s",
            "key_hint = %s",
            "is_active = TRUE",
            "last_error = NULL",
            "updated_at = now()",
        ]
        params: list[object] = [cipher, hint]
        if clean_label:
            set_clauses.append("label = %s")
            params.append(clean_label)
        if daily_token_limit is not None:
            set_clauses.append("daily_token_limit = %s")
            params.append(limit_val)
        params.extend([existing[0]["id"], erp_id])
        db_conn.execute(
            f"UPDATE user_llm_key_entries SET {', '.join(set_clauses)} WHERE id = %s AND erp_id = %s",
            tuple(params),
        )
    else:
        entry_id = f"key_{uuid.uuid4().hex[:12]}"
        db_conn.execute(
            """
            INSERT INTO user_llm_key_entries (
                id, erp_id, provider, label, key_cipher, key_hint,
                is_active, priority, daily_token_limit, created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, TRUE, 0, %s, now(), now())
            """,
            (entry_id, erp_id, provider, clean_label or "Primary key", cipher, hint, limit_val),
        )


def _same_key(row: dict, key: str) -> bool:
    if row["key_hint"] != key[-4:]:
        return False
    try:
        return _vault().decrypt(row["key_cipher"].encode()).decode() == key
    except (InvalidToken, ValueError):
        return False


@_own_rows
def add_key_entry(
    erp_id: str,
    provider: str,
    api_key: str,
    *,
    label: str | None = None,
    daily_token_limit: int | None = None,
) -> str:
    """Add an additional named key for a provider without overwriting existing keys."""
    key = normalize_key(provider, api_key)
    cipher = _vault().encrypt(key.encode()).decode()
    hint = key[-4:]
    clean_label = normalize_label(label)

    if daily_token_limit is not None and daily_token_limit < 0:
        raise InvalidKeyFormat("Daily token limit must be a positive number.")

    if not _supports_entries_table():
        save_key(erp_id, provider, key, label=clean_label)
        return f"legacy-{erp_id}-{provider}"

    existing = db_conn.query(
        """
        SELECT id, priority, key_cipher, key_hint FROM user_llm_key_entries
        WHERE erp_id = %s AND provider = %s
        ORDER BY priority ASC, created_at ASC
        """,
        (erp_id, provider),
    )
    if any(_same_key(row, key) for row in existing):
        raise DuplicateKey("This key is already saved.")
    if len(existing) >= MAX_KEYS_PER_PROVIDER:
        raise KeyLimitReached(f"You can store up to {MAX_KEYS_PER_PROVIDER} {provider} keys.")

    next_priority = (max((int(r.get("priority", 0)) for r in existing), default=-1) + 1) if existing else 0
    default_label = "Primary key" if not existing else f"Key #{len(existing) + 1}"
    entry_id = f"key_{uuid.uuid4().hex[:12]}"
    db_conn.execute(
        """
        INSERT INTO user_llm_key_entries (
            id, erp_id, provider, label, key_cipher, key_hint,
            is_active, priority, daily_token_limit, created_at, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, TRUE, %s, %s, now(), now())
        """,
        (
            entry_id,
            erp_id,
            provider,
            clean_label or default_label,
            cipher,
            hint,
            next_priority,
            daily_token_limit if daily_token_limit and daily_token_limit > 0 else None,
        ),
    )
    _sync_legacy_primary(erp_id, provider)
    return entry_id


@_own_rows
def update_key_entry(
    erp_id: str,
    provider: str,
    key_id: str,
    *,
    label: str | None = None,
    is_active: bool | None = None,
    is_primary: bool | None = None,
    daily_token_limit: int | None = None,
    clear_daily_limit: bool = False,
) -> bool:
    if provider not in PROVIDERS:
        raise InvalidKeyFormat("Unknown provider.")
    if not _KEY_ID_RE.match(key_id or ""):
        raise InvalidKeyFormat("Invalid key id.")
    if not _supports_entries_table():
        return False

    rows = db_conn.query(
        "SELECT id FROM user_llm_key_entries WHERE id = %s AND erp_id = %s AND provider = %s",
        (key_id, erp_id, provider),
    )
    if not rows:
        return False

    if is_primary:
        db_conn.execute(
            """
            UPDATE user_llm_key_entries
            SET priority = priority + 1, updated_at = now()
            WHERE erp_id = %s AND provider = %s AND id <> %s
            """,
            (erp_id, provider, key_id),
        )
        db_conn.execute(
            """
            UPDATE user_llm_key_entries
            SET priority = 0, is_active = TRUE, updated_at = now()
            WHERE id = %s AND erp_id = %s
            """,
            (key_id, erp_id),
        )

    updates: list[str] = []
    params: list[object] = []
    if label is not None:
        updates.append("label = %s")
        params.append(normalize_label(label) or "API Key")
    if is_active is not None:
        updates.append("is_active = %s")
        params.append(bool(is_active))
        if is_active:
            updates.append("last_error = NULL")
    if clear_daily_limit:
        updates.append("daily_token_limit = NULL")
    elif daily_token_limit is not None:
        if daily_token_limit < 0:
            raise InvalidKeyFormat("Daily token limit must be non-negative.")
        updates.append("daily_token_limit = %s")
        params.append(daily_token_limit if daily_token_limit > 0 else None)

    if updates:
        updates.append("updated_at = now()")
        params.extend([key_id, erp_id, provider])
        db_conn.execute(
            f"UPDATE user_llm_key_entries SET {', '.join(updates)} WHERE id = %s AND erp_id = %s AND provider = %s",
            tuple(params),
        )

    _sync_legacy_primary(erp_id, provider)
    return True


@_own_rows
def delete_key_entry(erp_id: str, provider: str, key_id: str) -> None:
    if provider not in PROVIDERS:
        raise InvalidKeyFormat("Unknown provider.")
    if not _KEY_ID_RE.match(key_id or ""):
        raise InvalidKeyFormat("Invalid key id.")
    if not _supports_entries_table():
        delete_key(erp_id, provider)
        return
    db_conn.execute(
        "DELETE FROM user_llm_key_entries WHERE id = %s AND erp_id = %s AND provider = %s",
        (key_id, erp_id, provider),
    )
    _sync_legacy_primary(erp_id, provider)


@_own_rows
def delete_key(erp_id: str, provider: str) -> None:
    """Remove all keys for a provider (backward-compatible DELETE /{provider})."""
    if provider not in PROVIDERS:
        raise InvalidKeyFormat("Unknown provider.")
    if _supports_entries_table():
        db_conn.execute(
            "DELETE FROM user_llm_key_entries WHERE erp_id = %s AND provider = %s",
            (erp_id, provider),
        )
    db_conn.execute(
        "DELETE FROM user_llm_keys WHERE erp_id = %s AND provider = %s",
        (erp_id, provider),
    )


def _format_entry(row: dict, *, is_primary: bool, today_iso: str) -> dict:
    row_date = row.get("today_date")
    row_date_iso = row_date.isoformat() if hasattr(row_date, "isoformat") else str(row_date or "")
    is_today = row_date_iso == today_iso
    today_tokens = int(row.get("today_tokens") or 0) if is_today else 0
    today_requests = int(row.get("today_requests") or 0) if is_today else 0
    last_used = row.get("last_used_at")
    created_at = row.get("created_at")
    updated_at = row.get("updated_at")
    daily_limit = row.get("daily_token_limit")
    return {
        "id": str(row["id"]),
        "provider": str(row["provider"]),
        "label": str(row.get("label") or ("Primary key" if is_primary else "API Key")),
        "hint": str(row["key_hint"]),
        "isActive": bool(row.get("is_active", True)),
        "isPrimary": is_primary,
        "priority": int(row.get("priority") or 0),
        "promptTokens": int(row.get("prompt_tokens") or 0),
        "completionTokens": int(row.get("completion_tokens") or 0),
        "totalTokens": int(row.get("total_tokens") or 0),
        "requestCount": int(row.get("request_count") or 0),
        "todayTokens": today_tokens,
        "todayRequests": today_requests,
        "dailyTokenLimit": int(daily_limit) if daily_limit is not None else None,
        "lastUsedAt": last_used.isoformat() if hasattr(last_used, "isoformat") else last_used,
        "lastError": row.get("last_error"),
        "createdAt": created_at.isoformat() if hasattr(created_at, "isoformat") else created_at,
        "updatedAt": updated_at.isoformat() if hasattr(updated_at, "isoformat") else updated_at,
    }


@_own_rows
def list_key_entries(erp_id: str) -> list[dict]:
    """Return all saved key entries with real token usage stats (never plaintext keys)."""
    today_iso = _utc_today_iso()
    if _supports_entries_table():
        try:
            rows = db_conn.query(
                """
                SELECT id, provider, label, key_hint, is_active, priority,
                       prompt_tokens, completion_tokens, total_tokens, request_count,
                       today_tokens, today_requests, today_date, daily_token_limit,
                       last_used_at, last_error, created_at, updated_at
                FROM user_llm_key_entries
                WHERE erp_id = %s
                ORDER BY provider ASC, priority ASC, created_at ASC
                """,
                (erp_id,),
            )
            if rows and "id" in rows[0]:
                seen_primary: set[str] = set()
                entries: list[dict] = []
                for row in rows:
                    prov = str(row["provider"])
                    is_primary = bool(row.get("is_active", True)) and prov not in seen_primary
                    if is_primary:
                        seen_primary.add(prov)
                    entries.append(_format_entry(row, is_primary=is_primary, today_iso=today_iso))
                return entries
            if rows == []:
                return []
        except Exception as exc:
            logger.debug("user_llm_key_entries read fell back to legacy (%s)", type(exc).__name__)

    # Fallback: synthesize entries from legacy user_llm_keys rows.
    legacy = db_conn.query(
        "SELECT provider, key_hint, updated_at FROM user_llm_keys WHERE erp_id = %s",
        (erp_id,),
    )
    out: list[dict] = []
    for row in legacy:
        prov = row.get("provider")
        if prov in PROVIDERS:
            out.append(
                _format_entry(
                    {
                        "id": f"legacy-{erp_id}-{prov}",
                        "provider": prov,
                        "label": "Primary key",
                        "key_hint": row["key_hint"],
                        "is_active": True,
                        "priority": 0,
                        "updated_at": row.get("updated_at"),
                        "created_at": row.get("updated_at"),
                    },
                    is_primary=True,
                    today_iso=today_iso,
                )
            )
    return out


def get_usage_summary(entries: list[dict] | None = None, erp_id: str | None = None) -> dict:
    """Aggregate real token usage across all saved keys and per provider."""
    items = entries if entries is not None else (list_key_entries(erp_id) if erp_id else [])
    by_provider = {
        p: {
            "keyCount": 0,
            "activeKeyCount": 0,
            "todayTokens": 0,
            "todayRequests": 0,
            "totalTokens": 0,
            "promptTokens": 0,
            "completionTokens": 0,
            "totalRequests": 0,
        }
        for p in PROVIDERS
    }
    totals = {
        "todayTokens": 0,
        "todayRequests": 0,
        "totalTokens": 0,
        "promptTokens": 0,
        "completionTokens": 0,
        "totalRequests": 0,
        "activeKeyCount": 0,
        "totalKeyCount": 0,
    }
    for e in items:
        prov = e["provider"]
        if prov not in by_provider:
            continue
        bp = by_provider[prov]
        bp["keyCount"] += 1
        totals["totalKeyCount"] += 1
        if e["isActive"]:
            bp["activeKeyCount"] += 1
            totals["activeKeyCount"] += 1
        for k, src in (
            ("todayTokens", "todayTokens"),
            ("todayRequests", "todayRequests"),
            ("totalTokens", "totalTokens"),
            ("promptTokens", "promptTokens"),
            ("completionTokens", "completionTokens"),
            ("totalRequests", "requestCount"),
        ):
            val = int(e.get(src) or 0)
            bp[k] += val
            totals[k] += val

    return {**totals, "byProvider": by_provider}


def record_key_usage(
    key_id: str | None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int | None = None,
) -> None:
    """Record real token usage against a specific user key entry after an LLM call."""
    if not key_id or not _supports_entries_table():
        return
    p_tok = max(0, int(prompt_tokens or 0))
    c_tok = max(0, int(completion_tokens or 0))
    t_tok = max(0, int(total_tokens if total_tokens is not None else p_tok + c_tok))
    try:
        db_conn.execute(
            """
            UPDATE user_llm_key_entries
            SET prompt_tokens     = prompt_tokens + %s,
                completion_tokens = completion_tokens + %s,
                total_tokens      = total_tokens + %s,
                request_count     = request_count + 1,
                today_tokens      = CASE
                    WHEN today_date = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date
                    THEN today_tokens + %s
                    ELSE %s
                END,
                today_requests    = CASE
                    WHEN today_date = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date
                    THEN today_requests + 1
                    ELSE 1
                END,
                today_date        = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date,
                last_used_at      = now(),
                last_error        = NULL,
                updated_at        = now()
            WHERE id = %s
            """,
            (p_tok, c_tok, t_tok, t_tok, t_tok, key_id),
        )
    except Exception as exc:
        logger.debug("record_key_usage skipped (%s)", type(exc).__name__)


def record_key_error(key_id: str | None, error_message: str) -> None:
    """Record the latest rate-limit or auth error on a user key entry."""
    if not key_id or not _supports_entries_table():
        return
    clean = (error_message or "").strip()[:160]
    try:
        db_conn.execute(
            """
            UPDATE user_llm_key_entries
            SET last_error = %s, updated_at = now()
            WHERE id = %s
            """,
            (clean, key_id),
        )
    except Exception as exc:
        logger.debug("record_key_error skipped (%s)", type(exc).__name__)


@_own_rows
def get_status(erp_id: str) -> dict[str, dict]:
    """{provider: {"set": bool, "hint": "a1b2" | None, "updatedAt": iso | None}}.
    Never touches the ciphertext, so it works even without a vault key."""
    status = {p: {"set": False, "hint": None, "updatedAt": None} for p in PROVIDERS}
    if _supports_entries_table():
        try:
            entries = list_key_entries(erp_id)
            for p in PROVIDERS:
                p_entries = [e for e in entries if e["provider"] == p]
                primary = next((e for e in p_entries if e["isActive"]), p_entries[0] if p_entries else None)
                if primary:
                    status[p] = {
                        "set": True,
                        "hint": primary["hint"],
                        "updatedAt": primary["updatedAt"],
                    }
            return status
        except Exception as exc:
            logger.debug("get_status entries lookup fell back (%s)", type(exc).__name__)

    rows = db_conn.query(
        "SELECT provider, key_hint, updated_at FROM user_llm_keys WHERE erp_id = %s",
        (erp_id,),
    )
    for row in rows:
        if row["provider"] in status:
            status[row["provider"]] = {
                "set": True,
                "hint": row["key_hint"],
                "updatedAt": row["updated_at"].isoformat() if row["updated_at"] else None,
            }
    return status


def over_token_budget(row: dict) -> bool:
    """True when a key entry reached the daily token limit set for it."""
    limit = row.get("daily_token_limit")
    return (
        limit is not None
        and str(row.get("today_date")) == _utc_today_iso()
        and int(row.get("today_tokens") or 0) >= int(limit)
    )


@_own_rows
def load_keys(erp_id: str | None) -> UserLLMKeys | None:
    """Distinguish an empty vault from a lookup or decryption failure."""
    if not erp_id:
        return None
    try:
        rows = None
        using_entries = False
        if _supports_entries_table():
            try:
                entry_rows = db_conn.query(
                    """
                    SELECT id, provider, key_cipher, today_tokens, today_date, daily_token_limit
                    FROM user_llm_key_entries
                    WHERE erp_id = %s AND is_active = TRUE
                    ORDER BY priority ASC, created_at ASC
                    """,
                    (erp_id,),
                )
                if entry_rows and "id" in entry_rows[0]:
                    rows = entry_rows
                    using_entries = True
                elif entry_rows == []:
                    rows = []
                    using_entries = True
            except Exception:
                rows = None

        if rows is None:
            rows = db_conn.query(
                "SELECT provider, key_cipher FROM user_llm_keys WHERE erp_id = %s",
                (erp_id,),
            )
        if not rows:
            return None
        vault = _vault()
    except Exception as exc:
        logger.warning("user LLM keys unavailable (%s)", type(exc).__name__)
        return UserLLMKeys(load_failed=True)

    found_multi: dict[str, list[tuple[str | None, str]]] = {"gemini": [], "groq": []}
    load_failed = False
    spent_keys = 0
    for row in rows:
        prov = row.get("provider")
        if prov not in found_multi:
            continue
        if over_token_budget(row):
            spent_keys += 1
            continue
        try:
            plaintext = vault.decrypt(row["key_cipher"].encode()).decode()
            kid = str(row["id"]) if using_entries and row.get("id") else None
            found_multi[prov].append((kid, plaintext))
        except (InvalidToken, ValueError):
            load_failed = True
            logger.warning("a saved %s key could not be decrypted; ignoring it", prov)

    gemini_tuple = tuple(found_multi["gemini"])
    groq_tuple = tuple(found_multi["groq"])
    keys = UserLLMKeys(
        gemini=gemini_tuple[0][1] if gemini_tuple else None,
        groq=groq_tuple[0][1] if groq_tuple else None,
        gemini_keys=gemini_tuple,
        groq_keys=groq_tuple,
        load_failed=load_failed,
        spent_keys=spent_keys,
    )
    return keys if keys or load_failed or spent_keys else None
