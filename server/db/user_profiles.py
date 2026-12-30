"""What someone told AURA about themselves, the same on all their devices."""
from psycopg2.extras import Json

from db.connection import as_person, get_conn


def load(subject: str) -> dict | None:
    with as_person(subject.lower()), get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT profile FROM user_profiles WHERE subject = %s", (subject.lower(),))
        row = cur.fetchone()
    return row["profile"] if row else None


def save(subject: str, profile: dict, only_first: bool = False) -> dict:
    """Return the profile that is stored afterwards. `only_first` leaves an earlier one alone."""
    subject = subject.lower()
    with as_person(subject), get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO user_profiles(subject, profile) VALUES (%s, %s) ON CONFLICT (subject) DO "
            + ("NOTHING" if only_first else "UPDATE SET profile = excluded.profile, updated_at = now()"),
            (subject, Json(profile)))
        cur.execute("SELECT profile FROM user_profiles WHERE subject = %s", (subject,))
        return cur.fetchone()["profile"]
