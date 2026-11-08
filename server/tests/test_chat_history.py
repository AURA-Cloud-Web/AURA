from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import Identity, require_identity
from api.routes import history_routes
from db import chat_history
from db.import_chat_history import run as import_history


@pytest.fixture(autouse=True)
def database(monkeypatch, tmp_path):
    monkeypatch.setenv("AURA_CHAT_HISTORY_DB", str(tmp_path / "history.db"))


def threads(text):
    return [{"id": "thread", "title": text, "messages": [{"role": "user", "content": text}]}]


def test_concurrent_accounts_never_overwrite_each_other():
    barrier = Barrier(12)
    def save(index):
        barrier.wait()
        return chat_history.save(f"user{index}@example.test", threads(str(index)), 1)
    with ThreadPoolExecutor(max_workers=12) as pool:
        assert all(pool.map(save, range(12)))
    for index in range(12):
        assert chat_history.load(f"user{index}@example.test")[0]["title"] == str(index)


def test_atomic_stale_check_with_concurrent_snapshots():
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda version: chat_history.save("a@example.test", threads(str(version)), version), range(20)))
    assert chat_history.load("a@example.test")[0]["title"] == "19"
    assert not chat_history.save("a@example.test", [], 18)


def test_separate_backend_processes_share_the_same_store():
    import subprocess
    import sys
    from pathlib import Path
    script = """import sys
sys.path.insert(0, sys.argv[1])
from db import chat_history
assert chat_history.save(sys.argv[2], [{"id": "t", "title": sys.argv[2], "messages": []}], 1)
"""
    processes = [subprocess.Popen([sys.executable, "-c", script, str(Path(__file__).resolve().parents[1]), f"process{index}@example.test"]) for index in range(4)]
    for process in processes:
        assert process.wait(timeout=15) == 0
    for index in range(4):
        assert chat_history.load(f"process{index}@example.test")[0]["title"] == f"process{index}@example.test"


def test_personal_data_redacted_and_read_after_connection_restart():
    payload = threads("sensitive")
    payload[0]["messages"][0]["is_personal_data"] = True
    assert chat_history.save("USER@example.test", payload, 1)
    assert chat_history.load("user@example.test")[0]["messages"][0]["content"] == "[Personal data — not stored]"
    assert payload[0]["messages"][0]["content"] == "sensitive"


def test_route_is_bound_to_signed_identity_and_denies_guests():
    app = FastAPI()
    app.include_router(history_routes.router)
    app.dependency_overrides[require_identity] = lambda: Identity("A", "student", email="a@example.test")
    client = TestClient(app)
    assert client.post("/history", json={"threads": threads("A"), "email": "b@example.test", "clientSyncAt": 2}).status_code == 200
    assert chat_history.load("b@example.test") == []
    assert client.post("/history", json={"threads": [], "clientSyncAt": 1}).status_code == 409
    app.dependency_overrides[require_identity] = lambda: Identity("GUEST", "guest")
    assert client.get("/history").status_code == 403


def test_disk_failure_returns_503_without_advancing_watermark(monkeypatch):
    assert chat_history.save("a@example.test", threads("old"), 1)
    app = FastAPI()
    app.include_router(history_routes.router)
    app.dependency_overrides[require_identity] = lambda: Identity("A", "student", email="a@example.test")
    original = chat_history._connection
    def fail():
        raise OSError("disk full")
    monkeypatch.setattr(chat_history, "_connection", fail)
    response = TestClient(app).post("/history", json={"threads": threads("lost"), "clientSyncAt": 10})
    assert response.status_code == 503
    monkeypatch.setattr(chat_history, "_connection", original)
    assert chat_history.save("a@example.test", threads("retry"), 2)
    assert chat_history.load("a@example.test")[0]["title"] == "retry"


def test_production_path_uses_existing_persistent_volume(monkeypatch):
    monkeypatch.delenv("AURA_CHAT_HISTORY_DB")
    monkeypatch.setenv("ENV", "production")
    assert str(chat_history.database_path()) == "/var/lib/aura/chat_history.db"


def test_failed_sql_write_rolls_back_both_snapshot_and_watermark():
    import sqlite3
    assert chat_history.save("a@example.test", threads("old"), 1)
    with sqlite3.connect(chat_history.database_path()) as conn:
        conn.execute("""CREATE TRIGGER fail_update BEFORE UPDATE ON chat_history
            WHEN NEW.sync_at = 10 BEGIN SELECT RAISE(ABORT, 'synthetic disk failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        chat_history.save("a@example.test", threads("failed"), 10)
    assert chat_history.load("a@example.test")[0]["title"] == "old"
    assert chat_history.save("a@example.test", threads("retry"), 2)


def test_import_keeps_source_and_does_not_overwrite_newer_history(tmp_path):
    import json
    source = tmp_path / "chats.json"
    source.write_text(json.dumps({"a@example.test": threads("legacy")}))
    original = source.read_bytes()
    assert import_history(source) == (1, 0)
    assert chat_history.load("a@example.test")[0]["title"] == "legacy"
    chat_history.save("a@example.test", threads("new"), 10)
    assert import_history(source) == (0, 1)
    assert source.read_bytes() == original
