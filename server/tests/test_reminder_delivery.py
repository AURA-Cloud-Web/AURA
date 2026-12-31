"""A reminder that cannot be delivered is one device's problem, and a stopped backend makes up for the minutes it missed."""
import asyncio
import base64
import datetime

import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import timetable_routes
from helpers import make_auth_headers
from pipeline.timetable import notifier, service

AT_0750 = datetime.datetime(2026, 9, 21, 7, 50, tzinfo=service._IST)


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


KEY = ec.generate_private_key(ec.SECP256R1()).public_key()
P256DH = b64(KEY.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
AUTH = b64(b"0123456789abcdef")
BAD_KEYS = [("not-a-key", AUTH), (P256DH[:40], AUTH), (b64(b"\x04" + b"1" * 64), AUTH), (P256DH, "short"), (P256DH, "?" * 22)]


@pytest.fixture
def push(monkeypatch):
    """Students S1 to S3 with a class at 8:00. The push service is a list."""
    vapid = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big")
    monkeypatch.setenv("VAPID_PRIVATE_KEY", b64(vapid))
    devices = [{"id": n, "erp_id": f"S{n}", "endpoint": f"https://fcm.googleapis.com/{n}", "p256dh": P256DH, "auth_key": AUTH}
               for n in (1, 2, 3)]
    log = type("Push", (), {"devices": devices, "sent": [], "off": [], "down": set()})()

    def post(self, url, timeout=None, headers=None, **_):
        if url[-1] in log.down:
            raise requests.ConnectionError("down")
        log.sent.append((url[-1], timeout, int(headers["ttl"])))
        answer = requests.Response()
        answer.status_code = 201
        return answer

    claims = set()
    monkeypatch.setattr(requests.Session, "post", post)
    monkeypatch.setattr(notifier.socket, "getaddrinfo", lambda *a, **k: [])
    monkeypatch.setattr(notifier.db_conn, "execute", lambda sql, params=None: log.off.append(params[0]))
    monkeypatch.setattr(notifier.redis_client, "available", lambda: True)
    monkeypatch.setattr(notifier.redis_client, "set_if_not_exists", lambda key, ttl_seconds: key not in claims and not claims.add(key))
    monkeypatch.setattr(notifier, "_record_sent", lambda *a: None)
    monkeypatch.setattr(notifier, "_get_active_subscriptions", lambda: devices)
    monkeypatch.setattr(notifier, "_send_exam_reminders", lambda now: 0)
    monkeypatch.setattr(notifier.feature_switches, "is_on", lambda _: True)
    monkeypatch.setattr(notifier, "_class_batch", lambda erp_ids, now: (True, None))
    monkeypatch.setattr(service, "with_course_names", lambda timetable: timetable)
    monkeypatch.setattr(service, "find_slots_starting_in", lambda erp_id, minutes, now: [] if f"{now:%H:%M}" != "07:50" else [
        {"session_type": "lecture", "course_code": "IT314", "course_name": "SE", "start_time": "08:00", "room": "LT-1"}])
    return log


@pytest.mark.parametrize("keys", BAD_KEYS)
def test_a_device_with_unusable_keys_is_switched_off_and_the_others_are_told(push, keys):
    push.devices[0] |= {"p256dh": keys[0], "auth_key": keys[1]}
    assert notifier.run_scheduler_tick(AT_0750) == 2
    assert [device for device, *_ in push.sent] == ["2", "3"] and push.off == [1]


def test_a_push_host_that_is_down_does_not_stop_the_others(push):
    push.down = {"1"}
    assert notifier.run_scheduler_tick(AT_0750) == 2
    assert push.off == []


def test_a_failure_around_one_reminder_does_not_stop_the_others(push, monkeypatch):
    real = notifier._already_notified
    monkeypatch.setattr(notifier, "_already_notified", lambda erp_id, *a: 1 / 0 if erp_id == "S1" else real(erp_id, *a))
    assert notifier.run_scheduler_tick(AT_0750) == 2


def test_a_reminder_waits_for_a_sleeping_phone_until_the_class_and_never_hangs(push):
    notifier.run_scheduler_tick(AT_0750)
    assert push.sent[0] == ("1", notifier.PUSH_TIMEOUT_SECONDS, 600)
    assert notifier.send_push(push.devices[0], "Meeting", "Confirmed")
    assert push.sent[-1][2] == notifier.PUSH_TTL_SECONDS


@pytest.mark.parametrize("keys", BAD_KEYS)
def test_a_browser_with_unusable_keys_cannot_subscribe(push, keys):
    app = FastAPI()
    app.include_router(timetable_routes.push_router)
    with TestClient(app) as client:
        answer = client.post("/push/subscribe", headers=make_auth_headers("S1", "student"), json={
            "endpoint": "https://fcm.googleapis.com/1", "keys": {"p256dh": keys[0], "auth": keys[1]}})
    assert answer.status_code == 400 and push.off == []


def run_loop_once(monkeypatch, now, stored):
    kept, handled = {}, []
    if stored:
        kept[notifier._LAST_MINUTE_KEY] = stored.isoformat()

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    async def stop(_):
        raise asyncio.CancelledError
    monkeypatch.setattr(notifier.datetime, "datetime", Clock)
    monkeypatch.setattr(notifier.redis_client, "get_value", kept.get)
    monkeypatch.setattr(notifier.redis_client, "set_value", lambda key, value, ttl: kept.update({key: value}) or True)
    real = notifier.run_scheduler_tick
    monkeypatch.setattr(notifier, "run_scheduler_tick",
                        lambda minute, minutes_late: handled.append((f"{minute:%H:%M}", minutes_late)) or real(minute, minutes_late=minutes_late))
    monkeypatch.setattr(notifier.asyncio, "sleep", stop)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(notifier._scheduler_loop())
    return handled, kept[notifier._LAST_MINUTE_KEY]


def test_a_new_process_makes_up_for_the_minutes_since_the_last_one(push, monkeypatch):
    titles = []
    real = notifier.send_push
    monkeypatch.setattr(notifier, "send_push", lambda sub, title, body, **kw: titles.append((title, kw["ttl"])) or real(sub, title, body, **kw))
    woke = AT_0750 + datetime.timedelta(minutes=6)
    handled, last = run_loop_once(monkeypatch, woke, AT_0750 - datetime.timedelta(hours=9))
    assert handled[0] == ("07:48", 8) and handled[-1] == ("07:56", 0)
    assert titles == [("Lecture in 4 minutes", 240)] * 3
    assert last == woke.isoformat()


def test_a_first_start_handles_this_minute_only(push, monkeypatch):
    assert run_loop_once(monkeypatch, AT_0750, None)[0] == [("07:50", 0)]
