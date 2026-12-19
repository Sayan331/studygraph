"""
e2e_resolve.py - resolve ONE module of the sample RAG roadmap through the real HTTP API, once, and report. ( live proof)

THIS SPENDS REAL QUOTA: up to `transcripts_per_roadmap` Supadata credits (6 by default; the approved proof uses a
handful), ~60-100 YouTube units and about one cheap LLM request per concept. Do not run it without the maintainer's go-ahead.
Why this file exists: unit tests use fakes; this proves YouTube + Supadata + the database + the judge work together.
It makes exactly ONE job: no retries, no loops. It gives up waiting after --max-minutes.
Keys: the LLM key comes from backend/.env.dev (never printed); the YouTube and Supadata keys live in backend/.env and are used
by the server. The server must be running, started WITHOUT the test failure switch.

Run from backend/:  python -m scripts.e2e_resolve [--module N] [--max-minutes 20]      (N = 1-based module number, default 1)
After the job it prints the job counts and, from the database, each concept's segments (video, times, score, one-sentence summary).
The ledger numbers (YouTube units today, Supadata credits total) are printed before and after.
"""
import asyncio
import json
import sys
import time
import urllib.error
import urllib.request

from sqlalchemy import text

from app.db.session import SessionLocal, engine
from scripts.devkey import get_key
from scripts.server_check import require_fresh_server

BASE = sys.argv[sys.argv.index("--base") + 1] if "--base" in sys.argv else "http://127.0.0.1:8000"
MAX_MINUTES = float(sys.argv[sys.argv.index("--max-minutes") + 1]) if "--max-minutes" in sys.argv else 20
MODULE_NUMBER = int(sys.argv[sys.argv.index("--module") + 1]) if "--module" in sys.argv else 1
ROADMAP = "b03300fa-df93-4e8b-ae31-86a673012a23"


def call(method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"{}")


async def ledger() -> dict:
    async with SessionLocal() as s:
        rows = (await s.execute(text("""select service, coalesce(sum(amount) filter (where day = current_date), 0), coalesce(sum(amount), 0)
                                        from api_usage group by service"""))).all()
    return {r[0]: {"today": int(r[1]), "total": int(r[2])} for r in rows}


async def report() -> None:
    async with SessionLocal() as s:
        rows = (await s.execute(text("""select c.title, p.gap, p.segments from path_steps p join concepts c on c.id = p.concept_id
                                        join modules m on m.id = c.module_id where p.roadmap_id = cast(:r as uuid) and m.position = :n
                                        order by p.position"""), {"r": ROADMAP, "n": MODULE_NUMBER})).all()
        titles = {r[0]: r[1] for r in (await s.execute(text("select youtube_id, title from resources where youtube_id is not null"))).all()}
    for title, gap, segments in rows:
        segments = segments if isinstance(segments, list) else json.loads(segments)
        print(f"\n{title}" + ("   [GAP: nothing good enough found]" if gap else ""))
        for seg in segments:
            a, b = int(seg["start_s"]), int(seg["end_s"])
            print(f"  {seg['score']:.2f}  {titles.get(seg['youtube_id'], seg['youtube_id'])[:60]}  {a // 60}:{a % 60:02d}-{b // 60}:{b % 60:02d}"
                  f"  depth={seg['depth']} {'(low confidence)' if seg['low_confidence'] else ''}\n        {seg['summary']}")


LOOP = asyncio.new_event_loop()      # one loop for every database call (the connection pool belongs to the loop that made it)


def main() -> None:
    require_fresh_server(BASE)
    key = get_key("gemini")
    before = LOOP.run_until_complete(ledger())
    status, roadmap = call("GET", f"/roadmaps/{ROADMAP}")
    modules = sorted(roadmap["modules"], key=lambda m: m["position"])
    module = modules[MODULE_NUMBER - 1]
    print(f"Resolving module {MODULE_NUMBER}: {module['title']}\nledger before: {before}")
    status, created = call("POST", f"/roadmaps/{ROADMAP}/resolve", {"module_id": module["id"]}, {"X-LLM-Key": key, "X-LLM-Provider": "gemini"})
    if status != 202:
        sys.exit(f"POST failed: HTTP {status} {created}")
    job_id, started, last = created["job_id"], time.time(), None
    while time.time() - started < MAX_MINUTES * 60:
        _, job = call("GET", f"/jobs/{job_id}")
        if (job["status"], job["stage"]) != last:
            last = (job["status"], job["stage"])
            print(f"  {time.time() - started:5.0f}s  {job['status']} / {job['stage']}")
        if job["status"] in ("done", "failed", "needs_key"):
            break
        time.sleep(3)
    else:
        sys.exit("Gave up waiting (the job may still be running; check GET /jobs/" + job_id + ").")
    print("\nfinal:", job["status"], "| error:", job.get("error"), "\ncounts:", json.dumps(job["counts"]))
    after = LOOP.run_until_complete(ledger())
    print("ledger after:", after)
    if job["status"] == "done":
        LOOP.run_until_complete(report())
    LOOP.run_until_complete(engine.dispose())


main()
