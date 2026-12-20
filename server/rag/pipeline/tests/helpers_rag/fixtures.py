"""Shared test doubles, builders, and auth helpers for core RAG tests."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jwt

from api.auth import (
    ALGORITHM,
    INTERNAL_JWT_AUDIENCE,
    INTERNAL_JWT_ISSUER,
    get_internal_jwt_secret,
)
from pipeline.retrieval.bm25_retriever import BM25Retriever


class ImmediateFuture:
    """Synchronous Future stand-in for deterministic executor tests."""

    def __init__(self, value: Any):
        self._value = value

    def result(self) -> Any:
        return self._value


class ImmediateExecutor:
    """Executes submitted callables inline on the calling thread."""

    def submit(self, function, *args, **kwargs):
        return ImmediateFuture(function(*args, **kwargs))


class FakeRedis:
    """In-memory Redis key-value stand-in matching redis_client helpers."""

    def __init__(self):
        self.store: dict[str, Any] = {}
        self.ttls: dict[str, int] = {}

    def ping(self) -> bool:
        return True

    def get(self, key: str):
        return self.store.get(key)

    def set(self, key: str, value: Any, ttl_seconds: int | None = None, ex: int | None = None) -> bool:
        self.store[key] = value
        ttl = ex if ex is not None else ttl_seconds
        if ttl is not None:
            self.ttls[key] = ttl
        return True

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self.store:
                del self.store[key]
                self.ttls.pop(key, None)
                removed += 1
        return removed


class FakeCompletions:
    """Minimal chat.completions stub returning fixed content or raising."""

    def __init__(self, content: str | None = "", raises: Exception | None = None):
        self._content = content
        self._raises = raises
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self._raises is not None:
            raise self._raises
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._content), finish_reason="stop")]
        )


class FakeInferenceClient:
    """Minimal OpenAI-compatible client stub."""

    def __init__(self, content: str | None = "", raises: Exception | None = None, base_url: str = "http://stub-node/v1"):
        self.base_url = base_url
        self.completions = FakeCompletions(content=content, raises=raises)
        self.chat = SimpleNamespace(completions=self.completions)


def stub_call_with_rotation(monkeypatch, target: str, client: Any):
    """Patch InferenceRouter.call_with_rotation on *target* to invoke *client*."""
    monkeypatch.setattr(target, lambda fn, max_retries=3, **_kw: fn(client))
    return client


def build_bm25_corpus(
    tmp_path: Path,
    rows: list[dict[str, Any]],
    *,
    pad_count: int = 0,
    pad_role: str | None = None,
    pad_text: str = "Other material",
) -> BM25Retriever:
    """Write rows to a temp metadata.json and return a BM25Retriever over it."""
    payload = [dict(r) for r in rows]
    for i in range(pad_count):
        entry: dict[str, Any] = {"chunk_id": f"_pad_{i}", "text": pad_text}
        if pad_role is not None:
            entry["authorization"] = [pad_role]
        payload.append(entry)
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return BM25Retriever(path)


def make_internal_jwt(
    role: str = "student",
    erp_id: str | None = "202401001",
    *,
    secret: str | None = None,
    exp_delta_seconds: int = 900,
    include_exp: bool = True,
    include_iat: bool = True,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    """Mint a signed internal JWT matching Next.js -> FastAPI SSO claims."""
    now = dt.datetime.now(dt.timezone.utc)
    payload: dict[str, Any] = {
        "role": role,
        "iss": INTERNAL_JWT_ISSUER,
        "aud": INTERNAL_JWT_AUDIENCE,
    }
    if erp_id is not None:
        payload["erpId"] = erp_id
    if include_iat:
        payload["iat"] = now
    if include_exp:
        payload["exp"] = now + dt.timedelta(seconds=exp_delta_seconds)
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, secret or get_internal_jwt_secret(), algorithm=ALGORITHM)


def make_identity_headers(
    role: str = "student",
    erp_id: str | None = "202401001",
    **jwt_kwargs,
) -> dict[str, str]:
    """Build Authorization Bearer headers for FastAPI TestClient requests."""
    return {"Authorization": f"Bearer {make_internal_jwt(role=role, erp_id=erp_id, **jwt_kwargs)}"}


class FakeDB:
    """Minimal in-memory stand-in for db.connection on user_llm_keys queries."""

    def __init__(self):
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}
        self.fail = False

    def execute(self, sql: str, params=()):
        if self.fail:
            raise RuntimeError("db down")
        if sql.lstrip().startswith("INSERT"):
            erp, provider, cipher, hint = params
            self.rows[(erp, provider)] = {
                "provider": provider,
                "key_cipher": cipher,
                "key_hint": hint,
                "updated_at": dt.datetime.now(dt.timezone.utc),
            }
        elif sql.lstrip().startswith("DELETE"):
            self.rows.pop((params[0], params[1]), None)

    def query(self, sql: str, params=()):
        if self.fail:
            raise RuntimeError("db down")
        return [dict(r) for (erp, _), r in self.rows.items() if erp == params[0]]
