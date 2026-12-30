"""Resolve simple price questions across a menu's vendor directory and item rows."""
import re

from .comparisons import _authorized_chunks, _facts, _render
from .record_evidence import _item_matches, record_lookup


def menu_price_request(query):
    if not query or len(query) > 160:
        return None
    text = " ".join(query.casefold().split()).rstrip("?.!")
    if not re.search(r"\b(?:prices?|cost|rate|how much)\b", text):
        return None
    if re.search(r"[^\w '+’-]|\b(?:my|your|its|it|this|that|they|their|and|or|compare|cheapest|only|per|each)\b", text):
        return None
    subject, *venue = re.split(r"\s+(?:at|from|in)\s+", text)
    if len(venue) > 1:
        return None
    subject = re.sub(r"\bprices\b", "price", subject)
    if not re.fullmatch(r"(?:(?:what is |what's |what are )?(?:the )?(?:price|cost|rate) (?:of |for )?.+"
                        r"|how much is .+|how much does .+ cost|.+ (?:price|cost|rate))", subject):
        return None
    lookup = record_lookup(subject)
    if not lookup or lookup.kind != "price":
        return None
    name = venue[0] if venue else ""
    return lookup.subject, name.removeprefix("the ").removesuffix(" canteen")


def _key(name):
    return re.sub(r"[\s'’-]", "", name.casefold())


def menu_price_answer(request, chunks, ctx):
    subject, venue = request
    # A directory links a vendor to a document, never to every price in it.
    vendors = {}
    if venue:
        directories = (m for m in chunks if re.search(r"\bvendors?\b", m.get("h2") or "", re.I))
        for meta in _authorized_chunks(directories, ctx, ""):
            for name in re.findall(r"^\s*\d+[.)]\s+([^\n]+)", meta["text"], re.M):
                if _key(name) == _key(venue):
                    vendors[meta["relative_path"]] = name.strip()

    shared, specific = {}, {}
    for row in _facts(chunks, ctx, "price", None, None):
        path = row.meta["relative_path"]
        if not _item_matches(subject, row.label):
            continue
        heading = row.meta.get("h3") or row.meta.get("h2") or ""
        counter = re.match(r"(.+?)\s+(?:counter|canteen|stall|shop)\b", heading, re.I)
        if counter:
            if venue and _key(counter[1]) != _key(venue):
                continue
            if venue:
                vendors[path] = counter[1]
            else:
                row.label += f" ({heading})"
            target = specific if venue else shared
        else:
            if venue and path not in vendors:
                continue
            target = shared
        target[row.label, row.value] = row

    rows = list((specific or shared).values())
    if not rows or len({r.label.casefold() for r in rows}) != len(rows):
        return None
    result = _render(rows, "price", "", set(), None)
    if venue:
        name = vendors[rows[0].meta["relative_path"]]
        note = (f"**{name} counter prices**" if specific else
                f"The cafeteria lists **{name}** as a vendor. These are shared menu prices. "
                "The list doesn't confirm this vendor's prices or availability.")
        result["answer"] = note + "\n\n" + result["answer"]
    return result
