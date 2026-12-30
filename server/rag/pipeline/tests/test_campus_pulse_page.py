"""The Campus Pulse page: who may use it, what it shows, and how a review is posted."""
import uuid
from types import SimpleNamespace as NS

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import Identity, require_identity
from api.routes.pulse_routes import router
from pipeline.campus_pulse import board, entities, nodes, store

from .test_campus_pulse_chat import services  # noqa: F401  (needs PULSE_TEST_* to run)

STUDENT = Identity("S1", "student", email="one@dau.ac.in")


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "true")
    monkeypatch.setenv("INTERNAL_RESOLVE_SECRET", "test-secret")
    app = FastAPI()
    app.include_router(router)
    who = NS(identity=STUDENT)
    app.dependency_overrides[require_identity] = lambda: who.identity
    client = TestClient(app)
    client.who = who
    return client


def model_says(monkeypatch, **changes):
    seen = []

    def extract(model, message, entity, category, action):
        seen.append(message)
        return {"clean_summary": "The labs helped with the project.", "overall_rating": 1, "metrics": {},
                "teaching_only": True, **changes}
    monkeypatch.setattr(nodes, "extract", extract)
    return seen


@pytest.fixture
def one_course(monkeypatch):
    """A course and a Redis stand-in, for the checks that come before anything is stored."""
    counts = {}
    course = {"entity_id": "course:IT314", "category": "course", "code": "IT314",
              "title": "Software Engineering", "aliases": ["it314"]}
    monkeypatch.setattr(entities, "query", lambda sql, params=(): [course] if "aliases FROM" in sql else [])

    def incr(key):
        counts[key] = counts.get(key, 0) + 1
        return counts[key]
    monkeypatch.setattr(store, "redis_client", lambda: NS(incr=incr, expire=lambda *a: None, delete=lambda *a: None))
    kept = {}
    monkeypatch.setattr(store, "save", lambda key, draft: kept.update({key: {**draft, "id": str(uuid.uuid4())}}) or True)
    monkeypatch.setattr(store, "pending", kept.get)
    return kept


def test_only_dau_students_while_it_is_on(api, monkeypatch):
    for identity in (Identity("F1", "faculty", email="prof@dau.ac.in"), Identity("G", "guest"),
                     Identity("S2", "student", email="someone@example.org")):
        api.who.identity = identity
        assert api.get("/pulse").status_code == 403
        assert api.post(f"/pulse/drafts/{uuid.uuid4()}/publish").status_code == 403
    api.who.identity = STUDENT
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    assert api.get("/pulse").status_code == 404


def test_draft_keeps_the_picked_rating_and_no_name(api, one_course, monkeypatch):
    asked = model_says(monkeypatch)
    res = api.post("/pulse/drafts", json={"subject": "course:IT314", "rating": 4, "text": "Labs helped a lot."})
    assert res.status_code == 200 and res.json()["rating"] == 4
    assert res.json()["body"] == "The labs helped with the project."
    assert asked == ["Software Engineering, 4/5: Labs helped a lot."]
    assert "one@dau.ac.in" not in str(one_course) and "S1" not in str(one_course)


@pytest.mark.parametrize("body", [
    {"rating": 4, "text": "Call me on 9876543210 for notes"},
    {"rating": 4, "text": "The professor is an idiot, really"},
    {"rating": 4, "text": "too short"},
    {"rating": 6, "text": "Labs helped a lot."},
    {"text": "Labs helped a lot."},
])
def test_bad_text_never_reaches_the_model(api, one_course, monkeypatch, body):
    asked = model_says(monkeypatch)
    assert api.post("/pulse/drafts", json={"subject": "course:IT314", **body}).status_code == 422
    assert not asked and not one_course


def test_model_trouble_and_too_many_drafts(api, one_course, monkeypatch):
    good = {"subject": "course:IT314", "rating": 4, "text": "Labs helped a lot."}
    model_says(monkeypatch, clean_summary="The teacher is an idiot.")
    assert api.post("/pulse/drafts", json=good).status_code == 422

    def down(*_):
        raise RuntimeError("provider down")
    monkeypatch.setattr(nodes, "extract", down)
    res = api.post("/pulse/drafts", json=good)
    assert res.status_code == 503 and "provider" not in res.text and not one_course
    model_says(monkeypatch)
    codes = [api.post("/pulse/drafts", json=good).status_code for _ in range(9)]
    assert codes == [200] * 8 + [429]


def test_expired_draft_is_not_published(api, one_course, monkeypatch):
    monkeypatch.setattr(store, "finish", lambda *a: pytest.fail("published"))
    res = api.post(f"/pulse/drafts/{uuid.uuid4()}/publish")
    assert res.status_code == 409 and "expired" in res.json()["detail"]
    assert api.post("/pulse/drafts/not-an-id/publish").status_code == 422


# ── With a real Postgres and Redis ───────────────────────────────────────────

