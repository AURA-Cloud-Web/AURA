"""Safe retries for requests that create something.

A phone on campus Wi-Fi can lose the answer to a request that succeeded. When
the person tries again, the site sends the same Idempotency-Key header, and
the first answer is returned instead of a second goal, event or report.
Requests without the header behave as they always did.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from typing import Callable, Optional

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from db.connection import get_conn

logger = logging.getLogger(__name__)

# POST /calendar/bookings is not here: it stores its own key with the booking.
_ROUTES = re.compile(
    r"/bug-report"
    r"|/calendar/goals"
    r"|/calendar/shared-events"
    r"|/calendar/bookings/[^/]+/(?:confirm|reschedule|cancel)"
    r"|/admin/users/[^/]+/bindings"
)
_KEY = re.compile(r"[A-Za-z0-9._:-]{8,128}")
_MAX_JSON_BYTES = 256 * 1024
# A process that dies mid-request leaves its key claimed. After this long the
# key can be claimed again. It is longer than any time limit of the site.
_STALE_SECONDS = 120
_KEEP = "1 day"


def _claim(erp_id: str, key: str, request_hash: str) -> Optional[dict]:
    """Claim the key. Returns None when this request should run, or the row that holds it."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM idempotency_keys WHERE created_at < now() - %s::interval", (_KEEP,))
        cur.execute(
            """
            INSERT INTO idempotency_keys (erp_id, key, request_hash) VALUES (%s, %s, %s)
            ON CONFLICT (erp_id, key) DO UPDATE SET created_at = now()
              WHERE idempotency_keys.status_code IS NULL
                AND idempotency_keys.request_hash = EXCLUDED.request_hash
                AND idempotency_keys.created_at < now() - %s * interval '1 second'
            RETURNING 1
            """,
            (erp_id, key, request_hash, _STALE_SECONDS),
        )
        if cur.fetchone():
            return None
        cur.execute(
            "SELECT request_hash, status_code, response FROM idempotency_keys WHERE erp_id = %s AND key = %s",
            (erp_id, key),
        )
        row = cur.fetchone()
        # The first request can fail and release the key between the two statements.
        return dict(row) if row else {"request_hash": request_hash, "status_code": None, "response": None}


def _finish(erp_id: str, key: str, status: int, body: bytes) -> None:
    """Keep a successful answer. Release the key after any other, so a retry runs again."""
    with get_conn() as conn, conn.cursor() as cur:
        if 200 <= status < 300:
            cur.execute(
                "UPDATE idempotency_keys SET status_code = %s, response = %s::jsonb WHERE erp_id = %s AND key = %s",
                (status, json.dumps(json.loads(body)), erp_id, key),
            )
        else:
            cur.execute("DELETE FROM idempotency_keys WHERE erp_id = %s AND key = %s", (erp_id, key))


async def _read_json_body(receive: Receive) -> Optional[bytes]:
    """The whole body, or None if the client left or sent more than a JSON request should hold."""
    body = b""
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        body += message.get("body", b"")
        if len(body) > _MAX_JSON_BYTES:
            return None
        if not message.get("more_body"):
            return body


class IdempotencyKeys:
    def __init__(self, app: ASGIApp, identify: Callable[[str], Optional[str]]) -> None:
        self.app = app
        self.identify = identify

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST" or not _ROUTES.fullmatch(scope["path"]):
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        key = headers.get(b"idempotency-key", b"").decode("latin-1")
        token = headers.get(b"authorization", b"").decode("latin-1")
        erp_id = self.identify(token[7:].strip()) if token[:7].lower() == "bearer " else None
        # Guests share one identity, so a key could reach another guest's answer.
        # An unsigned request goes on to be refused by the route itself.
        if not key or not erp_id or erp_id == "GUEST" or not os.getenv("AUTH_DB_URL"):
            await self.app(scope, receive, send)
            return
        if not _KEY.fullmatch(key):
            await JSONResponse({"detail": "Invalid Idempotency-Key."}, 400)(scope, receive, send)
            return

        digest = hashlib.sha256(scope["path"].encode())
        inner_receive = receive
        # A multipart body has a new boundary on every attempt, so only JSON is compared.
        if headers.get(b"content-type", b"").startswith(b"application/json"):
            body = await _read_json_body(receive)
            if body is None:
                await JSONResponse({"detail": "Request body too large."}, 413)(scope, receive, send)
                return
            digest.update(b"\0" + body)
            pending = [{"type": "http.request", "body": body, "more_body": False}]

            async def inner_receive() -> Message:
                return pending.pop() if pending else await receive()

        request_hash = digest.hexdigest()
        try:
            earlier = await run_in_threadpool(_claim, erp_id, key, request_hash)
        except Exception as exc:
            # The route needs the same database and will report the outage itself.
            logger.warning("[idempotency] key store unavailable: %s", type(exc).__name__)
            await self.app(scope, inner_receive, send)
            return
        if earlier is not None:
            await self._answer_repeat(earlier, request_hash)(scope, receive, send)
            return
        await self._run_and_keep(scope, inner_receive, send, erp_id, key)

    @staticmethod
    def _answer_repeat(earlier: dict, request_hash: str) -> JSONResponse:
        if earlier["request_hash"] != request_hash:
            return JSONResponse({"detail": "This Idempotency-Key was already used for a different request."}, 422)
        if earlier["status_code"] is None:
            return JSONResponse(
                {"detail": "Your first request is still being processed. Please try again in a moment."},
                409, headers={"Retry-After": "2"},
            )
        return JSONResponse(earlier["response"], earlier["status_code"], headers={"Idempotent-Replayed": "true"})

    async def _run_and_keep(self, scope: Scope, receive: Receive, send: Send, erp_id: str, key: str) -> None:
        start: Message = {}
        body = b""

        async def hold(message: Message) -> None:
            # These routes answer with one small JSON record. It is stored before
            # it is sent, so an answer lost on the way can be repeated.
            nonlocal start, body
            if message["type"] == "http.response.start":
                start = message
                return
            if message["type"] != "http.response.body":
                await send(message)
                return
            body += message.get("body", b"")
            if not message.get("more_body"):
                await self._keep(erp_id, key, start["status"], body)
                await send(start)
                await send({"type": "http.response.body", "body": body})

        try:
            await self.app(scope, receive, hold)
        except BaseException:
            await self._keep(erp_id, key, 500, b"")
            raise

    @staticmethod
    async def _keep(erp_id: str, key: str, status: int, body: bytes) -> None:
        try:
            await run_in_threadpool(_finish, erp_id, key, status, body)
        except Exception as exc:
            # The work is done, so the person still gets their answer.
            logger.warning("[idempotency] could not store an answer: %s", type(exc).__name__)
