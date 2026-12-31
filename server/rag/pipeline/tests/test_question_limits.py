"""What a question uses up when it gets an answer, when it doesn't, and when the reader leaves early."""
import asyncio
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock

import jwt
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER, Identity, require_identity
from api.request_context import RequestContext
from api.routes import chat_routes, pulse_routes
from api.schemas import ChatRequest
from pipeline import rate_limiter as limits
from pipeline.campus_pulse import author, board
from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics, record_attempt, record_dispatch

GUEST = Identity("GUEST-1", "guest")
STUDENT = Identity("S1", "student", email="one@dau.ac.in")
OFF_TOPIC = {"answer": "I can only help with campus questions.", "status": "blocked", "failure_stage": "off_topic"}
ANSWER = {"answer": "The library opens at 9.", "sources": []}


@pytest.fixture(autouse=True)
def chat(monkeypatch):
    memory = NS(summary_max_tokens=512, prepare=lambda *a: NS(
        history=[], summary="", summary_changed=False, folded_turns=0, should_fork=False))
    limits.reset_store_for_tests()
    monkeypatch.setenv("AURA_QUOTA_NO_KEY", "3")
    monkeypatch.setenv("AURA_PLATFORM_DAILY_CAP", "100")
    monkeypatch.setenv("AURA_GUEST_DAILY_SHARE", "50")
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "true")
    monkeypatch.setenv("INTERNAL_RESOLVE_SECRET", "test-secret")
    monkeypatch.setattr("pipeline.inference_router.InferenceRouter.platform_key_count", lambda: 1)
    monkeypatch.setattr(chat_routes, "resolve_effective_role", lambda identity: identity.role)
    monkeypatch.setattr(chat_routes, "_scope_resolver", NS(resolve=lambda identity, role: RequestContext(identity, role, None)))
    monkeypatch.setattr(chat_routes, "get_conversation_memory", lambda: memory)
    monkeypatch.setattr(chat_routes, "get_user_memory_store", lambda: NS(get=lambda *a, **k: "", merge=lambda *a, **k: None))
    monkeypatch.setattr(chat_routes, "get_response_cache", lambda: None)
    monkeypatch.setattr(chat_routes, "record_query_trace_async", Mock())
    monkeypatch.setattr(chat_routes, "load_keys", lambda _: None)
    monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(4))
    yield
    limits.reset_store_for_tests()


def answers(monkeypatch, result, *, outcome="completed", deltas=()):
    """The chat pipeline, reduced to one provider call and its result."""
    def ask(on_delta=None, **_):
        if outcome:
            record_dispatch()
            record_attempt("groq", "model", "answer", outcome)
        for text in deltas if on_delta else ():
            on_delta(text)
        if isinstance(result, Exception):
            raise result
        return dict(result)
    monkeypatch.setattr(chat_routes, "get_aura", lambda: NS(ask=ask))


def ask(identity, *, stream=False, stop_after=None, question="When does the library open?"):
    async def run():
        chat_routes.chat_queue_lock = asyncio.Semaphore(4)  # Restored by the fixture.
        body = ChatRequest(question=question, threadId="t")
        if not stream:
            return await chat_routes.chat(None, body, identity)
        response = await chat_routes.chat_stream(None, body, identity)
        gone, seen = asyncio.Event(), []

        async def receive():
            await gone.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if b"text-delta" in message.get("body", b""):
                seen.append(message["body"])
                if stop_after is not None and len(seen) >= stop_after:
                    gone.set()
                    await asyncio.sleep(1)  # The reader has left and takes nothing more.

        await asyncio.wait_for(response({"type": "http"}, receive, send), 5)
        return seen
    return asyncio.run(run())


def left(identity=GUEST):
    store = limits._get_store()
    return (limits.peek_remaining(identity.email or identity.erp_id, identity.role),
            store.remaining(limits.PLATFORM_BUCKET, 100), store.remaining(limits.GUEST_BUCKET, 50))


@pytest.mark.parametrize("stream", [False, True])
def test_a_question_without_an_answer_is_given_back_but_the_shared_call_counts(monkeypatch, stream):
    answers(monkeypatch, OFF_TOPIC)
    ask(GUEST, stream=stream)
    assert left() == (3, 99, 49)


@pytest.mark.parametrize("stream", [False, True])
def test_only_so_many_questions_are_given_back(monkeypatch, stream):
    answers(monkeypatch, OFF_TOPIC)
    for _ in range(6):  # Three are given back and three count.
        ask(GUEST, stream=stream)
    assert left() == (0, 94, 44)
    with pytest.raises(HTTPException) as refused:
        ask(GUEST, stream=stream)
    assert refused.value.status_code == 429


def test_leaving_in_the_middle_of_an_answer_counts_the_shared_call(monkeypatch):
    answers(monkeypatch, ANSWER, outcome="stream_opened", deltas=["The library ", "opens at 9."])
    # The pipeline is held open so that the reader leaves before it is done.
    inner = chat_routes.get_aura().ask

    def slow(**kwargs):
        result = inner(**kwargs)
        time.sleep(0.3)
        return result
    monkeypatch.setattr(chat_routes, "get_aura", lambda: NS(ask=slow))
    for _ in range(6):
        ask(GUEST, stream=True, stop_after=1)
    assert left() == (0, 94, 44)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("outcome", [None, "http_429", "http_503"])
