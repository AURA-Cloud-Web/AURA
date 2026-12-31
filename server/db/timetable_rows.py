"""Bring the classes of a term up to date without losing what students chose.

Elective choices and personal changes point at the id of a class. So a class keeps
its id when its room, time, teacher or weekday changes, a new slot of an elective
goes to everyone who takes it, and nothing that a student points at is deleted
unless the caller insists.
"""
from collections import defaultdict

from psycopg2 import sql
from psycopg2.extras import execute_values

# What makes two rows the same class, from the closest match to the widest.
_CLASS = ("year", "sem", "sec", "program", "branch", "lab_group", "course_code", "session_type")
_MATCHES = ((*_CLASS, "day_of_week", "start_time"), (*_CLASS, "day_of_week"), _CLASS)
_COURSE = ("year", "sem", "sec", "program", "branch", "course_code")


class StudentChoicesAtRisk(ValueError):
    """Classes that students chose or changed are missing from the new timetable."""


def _text(field, value) -> str:
    # Older rows have NULL where newer ones have an empty text. A time can be a text or a time.
    text = "" if value is None else str(value)
    return text[:5] if field in ("start_time", "end_time") else text


def _key(row, fields):
    return tuple(_text(field, row.get(field)) for field in fields)


def replace_rows(cur, scope: sql.Composable, params: tuple, rows: list[dict], *, retire=False, force=False) -> tuple[int, int]:
    """Make the rows in `scope`, a condition on timetable_master, equal to `rows`.

    Returns how many rows were written and how many are gone.

    Classes that are gone are deleted. With `retire` they only lose their term, so that they are no
    longer shown. Runs in the caller's transaction.
    """
    cur.execute("LOCK TABLE timetable_master IN SHARE ROW EXCLUSIVE MODE")
    cur.execute(sql.SQL("SELECT * FROM timetable_master WHERE {} ORDER BY day_of_week, start_time, id").format(scope), params)
    left = {row["id"]: dict(row) for row in cur.fetchall()}
    todo = sorted(rows, key=lambda row: (row["day_of_week"], str(row["start_time"])))
    pairs = []
    for fields in _MATCHES:
        known = defaultdict(list)
        for row in left.values():
            known[_key(row, fields)].append(row)
        unmatched = []
        for row in todo:
            same = known[_key(row, fields)]
            if same:
                old = same.pop(0)
                pairs.append((old, row))
                del left[old["id"]]
            else:
                unmatched.append(row)
        todo = unmatched

    if left and not retire and not force:
        cur.execute("""SELECT count(DISTINCT erp_id) AS students FROM (
                           SELECT erp_id FROM student_elective_selections WHERE master_id = ANY(%(ids)s::uuid[])
                           UNION ALL SELECT erp_id FROM timetable_overrides WHERE master_id = ANY(%(ids)s::uuid[])
                       ) AS pointing""", {"ids": list(left)})
        students = cur.fetchone()["students"]
        if students:
            raise StudentChoicesAtRisk(
                f"{len(left)} classes are missing from the new timetable, and {students} students chose or changed "
                "some of them. Nothing was changed. Run it again with --force to delete these classes and those choices.")

    changed = 0
    for old, row in pairs:
        different = [field for field in row if _key(old, (field,)) != _key(row, (field,))]
        if different:
            cur.execute(sql.SQL("UPDATE timetable_master SET {}, updated_at = now() WHERE id = %s").format(
                sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(field)) for field in different)),
                (*(row[field] for field in different), old["id"]))
            changed += 1

    if todo:
        fields = list(todo[0])
        new = execute_values(cur, sql.SQL("INSERT INTO timetable_master ({}) VALUES %s RETURNING *").format(
            sql.SQL(", ").join(map(sql.Identifier, fields))), [[row[field] for field in fields] for row in todo],
            page_size=len(todo), fetch=True)
        changed += len(new)
        _give_to_those_who_take_it(cur, new, [old["id"] for old, _ in pairs] + list(left))

    if left:
        if retire:
            cur.execute("UPDATE timetable_master SET semester_label = NULL WHERE id = ANY(%s::uuid[])", (list(left),))
        else:
            cur.execute("DELETE FROM timetable_master WHERE id = ANY(%s::uuid[])", (list(left),))
    return changed, len(left)


def _give_to_those_who_take_it(cur, new, earlier_ids) -> None:
    """Choosing an elective takes all its slots, so a slot that comes later belongs to the choice too."""
    if not earlier_ids:
        return
    same_course = " AND ".join(f"COALESCE(n.{field}::text, '') = COALESCE(o.{field}::text, '')" for field in _COURSE)
    cur.execute(f"""INSERT INTO student_elective_selections (erp_id, master_id)
                    SELECT DISTINCT s.erp_id, n.id
                    FROM student_elective_selections s
                    JOIN timetable_master o ON o.id = s.master_id
                    JOIN timetable_master n ON n.id = ANY(%s::uuid[]) AND {same_course}
                    WHERE s.master_id = ANY(%s::uuid[])
                    ON CONFLICT DO NOTHING""", ([row["id"] for row in new], list(earlier_ids)))
