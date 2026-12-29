"""Outgoing look-ups that are not on the list are logged, or blocked when asked."""
import socket

import pytest
import requests

from api import egress


@pytest.fixture
def mode(monkeypatch):
    monkeypatch.setattr(egress, "_seen", set())
    monkeypatch.setenv("REDIS_URL", "rediss://default:secret@eu1-cache.example.net:6379")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "aura-x.svc.example.org")

    def start(name):
        monkeypatch.setenv("AURA_OUTGOING", name)
        egress.watch()
    yield start
    monkeypatch.setenv("AURA_OUTGOING", "off")
    egress.watch()


@pytest.mark.parametrize("host, expected", [
    ("api.groq.com", True), ("aura-1.svc.aped.pinecone.io", True), ("lambda.ap-southeast-2.amazonaws.com", True),
    ("wns2.notify.windows.com", True), ("eu1-cache.example.net", True), ("aura-x.svc.example.org", True),
    ("127.0.0.1", True), ("localhost", True), ("0.0.0.0", True),
    ("evilgroq.com", False), ("groq.com.evil.net", False), ("169.254.169.254", False), ("10.0.0.5", False),
])
def test_the_list(mode, host, expected):
    mode("log")
    assert egress.allowed(host) is expected


def test_block_stops_a_request_and_a_library_sees_a_connection_error(mode, caplog):
    mode("block")
    with pytest.raises(requests.ConnectionError):
        requests.get("http://169.254.169.254/latest/meta-data", timeout=2, proxies={"http": None})
    with pytest.raises(OSError, match="not allowed"):
        socket.getaddrinfo("somewhere.example.com", 443)
    socket.getaddrinfo("localhost", 80)
    assert "somewhere.example.com is not on the list" in caplog.text


def test_log_lets_it_through_and_names_a_host_once(mode, caplog):
    mode("log")
    for _ in range(3):
        socket.getaddrinfo("192.0.2.1", 443)     # an address, so nothing is really looked up
    assert caplog.text.count("192.0.2.1 is not on the list") == 1
