"""Campus Pulse public chat contracts; opt-in store tests use disposable services."""
import asyncio
import hashlib
import json
import os
import uuid
from contextlib import contextmanager
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from api.auth import Identity
from api.request_context import RequestContext
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.campus_pulse import author, entities, moderator, nodes, reports, retriever, store
from pipeline.inference_router import InferenceRouter
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.folder_planner import validate_plan
from pipeline.retrieval.query_planner import QueryPlanner


def context(role="student", thread="thread"):
    identity = Identity("ERP", role, email="student@dau.ac.in")
    return RequestContext(identity, role, None, pulse_thread=thread)


def plan(intent, category="course", terms=None, action=None):
    return {"intent": intent, "safety": "safe",
            "sub_queries": [{"query": "IT314 syllabus", "folders": ["academics"]}] if intent == "hybrid_rag_pulse" else [],
            "pulse_filter": {"category": category, "lookup_terms": ["IT314"] if terms is None else terms,
                             "contribution_action": action}}


entity = {"entity_id": "course:IT314", "code": "IT314", "title": "Software Engineering", "aliases": ["it314"]}
review = {"clean_summary": "The labs helped with the project.", "overall_rating": 4, "metrics": {"workload": 3}}


@pytest.fixture
def graph(monkeypatch):
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "true")
    instance = AuraChatGraph.__new__(AuraChatGraph)
    instance.pipeline = NS(planner=QueryPlanner(), builder=ContextBuilder())
    instance.generator = Mock()
    instance.wellness = Mock()
    instance._graph = instance._build_graph()
    return instance


def completions(monkeypatch, responses):
    calls = []
    def route(fn, **kwargs):
        calls.append(kwargs)
        result = responses.pop(0)
        response = NS(choices=[NS(message=NS(content=json.dumps(result)))])
        return fn(NS(chat=NS(completions=NS(create=lambda **kw: response))))
    monkeypatch.setattr(InferenceRouter, "call_with_rotation", route)
    return calls


def test_draft_confirmation_and_isolation(graph, monkeypatch):
    drafts = {}
    monkeypatch.setattr(store, "pending", drafts.get)
    monkeypatch.setattr(store, "save", lambda k, d: drafts.setdefault(k, {**d, "id": "draft-1"}))
    monkeypatch.setattr(entities, "matches", lambda *args: [entity])
    finish = Mock(return_value="Published anonymously.")
    monkeypatch.setattr(store, "finish", finish)
    calls = completions(monkeypatch, [plan("pulse_contribute", action="new_review"), review])
    question = "Post a review of IT314: the labs helped with the project, 4/5."
    ctx = nodes.request_context(context(), question, "t1")
    result = graph.chat(question, request_context=ctx)
    assert "Software Engineering" in result["answer"] and "4/5" in result["answer"]
    assert len(calls) == 2 and all(call["utility"] for call in calls)
    assert result["is_personal_data"] and ctx.pulse_write_only
    assert "student@" not in str(drafts)
    assert not nodes.request_context(context(), "confirm", "other").pulse_draft_id
    other = RequestContext(Identity("S2", "student", email="other@dau.ac.in"), "student", None)
    assert not nodes.request_context(other, "confirm", "t1").pulse_draft_id
    for word, cancel in [("confirm", False), ("discard", True)]:
        confirmed = nodes.request_context(context(), word, "t1")
        assert graph.chat(word, request_context=confirmed)["answer"] == finish.return_value
        finish.assert_called_with(store.draft_key(author(confirmed.identity), "t1"), author(confirmed.identity), "draft-1", cancel)
    assert len(calls) == 2


def test_guest_and_moderation(graph, monkeypatch):
    calls = completions(monkeypatch, [plan("pulse_contribute", action="new_review")])
    assert "Sign in" in graph.chat("Post an IT314 review", request_context=context("guest"))["answer"]
    for text in ["IT314 workload is shit", "Post an IT314 review: reach me at 9876543210",
                 "Post a review of IT314: a@dau.ac.in"]:
        ctx = nodes.request_context(context(), text, "t")
        assert "remove personal details" in graph.chat(text, request_context=ctx)["answer"]
    assert len(calls) == 1
    assert not author(context("guest").identity)
    assert not author(Identity("S1", "student", email="elsewhere@example.org"))
    with pytest.raises(ValueError):
        moderator.validate({**review, "clean_summary": "The teacher is an idiot."}, "course", "Post review")


