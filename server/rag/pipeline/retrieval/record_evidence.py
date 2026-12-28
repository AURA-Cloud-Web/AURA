"""Match a short lookup to a single labelled record in an authorised passage.

A column heading can explain the question ("package" -> "salary offered"),
but cannot identify the subject. Check the subject against the value in that
row, never a neighbouring row, the filename or the table's repeated header.
"""
import re
from dataclasses import dataclass

from .hinglish_search import english_search_text
from .programme_match import programmes_in, single_programme_mention
from .relevance import _terms
from .word_forms import normalize_degrees

_PRICE = re.compile(r"\b(?:price|cost|rate|how much)\b")
_ROLE = re.compile(r"\b(?:handl(?:es?|ed|er)|looks? after|in charge of|responsible for)\b")
_PAY = re.compile(r"\b(?:packages?|ctc|salary|salaries)\b")
_COUNT = re.compile(r"\b(?:how many|count|number|hire[ds]?|recruit(?:ed)?|placed)\b")
_STUDY = re.compile(r"\b(?:went to|go to|got into|higher studies|admits?|admitted)\b")
_CONTACT = re.compile(r"\b(?:co-?ordinator|e-?mail|mail|contact|call|phone)\b")
_EMPLOYER = re.compile(r"\b(?:where .*(?:job|work\w*)|(?:job|works?|working) where|which company)\b")
_BATCH = re.compile(r"\b(?:which year|what year|graduated|pass(?:ed)?[ -]?out)\b")
# Lookups may include an exact year or serving size. Do not interpret a
# comparison, negation or budget as a request for a single record.
_COMPLEX = re.compile(r"\b(?:not|no|except|without|other than|under|over|above|below|before|after|"
                      r"less|more|between|than|top|latest|current|last|this year|private|personal)\b")


def _tokens(text):
    return re.findall(r"[a-z0-9]+", normalize_degrees(text.lower()))


def _item_matches(subject, value):
    # A menu can split compounds ("milk shake"). Join adjacent words only
    # inside an item value. Never glue numbers or different table columns.
    if "veg" in subject and re.search(r"\bnon[- ]?veg", value, re.I) and "non" not in subject:
        return False
    words = _tokens(value)
    terms = _terms(value)
    compounds = (a + b for a, b in zip(words, words[1:]) if a.isalpha() and b.isalpha())
    terms.update(_terms(" ".join(compounds)))
    return bool(subject) and subject <= terms


@dataclass(frozen=True)
class RecordLookup:
    kind: str
    subject: frozenset[str]
    topic: str
    field: str = ""
    year: str = ""

    def matches(self, meta):
        text = str(meta.get("text") or "")
        heading = " ".join(str(meta.get(k) or "") for k in ("title", "h1", "h2", "h3"))
        if self.kind == "coordinator":
            for program, contact in re.findall(
                r"^Program(?:me)?: (.+?)\. Coordinator: [A-Za-z].+?\. Contact: (.+)$", text, re.I | re.M
            ):
                if programmes_in(program.replace("(", " ")) != self.subject:
                    continue
                if self.field == "email":
                    return "@" in contact
                if self.field == "phone":
                    return bool(re.search(r"\d{6}", contact))
                return bool(re.search(r"@|\d{6}", contact))
            return False
        if self.kind == "price":
            return any(_item_matches(self.subject, item) for item in re.findall(
                r"\bItem: ([^\n]+?)\. Price(?: \(₹\))?: (?:₹|Rs\.?|INR)\s*\d", text, re.I))
        if self.kind == "role":
            if not re.search(r"\b(?:committee|club)\b", heading, re.I):
                return False
            role_terms = self.subject - _terms(heading)
            return bool(role_terms) and any(role_terms == _terms(role) for role in re.findall(
                r"^Name: [A-Za-z].+?\. Role: (.+)$", text, re.M))
        if self.kind in ("batch", "employer"):
            if not re.search(r"\bAlumni Batch \d{4}\b", heading, re.I):
                return False
            for name, fields in re.findall(r"^Name: (.+?)\. Programme: (.+)$", text, re.M):
                if self.kind == "employer" and not re.search(r"\bCompany: [A-Za-z0-9]", fields):
                    continue
                if self.subject == frozenset(_tokens(name)):
                    return True
            return False

        # Use a UG/PG table as group evidence only, never infer the degree
        # or branch of individual students from the group's heading.
        group = self.subject & {"ug", "pg"}
        if not group <= _terms(heading):
            return False
        wanted = self.subject - group
        for row in text.splitlines():
            if self.year and not re.search(
                rf"\b(?:Academic Year|Graduating year of the Student|Year of admission): {self.year}\b",
                row.replace("–", "-"), re.I,
            ):
                continue
            if self.kind == "study":
                field = re.search(
                    r"Name of the +University/Institutions: (.+?)\. Number of Students admitted: \d", row, re.I
                )
            else:
                field = re.search(r"Name of the Company: (.+?)\. No\.? of students recruited: \d", row, re.I)
                if self.kind == "pay" and not re.search(rf"\b{self.field}salary offered: \d", row, re.I):
                    continue
            if field and wanted and wanted <= _terms(field[1]):
                return True
        return False


