"""Deterministic, clause-local action and evidence extraction."""
from __future__ import annotations

import re

from .offset_mapper import raw_span
from .schemas import ActionConstraint, OffsetMap

_ACTIONS = {
    "cancel": r"cancel|cancell?ed|કૅન્સલ|कैंसल|取消|रद्द|રદ",
    "delete": r"delete|remove|હટાવ|हटाओ",
    "add": r"add(?!\s*[-–/]\s*drop\b)|create|schedule|book|જોડ|ઉમેર",
    "move": r"move|shift|reschedule|change|બદલો|बदल",
    "confirm": r"confirm|approve|yes|हाँ|હા",
    "reject": r"reject|deny|no|नकार|अस्वीकार",
    "sync": r"sync|synchroni[sz]e",
    "show": r"show|display|list|બતાવો|दिखाओ",
    "tell": r"tell|give|provide|બતાવ|बताओ",
    "exclude": r"exclude|excluding|omit|without",
    "restrict": r"limit|restrict",
    "require": r"require|requires|need|needs",
}
_ACTION_REGEX = {key: re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.I) for key, pattern in _ACTIONS.items()}
_NEGATION = re.compile(
    r"\b(?:do\s+not|don['’]t|dont|never|not|no|cannot|can['’]t|without)\b"
    r"|ન\s*(?:કરો|કરશો)|नहीं|मत|नहि|નહીં|નહિ|નથી|\b(?:mat|nahin|nahi|na)\s+(?:karo|karो|karna|karશો|karsho)\b",
    re.I,
)
_POST_NEGATION = re.compile(
    r"\b(?:not|no|never)\b|मत\s*(?:करें|करो|करना)?|नहीं\s*(?:करें|करो|करना)?"
    r"|ન\s*(?:કરો|કરશો)|નહીં\s*(?:કરો|કરશો)?|ના\s*(?:કરો|કરશો)?|\b(?:mat|na|nahi|nahin)\s+(?:karo|karna|karsho)\b",
    re.I,
)
_UNCERTAIN = re.compile(r"\b(?:maybe|perhaps|possibly|might|could|not sure|if possible)\b|शायद|કદાચ", re.I)
_CONDITION = re.compile(r"\b(?:only\s+if|if|unless|provided\s+that)\b[^,;.!?]*", re.I)
_RESTRICTION = re.compile(r"\b(?:only(?!\s+if)|just|excluding|exclude|except|without|fewer\s+than|less\s+than|at\s+least|at\s+most|no\s+more\s+than)\b[^,;!?]*", re.I)
_QUOTED = re.compile(r"(?:(\").*?\1|(?<![A-Za-z0-9])'(?!s\b).*?(?<![A-Za-z0-9])'(?![A-Za-z0-9])|“.*?”|‘.*?’)", re.S)
_REPORTED = re.compile(r"\b(?:said|says|told|reported|wrote|emailed|according\s+to)\b", re.I)
# Contrastive and additive coordinators create local scopes. Sentence-ending
# punctuation remains a boundary too.
_CLAUSE = re.compile(r"[^;!?\n]+?(?:[;!?\n]|(?<!Dr)(?<!Prof)(?<!Mr)(?<!Mrs)(?<!Ms)(?<!B)(?<!Tech)(?<!S)(?<!K)\.(?!\d)|$)", re.I)
_SPLIT = re.compile(r",\s*(?=(?:but|and|while|whereas|excluding|exclude|tell|show|give)\b)|\band\s+(?=(?:show|tell|give|add|create|schedule|book|move|shift|reschedule|change|cancel|delete|remove|sync|connect|disconnect)\b)|\b(?:but|whereas|excluding)\b", re.I)


def _raw_text(raw: str | None, offsets: OffsetMap, start: int, end: int) -> str:
    a, b = raw_span(offsets, start, end)
    return raw[a:b] if raw is not None else ""


