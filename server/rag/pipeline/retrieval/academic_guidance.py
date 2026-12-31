"""Bounded academic guidance for standalone questions with structured evidence."""
import os
import re

from .rbac import get_allowed_roles

# DAU has no single minimum. The B.Tech policies let each instructor require "80% or
# less", and many course policies say 70%, so a sum without a target shows both.
USUAL_ATTENDANCE_PERCENTS = (70, 80)
# Finds that rule whatever words the question uses.
ATTENDANCE_RULE_SEARCH = "instructor may make attendance in lectures compulsory 80% or less award F grade"
_POLICY = re.compile(
    r"(?:what(?: is|'s| are) |tell me |explain )?(?:the )?(?:dau |general |minimum |required |student )*"
    r"attendance(?: percentage)?(?: policy| rules?| requirements?| required| needed| minimum)?(?: at dau)?"
)
_RATIO = re.compile(r"\b(\d{1,5})\s*(?:/|out of|of)\s*(\d{1,5})\b")
_TARGET = re.compile(r"\b(\d{1,3})\s*(?:%|percent\b)")


def attendance_policy(query):
    """True for a question about the rule itself, which the documents answer."""
    return bool(_POLICY.fullmatch(" ".join(query.lower().split()).rstrip("?.!")))


def attendance_request(query):
    """True for the rule and for the sum. Both are public questions, not a student's record."""
    return attendance_policy(query) or attendance_answer(query) is not None


