"""
e2e_path.py - build the ordered path of ONE already-resolved module through the real HTTP API, once, and print it. ( live proof)

SPENDS: one educator LLM call (cheap tier for Gemini, `educator_tier` in models.yaml). No Supadata credits, no YouTube units.
Needs migration 008 applied and the server running on the CURRENT code (the script refuses a stale server).
One job, no retries. Prints the job counts (incl. educator_vetoes and educator_veto_rate_percent) and then GET /roadmaps/{id}/path:
per step the segments (video, start-end, score, one-sentence summary), follow-ups, gap flag, why_next and any vetoed segment with reason.
Run from backend/:  python -m scripts.e2e_path [--module N] [--max-minutes 10]
"""
import json
import sys
import time
import urllib.error
import urllib.request

from scripts.devkey import get_key
from scripts.server_check import require_fresh_server

BASE = sys.argv[sys.argv.index("--base") + 1] if "--base" in sys.argv else "http://127.0.0.1:8000"
MAX_MINUTES = float(sys.argv[sys.argv.index("--max-minutes") + 1]) if "--max-minutes" in sys.argv else 10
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


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def main() -> None:
    require_fresh_server(BASE)
    key = get_key("gemini")
    _, roadmap = call("GET", f"/roadmaps/{ROADMAP}")
    module = sorted(roadmap["modules"], key=lambda m: m["position"])[MODULE_NUMBER - 1]
    print(f"Building the path for module {MODULE_NUMBER}: {module['title']}")
    status, created = call("POST", f"/roadmaps/{ROADMAP}/path", {"module_id": module["id"]}, {"X-LLM-Key": key, "X-LLM-Provider": "gemini"})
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
        time.sleep(2)
    else:
        sys.exit("Gave up waiting (check GET /jobs/" + job_id + ").")
    print("\nfinal:", job["status"], "| error:", job.get("error"), "\ncounts:", json.dumps(job["counts"]))
    if job["status"] != "done":
        return
    _, path = call("GET", f"/roadmaps/{ROADMAP}/path?module_id={module['id']}")
    for step in path["steps"]:
        print(f"\n{step['position']}. {step['concept_title']}  [{step['level']}]" + ("   [GAP]" if step["gap"] else ""))
        print(f"   watch: {step['watch_minutes']} min of video vs concept estimate {step['est_minutes']} min")
        print(f"   why next: {step['why_next'] or '(none)'}")
        for seg in step["segments"]:
            video = step["videos"].get(seg["youtube_id"], {})
            shared = f"  shared with {seg['shared_with']}" if seg["shared_with"] else ""
            print(f"   {seg['role']:9} {video.get('title', seg['youtube_id'])[:50]} ({video.get('channel_title', '')})  "
                  f"{clock(seg['start_s'])}-{clock(seg['end_s'])}  score={seg['score']:.2f} cov={seg['coverage']} clarity={seg['clarity']}{shared}")
            print(f"             {seg['summary']}")
        for seg in step["vetoed_segments"]:
            print(f"   VETOED    {seg['ref']}  reason: {seg['veto_reason']}")


main()
