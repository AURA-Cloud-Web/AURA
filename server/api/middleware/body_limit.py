"""How much of a request the server reads.

A route checks who is asking only after the whole body has been read, so the
size is checked here first. The small instance has little memory to spare, and
no page of the site sends more than these limits.
"""
from __future__ import annotations

from typing import Callable, Optional

from fastapi import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api.schemas import MAX_AUDIO_BYTES, MAX_IMAGE_BYTES

_KB = 1024
_MB = 1024 * _KB
# A form adds its field names and boundaries to the file.
_FORM_OVERHEAD = 256 * _KB

DEFAULT_LIMIT = 256 * _KB
# Without a valid sign-in, only the site's own small internal calls have a body to read.
UNSIGNED_LIMIT = 64 * _KB
LIMITS = {
    "/chat": 3 * _MB,  # 20 earlier messages of 20,000 characters, in any script
    "/chat/stream": 3 * _MB,
    "/history": 5 * _MB,  # the site's host accepts 4.5 MB
    "/speech": MAX_AUDIO_BYTES + _FORM_OVERHEAD,
    "/bug-report": MAX_IMAGE_BYTES + _FORM_OVERHEAD,
}


class RequestSizeLimit:
    def __init__(self, app: ASGIApp, identify: Callable[[str], Optional[str]]) -> None:
        self.app = app
        self.identify = identify

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        limit = LIMITS.get(scope["path"].rstrip("/"), DEFAULT_LIMIT)
        refusal = HTTPException(413, "This request is too large.", headers={"Connection": "close"})
        if limit > UNSIGNED_LIMIT and not self._signed(headers):
            limit = UNSIGNED_LIMIT
            refusal = HTTPException(401, "Please sign in again.", headers={"Connection": "close"})

        declared = headers.get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            await _refuse(refusal)(scope, receive, send)
            return

        received = 0
        started = False

        async def counted_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # FastAPI answers with an HTTPException raised while it reads a body.
                    raise refusal
            return message

        async def watched_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted_receive, watched_send)
        except HTTPException as exc:
            if exc is not refusal or started:
                raise
            await _refuse(refusal)(scope, receive, send)

    def _signed(self, headers: dict) -> bool:
        authorization = headers.get(b"authorization", b"").decode("latin-1")
        return authorization[:7].lower() == "bearer " and bool(self.identify(authorization[7:].strip()))


def _refuse(refusal: HTTPException) -> JSONResponse:
    return JSONResponse({"detail": refusal.detail}, refusal.status_code, headers=refusal.headers)
