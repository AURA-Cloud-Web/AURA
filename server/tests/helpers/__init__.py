"""Shared test utilities, tokenizers, JWT helpers, and SQLite vault isolation for server/tests."""

from __future__ import annotations

import datetime
import os
import re
from pathlib import Path

import jwt
from cryptography.fernet import Fernet

from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER

DEFAULT_TEST_JWT_SECRET = "test-internal-secret-for-auth-middleware"


class WhitespaceTokenizer:
    """Offline whitespace tokenizer returning HuggingFace-compatible offset mappings."""

    _TOKEN_RE = re.compile(r"\S+")

    def __call__(self, text, add_special_tokens=False, truncation=False, return_offsets_mapping=False):
        offsets = [(m.start(), m.end()) for m in self._TOKEN_RE.finditer(text)]
        result = {"input_ids": list(range(len(offsets)))}
        if return_offsets_mapping:
            result["offset_mapping"] = offsets
        return result

    def decode(self, ids, skip_special_tokens=True):
        return ""


class SubwordTokenizer:
    """Punctuation- and word-aware offline tokenizer with exact char offsets."""

    _TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[^\sA-Za-z0-9]")

    def __call__(self, text, add_special_tokens=False, truncation=False, return_offsets_mapping=False):
        offsets = [(m.start(), m.end()) for m in self._TOKEN_RE.finditer(text)]
        result = {"input_ids": list(range(len(offsets)))}
        if return_offsets_mapping:
            result["offset_mapping"] = offsets
        return result

    def decode(self, ids, skip_special_tokens=True):
        return ""


def mint_internal_jwt(
    erp_id: str = "ADMIN001",
    role: str = "admin",
    *,
    secret: str | None = None,
    dept: str = "ICT",
    minutes: int = 15,
) -> str:
    """Mint a signed internal HS256 JWT matching api.auth expectations."""
    signing_secret = secret or os.environ.get("INTERNAL_JWT_SECRET") or DEFAULT_TEST_JWT_SECRET
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "erpId": erp_id,
        "role": role,
        "department": dept,
        "iss": INTERNAL_JWT_ISSUER,
        "aud": INTERNAL_JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int((now + datetime.timedelta(minutes=minutes)).timestamp()),
    }
    return jwt.encode(payload, signing_secret, algorithm=ALGORITHM)


def make_auth_headers(
    erp_id: str = "ADMIN001",
    role: str = "admin",
    *,
    secret: str | None = None,
    dept: str = "ICT",
    token: str | None = None,
) -> dict[str, str]:
    """Return Bearer Authorization headers for TestClient requests."""
    tok = token or mint_internal_jwt(erp_id=erp_id, role=role, secret=secret, dept=dept)
    return {"Authorization": f"Bearer {tok}"}


def setup_isolated_sqlite_vault(
    tmp_path: Path,
    monkeypatch,
    *,
    db_name: str = "test_vault.sqlite",
    jwt_secret: str = DEFAULT_TEST_JWT_SECRET,
) -> Path:
    """Configure an isolated SQLite Google Calendar token vault and OAuth env vars."""
    from pipeline.google_calendar import token_vault

    db_file = tmp_path / db_name
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(token_vault, "uses_postgres", lambda: False)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_file))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("INTERNAL_JWT_SECRET", jwt_secret)
    return db_file
