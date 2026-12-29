"""See how many students one AURA backend can serve at once.

    INTERNAL_JWT_SECRET=... python scripts/load_test.py http://localhost:8000 --students 10 25 50 100

Each student opens the dashboard again and again, with a short pause to read it,
the way people do between classes. It only reads, and it signs in as made-up
students with the secret of your own test server.

It leaves out the AI answers, because every question costs quota at Groq and
Gemini. It runs against this computer only, so the live site can't be slowed
down by mistake. Start the test server with AURA_IP_REQUESTS_PER_MINUTE=1000000:
all these students share one address, which the server would otherwise turn away.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import http.client
import os
import random
import sys
import time
from urllib.parse import urlsplit

import jwt

PAGE = [
    "/timetable/me",
    "/calendar/status",
    "/calendar/bookings",
    "/calendar/notifications",
    "/calendar/shared-events",
    "/calendar/goals",
]


def token(number: int, secret: str) -> str:
    return jwt.encode({
        "erpId": f"9999{number:05d}", "role": "student", "iss": "aura-next", "aud": "aura-api",
        "currentYear": 3, "currentSem": 5, "currentSec": "A", "exp": int(time.time()) + 3600,
    }, secret, algorithm="HS256")


def student(number: int, server, secret: str, until: float, pause: float) -> list[tuple[str, int, float]]:
    """Opens the dashboard until time is up. Returns (path, status, seconds), status 0 for no answer."""
    headers = {"Authorization": f"Bearer {token(number, secret)}"}
    results = []
    time.sleep(random.uniform(0, pause))  # people don't all arrive in the same moment
    while time.monotonic() < until:
        connection = http.client.HTTPConnection(server.hostname, server.port or 80, timeout=30)
        for path in PAGE:
            started = time.perf_counter()
            try:
                connection.request("GET", path, headers=headers)
                response = connection.getresponse()
                response.read()
                status = response.status
            except (OSError, http.client.HTTPException):
                status = 0
                connection.close()
            results.append((path, status, time.perf_counter() - started))
        connection.close()
        time.sleep(random.uniform(0.5, 1.5) * pause)
    return results


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[min(len(values) - 1, int(len(values) * share))]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument("--students", type=int, nargs="+", default=[10, 25, 50, 100])
    parser.add_argument("--seconds", type=int, default=12, help="how long each step runs")
    parser.add_argument("--pause", type=float, default=5, help="average seconds between two page openings")
    parser.add_argument("--slowest", type=float, default=1000, help="95 of 100 answers must be faster than this, in ms")
    args = parser.parse_args()

    server = urlsplit(args.url)
    if server.scheme != "http" or server.hostname not in ("localhost", "127.0.0.1", "::1"):
        parser.error("only a server on this computer, such as http://localhost:8000")
    secret = os.getenv("INTERNAL_JWT_SECRET")
    if not secret:
        parser.error("set INTERNAL_JWT_SECRET to the one your test server uses")

    print(f"{'students':>8} {'per second':>11} {'half under':>11} {'95% under':>10} {'failed':>7}")
    good, slow_paths = 0, {}
    for count in args.students:
        until = time.monotonic() + args.seconds
        with ThreadPoolExecutor(count) as pool:
            started = time.perf_counter()
            runs = list(pool.map(lambda n: student(n, server, secret, until, args.pause), range(count)))
            took = time.perf_counter() - started
        results = [result for run in runs for result in run]
        times = [seconds * 1000 for _, _, seconds in results]
        failed = [(path, status) for path, status, _ in results if status != 200]
        p95 = percentile(times, 0.95)
        print(f"{count:>8} {len(results) / took:>11.1f} {percentile(times, 0.5):>8.0f} ms {p95:>7.0f} ms {len(failed):>7}")
        if failed:
            print("         failed:", ", ".join(f"{path} ({status or 'no answer'})" for path, status in sorted(set(failed))[:5]))
        slow_paths = {
            path: percentile([s * 1000 for p, _, s in results if p == path], 0.95) for path in PAGE
        }
        if failed or p95 > args.slowest:
            break
        good = count

    print("Slowest in the last step:", ", ".join(
        f"{path} {ms:.0f} ms" for path, ms in sorted(slow_paths.items(), key=lambda item: -item[1])[:3]))
    print(f"Served well: {good} students at once" + ("" if good == args.students[-1] else ", and not the next step"))
    return 0 if good == args.students[-1] else 1


if __name__ == "__main__":
    sys.exit(main())
