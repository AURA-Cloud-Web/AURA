"""Search hints only. A roster entry grants neither access nor a safety override."""
import re

from .folder_planner import FOLDERS

_ENTRY = re.compile(
    r"^\s*(?:[-*•]|\d+[.)])\s+(?:\*\*)?([^\n:|,–—*]{3,70}?)(?:\*\*)?"
    r"(?:\s+[-–—|]|[:,]|\s*$)"
)
_ASK = re.compile(r"(who is|who's|tell me about|information about) (?:the )?(.+?)\s*[?.!]*", re.I)


def public_rosters(chunks):
    folders = {}
    for chunk in chunks:
        labels = chunk.get("authorization") or ()
        if isinstance(labels, str):
            labels = [labels]
        folder = chunk.get("cluster")
        if folder not in FOLDERS or not {"public", "guest"}.intersection(labels):
            continue
        for line in (chunk.get("text") or "").splitlines():
            match = _ENTRY.match(line)
            if not match:
                continue
            words = match[1].split()
            if 2 <= len(words) <= 5 and all(
                word[0].isupper() and word.replace("-", "").replace("'", "").isalpha()
                for word in words
            ):
                folders.setdefault(" ".join(words).casefold(), set()).add(folder)
    return {name: tuple(sorted(values)) for name, values in folders.items()}


def roster_lookup(question, roster, directory=()):
    match = _ASK.fullmatch(" ".join(question.split()))
    if match:
        name = match[2].casefold()
        if name not in roster:
            if name in directory:
                return None
            name = _unique_spelling(name, set(roster).union(directory))
        if name and name in roster:
            prefix = "Who is" if match[1].casefold().startswith("who") else "Tell me about"
            return f"{prefix} {name}?", roster[name]
    return None


# Table rows in the retrieval bundle use labelled fields. Extract only a name
# and a bounded office title, never a complete row (which can include contacts).
_TABLE = re.compile(
    r"^Name:\s*(?:(?:Mr|Ms|Mrs|Dr|Prof)\.?\s+)?"
    r"(?P<name>[^.():|,\n]{3,70}?)(?:\s+\((?P<office>[^()\n]{2,55})\))?"
    r"\.\s+(?:Role|Designation):\s*(?P<role>[^.\n|]{1,55})(?:\.|$)", re.I
)
_OFFICE = re.compile(
    r"(?:(?:student|faculty|joint|deputy|vice|assistant|general|co|club|committee|"
    r"placement|cultural|sports|technical|executive|student body government|(?-i:[A-Z]{2,8}))[ -]){0,4}"
    r"(?:conven[oe]r|president|secretary|co-?ordinator|treasurer|chairperson|representative|member|captain)"
    r"(?:, (?-i:[A-Z]{2,8}))?", re.I
)


def public_offices(chunks):
    entries = {}
    for chunk in chunks:
        if chunk.get("authorization") not in (["public"], "public", ["guest"], "guest"):
            continue
        if not chunk.get("relative_path") or chunk.get("cluster") not in FOLDERS:
            continue
        for line in (chunk.get("text") or "").splitlines():
            if not (match := _TABLE.match(line.strip())):
                continue
            name = " ".join(match["name"].split())
            role = (match["office"] or match["role"]).strip()
            if (not 2 <= len(name.split()) <= 5 or not _OFFICE.fullmatch(role)
                    or not all(w.replace("-", "").replace("'", "").isalpha() for w in name.split())):
                continue
            entries.setdefault(name.casefold(), []).append((name, role, chunk))
    return entries


def _unique_spelling(name, roster):
    from rapidfuzz.distance import DamerauLevenshtein

    words = name.split()
    if not 2 <= len(words) <= 5 or len(name) < 8 or not all(w.isalpha() for w in words):
        return None
    found = None
    for candidate in roster:
        if len(candidate) < 8 or abs(len(name) - len(candidate)) > 1:
            continue
        parts = candidate.split()
        if len(parts) != len(words):
            continue
        changed = [(a, b) for a, b in zip(words, parts) if a != b]
        if len(changed) != 1:
            continue
        a, b = changed[0]
        if min(len(a), len(b)) < 4 or DamerauLevenshtein.distance(a, b, score_cutoff=1) != 1:
            continue
        if found is not None:
            return None
        found = candidate
    return found


def office_answer(question, roster, offices, scope=None):
    """A narrow, cited response for approved public identity questions only."""
    lookup = roster_lookup(question, roster)
    if not lookup:
        return None
    key = _ASK.fullmatch(lookup[0])[2].casefold()
    records = offices.get(key, ())
    for name, role, chunk in records:
        if scope is not None and not scope.document_is_eligible(chunk):
            continue
        if chunk.get("authorization") not in (["public"], "public", ["guest"], "guest"):
            continue
        source = {"path": chunk["relative_path"],
                  **{k: chunk.get(k) for k in ("title", "url", "start_line", "end_line", "cluster")}}
        exact = _ASK.fullmatch(" ".join(question.split()))[2].casefold() == key
        subject = f"The university lists **{name}**" if exact else f"If you mean **{name}**, the university lists them"
        return {"answer": f"{subject} as **{role}** [1].",
                "sources": [source], "is_personal_data": False}
    return None
