"""Rank published Campus Pulse reviews, without sending reviews to a model."""
import logging
import re

from . import MIN_REVIEWS, entities
from .dishes import CUISINES, DISHES

logger = logging.getLogger(__name__)
_REQUEST = re.compile(
    r"(?:(?:show|give|tell) me |list |what are )?(?:the )?"
    r"(?:top|best|highest rated|top rated) (?:(\d{1,2}|five) )?(?:rated )?"
    r"(?:(.{1,35}?) )?(courses?|professors?|profs?|foods?|dish(?:es)?|items)(?: (.+))?"
)


def _rows(limit, category, student, cuisine, venue):
    # Rank before rounding. Count breaks ties in favour of better-supported results.
    if category == "course":
        label = "e.code || ' — ' || e.title"
        conditions = ["e.category='course'", "e.code IS NOT NULL"]
        params = []
    elif category == "professor":
        label = "e.title"
        conditions = ["e.category='professor'"]
        params = []
    else:
        label = "r.metrics->>'dish'"
        conditions = ["e.category='food'", "r.created_at >= now() - interval '24 hours'",
                      "r.metrics->>'dish' = ANY(%s)"]
        params = [list(CUISINES[cuisine] if cuisine else DISHES)]
        if not student:
            conditions.append("e.entity_id NOT LIKE 'food:vendor-%%'")
        if venue:
            conditions.append("e.entity_id=%s")
            params.append(venue["entity_id"])
    grouping = "e.entity_id, 1" if category == "professor" else "1"
    threshold = f"HAVING count(DISTINCT r.author_hash) >= {MIN_REVIEWS}" if category == "professor" else ""
    return entities.query(f"""SELECT {label} AS item, count(*) AS n, avg(r.overall_rating) AS rating
        FROM campus_reviews r JOIN campus_entities e USING(entity_id)
        WHERE r.status='published' AND {' AND '.join(conditions)}
        GROUP BY {grouping} {threshold} ORDER BY rating DESC, n DESC, item LIMIT %s""", (*params, limit))


def _result(message):
    return {"answer": message, "sources": [], "pulse_cache_skip": True}


def _match(state):
    text = entities.normalize(state["query"])
    text = re.sub(r" (?:by (?:student )?ratings?|rating wise|based on ratings?)$", "", text)
    return _REQUEST.fullmatch(text)


def matches(state):
    match = _match(state)
    return bool(match and (not match[3].startswith(("course", "prof")) or (not match[2] and not match[4])))


def lookup(state):
    match = _match(state)
    if not match:
        return None
    count, cuisine, kind, tail = match.groups()
    limit = 5 if count in (None, "five") else int(count)
    category = "food"
    if kind.startswith("course"):
        category = "course"
    elif kind.startswith("prof"):
        category = "professor"
    if cuisine == "food" and kind == "items":
        cuisine = None
    if category != "food" and (cuisine or tail):
        return None  # Leave scoped or mixed academic questions to the planner.
    if not 1 <= limit <= 10:
        return _result("Choose a ranking size from 1 to 10.")
    venue_name = None
    if tail:
        parts = re.split(r"\b(?:at|from)\s+", tail, maxsplit=1)
        if len(parts) == 2:
            venue_name = parts[1]
        scope = re.sub(r"^(?:of|in|for|by) ", "", parts[0].strip())
        if scope:
            if "cuisine" in scope or scope in CUISINES:
                cuisine = scope
            elif not venue_name:
                venue_name = scope
            else:
                return None
    if cuisine:
        cuisine = cuisine.removeprefix("cuisine ").removesuffix(" cuisine").removeprefix("indo ")
        if cuisine not in CUISINES:
            return _result("Choose a cuisine to rank dishes. I can filter by " +
                           ", ".join(name.title() for name in CUISINES) + ".")
    ctx = state.get("request_context")
    student = bool(ctx and ctx.identity.role == "student")
    venue = None
    try:
        if venue_name:
            venues = entities.matches("food", [venue_name])
            if not venues and venue_name.endswith(" canteen"):
                venues = entities.matches("food", [venue_name.removesuffix(" canteen")])
            if len(venues) != 1 or (not student and venues[0]["entity_id"].startswith("food:vendor-")):
                return _result("I couldn’t identify a single venue. Try “Top 5 dishes at Night canteen” or use the full venue name.")
            venue = venues[0]
        rows = _rows(limit, category, student, cuisine, venue)
    except Exception:
        logger.warning("Campus Pulse ranking unavailable", exc_info=True)
        return _result("Campus Pulse ratings are temporarily unavailable. Please try again shortly.")
    subject = category + "s" if category != "food" else (cuisine.title() + " " if cuisine else "") + "dishes"
    if venue:
        subject += " at " + venue["title"]
    period = "all time" if category != "food" else "last 24 hours"
    if not rows:
        return _result(f"No published Campus Pulse ratings for {subject} ({period}).")
    lines = [f"**Highest-rated {subject}** · Campus Pulse · {period}", ""]
    for rank, row in enumerate(rows, 1):
        name = row["item"] if category != "food" else row["item"].title()
        unit = "review" if row["n"] == 1 else "reviews"
        lines.append(f"{rank}. {name} — **{row['rating']:.2f}/5** ({row['n']} {unit})")
    if len(rows) < limit:
        lines.append("\nOnly these entries have published ratings for this selection.")
    return _result("\n".join(lines))
