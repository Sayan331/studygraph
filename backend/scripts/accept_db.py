"""
accept_db.py - server acceptance test 4: how far is the database from the server?

Why this file exists:
- The API is only as fast as its round trips to Supabase (Mumbai). The server is in the same city, so a round trip should take a few
  milliseconds; if it took 80 ms every page would feel slow and a job with hundreds of queries would take minutes longer.
- Part 1: 200 times `select 1` on one connection from the pool the app uses (same DATABASE_URL, same driver). Reports median, 95th
  percentile and maximum. Pass mark: median under 15 ms.
- Part 2 (optional, with --url): times `GET /roadmaps/<sample id>` against one or more API addresses, e.g. the container itself and
  the public https address, so the cost of the proxy and the internet is visible. It is a read of public data; no cost.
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

import httpx

MEDIAN_LIMIT_MS = 15.0
ROUND_TRIPS = 200
HTTP_REQUESTS = 20


def summarize(values_ms: list[float]) -> dict[str, float]:
    """Median, 95th percentile (nearest-rank) and maximum of a list of timings, in milliseconds."""
    if not values_ms:
        raise ValueError("no timings")
    ordered = sorted(values_ms)
    rank = max(1, -(-95 * len(ordered) // 100))           # ceil(0.95 * n) without floating point
    return {"count": len(ordered), "median_ms": round(statistics.median(ordered), 2), "p95_ms": round(ordered[rank - 1], 2), "max_ms": round(ordered[-1], 2)}


def database_verdict(summary: dict[str, float]) -> bool:
    return summary["median_ms"] < MEDIAN_LIMIT_MS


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
        row = (await session.execute(text("select id from roadmaps where is_sample limit 1"))).first()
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
    report: dict = {"first_connection_seconds": round(connect_seconds, 2), "select_1": db, "select_1_ok": database_verdict(db), "http": {}}
    print(f"first connection: {report['first_connection_seconds']} s")
    print(f"select 1 x{ROUND_TRIPS}: median {db['median_ms']} ms, p95 {db['p95_ms']} ms, max {db['max_ms']} ms "
          f"(median limit {MEDIAN_LIMIT_MS} ms) -> {'OK' if report['select_1_ok'] else 'FAIL'}")
    if urls:
        roadmap_id = await sample_roadmap_id()
        if roadmap_id is None:
            print("No sample roadmap in the database; skipping the HTTP timing.")
        for url in urls if roadmap_id else []:
            http = time_http(url.rstrip("/"), f"/roadmaps/{roadmap_id}", HTTP_REQUESTS)
            report["http"][url] = http
            print(f"GET /roadmaps/<sample> via {url}: median {http['median_ms']} ms, p95 {http['p95_ms']} ms, max {http['max_ms']} ms")
    print(json.dumps(report))
    return 0 if report["select_1_ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", action="append", default=[], help="an API address to time the sample roadmap read against (repeatable)")
    return asyncio.run(main_async(parser.parse_args().url))


if __name__ == "__main__":
    sys.exit(main())
