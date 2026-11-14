"""Backend selection and graceful failure for the Postgres memory replacement."""
import pytest
from pipeline.memory.postgres_memory import PostgresUserMemoryStore
from pipeline.memory.user_memory import _build_store


def test_postgres_is_default_in_production(monkeypatch):
    monkeypatch.delenv("AURA_MEMORY_BACKEND", raising=False)
    monkeypatch.setenv("AURA_ENV", "production")
    assert isinstance(_build_store(), PostgresUserMemoryStore)
    monkeypatch.setenv("AURA_MEMORY_BACKEND", "langgraph")
    with pytest.raises(ValueError):
        _build_store()


def test_outage_degrades_reads_and_merges_but_reports_deletion_failure(monkeypatch):
    def fail():
        raise RuntimeError("offline")
    monkeypatch.setattr("pipeline.memory.postgres_memory.get_conn", fail)
    store = PostgresUserMemoryStore()
    identity = {"role": "student", "erp_id": "account-a"}
    assert store.get(identity) == ""
    assert store.merge(identity, "question", "one") == ""
    with pytest.raises(RuntimeError):
        store.delete_all(identity)


def test_guests_never_access_postgres(monkeypatch):
    def fail():
        pytest.fail("guest accessed database")
    monkeypatch.setattr("pipeline.memory.postgres_memory.get_conn", fail)
    store = PostgresUserMemoryStore()
    guest = {"role": "guest", "erp_id": "g"}
    assert store.get(guest) == ""
    assert store.merge(guest, "question", "one") == ""
    assert store.delete(guest, "one") is False
    assert store.delete_all(guest) is False


def test_invalid_ttl_is_rejected():
    with pytest.raises(ValueError):
        PostgresUserMemoryStore(ttl=0)
