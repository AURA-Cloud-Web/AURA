"""Oversized and mistyped input is refused with a clear 422 or 400, before any work is done."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api.api import app
from api.auth import Identity, require_identity
from api.calendar_body import checked_body
from api.upload_checks import is_audio, is_image


@pytest.fixture
def client():
    app.dependency_overrides[require_identity] = lambda: Identity(erp_id="202401010", role="student")
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


@pytest.mark.parametrize("change, message", [
    ({"title": "x" * 251}, "title can be at most 250 characters."),
    ({"description": "x" * 2001}, "description can be at most 2000 characters."),
    ({"duration_minutes": "abc"}, "duration_minutes must be a whole number."),
    ({"duration_minutes": 10**9}, "duration_minutes must be between 1 and 1440."),
    ({"participant_erp_ids": ["1"] * 201}, "participant_erp_ids has too many entries."),
    ({"participants": [{"erp_id": "x" * 300}]}, "erp_id can be at most 256 characters."),
])
def test_a_booking_that_makes_no_sense_is_refused(client, change, message):
    answer = client.post("/calendar/bookings", json={"title": "Meet", "start_at": "2027-01-05T10:00:00+05:30", **change})
    assert (answer.status_code, answer.json()["detail"]) == (422, message)


def test_deep_nesting_is_refused():
    with pytest.raises(HTTPException):
        checked_body({"a": [[[["x"]]]]})


def test_an_ordinary_booking_is_untouched():
    body = {"title": "Meet", "description": "x" * 2000, "duration_minutes": 30, "sync_to_google": None,
            "participants": [{"erp_id": "1", "required": True}], "location": None}
    assert checked_body(body) is body


@pytest.mark.parametrize("start", [
    b"\x1a\x45\xdf\xa3....", b"OggS....", b"fLaC....", b"ID3.....", b"RIFF....WAVE", b"\0\0\0\x1cftypiso5", b"\xff\xfb\x90\x00",
])
def test_recordings_are_recognised(start):
    assert is_audio(start) and not is_image(start)


@pytest.mark.parametrize("start", [b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff\xe0", b"GIF89a", b"RIFF....WEBP"])
def test_pictures_are_recognised(start):
    assert is_image(start)


def test_a_renamed_file_is_not_sent_for_transcription(client, monkeypatch):
    from pipeline import speech

    monkeypatch.setattr(speech, "transcribe_audio", lambda *a, **k: pytest.fail("must not be called"))
    answer = client.post("/speech", files={"file": ("voice.webm", b"<html>not sound</html>", "audio/webm")})
    assert (answer.status_code, answer.json()["detail"]) == (400, "This file is not a sound recording")
