"""Postgres chat snapshots: atomicity, account isolation and restart durability."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
import subprocess
import sys
import time

import psycopg2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import Identity, require_identity
from api.routes import history_routes, personal_profile_routes
from db import chat_history, connection, user_profiles

pytestmark = pytest.mark.usefixtures("postgres_db")


def threads(text):
    return [{"id": "thread", "title": text, "messages": [{"role": "user", "content": text}]}]


def test_twenty_concurrent_accounts_share_three_connections():
    barrier = Barrier(20)
    def save(index):
        barrier.wait(timeout=10)
        chat_history.save(f"user{index}@example.test", threads(str(index)), 1)
    with ThreadPoolExecutor(max_workers=20) as executor:
        list(executor.map(save, range(20)))
    for index in range(20):
        assert chat_history.load(f"user{index}@example.test")[0]["title"] == str(index)
    assert connection.pool().maxconn == 3


def test_concurrent_saves_keep_the_newest_version_of_each_chat():
    def save(version):
        chat_history.save("a@example.test", [chat("shared", version, str(version)), chat(f"own{version}", version)], version)
    with ThreadPoolExecutor(max_workers=20) as executor:
        list(executor.map(save, range(1, 21)))
    saved = chat_history.load("a@example.test")
    assert [t["id"] for t in saved if t["id"] != "shared"] == [f"own{n}" for n in range(20, 11, -1)]
    assert next(t for t in saved if t["id"] == "shared")["title"] == "20"


def test_a_tab_that_was_open_before_does_not_remove_a_chat_from_another_device():
    chat_history.save("a@example.test", [chat("old", 1)])
    chat_history.save("a@example.test", [chat("from phone", 3), chat("old", 1)])
    chat_history.save("a@example.test", [chat("from laptop", 4), chat("old", 1)])
    chat_history.save("a@example.test", [])
    assert titles() == ["from laptop", "from phone", "old"]


def test_a_late_request_does_not_bring_back_an_older_version():
    chat_history.save("a@example.test", [chat("a", 5, "new")], 5)
    chat_history.save("a@example.test", [chat("a", 4, "older")], 4)
    assert titles() == ["new"]


def test_a_clock_that_runs_ahead_does_not_stop_other_devices():
    now = time.time() * 1000
    ahead = now + 30 * 86_400_000
    chat_history.save("a@example.test", [chat("a", ahead, "ahead")], ahead)
    assert chat_history.load("a@example.test")[0]["updatedAt"] <= time.time() * 1000
    chat_history.save("a@example.test", [chat("a", time.time() * 1000, "right"), chat("b", time.time() * 1000)], now)
    assert sorted(titles()) == ["b", "right"]
    # As such a device left it before this was limited.
    connection.execute("UPDATE chat_history SET threads = jsonb_set(threads, '{0,updatedAt}', %s::jsonb), sync_at = %s", (str(ahead), ahead))
    chat_history.save("a@example.test", [chat("a", time.time() * 1000, "later")], now)
    assert "later" in titles()


def test_separate_backend_processes_share_the_same_store():
    script = """import sys
