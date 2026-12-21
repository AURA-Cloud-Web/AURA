"""Verify citation spans for already-indexed public documents."""

from functools import lru_cache
from pathlib import Path
import re

from pipeline.source_paths import current_source_path
from pipeline.ingestion.chunking.markdown_tables import linearized_lines, normalize_source_line

_DATA_ROOT = Path(__file__).resolve().parents[4] / "data"
_TABLE_SENTENCE = re.compile(r"^[^:]{1,150}: .+\. [^:]{1,150}: .+\.$")
_MIN_PROSE_ANCHOR_LENGTH = 40


@lru_cache(maxsize=32)
def _source_anchors(source, _modified_at, _size):
    original = source.read_text(encoding="utf-8").splitlines()
    anchors = {}
    for number, text in linearized_lines(original):
        normalized = normalize_source_line(text)
        if (
            len(normalized) >= _MIN_PROSE_ANCHOR_LENGTH
            or (_TABLE_SENTENCE.fullmatch(text) and original[number - 1].lstrip().startswith("|"))
        ):
            anchors.setdefault(normalized, []).append(number)
    return anchors


def verified_source_span(metadata, rendered_text, start, end):
    if isinstance(start, float) and start.is_integer():
        start = int(start)
    if isinstance(end, float) and end.is_integer():
        end = int(end)
    if not (type(start) is int and type(end) is int and 0 < start <= end):
        return start, end
    roles = metadata.get("authorization") or []
    if isinstance(roles, str):
        roles = [roles]
    if not isinstance(roles, (list, tuple, set)) or not any(role in ("public", "guest") for role in roles):
        return start, end
    relative = metadata.get("relative_path")
    if not isinstance(relative, str) or not relative:
        return start, end
    sentences = [
        normalize_source_line(line)
        for line in rendered_text.splitlines()
        if _TABLE_SENTENCE.fullmatch(line) or (start == end and len(line) >= _MIN_PROSE_ANCHOR_LENGTH)
    ]
    if not sentences:
        return start, end
    try:
        root = _DATA_ROOT.resolve()
        source = (root / current_source_path(relative).removeprefix("data/")).resolve()
        if source.suffix.lower() != ".md" or not source.is_relative_to(root):
            return start, end
        info = source.stat()
        if info.st_size > 1024 * 1024:
            return start, end
        anchors = _source_anchors(source, info.st_mtime_ns, info.st_size)
    except (OSError, RuntimeError, UnicodeError):
        return start, end
    for sentence in sentences:
        matches = anchors.get(sentence, [])
        if len(matches) == 1:
            start = min(start, matches[0])
            end = max(end, matches[0])
    return start, end
