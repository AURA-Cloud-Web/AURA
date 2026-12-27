"""Read the shorthand of a short question against one passage, without a model call.

"mohit gera tcs" names Tata Consultancy Services, and "aditi agarwal 2014 passout"
asks about a batch. The passage filter needs every word of a question in the
passage, so one such word loses the right record. A word is accepted only when this
passage spells it out or carries the field it asks for. Every other word must match.
"""
import re

from .relevance import _STOPWORDS

_WORD = re.compile(r"[A-Za-z]+")
_SMALL = frozenset("a an of and the for in on at to".split())
# Short words that are never an abbreviation.
_ORDINARY = _STOPWORDS | _SMALL | frozenset(
    "any not no but if or so has have had get got go went into out up new one two also after act all now "
    "who why did does like need want last late next year date many much some still than then there here "
    "just only per pay fee fees exam class staff under over about other same help make take ask me ka ki ke "
    "ko ne se kya hai kab kaun aur kitna kitne kitni".split()
)

# (what the question calls it, what the passage must show for it)
_FIELDS = tuple((re.compile(rf"\b(?:{asked})\b", re.I), re.compile(shown, re.I)) for asked, shown in (
    (r"pass(?:ed)?[- ]?outs?(?: in)?(?: (?:which )?year)?|passing year|which batch", r"\bAlumni Batch\b"),
    (r"(?:which )?(?:degree|course)", r"\bProgramme: "),
    (r"designation|post|position", r"\bRole: "),
    (r"packages?|ctc", r"\bsalary offered: "),
    (r"hired|recruited", r"\bstudents recruited: "),
    (r"went(?: to)?|admits|got into", r"\bStudents admitted: "),
    (r"(?:for|after) (?:masters?|b\.?tech|higher studies)", r"\bUG Higher Studies\b"),
    (r"ph\.?d", r"\bDoctoral Scholars\b"),
    (r"guides?|supervisor", r"\bAdvisor: "),
    (r"join(?:ed|ing)?(?: date)?", r"\bYear of Joining ?: "),
    (r"(?:any|some)(?:one|body)", r"\b(?:Name: |Students admitted: )"),
))


def _spelled_out(letters, visible):
    """The words in the passage whose initials are these letters, or None."""
    letters = letters.lower()
    for line in visible.splitlines():
        for part in re.split(r"[.:,;|()/]", line):
            words = _WORD.findall(part)
            for run in (words, [w for w in words if w.lower() not in _SMALL]):
                for i in range(len(run) - len(letters) + 1):
                    span = run[i:i + len(letters)]
                    if span[0].lower() in _SMALL or span[-1].lower() in _SMALL:
                        continue
                    if (all(w[0].isupper() for w in span if w.lower() not in _SMALL)
                            and "".join(w[0] for w in span).lower() == letters):
                        return " ".join(span)
    return None


def plain_wording(query, metadata):
    """The question in this passage's own words, or None when nothing was shorthand."""
    visible = "\n".join(str(metadata.get(key) or "") for key in ("title", "h1", "h2", "h3", "text"))
    text = query
    for asked, shown in _FIELDS:
        if asked.search(text) and shown.search(visible):
            text = asked.sub(" ", text)
    present = {word.lower() for word in _WORD.findall(visible)}

    def expand(match):
        word = match[0]
        if word.lower() in present or word.lower() in _ORDINARY:
            return word
        return _spelled_out(word, visible) or word

    text = " ".join(re.sub(r"\b[A-Za-z]{2,5}\b", expand, text).split())
    return text if text != " ".join(query.split()) else None
