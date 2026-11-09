"""Durable LangGraph long-term memory, isolated by verified account identity.

Only conversation captures are stored. The chat execution graph contains ERP
responses and callbacks and is deliberately not checkpointed as user memory.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore, GetOp, Item, PutOp

from pipeline.memory.user_memory import (
    DEFAULT_USER_MEMORY_TTL_SECONDS, _delete_memory, _display_from_storage,
    _identity_key, _merge_memory,
)

logger = logging.getLogger(__name__)


class _TransactionStore(BaseStore):
    """Private SQLite get/put store; the caller owns one atomic transaction.

    Searches and embeddings are not used by this bounded memory graph.
    Unsupported operations fail explicitly instead of returning partial data.
    """
    def __init__(self, connection, ttl):
        self.connection, self.ttl = connection, ttl

    def batch(self, ops):
        result = []
        for op in ops:
            namespace = json.dumps(op.namespace) if isinstance(op, (GetOp, PutOp)) else None
            if isinstance(op, GetOp):
                row = self.connection.execute(
                    "SELECT value, updated FROM memories WHERE namespace=? AND key=? AND expires>?",
                    (namespace, op.key, time.time()),
                ).fetchone()
                stamp = datetime.fromtimestamp(row[1], timezone.utc) if row else None
                result.append(Item(value=json.loads(row[0]), key=op.key, namespace=op.namespace,
                                   created_at=stamp, updated_at=stamp) if row else None)
            elif isinstance(op, PutOp):
                if op.value is None:
                    self.connection.execute("DELETE FROM memories WHERE namespace=? AND key=?",
                                            (namespace, op.key))
                else:
                    now = time.time()
                    self.connection.execute(
                        "INSERT INTO memories VALUES (?, ?, ?, ?, ?) "
                        "ON CONFLICT(namespace,key) DO UPDATE SET value=excluded.value, "
                        "updated=excluded.updated, expires=excluded.expires",
                        (namespace, op.key, json.dumps(op.value), now, now + self.ttl),
                    )
                result.append(None)
            else:
                raise NotImplementedError("Memory store supports only get/put/delete")
        return result

    async def abatch(self, ops):
        return await asyncio.to_thread(self.batch, list(ops))


class MemoryState(TypedDict, total=False):
    account: str
    operation: str
    block: str
    thread: str | None
    result: str | bool


def _memory_node(state: MemoryState, runtime: Runtime):
    store = runtime.store
    namespace = ("aura", "user_memory", state["account"])
    item = store.get(namespace, "blocks")
    raw = item.value["text"] if item else ""
    operation, thread = state["operation"], state.get("thread")
    if operation == "get":
        return {"result": _display_from_storage(raw, thread)}
    if operation == "merge":
        merged = _merge_memory(raw, state["block"], thread)
        if merged:
            store.put(namespace, "blocks", {"text": merged})
        return {"result": merged}
    if operation == "delete":
        remaining, removed = _delete_memory(raw, thread) if thread else (raw, False)
    elif operation == "delete_all":
        remaining, removed = "", bool(raw)
    else:
        raise ValueError("Unsupported memory operation")
    if remaining:
        store.put(namespace, "blocks", {"text": remaining})
    else:
        store.delete(namespace, "blocks")
    return {"result": removed}


def default_memory_path():
    if os.getenv("AURA_LANGGRAPH_MEMORY_DB"):
        return Path(os.environ["AURA_LANGGRAPH_MEMORY_DB"])
    if any(os.getenv(name, "").lower() in {"production", "prod"}
           for name in ("ENV", "AURA_ENV", "ENVIRONMENT")):
        return Path("/var/lib/aura/langgraph_memory.db")
    return Path(__file__).resolve().parents[3] / ".cache" / "langgraph_memory.db"


class LangGraphUserMemoryStore:
    def __init__(self, path=None, ttl=None):
        self.path = Path(path) if path else default_memory_path()
        self.ttl = ttl if ttl is not None else int(os.getenv(
            "AURA_MEMORY_TTL_SECONDS", str(DEFAULT_USER_MEMORY_TTL_SECONDS)))
        if self.ttl <= 0:
            raise ValueError("Memory TTL must be positive")

    def _run(self, identity, operation, thread=None, block=""):
        account = _identity_key(identity)
        if account is None:
            return False if operation.startswith("delete") else ""
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        connection = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        read_only = operation == "get"
        try:
            connection.execute("PRAGMA secure_delete=ON")
            # Every chat request reads memory, so reads must not queue on the
            # write lock. WAL is avoided: it would keep deleted memory on disk.
            connection.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
            connection.execute("CREATE TABLE IF NOT EXISTS memories ("
                               "namespace TEXT, key TEXT, value TEXT, updated REAL, expires REAL, "
                               "PRIMARY KEY(namespace,key))")
            if not read_only:
                connection.execute("DELETE FROM memories WHERE expires<=?", (time.time(),))
            graph = StateGraph(MemoryState)
            graph.add_node("memory", _memory_node)
            graph.add_edge(START, "memory")
            graph.add_edge("memory", END)
            compiled = graph.compile(store=_TransactionStore(connection, self.ttl))
            result = compiled.invoke(dict(account=account, operation=operation,
                                          thread=thread, block=block))["result"]
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def get(self, identity, exclude_thread=None):
        try:
            return self._run(identity, "get", exclude_thread)
        except Exception as exc:
            logger.warning("LangGraph memory read unavailable (%s)", type(exc).__name__)
            return ""

    def merge(self, identity, block, thread_id=None):
        try:
            return self._run(identity, "merge", thread_id, block)
        except Exception as exc:
            logger.warning("LangGraph memory write unavailable (%s)", type(exc).__name__)
            return ""

    def delete(self, identity, thread_id):
        return self._run(identity, "delete", thread_id)

    def delete_all(self, identity):
        return self._run(identity, "delete_all")
