"""The Campus Pulse page: who may use it, what it shows, and how a review is posted."""
import uuid
from types import SimpleNamespace as NS

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import Identity, require_identity
from api.routes import pulse_admin_routes
from api.routes.pulse_routes import router
from pipeline.campus_pulse import board, entities, moderator, nodes, reports, retriever, store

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


@pytest.mark.parametrize("said", [
    "They harassed a girl in my batch", "Takes bribes for good grades", "He is having an affair with a TA",
    "She touched a student inappropriately in the viva", "They asked for money before the exam", "Comes drunk to class",
])
@pytest.mark.parametrize("model_hides_it", [True, False])
def test_serious_blame_is_sent_to_people_who_can_act(api, one_course, monkeypatch, said, model_hides_it):
    model_says(monkeypatch, **({} if model_hides_it else {"clean_summary": said + "."}))
    res = api.post("/pulse/drafts", json={"subject": "course:IT314", "rating": 1,
                                          "text": said if model_hides_it else "The labs were not good."})
    assert res.status_code == 422 and "Internal Complaints Committee" in res.json()["detail"] and not one_course


@pytest.mark.parametrize("text", [
    "Covers current affairs well", "Strict but fair grading", "The dataset we got was corrupted", "Too much money for this thali",
    "Asks tough questions in the viva", "Comments on code are helpful",
])
def test_ordinary_words_are_not_blame(text):
    assert not moderator.accuses(text)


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


@pytest.fixture
def as_admin(api, monkeypatch):
    done = []
    monkeypatch.setattr(pulse_admin_routes.admin_log, "record", lambda *entry: done.append(entry))
    api.app.include_router(pulse_admin_routes.router)
    api.app.dependency_overrides[pulse_admin_routes._require_admin] = lambda: Identity("ADM1", "admin")
    return done


def report_as(api, n, kind, item, reason="person"):
    api.who.identity = Identity(f"S{n}", "student", email=f"s{n}@dau.ac.in")
    return api.post("/pulse/reports", json={"kind": kind, "id": item, "reason": reason}).status_code


def test_three_reports_hide_a_review_until_an_admin_reads_it(api, services, as_admin):
    rows, _ = services
    review(1, 1, body="Something that should not be here.")
    (item,) = [r["review_id"] for r in rows("SELECT review_id FROM campus_reviews")]

    def shown():
        in_chat = retriever.document("course", "course:IT314", None, True)
        return (len(api.get("/pulse/subject", params={"id": "course:IT314"}).json()["reviews"]),
                len(api.get("/pulse").json()["course"]), "should not be here" in in_chat)

    assert [report_as(api, n, "review", item) for n in (1, 1, 1, 2)] == [200] * 4
    assert shown() == (1, 1, True)
    assert report_as(api, 3, "review", item, "rude") == 200
    assert shown() == (0, 0, False)
    assert report_as(api, 4, "review", item) == 404
    (entry,) = api.get("/admin/pulse").json()["entries"]
    assert (entry["hidden"], entry["checked"], entry["reports"], sorted(entry["reasons"])) == (True, False, 3, ["person", "rude"])
    assert not {"author_hash", "reporter_hash"} & set(entry)

    # An admin finds it fine: it comes back, and reports alone don't hide it again.
    assert api.post(f"/admin/pulse/review/{item}/show").json() == {"entries": []}
    assert shown() == (1, 1, True)
    assert [report_as(api, n, "review", item) for n in (2, 3, 4, 5)] == [200] * 4 and shown() == (1, 1, True)
    api.post(f"/admin/pulse/review/{item}/hide")
    assert shown() == (0, 0, False)
    assert as_admin == [("ADM1", "showed", f"Campus Pulse review {item}"), ("ADM1", "hid", f"Campus Pulse review {item}")]

    # The same student can't bring it back by posting again.
    review(1, 5, body="The labs helped with the project.")
    assert shown() == (0, 0, False)
    assert [e["checked"] for e in api.get("/admin/pulse").json()["entries"]] == [False]


def test_hostel_problems_can_be_hidden_too(api, services, as_admin):
    rows, _ = services

    def problem(who):
        store.publish(str(who).zfill(64), {"id": str(uuid.uuid4()), "category": "hostel", "action": "new_issue",
            "entity": "hostel:wing-b", "issue_type": "water", "location": "Second floor", "body": "The cooler is warm."})
        return max(r["issue_id"] for r in rows("SELECT issue_id FROM campus_hostel_issues"))

    first = problem(1)
    api.post(f"/admin/pulse/issue/{first}/hide")
    assert api.get("/pulse").json()["issues"] == [] and report_as(api, 2, "issue", first) == 404
    second = problem(2)
    # Only one problem of a kind can be open in a place.
    assert api.post(f"/admin/pulse/issue/{first}/show").status_code == 200
    assert [i["id"] for i in api.get("/pulse").json()["issues"]] == [second]
    assert api.post("/admin/pulse/issue/999999/hide").status_code == 404


@pytest.mark.parametrize("body, answer", [
    ("Rahul Mehta helped more than the lectures.", 422), ("Better than Arpit Rana, honestly.", 422),
    ("The labs helped with the project.", 200),
])
def test_other_peoples_names_are_kept_out(api, services, monkeypatch, body, answer):
    model_says(monkeypatch, clean_summary=body)
    res = api.post("/pulse/drafts", json={"subject": "course:IT314", "rating": 4, "text": "Labs helped a lot."})
    assert res.status_code == answer


def test_catalogue_has_the_food_vendors_and_hostel_wings():
    from db.seeds.seed_campus_entities import catalogue
    entries = catalogue()
    assert "food:vendor-shinestar" in entries and "hostel:wing-b" in entries