def review(who, rating, *, entity="course:IT314", category="course", body="The labs helped with the project.", **metrics):
    store.publish(str(who).zfill(64), {"id": str(uuid.uuid4()), "category": category, "entity": entity,
                                       "semester": store.semester(category, metrics.get("dish")), "rating": rating,
                                       "metrics": metrics, "body": body})


def test_ratings_wait_for_three_reviews(api, services):
    review(1, 5, entity="course:IT214", workload=2)
    for who, rating in enumerate((4, 4, 3)):
        review(who, rating, workload=3)
    review(1, 5, entity="food:night-canteen", category="food", dish="masala dosa")
    page = api.get("/pulse").json()
    assert [(c["code"], c["n"], c["rating"]) for c in page["course"]] == [("IT314", 3, 3.7), ("IT214", 1, None)]
    assert page["food"][0] | {"rating": None} == {"id": "food:night-canteen", "category": "food", "code": None,
                                                  "title": "Night canteen", "dish": "masala dosa", "n": 1, "rating": None}
    few = api.get("/pulse/subject", params={"id": "course:IT214"}).json()
    assert few["n"] == 1 and few["rating"] is None and few["details"] == {} and few["reviews"][0]["rating"] == 5
    many = api.get("/pulse/subject", params={"id": "course:IT314"}).json()
    assert many["rating"] == 3.7 and many["details"] == {"workload": 3.0} and len(many["reviews"]) == 3
    assert set(many["reviews"][0]) == {"id", "rating", "body", "dish", "month"}
    assert api.get("/pulse/subject", params={"id": "course:NONE"}).status_code == 404


def test_search_finds_courses_professors_and_places(api, services):
    def names(**params):
        return [s["code"] or s["title"] for s in api.get("/pulse/subjects", params=params).json()["subjects"]]
    assert names(q="it 314")[0] == "IT314" and "IT314" in names(q="software eng")
    assert names(q="", category="course") == [] and names(q="%", category="course") == []
    assert "Night canteen" in names(category="food") and "Wing B" in names(category="hostel")
    assert "Wing B" not in names(q="wing b")
    assert api.get("/pulse/subjects", params={"category": "tip"}).status_code == 422


def test_write_check_and_post(api, services, monkeypatch):
    model_says(monkeypatch)
    rows, _ = services
    body = {"subject": "course:IT314", "rating": 4, "text": "Labs helped a lot."}
    first = api.post("/pulse/drafts", json=body).json()["id"]
    draft = api.post("/pulse/drafts", json=body).json()["id"]
    assert api.post(f"/pulse/drafts/{first}/publish").status_code == 409
    api.who.identity = Identity("S3", "student", email="three@dau.ac.in")
    assert api.post(f"/pulse/drafts/{draft}/publish").status_code == 409
    api.who.identity = STUDENT
    posted = api.post(f"/pulse/drafts/{draft}/publish")
    assert posted.status_code == 200 and "Published anonymously" in posted.json()["message"]
    # The answer got lost and the page asks again.
    assert api.post(f"/pulse/drafts/{draft}/publish").json() == posted.json()
    assert [r["overall_rating"] for r in rows("SELECT overall_rating FROM campus_reviews")] == [4]
    gone = api.post("/pulse/drafts", json=body).json()["id"]
    assert api.delete(f"/pulse/drafts/{gone}").status_code == 200
    assert api.post(f"/pulse/drafts/{gone}/publish").status_code == 409


def test_hostel_problem_from_report_to_fixed(api, services, monkeypatch):
    model_says(monkeypatch, clean_summary="The water cooler does not cool.", issue_type="wifi", location_detail="")
    body = {"subject": "hostel:wing-b", "issue_type": "water", "location": "Second floor", "text": "Water cooler is not cooling."}
    assert api.post("/pulse/drafts", json={**body, "issue_type": "ghosts"}).status_code == 422
    draft = api.post("/pulse/drafts", json=body).json()["id"]
    api.post(f"/pulse/drafts/{draft}/publish")
    (issue,) = api.get("/pulse").json()["issues"]
    assert (issue["place"], issue["kind"], issue["location"], issue["confirmations"]) == ("Wing B", "water", "Second floor", 1)
    assert issue["i_confirmed"] and not issue["i_resolved"] and "author_hash" not in issue
    url = f"/pulse/issues/{issue['id']}/votes"

    def as_student(n, vote):
        api.who.identity = Identity(f"S{n}", "student", email=f"s{n}@dau.ac.in")
        return api.post(url, json={"vote": vote})
    assert as_student(2, "confirm").json()["issues"][0]["confirmations"] == 2
    assert as_student(2, "confirm").json()["issues"][0]["confirmations"] == 2
    for n in (2, 3):
        assert len(as_student(n, "resolve").json()["issues"]) == 1
    assert as_student(4, "resolve").json()["issues"] == []
    assert as_student(5, "confirm").status_code == 409


def test_catalogue_has_the_food_vendors_and_hostel_wings():
    from db.seeds.seed_campus_entities import catalogue
    entries = catalogue()
    assert "food:vendor-shinestar" in entries and "hostel:wing-b" in entries