def test_subject_clarification_and_no_free_tools(graph, monkeypatch):
    calls = completions(monkeypatch, [plan("pulse_contribute", terms=[], action="new_review"),
                                      {"intent": "timetable", "safety": "safe", "sub_queries": []}])
    monkeypatch.setattr(entities, "matches", lambda *args: [])
    for text in ("Grading is super chill and labs are easy", "Post review and add timetable event"):
        ctx = nodes.request_context(context(), text, "t")
        assert graph.chat(text, request_context=ctx)["pulse_contribution"]
    assert len(calls) == 2


def test_hybrid_separately_cites_official_and_peer_evidence(graph, monkeypatch):
    from pipeline.retrieval import planned_retrieval
    calls = completions(monkeypatch, [plan("hybrid_rag_pulse")])
    monkeypatch.setattr(planned_retrieval, "retrieve_planned", lambda *a: {
        "context": '<context>\n<doc id="1">Official syllabus</doc>\n</context>',
        "sources": [{"title": "Syllabus", "path": "academics/it314.md"}], "citation_map": {1: 0}})
    monkeypatch.setattr(retriever, "retrieve", lambda *a: {"path": "campus_pulse/ABC.md",
                            "title": "Campus Pulse", "text": "Average workload 3/5 across 10 reviews."})
    graph.generator.generate.return_value = "The syllabus [1]. Students rated workload 3/5 [2]. [Sources: 1, 2]"
    result = graph.chat("What is the IT314 syllabus and how heavy is the workload?", request_context=context("guest"))
    assert [s["title"] for s in result["sources"]] == ["Syllabus", "Campus Pulse"]
    assert result["pulse_category"] == "course"
    args = graph.generator.generate.call_args.kwargs
    assert '<doc id="2"' in args["context"] and "student feedback" in args["system_addendum"]
    assert "workload" in args["query"]
    assert len(calls) == graph.generator.generate.call_count == 1


def test_flag_gate_and_write_signals(monkeypatch):
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    with pytest.raises(ValueError):
        validate_plan(plan("pulse_query"))
    assert not moderator.write_signal("Is Wing B water fixed?")
    assert not moderator.write_signal("Don't publish my 5/5 review of IT314.")
    assert not moderator.command("yes and change the rating")
    assert moderator.hostel_action("Wing B cooler is fixed") == "resolve_issue"
    assert moderator.hostel_action("Wing B cooler is not fixed") == "new_issue"
    assert moderator.hostel_action("Same issue in Wing B") == "confirm_issue"
    assert not moderator.write_signal("Share my timetable")
    assert moderator.write_signal("Wing B water cooler has been broken since morning.")
    assert moderator.write_signal("Night canteen masala dosa today is 5/5.")


def test_exhausted_free_quota_and_platform_cap(graph, monkeypatch):
    from api.routes.chat_routes import _chat_reservation
    from pipeline import rate_limiter as limits
    monkeypatch.setenv("AURA_QUOTA_NO_KEY", "1")
    monkeypatch.setenv("AURA_PLATFORM_DAILY_CAP", "2")
    monkeypatch.setattr(limits, "_store", limits.InMemoryQuotaStore())
    ctx = context()
    key = ctx.identity.email
    ordinary = _chat_reservation(key, ctx.identity, None, ctx)
    ordinary.reserve()
    ordinary.finish(True)
    exempt = nodes.request_context(ctx, "Post an IT314 review: 4/5", "t")
    candidate = _chat_reservation(key, ctx.identity, None, exempt)
    assert candidate.reserve() == candidate.finish(True) == 0
    with pytest.raises(limits.QuotaExceeded):
        _chat_reservation(key, ctx.identity, None, exempt).reserve()
    monkeypatch.setattr(store, "pending", lambda k: {"id": "id"})
    confirmed = nodes.request_context(ctx, "confirm", "t")
    final = _chat_reservation(key, ctx.identity, None, confirmed)
    assert final.buckets == {} and final.reserve() == final.finish(True) == 0


@pytest.fixture(autouse=True)
def nobody_is_named(monkeypatch):
    """Without a database there are no names to compare with. `services` brings the real check back."""
    monkeypatch.setattr(entities, "query", lambda *a: [])