def _segments(text: str, base: int):
    for sentence in _CLAUSE.finditer(text):
        sent = sentence.group(0)
        cuts = [0]
        cuts.extend(m.start() for m in _SPLIT.finditer(sent))
        cuts.append(len(sent))
        for i in range(len(cuts) - 1):
            a, b = cuts[i], cuts[i + 1]
            seg = sent[a:b]
            left = len(seg) - len(seg.lstrip())
            right = len(seg.rstrip())
            if right > left:
                yield base + sentence.start() + a + left, base + sentence.start() + a + right, seg[left:right]


def extract_constraints(model_text: str, offsets: OffsetMap, raw: str | None = None) -> tuple[tuple[ActionConstraint, ...], tuple[str, ...]]:
    constraints: list[ActionConstraint] = []
    ambiguities: set[str] = set()
    prior_action: str | None = None
    for start, end, text in _segments(model_text, 0):
        action_match = None
        action = None
        for name, pattern in _ACTION_REGEX.items():
            candidate = pattern.search(text)
            if candidate and (action_match is None or candidate.start() < action_match.start()):
                action_match, action = candidate, name
        inherited = action_match is None and prior_action is not None and re.match(r"(?:but|and|whereas)\s+not\b", text, re.I)
        if inherited:
            # A coordinated ``but not <target>`` inherits the preceding verb,
            # while negation applies only to this target.
            target = re.sub(r"^(?:but|and|whereas)\s+not\s+", "", text, flags=re.I).strip(" ,.:;!?")
            a, b = raw_span(offsets, start, end)
            constraints.append(ActionConstraint(a, b, prior_action, target, "negated", _raw_text(raw, offsets, start, end) or text.strip()))
            continue
        if not action_match:
            continue
        quote = _QUOTED.search(text)
        if quote and quote.start() <= action_match.start() < quote.end():
            ambiguities.add("action_appears_in_quoted_text")
            continue
        if _REPORTED.search(text[:action_match.start()]):
            ambiguities.add("action_appears_in_reported_speech")
            continue
        prior_action = action
        # Intent marker words such as "only" can themselves be the action;
        # retain a useful target from the text that precedes them.
        after = text[action_match.end():]
        before = text[:action_match.start()]
        # Keep the action affirmative for the first target and scope the
        # trailing negation to the second target: "delete A, not B".
        contrast = re.search(r",\s*(?:but\s+)?not\s+(.+?)\s*$", after, re.I)
        if contrast and contrast.group(1).strip(" .!?;,"):
            affirmed_target = after[:contrast.start()].strip(" \t,.:;!?\n")
            negated_target = contrast.group(1).strip(" \t,.:;!?\n")
            a, b = raw_span(offsets, start, end)
            evidence = _raw_text(raw, offsets, start, end) or text.strip()
            constraints.append(ActionConstraint(a, b, action, affirmed_target, "affirmed", evidence))
            constraints.append(ActionConstraint(a, b, action, negated_target, "negated", evidence))
            prior_action = action
            continue
        cond = tuple(m.group(0).strip(" \t,.:;!?") for m in _CONDITION.finditer(text))
        restrictions = tuple(m.group(0).strip(" \t,.:;!?") for m in _RESTRICTION.finditer(text))
        target_text = after
        if cond:
            first_condition = _CONDITION.search(target_text)
            if first_condition:
                target_text = target_text[:first_condition.start()]
        negated = bool(_NEGATION.search(before[-80:]) or _POST_NEGATION.search(after[:80]))
        if negated and _POST_NEGATION.search(after[:80]) and before.strip(" \t,.:;!?\n"):
            target_text = before
        target = (target_text.strip(" \t,.:;!?\n") or before.strip(" \t,.:;!?\n"))
        uncertain = bool(_UNCERTAIN.search(text))
        polarity = "uncertain" if uncertain else ("negated" if negated else "affirmed")
        a, b = raw_span(offsets, start, end)
        evidence = _raw_text(raw, offsets, start, end) or text.strip()
        constraints.append(ActionConstraint(a, b, action, target, polarity, evidence,
                                            conditions=cond, restrictions=restrictions))
        if uncertain:
            ambiguities.add("uncertain_action_polarity")
        if cond:
            ambiguities.add("conditional_action_scope")
    return tuple(constraints), tuple(sorted(ambiguities))
