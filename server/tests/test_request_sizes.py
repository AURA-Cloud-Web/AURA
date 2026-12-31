"""How much of a request the API reads, signed in or not."""
import asyncio
import json
import time

import jwt
import pytest
from fastapi.testclient import TestClient

from api.app import app
from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
from api.middleware.body_limit import DEFAULT_LIMIT, LIMITS, UNSIGNED_LIMIT

SECRET = "test-only-internal-secret-for-request-sizes"
CHUNK = 64 * 1024


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", SECRET)


def sign_in(role="student"):
    claims = {"erpId": "202400001", "role": role, "iss": INTERNAL_JWT_ISSUER, "aud": INTERNAL_JWT_AUDIENCE,
              "exp": int(time.time()) + 60}
    return "Bearer " + jwt.encode(claims, SECRET, algorithm=ALGORITHM)


def post(path, total, *, token=None, declare=False, content_type="application/json", head=b""):
    """Send `total` bytes in pieces. Returns the status and how many bytes the API took."""
    sent, taken = [], 0
    pieces = [head] if head else []
    pieces += [b" " * min(CHUNK, total - at) for at in range(0, total, CHUNK)]
    headers = [(b"content-type", content_type.encode())]
    if token:
        headers.append((b"authorization", token.encode()))
    if declare:
        headers.append((b"content-length", str(sum(map(len, pieces))).encode()))

    async def receive():
        nonlocal taken
        if not pieces:
            return {"type": "http.request", "body": b"", "more_body": False}
        piece = pieces.pop(0)
        taken += len(piece)
        return {"type": "http.request", "body": piece, "more_body": bool(pieces)}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": headers,
             "client": ("192.0.2.9", 1234), "server": ("testserver", 80)}
    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    return start["status"], taken


FORM = "multipart/form-data; boundary=x"
FORM_HEAD = (b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.webm"\r\n'
             b"Content-Type: audio/webm\r\n\r\n")


@pytest.mark.parametrize("path, content_type, head", [
    ("/chat", "application/json", b""),
    ("/chat/stream", "application/json", b""),
    ("/history", "application/json", b""),
    ("/speech", FORM, FORM_HEAD),
    ("/bug-report", FORM, FORM_HEAD),
])
@pytest.mark.parametrize("token", [None, "Bearer not-a-token"])
def test_a_large_request_without_a_sign_in_is_refused_early(path, content_type, head, token):
    status, taken = post(path, 8 * 1024 * 1024, token=token, content_type=content_type, head=head)
    assert status == 401
    assert taken <= UNSIGNED_LIMIT + 2 * CHUNK


@pytest.mark.parametrize("path", ["/chat", "/calendar/goals", "/admin/users/202400001/bindings", "/internal/errors"])
def test_a_large_request_with_a_sign_in_is_refused_at_its_limit(path):
    limit = LIMITS.get(path, DEFAULT_LIMIT)
    status, taken = post(path, limit + 4 * 1024 * 1024, token=sign_in())
    assert status == 413
    assert taken <= limit + CHUNK


def test_a_declared_size_is_enough_to_refuse():
    assert post("/chat", 8 * 1024 * 1024, token=sign_in(), declare=True) == (413, 0)
    assert post("/chat", 8 * 1024 * 1024, declare=True) == (401, 0)


def test_the_longest_chat_and_recording_still_fit():
    turn = {"role": "assistant", "content": "म" * 20_000}
    longest = json.dumps({"question": "म" * 2000, "history": [turn] * 20, "summary": "म" * 20_000}, ensure_ascii=False)
    assert len(longest.encode()) < LIMITS["/chat"]
    assert LIMITS["/speech"] > 25 * 1024 * 1024
    # Reading ends at the check for a sign-in or the body, not at the size limit.
    assert post("/chat", 2 * 1024 * 1024, token=sign_in())[0] == 422


def test_a_small_request_without_a_sign_in_gets_the_usual_answer():
    client = TestClient(app)
    answer = client.post("/chat", json={"question": "hello"})
    assert (answer.status_code, answer.json()["detail"]) == (401, "Authorization header missing")
    assert client.post("/no-such-page", json={}).status_code == 404