@pytest.fixture
def services(monkeypatch):
    from pathlib import Path
    import psycopg2
    import psycopg2.extras
    import redis
    from db.seeds import seed_campus_entities as seed
    # The names that every other database test uses, so CI can't leave these out unnoticed.
    pg, url = os.getenv("AURA_TEST_POSTGRES_DSN"), os.getenv("AURA_TEST_REDIS_URL")
    if not pg or not url:
        pytest.skip("Set AURA_TEST_POSTGRES_DSN and AURA_TEST_REDIS_URL to disposable services")
    schema = "pulse_test_" + uuid.uuid4().hex
    with psycopg2.connect(pg) as conn, conn.cursor() as cur:
        cur.execute("CREATE SCHEMA " + schema)
        cur.execute("SET search_path TO " + schema)
        cur.execute((Path(seed.__file__).resolve().parents[1] / "migrations/018_campus_pulse.sql").read_text())
        cur.execute((Path(seed.__file__).resolve().parents[1] / "migrations/021_professor_feedback.sql").read_text())
        cur.execute((Path(seed.__file__).resolve().parents[1] / "migrations/041_review_reports.sql").read_text())
        cur.execute("CREATE TABLE user_identity_map (full_name text)")
        cur.execute("INSERT INTO user_identity_map VALUES ('Rahul Mehta'), ('Arpit Rana')")
        cur.execute("GRANT SELECT ON user_identity_map TO aura_app")
        cur.execute("GRANT USAGE ON SCHEMA " + schema + " TO aura_app")
    @contextmanager
    def connection():
        c = psycopg2.connect(pg, options="-c search_path=" + schema, cursor_factory=psycopg2.extras.RealDictCursor)
        try:
            with c:
                with c.cursor() as cur:
                    cur.execute("SET LOCAL ROLE aura_app")
                yield c
        finally:
            c.close()
    def rows(sql, params=()):
        with connection() as c, c.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    cache = redis.Redis.from_url(url, decode_responses=True)
    monkeypatch.setattr(store, "get_conn", connection)
    monkeypatch.setattr(reports, "get_conn", connection)
    monkeypatch.setattr(seed, "get_conn", connection)
    for module in (store, retriever, entities):
        monkeypatch.setattr(module, "query", rows)
    for module in (store, retriever):
        monkeypatch.setattr(module, "_get_redis", lambda: cache)
    try:
        assert seed.seed() == seed.seed() > 200
        yield rows, cache
    finally:
        with psycopg2.connect(pg) as c, c.cursor() as cur:
            cur.execute("DROP SCHEMA " + schema + " CASCADE")


def test_real_stores_publication_and_distinct_votes(services):
    from concurrent.futures import ThreadPoolExecutor
    rows, cache = services
    assert entities.matches("course", ["IT314"])[0]["title"] == "Software Engineering"
    assert entities.matches("course", ["IT9999", "Software Engineering"]) == []
    assert entities.matches("hostel", ["Hall B"])[0]["entity_id"] == "hostel:wing-b"
    actor = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    key = store.draft_key(actor, "thread")
    draft = {"category": "course", "entity": "course:IT314", "action": "new_review", "semester": store.semester(),
             "rating": 4, "metrics": {"workload": 3}, "body": "The labs helped with the project."}
    assert store.save(key, draft) and not store.save(key, draft) and 0 < cache.ttl(key) <= 300
    saved = store.pending(key)
    outcome = store.finish(key, actor, saved["id"], False)
    assert "4.0/5" in outcome and store.pending(key) is None
    assert store.publish(actor, saved) == outcome
    assert len(rows("SELECT review_id FROM campus_reviews")) == 1
    filters = {"category": "course", "lookup_terms": ["IT314"]}
    guest = retriever.retrieve(filters, False)
    assert "workload 3.0/5" in guest["text"] and draft["body"] not in guest["text"]
    assert guest["path"] == "campus_pulse/course/IT314.md"
    assert retriever.source_document(guest["path"], True).endswith(draft["body"])
    assert retriever.source_document(guest["path"], False) == guest["text"]
    store.publish(actor, {**saved, "id": str(uuid.uuid4()), "rating": 5})
    assert "5.0/5" in retriever.retrieve(filters, False)["text"]
    assert retriever.ttl("course") == 21600 and retriever.ttl("food") == retriever.ttl("hostel") == 300

    base = {"entity": "hostel:wing-b", "category": "hostel", "issue_type": "water", "body": "The water cooler is broken.",
            "action": "new_issue", "location": "Second floor"}
    def submit(i, **changes):
        return store.publish(str(i).zfill(64), {**base, **changes, "id": str(uuid.uuid4())})
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(submit, [1, 1, 2]))
    issue = rows("SELECT * FROM campus_hostel_issues")[0]
    assert issue["confirmations"] == 2
    for i in [1, 1, 2]:
        submit(i, action="resolve_issue", issue_id=issue["issue_id"])
    assert rows("SELECT status,resolved_votes FROM campus_hostel_issues")[0] == {"status": "open", "resolved_votes": 2}
    assert "resolved" in submit(3, action="resolve_issue", issue_id=issue["issue_id"])
    submit(4)
    assert "no longer active" in submit(5, action="resolve_issue", issue_id=issue["issue_id"])
    assert "1 report(s)" in retriever.retrieve({"category": "hostel", "lookup_terms": ["Wing B"]}, False)["text"]