sys.path.insert(0, sys.argv[1])
from db import chat_history
chat_history.save(sys.argv[2], [{"id": "t", "title": sys.argv[2], "messages": []}], 1)
"""
    processes = [subprocess.Popen([sys.executable, "-c", script, str(Path(__file__).resolve().parents[1]), f"process{index}@example.test"]) for index in range(4)]
    for process in processes:
        assert process.wait(timeout=15) == 0
    for index in range(4):
        assert chat_history.load(f"process{index}@example.test")[0]["title"] == f"process{index}@example.test"


def test_personal_data_redacted_without_mutating_caller():
    payload = threads("sensitive")
    message = payload[0]["messages"][0]
    message.update(is_personal_data=True, citations=[{"title": "sensitive"}], calendar_action={"description": "sensitive"})
    chat_history.save("USER@example.test", payload, 1)
    restored = chat_history.load("user@example.test")[0]["messages"][0]
    assert restored["content"] == "[Personal data — not stored]"
    assert "citations" not in restored and "calendar_action" not in restored
    assert payload[0]["messages"][0]["content"] == "sensitive"


def test_route_is_bound_to_signed_identity_and_denies_guests():
    app = FastAPI()
    app.include_router(history_routes.router)
    app.dependency_overrides[require_identity] = lambda: Identity("A", "student", email="a@example.test")
    client = TestClient(app)
    payload = threads("A")
    payload[0]["messages"][0]["is_error"] = True
    assert client.post("/history", json={"threads": payload, "email": "b@example.test", "clientSyncAt": 2}).status_code == 200
    assert client.get("/history").json()["threads"][0]["messages"][0]["is_error"] is True
    assert chat_history.load("b@example.test") == []
    assert client.post("/history", json={"threads": [], "clientSyncAt": 1}).status_code == 200
    assert len(client.get("/history").json()["threads"]) == 1
    app.dependency_overrides[require_identity] = lambda: Identity("GUEST", "guest")
    assert client.get("/history").status_code == 403


def test_database_failure_returns_503(monkeypatch):
    chat_history.save("a@example.test", threads("old"), 1)
    app = FastAPI()
    app.include_router(history_routes.router)
    app.dependency_overrides[require_identity] = lambda: Identity("A", "student", email="a@example.test")
    with monkeypatch.context() as patch:
        def fail():
            raise psycopg2.OperationalError("unavailable")
        patch.setattr(chat_history, "get_conn", fail)
        response = TestClient(app).post("/history", json={"threads": threads("lost"), "clientSyncAt": 10})
        assert response.status_code == 503
        assert TestClient(app).get("/history").status_code == 503
    chat_history.save("a@example.test", threads("retry"), 2)


def test_failed_sql_write_rolls_back():
    chat_history.save("a@example.test", threads("old"), 1)
    with connection.get_conn() as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE chat_history ADD CHECK (sync_at <> 10)")
    with pytest.raises(psycopg2.IntegrityError):
        chat_history.save("a@example.test", threads("failed"), 10)
    assert chat_history.load("a@example.test")[0]["title"] == "old"
    chat_history.save("a@example.test", threads("retry"), 2)


def test_ten_exchange_context_survives_backend_restart(monkeypatch):
    from pipeline.memory.conversation_memory import ConversationMemory
    memory = ConversationMemory(summariser=lambda prior, older: "Discussed ICT electives and hostel fees.")
    transcript, summary, pointer = [], "", 0
    for index in range(10):
        result = memory.prepare(summary, transcript[pointer:])
        summary = result.summary
        pointer += result.folded_turns
        transcript.extend([{"role": "user", "content": f"Question {index} about ICT"},
                           {"role": "assistant", "content": f"Answer {index} with list item {index}"}])
    saved = [{"id": "ten-turns", "title": "ICT", "messages": transcript,
              "summary": summary, "summaryTurnCount": pointer}]
    chat_history.save("restart@example.test", saved, 1)
    script = """import sys
