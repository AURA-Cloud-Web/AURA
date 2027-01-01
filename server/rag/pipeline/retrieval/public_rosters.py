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


def roster_lookup(question, roster):
    match = _ASK.fullmatch(" ".join(question.split()))
    if match:
        name = match[2].casefold()
        if name in roster:
            prefix = "Who is" if match[1].casefold().startswith("who") else "Tell me about"
            return f"{prefix} {name}?", roster[name]
    return None