@pytest.mark.parametrize("streaming", [False, True])
def test_chat_api_contributes_at_zero_quota(graph, services, monkeypatch, streaming):
    from api.routes import chat_routes
    from api.schemas import ChatRequest
    from pipeline import rate_limiter as limits

    rows, _ = services
    ctx = context()
    question = "Post a review of IT314: the labs helped with the project, 4/5."
    thread = uuid.uuid4().hex
    calls = completions(monkeypatch, [plan("pulse_contribute", action="new_review"), review])
    monkeypatch.setattr(chat_routes, "load_keys", lambda *a: None)
    monkeypatch.setattr(chat_routes, "resolve_effective_role", lambda identity: identity.role)
    monkeypatch.setattr(chat_routes._scope_resolver, "resolve", lambda *a: ctx)
    monkeypatch.setattr(chat_routes, "get_aura", lambda: NS(ask=lambda question, **kw: graph.chat(question, **kw)))
    monkeypatch.setattr(chat_routes, "record_query_trace_async", Mock())
    monkeypatch.setattr(chat_routes, "get_user_memory_store", Mock())
    monkeypatch.setenv("AURA_QUOTA_NO_KEY", "1")
    monkeypatch.setenv("AURA_PLATFORM_DAILY_CAP", "2")
    monkeypatch.setattr(limits, "_store", limits.InMemoryQuotaStore())
    used = limits.question_reservation(ctx.identity.email, "student", False)
    used.reserve()
    used.finish(True)

    async def turn(text):
        body = ChatRequest(question=text, threadId=thread)
        if streaming:
            response = await chat_routes.chat_stream(None, body, ctx.identity)
            events = [json.loads(line[6:]) async for line in response.body_iterator
                      if line.startswith("data: {")]
            assert next(e for e in events if e["type"] == "quota")["remaining"] == 0
            return "".join(e["delta"] for e in events if e["type"] == "text-delta")
        result = await chat_routes.chat(None, body, ctx.identity)
        assert result["quota_remaining"] == 0
        return result["answer"]

    async def run():
        monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(1))
        assert "Campus Pulse draft" in await turn(question)
        assert not rows("SELECT review_id FROM campus_reviews")
        assert "Published anonymously" in await turn("confirm")
        assert len(rows("SELECT review_id FROM campus_reviews")) == 1
    asyncio.run(run())
    assert len(calls) == 2
    chat_routes.get_user_memory_store.return_value.merge.assert_not_called()
    for call in chat_routes.record_query_trace_async.call_args_list:
        assert call.kwargs["is_personal_data"]


def test_food_search_citation_visibility_and_draft_expiry(graph, services):
    from api.routes.document_routes import get_document
    from fastapi import HTTPException
    rows, cache = services
    actor = author(context().identity)
    key = store.draft_key(actor, uuid.uuid4().hex)
    draft = {"entity": "food:night-canteen", "category": "food", "action": "new_review", "semester": store.semester(),
             "rating": 5, "metrics": {"dish": "masala dosa"}, "body": "The masala dosa was crispy and fresh."}
    store.save(key, draft)
    assert "discarded" in store.finish(key, actor, store.pending(key)["id"], True)
    assert not rows("SELECT * FROM campus_reviews")
    store.save(key, draft)
    expired = store.pending(key)
    cache.pexpire(key, 0)
    assert "expired" in store.finish(key, actor, expired["id"], False)
    assert not rows("SELECT * FROM campus_reviews")
    store.publish(actor, {**draft, "id": str(uuid.uuid4())})
    source = retriever.retrieve({"category": "food", "lookup_terms": ["Night canteen"], "search": "masala dosa"}, False)
    for role in ("guest", "student"):
        doc = asyncio.run(get_document(source["path"], context(role).identity))
        assert "masala dosa" in doc["content"] and "5.0/5" in doc["content"]
        assert ("crispy" in doc["content"]) == (role == "student")
        assert actor not in doc["content"]
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_document("campus_pulse/food/missing.md", context("guest").identity))
    assert exc.value.status_code == 404
    assert "No matching" in retriever.retrieve({"category": "food", "lookup_terms": [], "search": "idli"}, False)["text"]


