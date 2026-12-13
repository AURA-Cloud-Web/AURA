"""Seed the Campus Pulse lookup catalogue. Run with PYTHONPATH=server:server/rag."""
import json
import re
from pathlib import Path

from db.connection import get_conn
from pipeline.campus_pulse.entities import normalize
from pipeline.retrieval.artifacts import artifact_dir, require_bundle

DATA = Path(__file__).resolve().parents[3] / "data"
COURSE = r"[A-Z]{2,4}\s?\d{3,4}[A-Z]?"


def faculty_aliases(display):
    name = normalize(re.split(r"[<(\[]|\S+@\S+", display)[0])
    name = name.removeprefix("dr ").removeprefix("prof ")
    if not re.fullmatch(r"[^\W\d_]+(?: [^\W\d_]+){1,4}", name) or name in {"not specified", "not stated"}:
        return []
    first = name.split()[0]
    return [name, "professor " + name, first + " sir", first + " ma am"]


def catalogue(data=DATA, index_path=None):
    entries = {}

    def add(category, slug, title, aliases=(), code=None):
        row = entries.setdefault(f"{category}:{slug}", [category, code, title, set()])
        row[3].update(normalize(a) for a in (title, code or "", *aliases) if a)

    academics = data / "academics"
    course_policies = (academics / "course policies").rglob("*.md")
    for path in sorted([*course_policies, *academics.glob("course_policy_*.md")]):
        content = path.read_text(encoding="utf-8")
        match = re.search(r'^course_code:\s*["\']?(' + COURSE + r')\b', content, re.M)
        if not match:
            continue
        code = match[1].replace(" ", "")
        title = re.search(r"^#\s+" + COURSE + r"\s*[:–—-]\s*(.+)", content, re.M)
        name = title[1].strip() if title else code
        instructor = re.search(r"\|\s*\*\*Instructor(?:\(s\)|s)?\*\*\s*\|([^|\n]+)", content, re.I)
        aliases = re.split(r",|;|\s+and\s+", instructor[1]) if instructor else []
        aliases = [alias for display in aliases for alias in faculty_aliases(display)]
        add("course", code, name, aliases, code)
    initials = {}
    abbreviations = data / "faculty/faculty_name_abbreviations_raw.txt"
    if abbreviations.is_file():
        for line in abbreviations.read_text(encoding="utf-8").splitlines():
            entry = re.match(r"^\s*(.+?)\s*\(([A-Za-z0-9]+)\)", line)
            if entry:
                initials[entry[2].upper()] = entry[1].strip()

    tables = {path: path.read_text(encoding="utf-8").splitlines()
              for path in sorted((academics / "timetable").glob("*.md"))}
    faculty_table = academics / "timetable/Faculty_Timetable_Autumn2026-27.md"
    for line in tables.get(faculty_table, ()):
        entry = re.fullmatch(r"##\s+(.+?)\s+\(([A-Za-z0-9]+)\)", line)
        if entry:
            initials.setdefault(entry[2].upper(), entry[1])
    # A faculty name is a separate review subject, never a course average.
    # Use a stable name key rather than initials that can be reassigned.
    for display in initials.values():
        aliases = faculty_aliases(display)
        if not aliases or aliases[0] == "visiting faculty":
            continue
        name = aliases[0]
        slug = name.replace(" ", "-")
        if len(slug) <= 54:
            add("professor", slug, display, [name, "prof " + name, "professor " + name, "dr " + name])
    for lines in tables.values():
        for line in lines:
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if len(cells) != 5 or not re.fullmatch(r"Monday|Tuesday|Wednesday|Thursday|Friday|Saturday", cells[0]):
                continue
            match = re.fullmatch(rf"({COURSE})(?:\s*\(.*?\))?(?:\s*[—–-]\s*(.+))?", cells[2])
            if not match:
                continue
            code = match[1].replace(" ", "")
            name = match[2] or code
            faculty = re.fullmatch(r"(.+?)\s+\(([A-Za-z0-9]+)\)", cells[3])
            display = faculty[1] if faculty else initials.get(cells[3].strip("()").upper(), cells[3])
            add("course", code, name, faculty_aliases(display), code)
            if entries["course:" + code][2] == code:
                entries["course:" + code][2] = name

    food_path = next(
        (p for p in (data / "infrastructure/food_court_v2.md", data / "infrastructure/food_court.md") if p.exists()),
        None,
    )
    if food_path is not None:
        food = food_path.read_text(encoding="utf-8")
        for title in re.findall(r"^\| (Food Court \d+|Amul Outlet) \|", food, re.M):
            add("food", normalize(title).replace(" ", "-"), title)
    add("food", "canteen", "Campus canteen", ["canteen", "cafeteria", "mess"])
    add("food", "night-canteen", "Night canteen")
    # Vendor list numbers are not food court IDs. Import only top-level
    # business names, never the contact lines or menu prices below them.
    for path in sorted((data / "student_faculty").glob("cafeteria_management_committee*.md")):
        for section in re.split(r"^##\s+", path.read_text(encoding="utf-8"), flags=re.M):
            if not section.casefold().startswith("canteen vendors"):
                continue
            for title in re.findall(r"^\d+\. +([^\n]+)$", section, re.M):
                title = title.strip()
                if not re.fullmatch(r"[^\W\d_][^\d\n:@|]{0,50}", title):
                    continue
                slug = normalize(title).replace(" ", "-")
                add("food", "vendor-" + slug, title, [slug.replace("-", "")])
    halls_path = next(
        (p for p in (data / "infrastructure/halls_of_residence_v2.md", data / "infrastructure/halls_of_residence.md") if p.exists()),
        None,
    )
    if halls_path is not None:
        halls = halls_path.read_text(encoding="utf-8")
        for listing in re.findall(r"\d+ wings: ([^|(~]+)", halls):
            span = re.search(r"([A-Z]) to ([A-Z])", listing)
            letters = ([chr(i) for i in range(ord(span[1]), ord(span[2]) + 1)] if span
                       else re.findall(r"\b[A-Z]\b", listing))
            for letter in letters:
                add("hostel", "wing-" + letter.lower(), "Wing " + letter, ["Hall " + letter, "Hostel " + letter])
    # Only associate a faculty alias from the ingestion index when the same
    # chunk identifies exactly one course and that course is in the catalogue.
    if index_path and index_path.is_file():
        index = json.loads(index_path.read_text(encoding="utf-8"))
        by_chunk = {}
        for code, chunks in index.get("course_code", {}).items():
            for chunk in chunks:
                by_chunk.setdefault(chunk, set()).add(code)
        for name, chunks in index.get("faculty_name", {}).items():
            for chunk in chunks:
                codes = by_chunk.get(chunk, set())
                if len(codes) == 1:
                    row = entries.get("course:" + next(iter(codes)))
                    if row:
                        row[3].update(faculty_aliases(name))
    # Drop ambiguous first-name aliases ("<first> sir" / "<first> ma am") when
    # multiple courses share the same alias so Campus Pulse matches stay unique.
    alias_counts = {}
    for row in entries.values():
        if row[0] == "course":
            for alias in row[3]:
                if alias.endswith((" sir", " ma am")):
                    alias_counts[alias] = alias_counts.get(alias, 0) + 1
    ambiguous = {a for a, n in alias_counts.items() if n > 1}
    if ambiguous:
        for row in entries.values():
            if row[0] == "course":
                row[3] -= ambiguous
    add("tip", "campus", "Campus tips", ["campus", "campus tip"])
    return entries


def seed():
    index = artifact_dir() / "entity_index.json"
    if index.exists():
        require_bundle()
    entries = catalogue(index_path=index)
    with get_conn() as conn, conn.cursor() as cur:
        for entity_id, (category, code, title, aliases) in entries.items():
            cur.execute("""INSERT INTO campus_entities(entity_id,category,code,title,aliases)
                           VALUES (%s,%s,%s,%s,%s) ON CONFLICT(entity_id) DO UPDATE
                           SET code=excluded.code,title=excluded.title,aliases=excluded.aliases""",
                        (entity_id, category, code, title, sorted(aliases)))
    return len(entries)


if __name__ == "__main__":
    print(f"Seeded {seed()} Campus Pulse entities.")