def _classes_needed(attended, total, target):
    needed = max(0, -(-(target * total - 100 * attended) // (100 - target)))
    if not needed:
        return f"You already meet the {target}% target."
    noun = "class" if needed == 1 else "classes"
    return (f"Attend the next **{needed} {noun}** to reach at least {target}%. "
            f"That gives you {attended + needed}/{total + needed} "
            f"({100 * (attended + needed) / (total + needed):.2f}%).")


def attendance_answer(query):
    """How many more classes a student needs, from the numbers in the question."""
    q = " ".join(query.lower().split()).rstrip("?.!")
    ratio = _RATIO.search(q)
    if not ratio or re.search(r"\d\.\d|[-+]\d", q) or not re.search(r"\b(?:attend|attended|attendance)\b", q):
        return None
    # Don't infer a denominator for missed classes or apply a general target
    # to an identified course, a multi-part question or a different operation.
    rest = _TARGET.sub("", _RATIO.sub("", q, count=1), count=1)
    allowed = set(
        "i have had attended attend attending attendance lectures lecture classes class sessions session "
        "my is at in currently so far how many much more extra additional consecutive next do must should "
        "will need needed to reach meet maintain get achieve bring up target required requirement requirements "
        "minimum the a an for of if least and what percentage please calculate can be it now has been total "
        "out held conducted compulsory mandatory criteria policy".split())
    if (re.search(r"[^a-z ,.?!]", rest) or set(re.findall(r"[a-z]+", rest)) - allowed
            or not re.search(r"how many|how much|need|reach|meet|maintain|minimum|required", q)):
        return None
    attended, total = map(int, ratio.groups())
    explicit = _TARGET.search(q)
    target = int(explicit[1]) if explicit else USUAL_ATTENDANCE_PERCENTS[0]
    if explicit and explicit.start() < ratio.start() and "target" not in q and "required" not in q:
        return None
    if not total or attended > total or not 0 < target < 100:
        return None
    intro = f"You attended {attended}/{total} classes ({100 * attended / total:.2f}%)."
    if explicit:
        return {"answer": f"{intro} {_classes_needed(attended, total, target)}", "sources": []}
    options = "\n".join(f"- {_classes_needed(attended, total, percent)}" for percent in USUAL_ATTENDANCE_PERCENTS)
    return {"answer": f"{intro}\n\n{options}\n\nEach instructor sets the minimum for their course, and falling short "
                      "can mean an F grade. The course policy says which one applies to you.", "sources": []}


_ROW = re.compile(r"^Course code: ([A-Z]+\d+[A-Z]?)\. Course: (.+?)\. Category: (.+?)\. Instructor", re.M)
_SLOT = re.compile(r"data/academics/timetable/(winter|autumn)/(\d{4}-\d{2})/Slot_\d+\.md")
# Expand domain terms, never specific course codes or answers.
_TOPICS = {
    "artificial intelligence": ("ai", "genai", "machine learning", "deep learning", "reinforcement learning"),
    "machine learning": ("ml", "deep learning", "reinforcement learning", "neural networks"),
    "natural language processing": ("nlp",),
    "computer vision": ("cv",),
    "cybersecurity": ("cyber security", "information security", "network security"),
}


def elective_topics(query):
    q = query.lower()
    if (not re.search(r"\belectives?\b", q)
            or not re.search(r"\b(?:choose|recommend\w*|suggest\w*|take|career|pick|interested)\b", q)
            or re.search(r"\d|\b(?:my|registered|eligible|credits?|prerequisites?|instead|avoid|except|"
                         r"without|not|semester|sem|winter|autumn|compare|versus|only)\b", q)):
        return set()
    terms = set(re.findall(r"[a-z]+", q)) - set(
        "which what should could can would i you want to pursue a an the for in on electives elective "
        "choose take pick recommend suggest career interested and or am are is best good courses course "
        "please me if of with as become related some do like focus study".split())
    return {word for word in terms if len(word) >= 2}


def recommend_electives(query, chunks, ctx):
    terms = elective_topics(query)
    if not terms:
        return None
    role = ctx.effective_role if ctx else "public"
    scope = getattr(ctx, "academic_scope", None)
    roles = set(get_allowed_roles(role)) if role != "student" or scope else {"public"}
    term = os.getenv("CURRENT_SEMESTER_LABEL", "").strip()
    phrases = set()
    for topic, synonyms in _TOPICS.items():
        if set(topic.split()) <= terms or synonyms[0] in terms:
            phrases.update((topic, *synonyms))
    matches = {}
    for meta in chunks:
        slot = _SLOT.fullmatch(meta.get("relative_path") or "")
        if not slot:
            continue
        label = f"{slot[1].title()} {slot[2]}"
        if term and label.lower() != term.lower():
            continue
        labels = meta.get("authorization") or []
        if not roles.intersection([labels] if isinstance(labels, str) else labels):
            continue
        if scope is not None and not scope.document_is_eligible(meta):
            continue
        for code, title, category in _ROW.findall(meta.get("text") or ""):
            if "elective" not in category.lower():
                continue
            words = set(re.findall(r"[a-z]+", title.lower()))
            overlap = terms & words
            if not (any(set(p.split()) <= words for p in phrases) or
                    len(overlap) >= min(2, len(terms))):
                continue
            score = (len(overlap), -len(words))
            matches.setdefault((label, code), (score, title, meta))
    if not matches:
        return None
    latest = max((label for label, _ in matches), key=lambda s: s.split()[::-1])
    ranked = sorted((key for key in matches if key[0] == latest),
                    key=lambda key: matches[key][0], reverse=True)
    lines = [f"Based on the **{latest}** elective listings, I’d consider these options:"]
    sources = []
    cited = set()
    for key in ranked[:5]:
        _, title, meta = matches[key]
        lines.append(f"- **{key[1]} — {title}**")
        source_key = (meta["relative_path"], meta.get("start_line"), meta.get("end_line"))
        if source_key in cited:
            continue
        cited.add(source_key)
        sources.append({**{k: meta.get(k) for k in ("title", "cluster", "start_line", "end_line", "authorization")},
                        "file": meta["relative_path"], "path": meta["relative_path"]})
    lines.append("\nThese are topic matches. Check your programme, semester and prerequisites before registering.")
    return {"answer": "\n".join(lines), "sources": sources}