def test_pulse_only_question_and_empty_feedback(graph, monkeypatch):
    calls = completions(monkeypatch, [plan("pulse_query", category="hostel", terms=["Hall A"])])
    monkeypatch.setattr(retriever, "retrieve", lambda filters, student: {
        "path": "campus_pulse/hostel/wing-a.md", "title": "Campus Pulse · Wing A",
        "text": "No active matching student reports."})
    graph.generator.generate.return_value = "No active reports for Wing A [1]. [Sources: 1]"
    result = graph.chat("Any active water complaints in Hall A?", request_context=context("guest"))
    assert result["pulse_category"] == "hostel" and len(result["sources"]) == 1
    assert len(calls) == graph.generator.generate.call_count == 1


def test_course_feedback_prefix_and_exact_read(graph, services):
    graph.pipeline.planner.plan_turn = Mock(side_effect=RuntimeError("planner offline"))
    question = "give me feedback on course IT31"
    result = graph.chat(question, request_context=context())
    assert "full course code" in result["answer"] and "IT314" in result["answer"]
    assert not result["sources"]
    history = [{"role": "user", "content": question}, {"role": "assistant", "content": result["answer"]}]
    empty = graph.chat("IT-314", request_context=context(), history=history)
    assert "No published student reviews for IT314" in empty["answer"]
    store.publish(author(context().identity), {"id": str(uuid.uuid4()), "entity": "course:IT314",
                  "category": "course", "action": "new_review", "semester": store.semester(),
                  "rating": 4, "metrics": {}, "body": "The labs helped with the project."})
    for text in ("IT 314 reviews", "Show me student feedback for IT314", "give me feedback on course IT314"):
        response = graph.chat(text, request_context=context("guest"))
        assert "4.0/5" in response["answer"] and "labs helped" not in response["answer"]
        assert response["sources"][0]["path"] == "campus_pulse/course/IT314.md"
    assert "couldn't find" in graph.chat("feedback on XY9999", request_context=context())["answer"]
    graph.pipeline.planner.plan_turn.assert_not_called()
    graph.generator.generate.assert_not_called()


def test_answer_cache_refreshes_on_publication(graph, services):
    from api.routes.chat_routes import _cache_write_options
    from api.schemas import ChatRequest
    from pipeline.memory.cache_scope import shared_cache_scope
    from pipeline.memory.response_cache import ResponseCache

    _, redis = services
    cache = ResponseCache()
    cache._r = redis
    guest = context("guest")
    question = ChatRequest(question=f"How are reviews for IT314? {uuid.uuid4().hex}")
    key_scope = shared_cache_scope(question, guest.identity, guest)
    for category, ttl in (("course", 21600), ("hostel", 300), ("food", 300)):
        options = _cache_write_options({"scope": key_scope}, {"pulse_category": category})
        cache.set(question.question, {"answer": "Before publication", "sources": ["Campus Pulse"]}, **options)
        assert ttl-2 <= redis.ttl(cache._key(question.question, key_scope)) <= ttl
    store.publish(author(context().identity), {"id": str(uuid.uuid4()), "entity": "course:IT314",
                  "category": "course", "semester": store.semester(), "rating": 3, "metrics": {}, "body": review["clean_summary"]})
    fresh = shared_cache_scope(question, guest.identity, guest)
    assert fresh != key_scope and cache.get(question.question, scope=fresh) is None


@pytest.mark.parametrize("word", ["bhenchod", "dick", "idiot", "moron", "useless teacher"])
def test_history_aware_pulse_blocks_abuse_before_planning(graph, word):
    history = [{"role": "user", "content": "We were discussing IT314 reviews."}]
    query = f"{word}?"
    ctx = nodes.request_context(context(), query, "t", history)
    assert ctx.pulse_write_only
    result = graph.chat(query, history=history, request_context=ctx)
    assert result["pulse_contribution"]
    assert "remove personal details or insults" in result["answer"]
    graph.generator.generate.assert_not_called()


def test_history_aware_write_intent_honors_negation():
    history = [{"role": "assistant", "content": "Which details should I include in your hostel report?"}]
    assert moderator.write_signal("Report it as still broken.", history)
    assert not moderator.write_signal("Share my timetable.", history)
    assert not moderator.write_signal("I found it still broken but don’t publish this.", history)
    assert not moderator.write_signal("Do not report it. It is still broken.", history)