def record_lookup(query):
    """Parse only requests with a known field and a distinct named subject."""
    if not query or len(query) > 180 or re.search(r"[<>≤≥]", query):
        return None
    q = normalize_degrees((english_search_text(query) or query).lower())
    q = re.sub(r"\bi['’]m\b", "im", q)
    field = year = ""
    if _COMPLEX.search(_ROLE.sub(" ", q)) or re.search(r"\b(?:nahi|nahin|bina)\b", query, re.I):
        return None
    if _CONTACT.search(q):
        name = single_programme_mention(q)
        if name and ("ordinator" in q or re.search(r"\bcourses?\b", q)):
            # Keep lecturer names, course codes and unrelated offices out
            # of the programme directory lookup.
            remainder = _terms(q.replace(name, " "))
            frame = _terms("im am student course registration issue problem stuck confused "
                           "coordinator co ordinator email mail contact call phone number prof "
                           "reach write help need address get id")
            if remainder <= frame:
                key, = programmes_in(q)
                channel = "email" if "mail" in q else "phone" if "call" in q or "phone" in q else ""
                return RecordLookup("coordinator", frozenset({key}), key.replace("-", " ") + " coordinator contact", channel)
    if _ROLE.search(q) and re.search(r"\b(?:committee|club)\b", q):
        # Keep the committee name as a separate constraint on its heading.
        subject = _terms(_ROLE.sub(" ", q))
        return RecordLookup("role", frozenset(subject), q + " role")
    if _PAY.search(q) or re.search(r"\b(?:hire[ds]?|recruit(?:ed)?|placed)\b", q):
        stat = re.search(r"\b(min(?:imum)?|max(?:imum)?|avg|average|median)\b", q)
        kind = "pay" if _PAY.search(q) else "count"
        if stat and kind == "pay":
            field = {"min": "minimum", "max": "maximum", "avg": "average"}.get(stat[0], stat[0]) + " "
            q = q[:stat.start()] + q[stat.end():]
        q = _COUNT.sub(" ", _PAY.sub(" ", q))
        q = re.sub(r"\b(?:how much|students?|campus|placement|company|got in|got|n|bache|place)\b", " ", q)
        hint = "students recruited salary offered"
    elif _STUDY.search(q):
        kind = "study"
        q = re.sub(r"\b(?:anyone|any|some|students?|univ|here|how many|which year)\b", " ", _STUDY.sub(" ", q))
        hint = "higher studies students admitted"
    elif _PRICE.search(q):
        kind = "price"
        q = re.sub(r"\b(?:campus|canteen|cafeteria|available)\b", " ", _PRICE.sub(" ", q))
        q = re.sub(r"\bchai\b", "tea", q)
        hint = "item price"
    elif _EMPLOYER.search(q) or _BATCH.search(q):
        kind = "employer" if _EMPLOYER.search(q) else "batch"
        q = re.sub(r"\b(?:job|work(?:s|ing)?|company|alumni|year|batch|graduate)\b", " ", _BATCH.sub(" ", q))
        hint = "alumni batch"
    else:
        return None
    if kind in ("pay", "count", "study"):
        # A requested year belongs to the same row, not the scrape date.
        period = re.search(r"\b(?:19|20)\d{2}(?:[-–]\d{2,4})?\b", q)
        if period:
            year = period[0].replace("–", "-")
            q = q[:period.start()] + q[period.end():]
        q = re.sub(r"\bbtech\b", "ug", q)
        q = re.sub(r"\bmtech\b", "pg", q)
    if kind in ("batch", "employer"):
        q = re.sub(r"\b(?:did|does|do|what|where|who|which|when|is|was|has|in|at|for|from|dau|daiict)\b", " ", q)
        subject = frozenset(_tokens(q))
    else:
        subject = frozenset(_terms(q))
    if not any(term.isalpha() and term not in {"ug", "pg", "ml", "gm"} for term in subject):
        return None
    if kind in ("employer", "batch") and len(subject) < 2:
        return None
    return RecordLookup(kind, subject, " ".join((q + " " + year + " " + hint).split()), field, year)