def test_everything_comes_back_when_no_provider_did_any_work(monkeypatch, stream, outcome):
    answers(monkeypatch, {"answer": "Please try again.", "status": "failed"}, outcome=outcome)
    for _ in range(5):
        ask(GUEST, stream=stream)
    assert left() == (3, 100, 50)


def test_a_call_in_progress_counts_as_used():
    diagnostics = QueryDiagnostics()
    with collect_diagnostics(diagnostics):
        assert not diagnostics.model_was_used()
        record_dispatch()
        assert diagnostics.model_was_used()
        record_attempt("groq", "model", "answer", "http_429")
        assert not diagnostics.model_was_used()


def pulse_turn(monkeypatch):
    ctx = RequestContext(STUDENT, "student", None, pulse_write_only=True)
    monkeypatch.setattr(chat_routes.pulse, "request_context", lambda *a, **k: ctx)
    answers(monkeypatch, {"answer": "Campus Pulse draft", "pulse_contribution": True, "is_personal_data": True})


def test_chat_posts_and_page_posts_share_one_daily_limit(monkeypatch):
    monkeypatch.setenv("AURA_PULSE_DAILY_POSTS", "4")
    pulse_turn(monkeypatch)
    for _ in range(2):
        ask(STUDENT, question="Post a review of IT314: 4/5")

    def draft(*args, **kwargs):
        record_dispatch()
        record_attempt("groq", "model", "utility", "completed")
        return {"id": "draft"}
    monkeypatch.setattr(board, "draft", draft)
    body = pulse_routes.DraftIn(subject="course:IT314", text="The labs helped a lot.", rating=4)
    for _ in range(2):
        assert pulse_routes.write_draft(body, author(STUDENT)) == {"id": "draft"}
    assert left(STUDENT)[:2] == (3, 96)  # No question was used, and each check counts for the shared keys.

    with pytest.raises(HTTPException) as page:
        pulse_routes.write_draft(body, author(STUDENT))
    with pytest.raises(HTTPException) as turn:
        ask(STUDENT, question="Post a review of IT314: 4/5")
    assert page.value.status_code == turn.value.status_code == 429
    assert "Campus Pulse posts (4/day)" in page.value.detail and page.value.detail == turn.value.detail


def test_a_page_post_refused_before_the_check_uses_nothing(monkeypatch):
    def refuse(*args, **kwargs):
        raise board.PulseError(422, "Pick a rating from 1 to 5.")
    monkeypatch.setattr(board, "draft", refuse)
    body = pulse_routes.DraftIn(subject="course:IT314", text="The labs helped a lot.")
    with pytest.raises(HTTPException):
        pulse_routes.write_draft(body, author(STUDENT))
    assert limits._get_store().remaining(limits.CONTRIBUTION_PREFIX + author(STUDENT), 20) == 20
    assert left(STUDENT)[1] == 100


def test_the_page_stops_at_the_shared_limit(monkeypatch):
    monkeypatch.setenv("AURA_PLATFORM_DAILY_CAP", "1")
    monkeypatch.setattr(board, "draft", lambda *a, **k: record_dispatch() or {"id": "draft"})
    body = pulse_routes.DraftIn(subject="course:IT314", text="The labs helped a lot.", rating=4)
    pulse_routes.write_draft(body, author(STUDENT))
    with pytest.raises(HTTPException) as refused:
        pulse_routes.write_draft(body, author(STUDENT))
    assert "shared daily limit" in refused.value.detail


def test_a_post_found_after_the_limit_stays_a_question(monkeypatch):
    monkeypatch.setenv("AURA_PULSE_DAILY_POSTS", "1")
    answers(monkeypatch, {"answer": "Campus Pulse draft", "pulse_contribution": True, "is_personal_data": True})
    ask(STUDENT)
    assert left(STUDENT)[0] == 3
    ask(STUDENT)
    assert left(STUDENT)[0] == 2


def test_one_network_cannot_use_every_guest_question(monkeypatch):
    answers(monkeypatch, ANSWER)
    monkeypatch.setenv("AURA_PLATFORM_DAILY_CAP", "20")  # So 10 for guests, 5 of them for one network.
    for number in range(5):
        ask(Identity(f"GUEST-{number}", "guest", guest_source="campus"))
    with pytest.raises(HTTPException) as refused:
        ask(Identity("GUEST-6", "guest", guest_source="campus"))
    assert refused.value.headers["X-Quota-Scope"] == "platform"
    assert refused.value.detail.startswith("Guests on your network have used their questions for today. Sign in")
    assert ask(Identity("GUEST-7", "guest", guest_source="home"))["answer"] == ANSWER["answer"]
    assert ask(STUDENT)["answer"] == ANSWER["answer"]


@pytest.mark.parametrize("role, claim, kept", [
    ("guest", "abc", "abc"), ("guest", "x" * 65, None), ("guest", 5, None), ("guest", None, None), ("student", "abc", None),
])
def test_only_a_guest_token_carries_a_network(monkeypatch, role, claim, kept):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", "test-only-internal-secret-for-guests")
    token = jwt.encode({"erpId": "GUEST-1", "role": role, "guestSource": claim, "exp": int(time.time()) + 60,
                        "iss": INTERNAL_JWT_ISSUER, "aud": INTERNAL_JWT_AUDIENCE},
                       "test-only-internal-secret-for-guests", algorithm=ALGORITHM)
    identity = require_identity(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
    assert identity.guest_source == kept
    assert "guest_source" not in identity.as_dict()