def test_distinct_food_dishes_keep_separate_daily_reviews(graph, services):
    rows, _ = services
    actor = author(context().identity)
    entity = "food:night-canteen"
    store.publish("older-review", {
        "id": str(uuid.uuid4()), "entity": entity, "category": "food", "action": "new_review",
        "semester": store.semester("food", "masala dosa"), "rating": 1,
        "metrics": {"dish": "masala dosa"}, "body": "An older review.",
    })
    rows("UPDATE campus_reviews SET created_at = now() - interval '25 hours' RETURNING review_id")
    for dish, rating in (("masala dosa", 5), ("idli", 3)):
        result = store.publish(actor, {
            "id": str(uuid.uuid4()), "entity": entity, "category": "food", "action": "new_review",
            "semester": store.semester("food", dish), "rating": rating,
            "metrics": {"dish": dish}, "body": f"The {dish} was freshly prepared.",
        })
    assert "last 24 hours" in result
    assert "4.0/5 across 2" in result
    assert len(rows("SELECT review_id FROM campus_reviews")) == 3


def test_seeder_reads_flat_course_policy_and_resolves_timetable_initials(tmp_path):
    from db.seeds.seed_campus_entities import catalogue

    academics = tmp_path / "academics"
    timetable = academics / "timetable"
    faculty = tmp_path / "faculty"
    timetable.mkdir(parents=True)
    faculty.mkdir()
    (academics / "course_policy_it314.md").write_text(
        'course_code: "IT314"\n# IT314: Software Engineering\n', encoding="utf-8",
    )
    (faculty / "faculty_name_abbreviations_raw.txt").write_text("Example Researcher (ER) ER\n", encoding="utf-8")
    (timetable / "Faculty_Timetable_Autumn2026-27.md").write_text(
        "| Monday | 08:00-08:50 | IT314 | ER | R1 |\n", encoding="utf-8",
    )
    course = catalogue(tmp_path)["course:IT314"]
    assert course[2] == "Software Engineering"
    assert "professor example researcher" in course[3]


def test_food_shortcut_and_reply_without_planner(graph, monkeypatch):
    graph.pipeline.planner.plan_turn = Mock(side_effect=RuntimeError("planner unavailable"))
    question = "Post a food review for dosa"
    cache = {}
    monkeypatch.setattr(store, "redis_client", lambda: NS(
        set=lambda key, value, ex: cache.update({key: value}), get=cache.get))
    venue = {"entity_id": "food:night-canteen", "code": None, "title": "Night canteen",
             "aliases": ["night canteen"]}
    monkeypatch.setattr(entities, "matches", lambda category, terms: [venue] if terms == ["Night canteen"] else [])
    save = Mock(return_value=True)
    monkeypatch.setattr(store, "save", save)
    calls = completions(monkeypatch, [{"overall_rating": 4, "clean_summary": "The dosa was crispy and fresh."}])
    first = graph.chat(question, request_context=nodes.request_context(context(), question, "t"))
    assert "venue" in first["answer"] and first["is_personal_data"] and not calls
    save.assert_not_called()
    history = []  # Private turns are omitted by the browser.
    text = "Night canteen, 4/5, crispy and fresh."
    ctx = nodes.request_context(context(), text, "t", history)
    result = graph.chat(text, request_context=ctx, history=history)
    assert "Night canteen" in result["answer"] and "confirm" in result["answer"]
    assert save.call_args.args[1]["metrics"] == {"dish": "dosa"}
    assert len(calls) == 1
    graph.pipeline.planner.plan_turn.assert_not_called()


@pytest.mark.parametrize("subject", ["IT-314", "Professor Test Name"])
def test_course_shortcuts_use_catalogue_and_still_require_confirmation(graph, monkeypatch, subject):
    question = f"Post a course review for {subject}: the labs helped with the project, 4/5."
    match = Mock(return_value=[{**entity, "aliases": ["it314", "professor test name"]}])
    monkeypatch.setattr(entities, "matches", match)
    monkeypatch.setattr(store, "save", Mock(return_value=True))
    calls = completions(monkeypatch, [review])
    answer = graph.chat(question, request_context=nodes.request_context(context(), question, "t"))["answer"]
    match.assert_called_once_with("course", [subject])
    assert len(calls) == 1 and "IT314" in answer and "confirm" in answer


