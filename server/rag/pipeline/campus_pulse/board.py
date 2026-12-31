"""Campus Pulse as a page: what students said, what is broken, and a review form.

Writing goes through the same checks, draft and publication as the chat, so a review
is moderated and anonymous whichever way it was written.
"""
import logging
import uuid

from pipeline.model_call_budget import model_call_budget

from . import MIN_REVIEWS, entities, moderator, nodes, store

logger = logging.getLogger(__name__)

THREAD = "campus-pulse-page"
# An average of one or two opinions says more about those students than about the subject.
RATED = ("professor", "course", "food")
DRAFTS_PER_TEN_MINUTES = 10

_RECENT_FOOD = " AND r.created_at >= now() - interval '24 hours'"


class PulseError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _rated(category, limit):
    """The best rated first, then the ones that still need reviews, without a rating."""
    dish = "r.metrics->>'dish'" if category == "food" else "NULL::text"
    rows = entities.query(f"""SELECT e.entity_id,e.code,e.title,{dish} AS dish,count(*)::int AS n,
            CASE WHEN count(DISTINCT r.author_hash) >= {MIN_REVIEWS} THEN round(avg(r.overall_rating),1)::float END AS rating
        FROM campus_reviews r JOIN campus_entities e USING(entity_id)
        WHERE r.status='published' AND e.category=%s{_RECENT_FOOD if category == 'food' else ''}
        GROUP BY e.entity_id,4
        ORDER BY count(DISTINCT r.author_hash) >= {MIN_REVIEWS} DESC,
                 CASE WHEN count(DISTINCT r.author_hash) >= {MIN_REVIEWS} THEN avg(r.overall_rating) END DESC,
                 n DESC, e.title, 4 LIMIT %s""", (category, limit))
    return [_subject(row, category) for row in rows]


def _subject(row, category):
    return {"id": row["entity_id"], "category": category, "code": row["code"], "title": row["title"],
            **{key: row[key] for key in ("dish", "n", "rating") if key in row}}


def issues(actor):
    return [{**row, "created_at": row["created_at"].isoformat()} for row in entities.query(
        """SELECT i.issue_id AS id,e.title AS place,i.issue_type AS kind,i.location_detail AS location,i.summary,
                  i.confirmations,i.resolved_votes,i.created_at,
                  EXISTS(SELECT 1 FROM campus_issue_votes v WHERE v.issue_id=i.issue_id
                         AND v.author_hash=%s AND v.vote='confirm') AS i_confirmed,
                  EXISTS(SELECT 1 FROM campus_issue_votes v WHERE v.issue_id=i.issue_id
                         AND v.author_hash=%s AND v.vote='resolve') AS i_resolved
           FROM campus_hostel_issues i JOIN campus_entities e USING(entity_id)
           WHERE i.status='open' AND i.expires_at>now()
           ORDER BY i.confirmations DESC,i.created_at DESC LIMIT 30""", (actor, actor))]


def board(actor):
    return {"min_reviews": MIN_REVIEWS, "issues": issues(actor),
            **{category: _rated(category, 10) for category in RATED}}


def subjects(category, text):
    """What can be reviewed. Food places and hostel wings are few, so they need no search."""
    wanted = entities.normalize(text)
    if not wanted and category not in {"food", "hostel"}:
        return []
    rows = entities.query("""SELECT entity_id,category,code,title FROM campus_entities e
        WHERE category = ANY(%s) AND (%s = '' OR EXISTS(SELECT 1 FROM unnest(e.aliases) a WHERE a LIKE %s))
        ORDER BY lower(coalesce(code,title)) LIKE %s DESC, category DESC, title LIMIT %s""",
        ([category] if category else list(RATED), wanted, f"%{wanted}%", f"{wanted}%", 60 if category in {"food", "hostel"} else 12))
    return [_subject(row, row["category"]) for row in rows]


def _entity(entity_id):
    rows = entities.query("SELECT entity_id,category,code,title,aliases FROM campus_entities WHERE entity_id=%s", (entity_id,))
    if not rows or rows[0]["category"] not in (*RATED, "hostel"):
        raise PulseError(404, "Campus Pulse doesn't have that one.")
    return rows[0]


