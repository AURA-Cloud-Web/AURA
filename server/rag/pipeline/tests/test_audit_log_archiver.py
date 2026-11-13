"""audit_log_archiver: the archive filename was keyed on the cutoff DATE and
opened with "wt" (truncate). A second run on the same day -- cron retry,
manual re-run -- has a cutoff a few hours later but the same date, so it
wrote to the same filename and truncated the first archive: the whole
history whose rows the first run had already deleted from the database.

The fake connection below models what matters: SELECT returns rows with
ts < cutoff, DELETE removes them, so a first run really does empty the
table of old rows before the second one starts.
"""

import datetime
import gzip
import json

import pytest

import audit_log_archiver as arch

D = datetime.datetime


class FakeConn:
    def __init__(self, table, fail_delete=False, fail_commit=False):
        self.table = table
        self.fail_delete = fail_delete
        self.fail_commit = fail_commit
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        return _Cursor(self)

    def commit(self):
        if self.fail_commit:
            raise RuntimeError("connection lost during commit")
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params):
        cutoff = params[0]
        if sql.strip().upper().startswith("SELECT"):
            self._rows = [dict(r) for r in self.conn.table if r["ts"] < cutoff]
        else:
            if self.conn.fail_delete:
                raise RuntimeError("permission denied for table audit_log")
            keep = [r for r in self.conn.table if r["ts"] >= cutoff]
            self.rowcount = len(self.conn.table) - len(keep)
            self.conn.table[:] = keep

    def fetchall(self):
        return self._rows


def _row(i, ts):
    return {"id": i, "ts": ts, "erp_id": f"S{i}", "role": "student", "query_text": f"q{i}",
            "query_type": "personal", "access_granted": True, "erp_tables": ["academic_record"]}


def _table():
    return [
        *[_row(i, D(2026, 6, i)) for i in range(1, 6)],   # 5 old rows: 1-5 June
        _row(6, D(2026, 6, 29, 11, 0)),                    # between the two cutoffs below
        _row(7, D(2026, 6, 29, 12, 30)),                   # between the two cutoffs below
        _row(8, D(2026, 9, 1)),                            # recent: never archived
    ]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(arch, "ARCHIVE_DIR", tmp_path)
    clock = {"now": D(2026, 9, 27, 10, 0)}                 # cutoff1 = 2026-06-29 10:00
    monkeypatch.setattr(arch, "_utcnow", lambda: clock["now"])
    return tmp_path, clock


def _use(monkeypatch, conn):
    monkeypatch.setattr(arch, "_admin_conn", lambda: conn)