def test_food_shortcut_real_publish(graph, services, monkeypatch):
    rows, _ = services
    thread = uuid.uuid4().hex
    start = "Post a food review for idli"
    result = graph.chat(start, request_context=nodes.request_context(context(), start, thread))
    assert "venue" in result["answer"]
    key = store.draft_key(author(context().identity), thread)
    assert 0 < services[1].ttl(key + ":review") <= 300
    question = "Night canteen, 4/5, soft and fresh."
    assert not nodes.request_context(context(), question, "other").pulse_review_message
    calls = completions(monkeypatch, [{"overall_rating": 4, "clean_summary": "The idli was soft and fresh."}])
    draft = graph.chat(question, request_context=nodes.request_context(context(), question, thread))
    assert "confirm" in draft["answer"] and len(calls) == 1
    assert not store.pending(key + ":review")
    assert not rows("SELECT review_id FROM campus_reviews")
    result = graph.chat("confirm", request_context=nodes.request_context(context(), "confirm", thread))
    assert "Published anonymously" in result["answer"]
    assert rows("SELECT entity_id,metrics,overall_rating FROM campus_reviews") == [
        {"entity_id": "food:night-canteen", "metrics": {"dish": "idli"}, "overall_rating": 4}]

def test_course_clarification_is_private_and_cancellable(graph, services):
    thread = uuid.uuid4().hex

    def turn(text):
        return graph.chat(text, request_context=nodes.request_context(context(), text, thread))

    assert "rating" in turn("Post a course review for IT314")["answer"]
    reply = "4/5, the labs helped with the project"
    assert "IT314" in nodes.request_context(context(), reply, thread).pulse_review_message
    assert "remove personal details" in turn("4/5, email student@example.com")["answer"]
    assert "cancelled" in turn("discard")["answer"]
    assert not nodes.request_context(context(), reply, thread).pulse_review_message
    assert not services[0]("SELECT review_id FROM campus_reviews")


def test_vendor_review_from_dish_prompt(graph, services, monkeypatch):
    rows, _ = services
    thread = uuid.uuid4().hex
    calls = completions(monkeypatch, [{"overall_rating": 2, "clean_summary": "The sambhar was not good."}])

    def turn(text):
        return graph.chat(text, request_context=nodes.request_context(context(), text, thread))["answer"]

    assert "venue" in turn("Post a food review for dosa")
    answer = turn("Shinestar,2/5, sambhar was not good")
    assert "Shinestar" in answer and "2/5" in answer and "confirm" in answer
    assert len(calls) == 1 and not rows("SELECT review_id FROM campus_reviews")
    assert "Published anonymously" in turn("confirm")
    assert rows("SELECT entity_id, overall_rating, metrics FROM campus_reviews") == [
        {"entity_id": "food:vendor-shinestar", "overall_rating": 2, "metrics": {"dish": "dosa"}}]
    filters = {"category": "food", "lookup_terms": ["Shine Star"]}
    assert "Shinestar" in retriever.retrieve(filters, True)["text"]
    assert retriever.retrieve(filters, False) is None
    assert "Shinestar" not in retriever.document("food", "", "", False)
    assert "Shinestar" not in retriever.source_document("campus_pulse/food/vendor-shinestar.md", False)


def test_unknown_vendor_only_needs_name_correction(graph, services, monkeypatch):
    thread = uuid.uuid4().hex
    calls = completions(monkeypatch, [{"overall_rating": 4, "clean_summary": "The idli was soft and fresh."}])

    def turn(text):
        return graph.chat(text, request_context=nodes.request_context(context(), text, thread))["answer"]

    assert "venue" in turn("Post a food review for idli")
    answer = turn("Unknown vendor, 4/5, soft and fresh")
    assert "only the venue" in answer and "Padma Kamal" in answer and not calls
    assert not nodes.request_context(context(), "Padma Kamal", "other").pulse_review_message
    draft = turn("PadmaKamal")
    assert "Padma Kamal" in draft and "4/5" in draft and "confirm" in draft
    assert "discarded" in turn("discard")

def test_vendor_catalogue_excludes_contacts_and_menu(tmp_path):
    from db.seeds.seed_campus_entities import catalogue

    folder = tmp_path / "student_faculty"
    folder.mkdir()
    (folder / "cafeteria_management_committee_example.md").write_text(
        "## Canteen Vendors & Contact List\n1. Example Stand\n   - Contact: 9876543210\n"
        "2. Another Shop\n## Price List\n1. Sandwich\n", encoding="utf-8")
    vendors = {k: v for k, v in catalogue(tmp_path).items() if k.startswith("food:vendor-")}
    assert set(vendors) == {"food:vendor-example-stand", "food:vendor-another-shop"}
    assert "9876543210" not in str(vendors)


