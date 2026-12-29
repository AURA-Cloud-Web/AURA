"""Checks the size and type of what the booking and campus event routes accept.

Those routes take several spellings of the same field, so they read a plain dict and the
services behind them judge what it means. Nothing capped it on the way: a title could be a
megabyte, a booking could name a thousand people, and "abc" as a duration ended in a 500.
"""
from typing import Any

from fastapi import Body, HTTPException

# The same limits as the campus event model (booking_schemas.SharedEventRecord).
_TEXT_LIMITS = {"title": 250, "description": 2000, "notes": 2000, "note": 2000, "reason": 500,
                "location": 256, "meeting_link": 1024}
_OTHER_TEXT = 256
_MAX_ITEMS = 200
_MAX_FIELDS = 60
_WHOLE_NUMBERS = {"duration_minutes": (1, 24 * 60), "limit": (1, 200)}


def _refuse(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


def _check(name: str, value: Any, depth: int = 0) -> None:
    if isinstance(value, str):
        limit = _TEXT_LIMITS.get(name, _OTHER_TEXT)
        if len(value) > limit:
            raise _refuse(f"{name} can be at most {limit} characters.")
    elif isinstance(value, (list, dict)):
        if depth >= 3 or len(value) > _MAX_ITEMS:
            raise _refuse(f"{name} has too many entries.")
        for key, item in value.items() if isinstance(value, dict) else ((name, item) for item in value):
            _check(str(key)[:64], item, depth + 1)


def checked_body(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if len(body) > _MAX_FIELDS:
        raise _refuse("The request has too many fields.")
    for name, value in body.items():
        _check(name[:64], value)
        if name in _WHOLE_NUMBERS and value is not None:
            low, high = _WHOLE_NUMBERS[name]
            try:
                number = int(value)
            except (TypeError, ValueError, OverflowError):
                raise _refuse(f"{name} must be a whole number.") from None
            if not low <= number <= high:
                raise _refuse(f"{name} must be between {low} and {high}.")
    return body


def checked_optional_body(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    return checked_body(body)
