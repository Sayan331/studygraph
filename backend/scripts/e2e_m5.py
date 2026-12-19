"""
e2e_m5.py - drive the stages through the real HTTP API on the sample roadmap, and read the ledger. ( live proof)

Commands (run from backend/, server running on the CURRENT code: the script refuses a stale one):
  python -m scripts.e2e_m5 usage                  read-only: today's/ total quota usage from the ledger table
  python -m scripts.e2e_m5 resolve N              POST /resolve for module N        (cheap judge calls; Supadata credits only if the server allows)
  python -m scripts.e2e_m5 fill N                 POST /fill_gaps for module N      (web searches, maybe a YouTube search + credits, cheap LLM)
  python -m scripts.e2e_m5 path N                 POST /path for module N           (1 educator call)
  python -m scripts.e2e_m5 run                    POST /run: the whole orchestrated run  (many calls; see the server's quota settings)
  python -m scripts.e2e_m5 show [N]               GET /path: every step with segments, fallback source and time note (no spend)
  python -m scripts.e2e_m5 job JOB_ID             GET /jobs/{id}
Options: --max-minutes M (default 15; `run` default 60)
The dev key comes from backend/.env.dev and is never printed. One job per command, no retries.
"""
import asyncio
import json
import sys
import time
import urllib.error
import urllib.request

from sqlalchemy import text

from scripts.devkey import get_key
from scripts.server_check import require_fresh_server

BASE = sys.argv[sys.argv.index("--base") + 1] if "--base" in sys.argv else "http://127.0.0.1:8000"
ROADMAP = "b03300fa-df93-4e8b-ae31-86a673012a23"


def call(method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"{}")


def module_id(number: int) -> str:
    _, roadmap = call("GET", f"/roadmaps/{ROADMAP}")
    return sorted(roadmap["modules"], key=lambda m: m["position"])[number - 1]["id"]


def wait(job_id: str, max_minutes: float) -> dict:
    started, last = time.time(), None
    while time.time() - started < max_minutes * 60:
        _, job = call("GET", f"/jobs/{job_id}")
        if (job["status"], job["stage"]) != last:
            last = (job["status"], job["stage"])
            print(f"  {time.time() - started:5.0f}s  {job['status']} / {job['stage']}", flush=True)
        if job["status"] in ("done", "failed", "needs_key"):
            print("\nfinal:", job["status"], "| error:", job.get("error"))
            print("counts:", json.dumps(job["counts"], indent=1))
            return job
        time.sleep(3)
    sys.exit(f"Gave up waiting (check GET /jobs/{job_id}).")


def start(path: str, body: dict | None, max_minutes: float) -> dict:
    require_fresh_server(BASE)
    status, created = call("POST", f"/roadmaps/{ROADMAP}/{path}", body, {"X-LLM-Key": get_key("gemini"), "X-LLM-Provider": "gemini"})
    if status != 202:
        sys.exit(f"POST failed: HTTP {status} {created}")
    print("job", created["job_id"], flush=True)
    return wait(created["job_id"], max_minutes)


def show(number: int | None) -> None:
    query = f"?module_id={module_id(number)}" if number else ""
    _, path = call("GET", f"/roadmaps/{ROADMAP}/path{query}")
    for step in path["steps"]:
        print(f"\n{step['position']:>2}. {step['concept_title']}  [{step['level']}]  gap={step['gap']}")
        print("    time:", step["time_note"])
        for seg in step["segments"]:
            video = step["videos"].get(seg["youtube_id"], {})
            print(f"    {seg['role']:<9} {video.get('title', seg['youtube_id'])[:55]}  {int(seg['start_s'])//60}:{int(seg['start_s'])%60:02d}-"
                  f"{int(seg['end_s'])//60}:{int(seg['end_s'])%60:02d}  score {seg['score']}")
        for item in step.get("fallback", []):
            print(f"    FALLBACK {item['kind']}: {item['title']} {item['url']}\n             section: {item['section'] or '-'} | {item['summary'][:160]}")


async def usage() -> None:
    from app.db.session import SessionLocal, engine
    async with SessionLocal() as s:
        rows = (await s.execute(text("select service, sum(amount) total, sum(amount) filter (where day = current_date) today from api_usage group by service order by service"))).all()
        print("ledger (all time / today):")
        for service, total, today in rows:
            print(f"  {service:<18} {total:>6} / {today or 0}")
        review = (await s.execute(text("select review from roadmaps where id = cast(:r as uuid)"), {"r": ROADMAP})).scalar()
        print("review rounds saved:", len((review or {}).get("rounds", [])), "| known gaps:", len((review or {}).get("known_gaps", [])))
    await engine.dispose()


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    minutes = float(sys.argv[sys.argv.index("--max-minutes") + 1]) if "--max-minutes" in sys.argv else None
    if not args:
        sys.exit(__doc__)
    cmd = args[0]
    if cmd == "usage":
        asyncio.run(usage())
    elif cmd == "show":
        show(int(args[1]) if len(args) > 1 else None)
    elif cmd == "job":
        wait(args[1], 1)
    elif cmd in ("resolve", "fill", "path"):
        endpoint = {"resolve": "resolve", "fill": "fill_gaps", "path": "path"}[cmd]
        start(endpoint, {"module_id": module_id(int(args[1]))}, minutes or 15)
    elif cmd == "run":
        start("run", None, minutes or 60)
    else:
        sys.exit(__doc__)


main()