def test_teaching_review_is_separate_and_confirmed(graph, services, monkeypatch):
    rows, _ = services
    thread = uuid.uuid4().hex
    calls = completions(monkeypatch, [{"overall_rating": 4, "teaching_only": True,
                                      "clean_summary": "Clear examples during lectures."}])

    def turn(text):
        return graph.chat(text, request_context=nodes.request_context(context(), text, thread))["answer"]

    assert "No published" in turn("Give me feedback on Prof. Arpit Rana")
    assert "teaching" in turn("Post a professor review for Arpit Rana")
    assert "confirm" in turn("4/5, clear examples during lectures")
    assert not rows("SELECT * FROM campus_reviews")
    assert "Published anonymously" in turn("confirm")
    assert "4.0/5" in turn("Show me reviews for Professor Arpit Rana")
    assert "4.0/5" in turn("Give me feedback on Arpit Rana")
    assert "Arpit Rana" in turn("Top 5 professors by rating")
    assert "No published" in turn("Top 5 courses by rating")
    assert "full faculty name" in turn("Feedback on prof Unknown")
    assert len(calls) == 1
    with pytest.raises(ValueError, match="teaching"):
        moderator.validate(review, "professor", "Unrelated feedback")


@pytest.mark.parametrize("reply", [
    "4/5, good lectures", "4/5 my classes with them were fun", "5/5, explains well", "3/5 the lectures run long",
    "2/5, slides only", "4/5 keeps to the schedule", "4/5, helpful after classes", "5/5 clear and patient",
    "4/5, if you like maths you will enjoy it", "3/5 don't expect slides", "4/5 would add more labs next semester",
])
def test_everyday_words_do_not_stop_a_review(graph, services, monkeypatch, reply):
    rows, _ = services
    thread = uuid.uuid4().hex
    completions(monkeypatch, [{"overall_rating": int(reply[0]), "teaching_only": True, "clean_summary": "Clear examples."}])

    def turn(text):
        return graph.chat(text, request_context=nodes.request_context(context(), text, thread))["answer"]

    turn("Post a professor review for Arpit Rana")
    assert "confirm" in turn(reply)
    assert not rows("SELECT * FROM campus_reviews")


def test_rankings_by_cuisine_and_canteen(graph, services):
    rows, _ = services

    def rate(venue, dish, rating):
        store.publish(uuid.uuid4().hex, {"id": str(uuid.uuid4()), "entity": "food:" + venue,
            "category": "food", "action": "new_review", "semester": store.semester("food", dish),
            "rating": rating, "metrics": {"dish": dish}, "body": "Freshly prepared food."})

    def ask(text):
        return graph.chat(text, request_context=context())["answer"]

    rate("night-canteen", "uttapam", 5)
    rows("UPDATE campus_reviews SET created_at=now()-interval '25 hours' RETURNING review_id")
    rate("night-canteen", "plain dosa", 5)
    rows("UPDATE campus_reviews SET status='hidden' WHERE metrics->>'dish'='plain dosa' RETURNING review_id")
    rate("night-canteen", "idli", 4)
    rate("vendor-shinestar", "masala dosa", 5)
    rate("vendor-shinestar", "masala dosa", 3)
    rate("vendor-shinestar", "pizza", 5)
    for query in ("Top 5 foods of South Indian cuisine", "Top 5 dishes by cuisine South Indian"):
        answer = ask(query)
        assert answer.index("Masala Dosa") < answer.index("Idli")
        assert "2 reviews" in answer and "4.00/5" in answer
        assert all(name not in answer for name in ("Pizza", "Uttapam", "Plain Dosa"))
    assert "Pizza" in ask("Top 5 dishes at Shinestar")
    assert "Idli" not in ask("Top 5 foods of Shinestar")
    assert "Pizza" not in ask("Top 5 South Indian dishes at Shinestar")
    assert "Masala Dosa" not in ask("Top 1 dish at Shinestar canteen")
    assert "No published" in ask("Top 5 Gujarati dishes")
    assert "couldn’t identify" in ask("Top 5 dishes at Unknown Canteen")
    assert "Pizza" not in graph.chat("Top 5 foods", request_context=context("guest"))["answer"]


def test_course_ranking_uses_average_and_limit(graph, services):
    for code, rating in (("IT314", 5), ("IT314", 1), ("CS374", 4)):
        store.publish(uuid.uuid4().hex, {"id": str(uuid.uuid4()), "entity": "course:" + code,
            "category": "course", "action": "new_review", "semester": store.semester(),
            "rating": rating, "metrics": {}, "body": "The course included useful labs."})
    result = graph.chat("Top 5 courses rating wise", request_context=context())["answer"]
    assert result.index("CS374") < result.index("IT314") and "3.00/5" in result
    assert "IT314" not in graph.chat("Top 1 course by rating", request_context=context())["answer"]
