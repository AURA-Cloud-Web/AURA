"""Check that a deployed copy of the AURA site works, before or after people reach it.

    python scripts/check_site.py https://aura-dau-web.vercel.app

It reads public pages only and changes nothing. Exit codes: 0 works, 1 broken,
3 the copy is behind Vercel's sign-in, so it could not be checked.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def fetch(url):
    headers = {"User-Agent": "aura-deploy-check"}
    if secret := os.getenv("VERCEL_AUTOMATION_BYPASS_SECRET"):
        headers["x-vercel-protection-bypass"] = secret
    try:
        with _open(urllib.request.Request(url, headers=headers), timeout=20) as answer:
            return answer.status, answer.headers, answer.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read(2_000_000).decode("utf-8", "replace")
    except OSError as error:
        return 0, {}, str(error)


def is_protected(status, headers, body):
    return (status in {302, 307} and "vercel.com/sso" in (headers.get("Location") or "")) or (
        status == 401 and "vercel" in (headers.get("Server") or "").lower() and "Authentication Required" in body)


def sign_in_works(status, body):
    # Needs the server code and its production settings, not only static files.
    try:
        return status == 200 and "google" in json.loads(body)
    except ValueError:
        return False


CHECKS = {
    "/login": lambda status, body: status == 200 and "AURA" in body,
    "/api/auth/providers": sign_in_works,
    # Signed out, so the answer is a clean refusal. A 500 means that the route is broken.
    "/api/calendar/status": lambda status, body: status == 401,
    "/manifest.json": lambda status, body: status == 200 and "AURA" in body,
}


def main(base, tries=4, pause=5):
    base = base.rstrip("/")
    failed = dict(CHECKS)
    for attempt in range(tries):
        if attempt:
            time.sleep(pause)
        for path, works in list(failed.items()):
            status, headers, body = fetch(base + path)
            if is_protected(status, headers, body):
                print("This copy is behind Vercel's sign-in, so it was not checked.")
                return 3
            ok = works(status, body)
            print(f"{'ok    ' if ok else 'FAILED'} {status or 'no answer'} {path}")
            if ok:
                del failed[path]
        if not failed:
            return 0
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
