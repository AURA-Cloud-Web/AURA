"""Conservative catalogue-based alias candidates; ambiguous aliases are never chosen."""
import re
from .offset_mapper import raw_span
from .schemas import AliasCandidate

DEFAULT_ALIASES = {
    "Dhirubhai Ambani University": ("Dhirubhai Ambani University", "DAU"),
    "Dhirubhai Ambani Institute of Information and Communication Technology": (
        "DA-IICT", "DAIICT", "Dhirubhai Ambani Institute of Information and Communication Technology"),
}


class AliasResolver:
    def __init__(self, catalog: dict[str, tuple[str, ...]] | None = None):
        self.catalog = catalog or DEFAULT_ALIASES

    def resolve(self, text: str, offsets=None) -> tuple[AliasCandidate, ...]:
        found: dict[tuple[int, int], tuple[str, set[str]]] = {}
        for canonical, aliases in self.catalog.items():
            for alias in aliases:
                for m in re.finditer(rf"(?<!\w){re.escape(alias)}(?!\w)", text, re.I):
                    start, end = raw_span(offsets, m.start(), m.end()) if offsets else (m.start(), m.end())
                    key = (start, end)
                    surface, options = found.setdefault(key, (m.group(0), set()))
                    options.add(canonical)
        hits = []
        for (start, end), (surface, options) in found.items():
            if len(options) == 1:
                hits.append(AliasCandidate(start, end, surface, next(iter(options)), "institution"))
            else:
                hits.append(AliasCandidate(start, end, surface, "", "institution", "ambiguous", tuple(sorted(options))))
        return tuple(sorted(hits, key=lambda h: (h.start, h.end)))
