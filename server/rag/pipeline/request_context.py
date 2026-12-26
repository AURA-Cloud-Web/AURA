"""The id that ties together every log line written for one HTTP request."""
from contextvars import Context, ContextVar

_request_id: ContextVar[str | None] = ContextVar("aura_request_id", default=None)


def bind_request_id(request_id: str) -> None:
    _request_id.set(request_id)


def current_request_id() -> str | None:
    return _request_id.get()


def copy_request_context(context: Context) -> None:
    context.run(_request_id.set, _request_id.get())
