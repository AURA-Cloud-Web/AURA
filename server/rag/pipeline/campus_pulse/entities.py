import re
import unicodedata

from db.connection import query


def normalize(term):
    term = re.sub(r"\b([A-Za-z]{2,4})[- ]+(\d{3,4})\b", r"\1\2", term)
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", term).casefold()))


def matches(category, terms):
    aliases = list(dict.fromkeys(filter(None, (normalize(t) for t in terms))))
    if category == "food":
        aliases = list(dict.fromkeys(aliases + [a.replace(" ", "") for a in aliases]))
    if not aliases:
        return []
    rows = query("""SELECT entity_id,title,code,aliases FROM campus_entities
                    WHERE category=%s AND aliases && %s ORDER BY entity_id""", (category, aliases))
    # An exact course code disambiguates an instructor who teaches several courses.
    exact = [row for row in rows if row["code"] and normalize(row["code"]) in aliases]
    has_code = category == "course" and any(re.fullmatch(r"[a-z]{2,4}\d{3,4}[a-z]?", a) for a in aliases)
    return exact if has_code else rows


def names_someone_else(text, entity):
    """Whether a text has the full name of a teacher or student other than the one it is about."""
    words = normalize(text).split()
    pairs = {" ".join(words[i:i + n]) for n in (2, 3, 4) for i in range(len(words) - n + 1)}
    pairs = sorted(pairs - {normalize(entity["title"]), *entity["aliases"]})
    return bool(pairs and query("""SELECT 1 FROM campus_entities WHERE category='professor' AND entity_id<>%s AND aliases && %s
                                   UNION ALL SELECT 1 FROM user_identity_map WHERE lower(full_name) = ANY(%s) LIMIT 1""",
                                (entity["entity_id"], pairs, pairs)))


def food_choices():
    return [row["title"] for row in query(
        "SELECT title FROM campus_entities WHERE category='food' ORDER BY title")]
