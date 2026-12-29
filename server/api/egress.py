"""Which addresses the backend may look up, so a stray or planted request stands out.

AURA only talks to a short list of services. Render's free plan can't limit outgoing traffic,
so this does it inside the process: every host name a Python library is about to look up is
compared with that list. AURA_OUTGOING says what happens to one that isn't on it:

  log    (default) the request goes on and the server log names the host, once
  block  the look-up fails, as if the host did not exist
  off    nothing is checked

Hosts named in the backend's own settings (AUTH_DB_URL, REDIS_URL, PINECONE_INDEX_HOST and so on)
are always allowed. This is a net under the code, not a wall: a library written in C that opens
its own connections, such as the database driver, does not pass through here.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import sys
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# A name also covers everything under it.
ALLOWED = (
    "groq.com", "googleapis.com", "accounts.google.com",        # answers, Google Calendar, Android push
    "pinecone.io", "amazonaws.com",                             # search and reranking
    "upstash.io", "supabase.co", "supabase.com",
    "smith.langchain.com",                                      # tracing, when it is on
    "push.services.mozilla.com", "push.apple.com", "notify.windows.com",
)
_SETTING_ENDINGS = ("_URL", "_HOST", "_ORIGIN", "_ENDPOINT", "_BASE")

_mode = "off"
_from_settings: frozenset[str] = frozenset()
_seen: set[str] = set()
_watching = False


def _hosts_in_settings() -> frozenset[str]:
    hosts = set()
    for name, value in os.environ.items():
        if name.endswith(_SETTING_ENDINGS) and value.strip():
            value = value.strip()
            try:
                host = urlsplit(value if "://" in value else f"//{value}").hostname
            except ValueError:
                continue
            if host:
                hosts.add(host.lower())
    return frozenset(hosts)


def allowed(host: str) -> bool:
    host = host.lower().rstrip(".")
    if not host or host == "localhost" or host in _from_settings:
        return True
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return any(host == name or host.endswith("." + name) for name in ALLOWED)
    # Nothing in AURA uses a bare address, except to listen on or to reach itself.
    return address.is_loopback or address.is_unspecified


def _hook(event: str, args: tuple) -> None:
    if event != "socket.getaddrinfo" or _mode == "off":
        return
    host = args[0]
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str) or allowed(host):
        return
    if host not in _seen and len(_seen) < 200:
        _seen.add(host)
        logger.warning("[outgoing] %s is not on the list in api/egress.py (%s)", host,
                       "blocked" if _mode == "block" else "allowed for now")
    if _mode == "block":
        raise OSError(f"Outgoing requests to {host} are not allowed (AURA_OUTGOING=block)")


def watch() -> None:
    """Starts checking. Python can't remove such a hook again, so it is added once."""
    global _mode, _from_settings, _watching
    mode = os.environ.get("AURA_OUTGOING", "log").strip().lower()
    _mode = mode if mode in ("log", "block", "off") else "log"
    _from_settings = _hosts_in_settings()
    if not _watching and _mode != "off":
        sys.addaudithook(_hook)
        _watching = True
