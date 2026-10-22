"""Encrypted storage for a user's own Gemini / Groq API keys.

Keys are encrypted with Fernet before they touch Postgres and are only decrypted
inside the request that uses them (see chat_routes). The API never returns a key:
callers get a status record with the last four characters for display.

    LLM_KEY_VAULT_KEY   Fernet key. Comma-separate several to rotate: the first
                        encrypts, every one is tried when decrypting.
                        Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
from __future__ import annotations

import logging
import os
import re

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

import db.connection as db_conn
from pipeline.llm_context import UserLLMKeys

logger = logging.getLogger(__name__)

PROVIDERS = ("gemini", "groq")

# Printable ASCII, no whitespace: a pasted key with a newline would otherwise be
# usable for header injection when it is sent as a Bearer token.
_KEY_RE = re.compile(r"^[\x21-\x7e]{16,512}$")


class VaultNotConfigured(RuntimeError):
    """LLM_KEY_VAULT_KEY is missing or invalid; saving/reading keys is disabled."""


class InvalidKeyFormat(ValueError):
    pass


def _vault() -> MultiFernet:
    raw = (os.environ.get("LLM_KEY_VAULT_KEY") or "").strip()
    if not raw:
        raise VaultNotConfigured("LLM_KEY_VAULT_KEY is not set.")
    try:
        return MultiFernet([Fernet(k.strip().encode()) for k in raw.split(",") if k.strip()])
    except (ValueError, TypeError) as exc:
        raise VaultNotConfigured("LLM_KEY_VAULT_KEY is not a valid Fernet key.") from exc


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


def save_key(erp_id: str, provider: str, api_key: str) -> None:
    key = normalize_key(provider, api_key)
    cipher = _vault().encrypt(key.encode()).decode()
    db_conn.execute(
        """
        INSERT INTO user_llm_keys (erp_id, provider, key_cipher, key_hint, updated_at)
        VALUES (%s, %s, %s, %s, now())
        ON CONFLICT (erp_id, provider)
        DO UPDATE SET key_cipher = EXCLUDED.key_cipher,
                      key_hint   = EXCLUDED.key_hint,
                      updated_at = now()
        """,
        (erp_id, provider, cipher, key[-4:]),
    )


def delete_key(erp_id: str, provider: str) -> None:
    if provider not in PROVIDERS:
        raise InvalidKeyFormat("Unknown provider.")
    db_conn.execute(
        "DELETE FROM user_llm_keys WHERE erp_id = %s AND provider = %s",
        (erp_id, provider),
    )


def get_status(erp_id: str) -> dict[str, dict]:
    """{provider: {"set": bool, "hint": "a1b2" | None, "updatedAt": iso | None}}.
    Never touches the ciphertext, so it works even without a vault key."""
    status = {p: {"set": False, "hint": None, "updatedAt": None} for p in PROVIDERS}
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


def load_keys(erp_id: str | None) -> UserLLMKeys | None:
    """Decrypted keys for one request, or None.

    Runs on every authenticated chat turn, so it must never raise: a DB blip or a
    key that no longer decrypts degrades to "use the platform key", not a failed chat.
    """
    if not erp_id:
        return None
    try:
        rows = db_conn.query(
            "SELECT provider, key_cipher FROM user_llm_keys WHERE erp_id = %s", (erp_id,)
        )
        if not rows:
            return None
        vault = _vault()
    except Exception as exc:
        logger.warning("user LLM keys unavailable (%s); using platform keys", type(exc).__name__)
        return None

    found: dict[str, str] = {}
    for row in rows:
        try:
            found[row["provider"]] = vault.decrypt(row["key_cipher"].encode()).decode()
        except (InvalidToken, ValueError):
            logger.warning("a saved %s key could not be decrypted; ignoring it", row["provider"])
    keys = UserLLMKeys(gemini=found.get("gemini"), groq=found.get("groq"))
    return keys or None
