"""Check that several AURA backends behind the load balancer work as one.

    python scripts/check_scaling.py http://localhost:8080 --servers 3 --limit 240

It sends only unsigned requests to /health and to a path that does not exist, so
it needs no key and changes nothing. Point it at your own test set-up only.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import sys
import time
import urllib.error
import urllib.request


def get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, response.headers.get("X-Served-By", "?")
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("X-Served-By", "?")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument("--servers", type=int, required=True, help="how many backends are running")
    parser.add_argument("--limit", type=int, default=240, help="AURA_IP_REQUESTS_PER_MINUTE")
    args = parser.parse_args()
    base = args.url.rstrip("/")

    with ThreadPoolExecutor(20) as pool:
        health = list(pool.map(get, [f"{base}/health"] * args.servers * 20))
        served = Counter(server for _, server in health)
        print("Requests per server:", dict(served))
        spread_ok = len(served) == args.servers and all(status == 200 for status, _ in health)

        # Stay inside one minute, because the shared count starts again with each.
        if time.time() % 60 > 40:
            time.sleep(61 - time.time() % 60)
        burst = Counter(status for status, _ in pool.map(get, [f"{base}/no-such-path"] * (args.limit + 40)))
    print("Burst answers:", dict(burst))
    # 404 is a request that got through, 429 one that was turned away.
    limit_ok = burst[404] == args.limit and burst[429] == 40

    print("Load is shared:", "yes" if spread_ok else "NO")
    print("The limit holds for all servers together:", "yes" if limit_ok else "NO")
    return 0 if spread_ok and limit_ok else 1


if __name__ == "__main__":
    sys.exit(main())