def subject(entity_id):
    found = _entity(entity_id)
    category = found["category"]
    if category == "hostel":
        raise PulseError(404, "Campus Pulse doesn't have that one.")
    recent = _RECENT_FOOD if category == "food" else ""
    numbers = entities.query(f"""SELECT count(DISTINCT author_hash)::int AS authors,count(*)::int AS n,round(avg(overall_rating),1)::float AS rating,
            round(avg((metrics->>'workload')::int),1)::float AS workload,
            round(avg((metrics->>'grading')::int),1)::float AS grading,
            round(avg((metrics->>'exam_difficulty')::int),1)::float AS exams
        FROM campus_reviews r WHERE entity_id=%s AND status='published'{recent}""", (entity_id,))[0]
    reviews = entities.query(f"""SELECT review_id AS id,overall_rating AS rating,body,metrics->>'dish' AS dish,
            to_char(created_at AT TIME ZONE 'Asia/Kolkata','YYYY-MM') AS month
        FROM campus_reviews r WHERE entity_id=%s AND status='published'{recent}
        ORDER BY upvotes DESC,created_at DESC LIMIT 20""", (entity_id,))
    enough = numbers["authors"] >= MIN_REVIEWS
    details = {key: numbers[key] for key in ("workload", "grading", "exams") if enough and numbers[key] is not None}
    return {**_subject(found, category), "n": numbers["n"], "rating": numbers["rating"] if enough else None,
            "details": details, "reviews": reviews}


def _slow_down(actor):
    """Each draft costs a model call."""
    client = store.redis_client()
    key = f"pulse:drafts:{actor}"
    count = client.incr(key)
    if count == 1:
        client.expire(key, 600)
    if count > DRAFTS_PER_TEN_MINUTES:
        raise PulseError(429, "That's a lot of reviews at once. Please try again in ten minutes.")


def draft(actor, model, entity_id, text, *, rating=None, dish="", issue_type="", location=""):
    """Check the text and keep it for five minutes. Returns what others would read."""
    found = _entity(entity_id)
    category = found["category"]
    hostel = category == "hostel"
    if hostel and (issue_type not in moderator.ISSUES or not location.strip()):
        raise PulseError(422, "Say what is broken and where it is.")
    if not hostel and rating is None:
        raise PulseError(422, "Pick a rating from 1 to 5.")
    if not all(moderator.safe(part) for part in (text, dish, location)):
        raise PulseError(422, "Please leave out names, contact details, links and insults.")
    _slow_down(actor)
    message = (f"{issue_type.replace('_', ' ')} problem at {found['title']}, {location}: {text}" if hostel
               else f"{dish + ' at ' if dish else ''}{found['title']}, {rating}/5: {text}")
    action = "new_issue" if hostel else "new_review"
    try:
        with model_call_budget(2):
            raw = nodes.extract(model, message, found, category, action)
    except Exception as exc:
        logger.warning("Campus Pulse could not check a draft", exc_info=True)
        raise PulseError(503, "AURA couldn't check your text right now. Nothing was posted. Please try again.") from exc
    # What the student picked wins over what the model read into the text.
    if isinstance(raw, dict):
        raw |= {"issue_type": issue_type, "location_detail": location.strip()} if hostel else {"overall_rating": rating}
    try:
        data = moderator.validate(raw, category, message)
    except ValueError as exc:
        raise PulseError(422, str(exc)) from exc
    if entities.names_someone_else(data["body"], found):
        raise PulseError(422, nodes.NO_NAMES)
    kept = {**data, "category": category, "action": action, "entity": entity_id,
            "semester": store.semester(category, data.get("metrics", {}).get("dish"))}
    key = store.draft_key(actor, THREAD)
    store.redis_client().delete(key)
    if not store.save(key, kept):
        raise PulseError(409, "Another draft was started at the same time. Please try again.")
    return {"id": store.pending(key)["id"], "body": data["body"], "rating": data.get("rating"),
            "dish": data.get("metrics", {}).get("dish"), "location": data.get("location")}


def finish(actor, draft_id, cancel):
    key = store.draft_key(actor, THREAD)
    kept = store.pending(key)
    if kept and kept["id"] == draft_id:
        return store.finish(key, actor, draft_id, cancel)
    # The answer to an earlier try may have been lost on the way.
    done = entities.query("SELECT outcome FROM campus_pulse_receipts WHERE draft_id=%s::uuid", (draft_id,))
    if done:
        return done[0]["outcome"]
    if cancel:
        return "Draft discarded."
    raise PulseError(409, "This draft was kept for five minutes and has expired. Please check it again.")


def vote(actor, issue_id, action):
    rows = entities.query("""SELECT entity_id,issue_type FROM campus_hostel_issues
                             WHERE issue_id=%s AND status='open' AND expires_at>now()""", (issue_id,))
    if not rows:
        raise PulseError(409, "This problem is no longer open.")
    outcome = store.publish(actor, {"id": str(uuid.uuid4()), "category": "hostel", "entity": rows[0]["entity_id"],
                                    "issue_type": rows[0]["issue_type"], "issue_id": issue_id, "action": action})
    return {"message": outcome, "issues": issues(actor)}