def _ids(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [json.loads(line)["id"] for line in f]


# ── The bug ────────────────────────────────────────────────────────────────

def test_second_same_day_run_does_not_destroy_the_first_archive(env, monkeypatch):
    tmp, clock = env
    conn = FakeConn(_table())
    _use(monkeypatch, conn)

    arch.run()                                             # 10:00 -> archives rows 1-5, deletes them
    first = tmp / "audit_log_20260629.jsonl.gz"
    assert _ids(first) == [1, 2, 3, 4, 5]
    assert [r["id"] for r in conn.table] == [6, 7, 8]      # the DB copies of 1-5 are gone

    clock["now"] = D(2026, 9, 27, 16, 0)                   # same day, cutoff2 = 2026-06-29 16:00
    arch.run()                                             # finds rows 6, 7 in the window

    assert _ids(first) == [1, 2, 3, 4, 5], "first archive was overwritten: audit history destroyed"
    second = tmp / "audit_log_20260629_2.jsonl.gz"
    assert _ids(second) == [6, 7]
    assert [r["id"] for r in conn.table] == [8]


def test_every_deleted_row_exists_in_exactly_one_archive(env, monkeypatch):
    tmp, clock = env
    conn = FakeConn(_table())
    _use(monkeypatch, conn)
    arch.run()
    clock["now"] = D(2026, 9, 27, 16, 0)
    arch.run()
    archived = sorted(i for p in tmp.glob("audit_log_*.jsonl.gz") for i in _ids(p))
    assert archived == [1, 2, 3, 4, 5, 6, 7]


def test_a_third_run_gets_the_next_suffix(env, monkeypatch):
    tmp, clock = env
    conn = FakeConn(_table() + [_row(9, D(2026, 6, 29, 17, 30))])
    _use(monkeypatch, conn)
    arch.run()
    clock["now"] = D(2026, 9, 27, 16, 0)
    arch.run()
    clock["now"] = D(2026, 9, 27, 18, 0)
    arch.run()
    names = sorted(p.name for p in tmp.glob("audit_log_*.jsonl.gz"))
    assert names == ["audit_log_20260629.jsonl.gz", "audit_log_20260629_2.jsonl.gz",
                     "audit_log_20260629_3.jsonl.gz"]


def test_first_archive_of_a_day_keeps_the_original_filename(env, monkeypatch):
    tmp, _ = env
    _use(monkeypatch, FakeConn(_table()))
    arch.run()
    assert [p.name for p in tmp.glob("*")] == ["audit_log_20260629.jsonl.gz"]


# ── Failure handling ───────────────────────────────────────────────────────

def test_failed_delete_keeps_all_rows_and_leaves_no_stray_archive(env, monkeypatch):
    """migration 001 REVOKEs DELETE from aura_app and this falls back to
    AUTH_DB_URL, so a denied DELETE is a realistic misconfiguration. Since
    archives are never overwritten now, each failing run must not leave
    another full copy behind."""
    tmp, _ = env
    conn = FakeConn(_table(), fail_delete=True)
    _use(monkeypatch, conn)
    with pytest.raises(RuntimeError, match="permission denied"):
        arch.run()
    assert len(conn.table) == 8, "nothing may be deleted"
    assert conn.rolled_back and conn.closed
    assert list(tmp.glob("*")) == []


def test_repeated_failing_runs_do_not_accumulate_files(env, monkeypatch):
    tmp, _ = env
    for _ in range(3):
        _use(monkeypatch, FakeConn(_table(), fail_delete=True))
        with pytest.raises(RuntimeError):
            arch.run()
    assert list(tmp.glob("*")) == []


def test_commit_failure_keeps_the_archive_because_the_outcome_is_unknown(env, monkeypatch):
    """If commit() errors we can't tell whether the delete took effect, so the
    archive may be the only copy. It must survive."""
    tmp, _ = env
    conn = FakeConn(_table(), fail_commit=True)
    _use(monkeypatch, conn)
    with pytest.raises(RuntimeError, match="commit"):
        arch.run()
    assert _ids(tmp / "audit_log_20260629.jsonl.gz") == [1, 2, 3, 4, 5]


def test_failure_while_writing_leaves_no_half_written_archive(env, monkeypatch):
    tmp, _ = env
    bad = _table()
    bad[2]["query_text"] = object()                         # not JSON-serialisable
    _use(monkeypatch, FakeConn(bad))
    with pytest.raises(TypeError):
        arch.run()
    assert list(tmp.glob("*")) == []


# ── Unchanged behaviour ────────────────────────────────────────────────────

def test_nothing_to_archive_writes_nothing(env, monkeypatch):
    tmp, _ = env
    conn = FakeConn([_row(8, D(2026, 9, 1))])
    _use(monkeypatch, conn)
    arch.run()
    assert list(tmp.glob("*")) == [] and len(conn.table) == 1


def test_dry_run_writes_and_deletes_nothing(env, monkeypatch):
    tmp, _ = env
    conn = FakeConn(_table())
    _use(monkeypatch, conn)
    arch.run(dry_run=True)
    assert list(tmp.glob("*")) == [] and len(conn.table) == 8


def test_archive_is_valid_jsonl_with_isoformat_timestamps_and_lists(env, monkeypatch):
    tmp, _ = env
    _use(monkeypatch, FakeConn(_table()))
    arch.run()
    with gzip.open(tmp / "audit_log_20260629.jsonl.gz", "rt", encoding="utf-8") as f:
        first = json.loads(f.readline())
    assert first["ts"] == "2026-06-01T00:00:00"
    assert first["erp_tables"] == ["academic_record"]
    assert first["access_granted"] is True


def test_age_days_argument_moves_the_cutoff(env, monkeypatch):
    tmp, _ = env
    conn = FakeConn(_table())
    _use(monkeypatch, conn)
    arch.run(age_days=30)                                   # cutoff 2026-08-28: rows 1-7 qualify
    assert [r["id"] for r in conn.table] == [8]
    assert (tmp / "audit_log_20260828.jsonl.gz").exists()
