"""Codes from an authenticator app (TOTP, RFC 6238), as a second step after Google sign-in.

Next.js owns the session, so it asks for the code and holds the session back until one is
accepted (aura/lib/auth/two-factor.ts). This module keeps the secrets and judges the codes.

    AURA_TWO_FACTOR     "false" stops asking anyone for a code. What people set up is kept.
                        For when codes stop working for everybody, such as a lost vault key.
    LLM_KEY_VAULT_KEY   encrypts the secrets, as it does saved API keys. Without it nobody
                        can set this up.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from dataclasses import dataclass
from typing import Literal, Optional
from urllib.parse import quote, urlencode

from cryptography.fernet import InvalidToken
from psycopg2.extras import RealDictCursor

import db.connection as db_conn
from pipeline.user_llm_keys import VaultNotConfigured, _vault, vault_configured

STEP_SECONDS = 30
DIGITS = 6
# A phone clock may be one step out either way.
DRIFT_STEPS = 1
MAX_FAILURES = 5
LOCK_MINUTES = 15
RECOVERY_CODES = 10

Outcome = Literal["ok", "wrong", "locked", "off"]


@dataclass(frozen=True)
class Checked:
    outcome: Outcome
    # Changes each time someone sets this up again, so a session that passed the old one is asked again.
    enrolment: Optional[str] = None


def asking() -> bool:
    return os.environ.get("AURA_TWO_FACTOR", "true").strip().lower() not in ("false", "0", "off", "no")


def available() -> bool:
    return asking() and vault_configured()


def code_at(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def _matching_step(secret: str, code: str, after: int) -> Optional[int]:
    now = int(time.time()) // STEP_SECONDS
    for step in range(now - DRIFT_STEPS, now + DRIFT_STEPS + 1):
        if step > after and hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def _normalize(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isascii() and ch.isalnum())


def _new_recovery_code() -> str:
    code = base64.b32encode(secrets.token_bytes(10)).decode()[:12]
    return "-".join((code[:4], code[4:8], code[8:]))


def _seal(contents: dict) -> str:
    return _vault().encrypt(json.dumps(contents).encode()).decode()


def _open(cipher: str) -> dict:
    try:
        return json.loads(_vault().decrypt(cipher.encode()))
    except InvalidToken as exc:
        raise VaultNotConfigured("LLM_KEY_VAULT_KEY can't read this person's two-factor secret.") from exc


def status(erp_id: str) -> dict:
    rows = db_conn.query(
        "SELECT vault_cipher FROM user_two_factor WHERE erp_id = %s AND enabled_at IS NOT NULL", (erp_id,)
    )
    left = 0
    if rows:
        try:
            left = len(_open(rows[0]["vault_cipher"])["recovery"])
        except VaultNotConfigured:
            pass
    return {"available": available(), "enabled": bool(rows), "recovery_codes_left": left}


def start(erp_id: str, account: str) -> Optional[dict]:
    """A new secret for the person's app, not yet in use. None if they already use one."""
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    cipher = _seal({"secret": secret, "recovery": []})
    with db_conn.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO user_two_factor (erp_id, vault_cipher) VALUES (%s, %s)
               ON CONFLICT (erp_id) DO UPDATE
                   SET vault_cipher = EXCLUDED.vault_cipher, last_step = 0, created_at = now()
                   WHERE user_two_factor.enabled_at IS NULL""",
            (erp_id, cipher),
        )
        if not cur.rowcount:
            return None
    label = quote(f"AURA:{account}")
    return {"secret": secret, "uri": f"otpauth://totp/{label}?{urlencode({'secret': secret, 'issuer': 'AURA'})}"}


def check(erp_id: str, code: str, *, enrolling: bool = False) -> Checked:
    """Judges one code. Each works once, and five wrong ones in a row stop the next for 15 minutes."""
    code = _normalize(code)
    with db_conn.get_conn() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Locked, so two requests can't both spend the same code.
        cur.execute(
            """SELECT vault_cipher, enabled_at, last_step, failures, locked_until > now() AS locked
               FROM user_two_factor WHERE erp_id = %s FOR UPDATE""",
            (erp_id,),
        )
        row = cur.fetchone()
        if row is None or (row["enabled_at"] is None) != enrolling:
            return Checked("off")
        if row["locked"]:
            return Checked("locked")

        vault = _open(row["vault_cipher"])
        step = _matching_step(vault["secret"], code, row["last_step"])
        recovery = [saved for saved in vault["recovery"] if not hmac.compare_digest(_normalize(saved), code)]
        if step is None and len(recovery) == len(vault["recovery"]):
            failures = row["failures"] + 1
            lock = failures >= MAX_FAILURES
            cur.execute(
                """UPDATE user_two_factor
                   SET failures = %s, locked_until = CASE WHEN %s THEN now() + make_interval(mins => %s) END
                   WHERE erp_id = %s""",
                (0 if lock else failures, lock, LOCK_MINUTES, erp_id),
            )
            return Checked("locked" if lock else "wrong")

        vault["recovery"] = recovery
        cur.execute(
            """UPDATE user_two_factor
               SET vault_cipher = %s, last_step = %s, failures = 0, locked_until = NULL,
                   enabled_at = COALESCE(enabled_at, now())
               WHERE erp_id = %s
               RETURNING enabled_at::text AS enrolment""",
            (_seal(vault), step or row["last_step"], erp_id),
        )
        return Checked("ok", cur.fetchone()["enrolment"])


def new_recovery_codes(erp_id: str) -> list[str]:
    """Replaces the person's recovery codes. Only for someone who has just passed check()."""
    codes = [_new_recovery_code() for _ in range(RECOVERY_CODES)]
    with db_conn.get_conn() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT vault_cipher FROM user_two_factor WHERE erp_id = %s FOR UPDATE", (erp_id,))
        vault = _open(cur.fetchone()["vault_cipher"])
        cur.execute(
            "UPDATE user_two_factor SET vault_cipher = %s WHERE erp_id = %s",
            (_seal({**vault, "recovery": codes}), erp_id),
        )
    return codes


def turn_off(erp_id: str) -> None:
    db_conn.execute("DELETE FROM user_two_factor WHERE erp_id = %s", (erp_id,))
