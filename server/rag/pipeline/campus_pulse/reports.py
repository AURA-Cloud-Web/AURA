"""Reports about what students wrote, and what admins decide."""
from db.connection import get_conn
from psycopg2 import sql

from . import entities, store

# Enough reports to take something away until an admin has read it.
HIDE_AFTER = 3
REASONS = ("person", "rude", "untrue")

# kind: table, key, the status that others can see, the text
_KINDS = {
    "review": ("campus_reviews", "review_id", "published", "body"),
    "issue": ("campus_hostel_issues", "issue_id", "open", "summary"),
}


def _change(kind, item_id, work):
    """Lock one entry, let `work` pick its new status, and make every reader see the change."""
    table, key, shown, _ = _KINDS[kind]
    names = {"table": sql.Identifier(table), "key": sql.Identifier(key)}
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL("""SELECT t.status, t.checked_at, e.category FROM {table} t
                               JOIN campus_entities e USING(entity_id) WHERE t.{key}=%s FOR UPDATE OF t""")
                    .format(**names), (item_id,))
        row = cur.fetchone()
        if row is None:
            return None
        status = work(cur, row, shown)
        if status and status != row["status"]:
            cur.execute(sql.SQL("UPDATE {table} SET status=%s WHERE {key}=%s").format(**names), (status, item_id))
            cur.execute("UPDATE campus_pulse_versions SET version=version+1 WHERE category=%s", (row["category"],))
        done = {"counted": status is not None}
    store.forget_versions()
    return done


def report(actor, kind, item_id, reason):
    """One student's report. False when others can't see the entry (any more)."""
    def count(cur, row, shown):
        if row["status"] != shown:
            return None
        cur.execute("""INSERT INTO campus_reports (kind, item_id, reporter_hash, reason) VALUES (%s,%s,%s,%s)
                       ON CONFLICT DO NOTHING""", (kind, item_id, actor, reason))
        cur.execute("SELECT count(*) AS n FROM campus_reports WHERE kind=%s AND item_id=%s", (kind, item_id))
        return "hidden" if cur.fetchone()["n"] >= HIDE_AFTER and row["checked_at"] is None else shown

    return (_change(kind, item_id, count) or {}).get("counted", False)


def decide(kind, item_id, show):
    """An admin's word on one entry. False when it doesn't exist."""
    table, key, _, _ = _KINDS[kind]

    def settle(cur, row, shown):
        cur.execute(sql.SQL("UPDATE {} SET checked_at=now() WHERE {}=%s")
                    .format(sql.Identifier(table), sql.Identifier(key)), (item_id,))
        if not show:
            return "hidden"
        cur.execute("DELETE FROM campus_reports WHERE kind=%s AND item_id=%s", (kind, item_id))
        if row["status"] != "hidden":
            return None
        if kind == "issue":
            # Reported again meanwhile: only one entry per place and kind can be open.
            cur.execute("""SELECT 1 FROM campus_hostel_issues a JOIN campus_hostel_issues b USING(entity_id, issue_type)
                           WHERE a.issue_id=%s AND b.status='open'""", (item_id,))
            if cur.fetchone():
                return "expired"
        return shown

    return _change(kind, item_id, settle) is not None


def listing():
    """What is reported or hidden, with who wrote it left out. Hidden ones that wait for an admin come first."""
    rows = []
    for kind, (table, key, _, body) in _KINDS.items():
        rows += entities.query(f"""SELECT '{kind}' AS kind, t.{key} AS id, e.title AS subject, t.{body} AS body,
                t.status='hidden' AS hidden, t.checked_at IS NOT NULL AS checked, count(p.reporter_hash)::int AS reports,
                coalesce(array_agg(DISTINCT p.reason) FILTER (WHERE p.reason IS NOT NULL), '{{}}') AS reasons
            FROM {table} t JOIN campus_entities e USING(entity_id)
            LEFT JOIN campus_reports p ON p.kind='{kind}' AND p.item_id=t.{key}
            WHERE t.status='hidden' OR p.item_id IS NOT NULL
            GROUP BY t.{key}, e.title""")  # nosec B608: the names come from _KINDS above
    return sorted(rows, key=lambda row: (row["checked"], not row["hidden"], -row["reports"]))
