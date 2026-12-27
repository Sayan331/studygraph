"""
accept_db.py - server acceptance test 4: how far is the database from the server, and what does that cost a learner?

Why this file exists:
- The API is only as fast as its round trips to Supabase. Both the server (AWS EC2, Mumbai) and the database (Supabase, AWS Mumbai) are in
  the same region, so a round trip should take a few milliseconds. A distance number alone says little, though; what matters is how long a page
  takes. One read of the sample roadmap makes 6 database queries and the path read makes 4, so page time is about
  (queries + 1 connection check) x round trip + the API's own work.
- Part 1: 200 times `select 1` on one connection from the pool the app uses (same DATABASE_URL, same driver). Reports median, 95th
  percentile and maximum. Sanity mark: median under 15 ms (the same region should be well under that; above it means the route is wrong).
- Part 2 (with --url): times the two reads a page makes, `GET /roadmaps/<sample>` and `GET /roadmaps/<sample>/path`, against one or more API
  addresses. An address on the server itself (127.0.0.1, localhost, the compose name `api`) is judged by the "server" marks, any other
  (the public https address, from your laptop) by the "public" marks, which add the internet and TLS. These are the pass marks.
  Both reads are of public data and cost nothing.
- Reads only. Nothing is written.

Run on the server inside the API container:
    docker compose exec api python -m scripts.accept_db --url http://127.0.0.1:8000
Run from your laptop for comparison (backend/ with the venv): python -m scripts.accept_db --url https://api.studygraph.sayansadhukhan.dev
"""
import argparse
import asyncio
import json
import statistics
import sys
import time
from urllib.parse import urlsplit

import httpx

ROUND_TRIP_MEDIAN_LIMIT_MS = 15.0         # sanity limit for one query inside one region (expected 1-5 ms; a far-away database measured 55 ms from a home PC)
SERVER_PAGE_LIMITS_MS = {"median_ms": 700.0, "p95_ms": 1500.0}     # 7 round trips (6 queries + the connection health check) at 15 ms, + about 250 ms of the API's own work, doubled for a slow burstable CPU
PUBLIC_PAGE_LIMITS_MS = {"median_ms": 1200.0, "p95_ms": 2500.0}    # the same plus the internet and TLS, measured from the laptop
PAGE_PATHS = ("", "/path")                                         # the two reads the roadmap page makes
ROUND_TRIPS = 200
HTTP_REQUESTS = 20
ON_THE_SERVER = ("127.0.0.1", "localhost", "api")


def summarize(values_ms: list[float]) -> dict[str, float]:
    """Median, 95th percentile (nearest-rank) and maximum of a list of timings, in milliseconds."""
    if not values_ms:
        raise ValueError("no timings")
    ordered = sorted(values_ms)
    rank = max(1, -(-95 * len(ordered) // 100))           # ceil(0.95 * n) without floating point
    return {"count": len(ordered), "median_ms": round(statistics.median(ordered), 2), "p95_ms": round(ordered[rank - 1], 2), "max_ms": round(ordered[-1], 2)}


def database_verdict(summary: dict[str, float]) -> bool:
    return summary["median_ms"] < ROUND_TRIP_MEDIAN_LIMIT_MS


def limits_for(url: str) -> dict[str, float]:
    """The page-time marks for an address: the server's own addresses get the stricter ones."""
    host = urlsplit(url).hostname or ""
    return SERVER_PAGE_LIMITS_MS if host in ON_THE_SERVER else PUBLIC_PAGE_LIMITS_MS


def page_verdict(summary: dict[str, float], limits: dict[str, float]) -> bool:
    return summary["median_ms"] <= limits["median_ms"] and summary["p95_ms"] <= limits["p95_ms"]


async def time_select_one(n: int) -> tuple[float, list[float]]:
    """(seconds to open the first connection, [milliseconds per `select 1`])."""
    from sqlalchemy import text

    from app.db.session import engine
    started = time.perf_counter()
    async with engine.connect() as conn:
        await conn.execute(text("select 1"))
        connect_seconds = time.perf_counter() - started
        timings = []
        for _ in range(n):
            t = time.perf_counter()
            await conn.execute(text("select 1"))
            timings.append((time.perf_counter() - t) * 1000)
    await engine.dispose()
    return connect_seconds, timings


async def sample_roadmap_id() -> str | None:
    from sqlalchemy import text

    from app.db.session import SessionLocal
    async with SessionLocal() as session:
        row = (await session.execute(text("select id from roadmaps where is_sample and origin <> 'curated' limit 1"))).first()
    return str(row[0]) if row else None


def time_http(url: str, path: str, n: int) -> dict[str, float]:
    timings = []
    with httpx.Client(timeout=30) as client:
        client.get(url + path)                                   # warm-up: the TLS handshake and first connection are not what we measure
        for _ in range(n):
            t = time.perf_counter()
            response = client.get(url + path)
            response.raise_for_status()
            timings.append((time.perf_counter() - t) * 1000)
    return summarize(timings)


async def main_async(urls: list[str]) -> int:
    connect_seconds, timings = await time_select_one(ROUND_TRIPS)
    db = summarize(timings)
    report: dict = {"first_connection_seconds": round(connect_seconds, 2), "select_1": db, "select_1_ok": database_verdict(db), "pages": {}}
    print(f"first connection: {report['first_connection_seconds']} s")
    print(f"select 1 x{ROUND_TRIPS}: median {db['median_ms']} ms, p95 {db['p95_ms']} ms, max {db['max_ms']} ms "
          f"(median limit {ROUND_TRIP_MEDIAN_LIMIT_MS} ms) -> {'OK' if report['select_1_ok'] else 'FAIL'}")
    all_ok = report["select_1_ok"]
    if urls:
        roadmap_id = await sample_roadmap_id()
        if roadmap_id is None:
            print("No sample roadmap in the database; skipping the page timing.")
        for url in urls if roadmap_id else []:
            limits = limits_for(url)
            for suffix in PAGE_PATHS:
                path = f"/roadmaps/{roadmap_id}{suffix}"
                result = time_http(url.rstrip("/"), path, HTTP_REQUESTS)
                ok = page_verdict(result, limits)
                all_ok = all_ok and ok
                report["pages"][f"{url} GET /roadmaps/<sample>{suffix}"] = result | {"ok": ok}
                print(f"GET /roadmaps/<sample>{suffix} via {url}: median {result['median_ms']} ms, p95 {result['p95_ms']} ms, max {result['max_ms']} ms "
                      f"(limits {limits['median_ms']} / {limits['p95_ms']} ms) -> {'OK' if ok else 'FAIL'}")
    report["passed"] = all_ok
    print(json.dumps(report))
    print("PASSED" if all_ok else "FAILED")
    return 0 if all_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", action="append", default=[], help="an API address to time the sample roadmap reads against (repeatable)")
    return asyncio.run(main_async(parser.parse_args().url))


if __name__ == "__main__":
    sys.exit(main())
