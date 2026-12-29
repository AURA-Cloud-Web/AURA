"""Price independent meal alternatives from accessible fixed-price menu rows."""
import re
from decimal import Decimal

_NUMBER = r"\d{1,5}(?:\.\d{1,2})?"
_AMOUNT = re.compile(rf"(?:₹|\brs\.?|\binr|\brupees?)\s*({_NUMBER})(?!\d)|\b({_NUMBER})\s*rupees?\b")
_COUNTS = "one two three four five six seven eight nine ten".split()
_MAIN = re.compile(r"\b(thali|dosa|uttapam|idli|pulao|biryani|khichdi|pav bhaji|paratha|"
                   r"sandwich|burger|noodles|pasta|pizza|wrap|roll|poha|pauva|rice|dabeli|vadapav)\b", re.I)
_DRINK = re.compile(r"\b(tea|coffee|lassi|buttermilk|chaas|juices?|milk shake|lemonade|nimbu pani)\b", re.I)


def meal_request(query):
    text = " ".join(query.lower().split())
    if not re.search(r"\b(?:combos?|combinations?|meal options?|meal ideas?)\b", text):
        return None
    if (not re.search(r"\b(?:meals?|food|eat|canteen|cafeteria|menu)\b", text)
            or re.search(r"(?<!no )\bmore than\b|\b(?:over|at least)\b", text)):
        return None
    amounts = list(_AMOUNT.finditer(text))
    if len(amounts) != 1:
        return None
    amount, = amounts
    rest = text[:amount.start()] + " " + text[amount.end():]
    # Don't silently ignore dietary, vendor, group or shared-budget constraints.
    words = re.findall(r"\w+", rest)
    counts = [word for word in words if word in _COUNTS or word.isdecimal()]
    allowed = set(("i ve have got my me a an can could you what are the to spend on campus at in dau with "
                   "suggest recommend give list show find get for different distinct some possible please "
                   "meal meals food eat canteen cafeteria menu combo combos combination combinations ideas options "
                   "under below less than up within budget of each per max maximum no more and drink beverage").split())
    if len(counts) > 1 or set(words) - allowed - set(counts) or re.search(r"[-+>,.]\d", rest) or re.search(r"[-+>]\s*(?:₹|rs|inr)", text):
        return None
    count = counts[0] if counts else "three"
    if count not in _COUNTS and count not in {str(i) for i in range(1, 11)}:
        return None
    limit = Decimal(amount[1] or amount[2])
    strict = bool(re.search(r"\b(?:under|below|less than)\b", text))
    return limit, strict, _COUNTS.index(count) + 1 if count in _COUNTS else int(count)


def meal_answer(request, rows):
    limit, strict, count = request
    items, conflicts = {}, set()
    for row in rows:
        key = row.label.casefold()
        if key in items and items[key].value != row.value:
            conflicts.add(key)
        items[key] = row
    mains, drinks = [], []
    for key, row in items.items():
        if key in conflicts or row.value <= 0 or row.value >= limit:
            continue
        if re.search(r"\b(?:extra|add-on|additional)\b", key):
            continue
        if match := _MAIN.search(key):
            mains.append((match[1], row))
        elif _DRINK.search(key):
            drinks.append(row)
    choices, used, categories = [], set(), set()
    # First vary the main dish family. Then allow different items in one family.
    for distinct in (True, False):
        for family, main in mains:
            if main.label in used or (distinct and family in categories):
                continue
            affordable = [d for d in drinks if main.value + d.value < limit or
                          (not strict and main.value + d.value == limit)]
            if not affordable:
                continue
            drink = min(affordable, key=lambda d: (d.label in used, len(d.label), d.value))
            choices.append((main, drink))
            used.update((main.label, drink.label))
            categories.add(family)
            if len(choices) == count:
                break
        if len(choices) == count:
            break
    if not choices:
        return None
    lines = [f"Choose one of these campus meals ({'under' if strict else 'up to'} ₹{limit} each)."]
    sources = {}
    for i, (main, drink) in enumerate(choices, 1):
        lines.append(f"{i}. {main.label} (₹{main.value}) + {drink.label} (₹{drink.value}) "
                     f"= **₹{main.value + drink.value}**")
        for item in (main, drink):
            m = item.meta
            key = (m["relative_path"], m.get("start_line"), m.get("end_line"))
            sources[key] = {**{k: m.get(k) for k in ("title", "cluster", "authorization", "start_line", "end_line")},
                            "path": key[0], "file": key[0]}
    if len(choices) < count:
        lines.append(f"I could verify only {len(choices)} distinct combinations at listed prices.")
    return {"answer": "\n".join(lines), "sources": list(sources.values())}
