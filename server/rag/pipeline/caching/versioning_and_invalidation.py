"""Stages 18.6 & 18.11: Dependency Version Manager, Stale-Write Race Guard, and Invalidation Manager."""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from .backend import CacheBackendError
from .schemas import (
    NODE18_SCHEMA_VERSION,
    CacheConfig,
    CacheDependencyVersions,
    CacheLayer,
    InvalidationEvent,
)


class VersionManager:
    """Stage 18.6: Centralized, thread-safe dependency version tracker.

    Tracks trusted versions (KB/corpus, vector/lexical/entity indexes, folder registry,
    models, prompts, auth/scope/validator policies) and detects mid-flight version drift
    so stale computations cannot be published under newer versions.
    """

    def __init__(
        self,
        initial_versions: CacheDependencyVersions | None = None,
        version_provider: Callable[[], CacheDependencyVersions] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._versions = initial_versions or CacheDependencyVersions(
            cache_schema=NODE18_SCHEMA_VERSION,
            knowledge_base="kb-v1",
            vector_index="vec-v1",
            lexical_index="lex-v1",
            entity_index="ent-v1",
            folder_registry="folders-v1",
            normalization="norm-v1",
            understanding="und-v1",
            planner="plan-v1",
            retrieval="ret-v1",
            reranker="rerank-v1",
            embedding_model="emb-v1",
            embedding_dimensions=768,
            generation_model="gen-v1",
            generation_prompt="prompt-v1",
            authorization_policy="auth-v1",
            scope_policy="scope-v1",
            response_validator="val-v1",
        )
        self._version_provider = version_provider
        self._revoked_documents: set[str] = set()
        self._document_versions: dict[str, str] = {}

    def current(self) -> CacheDependencyVersions:
        if self._version_provider is not None:
            return self._version_provider()
        with self._lock:
            return self._versions

    def snapshot_for_layer(
        self,
        layer: CacheLayer,
        override: CacheDependencyVersions | None = None,
    ) -> dict[str, str]:
        ver = override if override is not None else self.current()
        return ver.select_for_layer(layer)

    def has_drifted(
        self,
        layer: CacheLayer,
        snapshot: dict[str, str],
        override: CacheDependencyVersions | None = None,
    ) -> bool:
        """Detect if any layer-relevant version changed between computation start and cache write."""
        current = self.snapshot_for_layer(layer, override=override)
        return current != snapshot

    def update_versions(self, **updates: Any) -> CacheDependencyVersions:
        with self._lock:
            data = {
                f: getattr(self._versions, f)
                for f in self._versions.__dataclass_fields__
            }
            unknown = set(updates) - set(data)
            if unknown:
                raise ValueError(
                    f"Unknown cache dependency version field(s): {sorted(unknown)}"
                )
            for k, v in updates.items():
                data[k] = v
            self._versions = CacheDependencyVersions(**data)
            return self._versions

    def set_document_version(self, document_id: str, content_version: str) -> None:
        with self._lock:
            self._document_versions[document_id] = content_version
            self._revoked_documents.discard(document_id)

    def revoke_document(self, document_id: str) -> None:
        with self._lock:
            self._revoked_documents.add(document_id)

    def is_document_revoked(self, document_id: str) -> bool:
        with self._lock:
            return document_id in self._revoked_documents

    def get_document_version(self, document_id: str) -> str | None:
        with self._lock:
            return self._document_versions.get(document_id)


class InvalidationManager:
    """Stage 18.11: Version-based + bounded reverse-index targeted invalidation.

    Never scans the entire Redis keyspace (`KEYS *`) and never calls `FLUSHALL`/`FLUSHDB`.
    Document-dependent publication and invalidation are serialized by the shared backend.
    """

    def __init__(
        self,
        config: CacheConfig,
        backend: Any,
        version_manager: VersionManager,
    ) -> None:
        self._config = config
        self._backend = backend
        self._versions = version_manager
        self._events: list[InvalidationEvent] = []

    def _doc_index_key(self, document_id: str) -> str:
        return f"aura:cache:{self._config.environment}:deps:document:{document_id}"

    def _revocation_key(self, document_id: str) -> str:
        digest = hashlib.sha256(document_id.encode()).hexdigest()
        return f"aura:cache:{self._config.environment}:revoked:{digest}"

    @property
    def revision_key(self) -> str:
        return f"aura:cache:{self._config.environment}:document_revision"

    async def current_revision(self) -> bytes | None:
        """The empty token is the initial revision; None means unavailable."""
        try:
            (revision,) = await asyncio.wait_for(
                self._backend.get_many([self.revision_key]),
                timeout=self._config.operation_timeout_ms / 1000.0,
            )
            return revision or b""
        except (CacheBackendError, asyncio.TimeoutError, OSError, RuntimeError, ValueError):
            return None

    async def documents_available(self, document_ids: Sequence[str]) -> bool:
        if not document_ids:
            return True
        if any(self._versions.is_document_revoked(doc) for doc in document_ids):
            return False
        try:
            values = await asyncio.wait_for(
                self._backend.get_many([self._revocation_key(doc) for doc in document_ids]),
                timeout=self._config.operation_timeout_ms / 1000.0,
            )
            return len(values) == len(document_ids) and all(value is None for value in values)
        except (CacheBackendError, asyncio.TimeoutError, OSError, RuntimeError, ValueError):
            return False

    async def publish(self, key: str, blob: bytes, ttl_seconds: int,
                      document_ids: Sequence[str], expected_revision: bytes | None) -> bool:
        docs = tuple(dict.fromkeys(doc for doc in document_ids if doc))
        if not docs:
            return await self._backend.set(key, blob, ttl_seconds)
        if any(self._versions.is_document_revoked(doc) for doc in docs):
            return False
        return await self._backend.publish_indexed(
            key, blob, ttl_seconds, [self._doc_index_key(doc) for doc in docs],
            [self._revocation_key(doc) for doc in docs], self._config.max_reverse_index_members,
            self.revision_key, expected_revision,
        )

    async def register_dependencies(
        self,
        cache_key: str,
        document_ids: Sequence[str],
        ttl_seconds: int,
    ) -> bool:
        """Best-effort bounded reverse-dependency registration."""
        if not document_ids:
            return True
        ok = True
        for doc_id in document_ids:
            if not doc_id:
                continue
            idx_key = self._doc_index_key(doc_id)
            try:
                added = await self._backend.sadd_bounded(
                    idx_key,
                    cache_key,
                    max_members=self._config.max_reverse_index_members,
                    ttl_seconds=max(ttl_seconds, 300),
                )
                if not added:
                    ok = False
            except (CacheBackendError, asyncio.TimeoutError, OSError, RuntimeError, ValueError):
                # Reverse index failure must NOT break caching or version-based correctness
                ok = False
        return ok

    async def invalidate_document(
        self,
        document_id: str,
        *,
        bump_kb_version: str | None = None,
        revoke: bool = False,
    ) -> InvalidationEvent:
        """Invalidate all cache entries referencing document_id and optionally bump KB version."""
        t0 = time.perf_counter()
        if revoke:
            self._versions.revoke_document(document_id)
        if bump_kb_version:
            self._versions.update_versions(knowledge_base=bump_kb_version)

        deleted = await asyncio.wait_for(
            self._backend.invalidate_index(
                self._doc_index_key(document_id), self.revision_key,
                self._revocation_key(document_id), uuid.uuid4().hex.encode(), revoke,
            ),
            timeout=self._config.operation_timeout_ms / 1000.0,
        )

        ev = InvalidationEvent(
            invalidation_type="document",
            target_id=document_id,
            keys_invalidated=deleted,
            version_bumped=bump_kb_version,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
        self._events.append(ev)
        return ev

    async def invalidate_version(
        self,
        field_name: str,
        new_version: str,
        *,
        invalidation_type: str = "version",
    ) -> InvalidationEvent:
        t0 = time.perf_counter()
        self._versions.update_versions(**{field_name: new_version})
        ev = InvalidationEvent(
            invalidation_type=invalidation_type,
            target_id=field_name,
            keys_invalidated=0,
            version_bumped=new_version,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
        self._events.append(ev)
        return ev

    async def invalidate_key(self, cache_key: str, *, admin_authorized: bool = False) -> InvalidationEvent:
        t0 = time.perf_counter()
        if not admin_authorized:
            raise PermissionError("Administrative authorization is required for direct cache key invalidation.")
        deleted = 1 if await self._backend.delete(cache_key) else 0
        ev = InvalidationEvent(
            invalidation_type="admin",
            target_id=cache_key[:64],
            keys_invalidated=deleted,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
        self._events.append(ev)
        return ev

    @property
    def recent_events(self) -> list[InvalidationEvent]:
        return list(self._events[-50:])