sys.path[:0] = sys.argv[1:3]
from db import chat_history
from pipeline.memory.conversation_memory import ConversationMemory
saved = chat_history.load('restart@example.test')[0]
assert len(saved['messages']) == 20
result = ConversationMemory(summariser=lambda p, o: p).prepare(saved['summary'], saved['messages'][saved['summaryTurnCount']:])
assert 'ICT electives' in result.summary
assert result.history[-1]['content'] == 'Answer 9 with list item 9'
assert len(result.history) >= 6
"""
    server = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-c", script, str(server), str(server / "rag")], check=True, timeout=15)


def chat(name, used=1, title=None):
    return {"id": name, "title": title or name, "messages": [], "updatedAt": used}


def titles(subject="a@example.test"):
    return [t["title"] for t in chat_history.load(subject)]


def test_a_deleted_chat_is_not_brought_back_by_another_device():
    both = [chat("keep", 2), chat("gone", 1)]
    chat_history.save("a@example.test", both, 5)
    chat_history.change_deleted("a@example.test", deleted=["gone"])
    assert titles() == ["keep"]
    chat_history.save("a@example.test", both, 6)  # the phone hasn't heard yet
    assert titles() == ["keep"]

    # Undo: the chat may be saved again.
    chat_history.change_deleted("a@example.test", restored=["gone"])
    chat_history.save("a@example.test", both, 7)
    assert titles() == ["keep", "gone"]


def test_deleting_all_chats_also_covers_chats_only_another_device_knows():
    now = time.time() * 1000
    chat_history.save("a@example.test", [chat("known", now - 50)], now)
    chat_history.change_deleted("a@example.test", cleared_at=now)
    assert titles() == []
    chat_history.save("a@example.test", [chat("later", now + 50), chat("only on the phone", now - 90)], now + 60)
    assert titles() == ["later"]


def test_a_clock_that_runs_ahead_does_not_delete_later_chats():
    year = 365 * 24 * 3600 * 1000
    chat_history.change_deleted("a@example.test", cleared_at=time.time() * 1000 + year)
    later = time.time() * 1000 + 50
    chat_history.save("a@example.test", [chat("later", later)], later)
    assert titles() == ["later"]


def test_deletion_leaves_other_accounts_alone():
    far = time.time() * 1000 + 10**9
    for subject in ("a@example.test", "b@example.test"):
        chat_history.save(subject, [chat("one")], far)
    chat_history.change_deleted("A@example.test", deleted=["one"], cleared_at=1)
    assert titles() == [] and titles("b@example.test") == ["one"]


def test_only_the_latest_deletions_are_kept():
    chat_history.change_deleted("a@example.test", deleted=[f"t{n}" for n in range(chat_history.MAX_DELETED_IDS)])
    chat_history.change_deleted("a@example.test", deleted=["newest"])
    ids = chat_history.load_state("a@example.test")["deleted_ids"]
    assert len(ids) == chat_history.MAX_DELETED_IDS and ids[-1] == "newest" and "t0" not in ids


def test_deletion_route():
    app = FastAPI()
    app.include_router(history_routes.router)
    app.dependency_overrides[require_identity] = lambda: Identity("A", "student", email="a@example.test")
    client = TestClient(app)
    assert client.get("/history").json() == {"threads": [], "deletedIds": [], "clearedAt": 0}
    assert client.post("/history", json={"threads": [chat("one"), chat("two")], "clientSyncAt": 2}).status_code == 200
    assert client.patch("/history", json={"deletedIds": ["one"], "clearedAt": 0}).status_code == 200
    state = client.get("/history").json()
    assert [t["id"] for t in state["threads"]] == ["two"] and state["deletedIds"] == ["one"]
    assert client.patch("/history", json={"deletedIds": [""]}).status_code == 422
    app.dependency_overrides[require_identity] = lambda: Identity("GUEST", "guest")
    assert client.patch("/history", json={"clearedAt": 5}).status_code == 403


def test_a_profile_is_the_same_on_every_device_and_belongs_to_one_account():
    app = FastAPI()
    app.include_router(personal_profile_routes.router)
    app.dependency_overrides[require_identity] = lambda: Identity("A", "student", email="A@example.test")
    client = TestClient(app)
    assert client.get("/profile/personal").json() == {"profile": None}

    # Two devices with a profile from before: the first one counts, until someone saves.
    old = client.put("/profile/personal", json={"profile": {"name": " Laptop "}, "onlyFirst": True}).json()["profile"]
    assert old == {"name": "Laptop", "program": "", "year": "", "interests": ""}
    assert client.put("/profile/personal", json={"profile": {"name": "Phone"}, "onlyFirst": True}).json()["profile"] == old
    assert client.put("/profile/personal", json={"profile": {"name": "New"}}).json()["profile"]["name"] == "New"
    assert client.get("/profile/personal").json()["profile"]["name"] == "New"
    assert client.put("/profile/personal", json={"profile": {"name": "x" * 201}}).status_code == 422

    assert user_profiles.load("b@example.test") is None
    with connection.as_person("b@example.test"):
        assert connection.query("SELECT * FROM user_profiles") == []
    app.dependency_overrides[require_identity] = lambda: Identity("GUEST", "guest")
    assert client.get("/profile/personal").status_code == 403
