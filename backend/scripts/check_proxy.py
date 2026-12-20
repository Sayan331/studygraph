"""
check_proxy.py - proves the rate limits see the right client address behind the reverse proxy.

Why this file exists:
- The per-minute limits are counted per client address. Behind Caddy two things can go wrong:
    (1) the API ignores the proxy header: every visitor then looks like Caddy and they all share ONE limit;
    (2) the API trusts the header from anyone: a visitor can invent a new address on every request and never hit a limit.
  The API is started with `--proxy-headers --forwarded-allow-ips <Caddy's fixed address>` to avoid both. This script checks it live.

Two checks:
  spoof URL   Run from a container that is NOT Caddy, on the compose network (see below). It sends more requests than the public
              limit allows, each with a different forged X-Forwarded-For. The API must ignore the forgery and count them all
              against this container's real address, so a 429 must appear. All 200s means the header is trusted from strangers: FAIL.
  burst URL   Run from your laptop against the PUBLIC https address. It exhausts the public limit for your address and expects a 429.
              Then YOU open <URL>/health on a phone using mobile data (a different address): it must still answer 200, because
              that address has its own limit. If it is a 429 as well, everybody shares one bucket.

On the server:
    cd /opt/studygraph/repo/deploy
    docker compose run --rm --no-deps --no-TTY api python -m scripts.check_proxy spoof http://api:8000
(`run` starts a fresh container, with its own address, on the same network as Caddy and the API.)
From your laptop (backend/ with the venv):  python -m scripts.check_proxy burst https://api.studygraph.sayansadhukhan.dev
"""
import argparse
import sys
from collections import Counter

import httpx

from app.limits import get_limits


FORGED_ADDRESSES = 250


def spoof_verdict(statuses: list[int]) -> bool:
    """PASS when the limit kicked in despite a different forged address on every request."""
    return 429 in statuses


def burst_verdict(statuses: list[int], limit: int) -> bool:
    """PASS when the first `limit` requests were served and a 429 followed."""
    return statuses[:1] == [200] and 429 in statuses and statuses.count(200) <= limit


def fire(url: str, extra: int, forge: bool) -> list[int]:
    limit = get_limits().rate_limits.public_per_ip
    statuses = []
    with httpx.Client(timeout=15) as client:
        for i in range(limit + extra):
            headers = {"X-Forwarded-For": f"203.0.113.{i % FORGED_ADDRESSES + 1}"} if forge else {}      # 203.0.113.x is a documentation range
            statuses.append(client.get(url.rstrip("/") + "/health", headers=headers).status_code)
    return statuses


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("mode", choices=["spoof", "burst"])
    parser.add_argument("url")
    args = parser.parse_args()
    limit = get_limits().rate_limits.public_per_ip

    if args.mode == "spoof":
        statuses = fire(args.url, extra=15, forge=True)
        print(f"{len(statuses)} requests, up to {FORGED_ADDRESSES} different forged addresses: {dict(Counter(statuses))}")
        ok = spoof_verdict(statuses)
        print("PASSED: the forged header was ignored (a 429 appeared)." if ok else "FAILED: no 429 at all, so the API believes X-Forwarded-For from strangers. Check --forwarded-allow-ips.")
        return 0 if ok else 1

    statuses = fire(args.url, extra=10, forge=False)
    print(f"{len(statuses)} requests from this address: {dict(Counter(statuses))} (limit {limit} a minute)")
    ok = burst_verdict(statuses, limit)
    print("PASSED part 1: this address is limited." if ok else "FAILED part 1: expected 200s and then a 429. Was the limit already used up, or is it not enforced?")
    print(f"\nPart 2, by hand: on a phone with mobile data open {args.url.rstrip('/')}/health. It must show status ok (200).")
    print("If it shows 'Too many requests' too, every visitor shares one limit: the proxy address is being used as the client address.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
