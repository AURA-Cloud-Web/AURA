"""Thread-scoped short-lived drafts and idempotent, transactional publication."""
import hashlib
import json
import logging
import uuid

from db.connection import get_conn, query
from pipeline.india_time import now_ist
from pipeline.model_call_budget import remaining_seconds
from pipeline.redis_client import _get_redis
from psycopg2.extras import Json
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)
VERSIONS_CACHE_KEY = "pulse:versions:v1"


def draft_key(actor, thread):
    if not actor or not thread:
        raise ValueError("A signed-in student chat thread is required.")
    return f"pulse:draft:{actor}:{hashlib.sha256(thread.encode()).hexdigest()}"


def redis_client():
    client = _get_redis()
    if client is None:
        raise RuntimeError("Campus Pulse draft storage is unavailable")
    return client


def pending(key):
    raw = redis_client().get(key)
    return json.loads(raw) if raw else None


def save(key, payload):
    draft = {**payload, "id": str(uuid.uuid4())}
    with redis_client().pipeline() as transaction:
        transaction.set(key, json.dumps(draft), ex=300, nx=True)
        transaction.delete(key + ":review")
        return transaction.execute()[0]


def finish(key, actor, draft_id, cancel):
    redis = redis_client()
    with redis.lock(key + ":publish", timeout=35, blocking_timeout=3):
        draft = pending(key)
        if not draft or draft["id"] != draft_id:
            return "That draft has expired or was already handled."
        if cancel:
            outcome = "Draft discarded."
        else:
            outcome = publish(actor, draft)
        # A new draft may have arrived just after this one expired.
        redis.eval("if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) end",
                   1, key, json.dumps(draft))
        return outcome


def publish(actor, draft):
    with get_conn() as conn, conn.cursor() as cur:
        remaining_seconds()
        cur.execute("SET LOCAL statement_timeout = '5s'")
        cur.execute("SET LOCAL lock_timeout = '3s'")
        # Serialize retries of the same draft, even if Redis failed after SQL commit.
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (draft["id"],))
        cur.execute("SELECT outcome FROM campus_pulse_receipts WHERE draft_id=%s", (draft["id"],))
        previous = cur.fetchone()
        if previous:
            return previous["outcome"]
        entity = draft["entity"]
        if draft["category"] == "hostel":
            outcome = _issue(cur, actor, draft)
        else:
            cur.execute("""INSERT INTO campus_reviews(entity_id,semester_tag,author_hash,author_programme,author_entry_year,overall_rating,metrics,body)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(entity_id,semester_tag,author_hash)
                           DO UPDATE SET author_programme=COALESCE(excluded.author_programme,campus_reviews.author_programme),
                                         author_entry_year=COALESCE(excluded.author_entry_year,campus_reviews.author_entry_year),
                                         overall_rating=excluded.overall_rating,metrics=excluded.metrics,
                                         body=excluded.body,created_at=now()
                           RETURNING status""",
                        (entity, draft["semester"], actor, draft.get("author_programme"), draft.get("author_entry_year"),
                         draft["rating"], Json(draft["metrics"]), draft["body"]))
            hidden = cur.fetchone()["status"] == "hidden"
            stats_query = """SELECT count(*) AS n,round(avg(overall_rating),1) AS rating FROM campus_reviews
                             WHERE entity_id=%s AND status='published'"""
            if draft["category"] == "food":
                cur.execute(stats_query + " AND created_at >= now() - interval '24 hours'", (entity,))
                period = "The last 24 hours’"
            else:
                cur.execute(stats_query + " AND semester_tag=%s", (entity, draft["semester"]))
                period = "This term’s"
            stats = cur.fetchone()
            outcome = f"Published anonymously. {period} average is {stats['rating']}/5 across {stats['n']} review(s)."
            if hidden:
                # Other students or an admin took this student's earlier text away.
                outcome = "Saved. Your earlier review here was hidden, so an admin reads this one before others can."
                cur.execute("UPDATE campus_reviews SET checked_at=NULL WHERE entity_id=%s AND semester_tag=%s AND author_hash=%s",
                            (entity, draft["semester"], actor))
        cur.execute("UPDATE campus_pulse_versions SET version=version+1 WHERE category=%s", (draft["category"],))
        cur.execute("INSERT INTO campus_pulse_receipts VALUES (%s,%s)", (draft["id"], outcome))
        remaining_seconds()
    # The new version is visible to other readers once the transaction commits.
    forget_versions()
    return outcome


def forget_versions():
    try:
        client = _get_redis()
        if client is not None:
            client.delete(VERSIONS_CACHE_KEY)
    except RedisError:
        logger.warning("Could not invalidate the Campus Pulse versions cache", exc_info=True)


def semester(category: str = "course", dish: str | None = None):
    today = now_ist()
    if category == "food":
        # Keep the key within campus_reviews.semester_tag's 16-character limit.
        day = today.date().isoformat()
        return f"{day}:{hashlib.sha256(dish.encode()).hexdigest()[:5]}" if dish else day
    return f"{today.year}-{'autumn' if today.month >= 7 else 'winter'}"


def open_issue(entity, kind):
    rows = query("""SELECT issue_id FROM campus_hostel_issues WHERE entity_id=%s AND issue_type=%s
                    AND status='open' AND expires_at>now()""", (entity, kind))
    return rows[0]["issue_id"] if rows else None


def _issue(cur, actor, draft):
    entity, kind = draft["entity"], draft["issue_type"]
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (entity + ":" + kind,))
    cur.execute("""UPDATE campus_hostel_issues SET status='expired'
                   WHERE entity_id=%s AND issue_type=%s AND status='open' AND expires_at<=now()""", (entity, kind))
    cur.execute("SELECT issue_id FROM campus_hostel_issues WHERE entity_id=%s AND issue_type=%s AND status='open'", (entity, kind))
    row = cur.fetchone()
    action = draft["action"]
    if action != "new_issue" and (not row or row["issue_id"] != draft.get("issue_id")):
        return "The original report is no longer active."
    if not row:
        cur.execute("""INSERT INTO campus_hostel_issues(entity_id,issue_type,location_detail,summary,author_hash)
                       VALUES (%s,%s,%s,%s,%s) RETURNING issue_id""",
                    (entity, kind, draft["location"], draft["body"], actor))
        row = cur.fetchone()
    vote = "resolve" if action == "resolve_issue" else "confirm"
    cur.execute("INSERT INTO campus_issue_votes VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING issue_id",
                (row["issue_id"], actor, vote))
    if not cur.fetchone():
        return "Your vote was already counted on this report."
    cur.execute("""UPDATE campus_hostel_issues SET confirmations=confirmations+%s,
                   resolved_votes=resolved_votes+%s,
                   status=CASE WHEN resolved_votes+%s>=3 THEN 'resolved' ELSE 'open' END
                   WHERE issue_id=%s RETURNING status,confirmations,resolved_votes""",
                (int(vote == "confirm"), int(vote == "resolve"), int(vote == "resolve"), row["issue_id"]))
    counts = cur.fetchone()
    return (f"Report {counts['status']}. {counts['confirmations']} student(s) reported the issue "
            f"and {counts['resolved_votes']} confirmed a fix.")
