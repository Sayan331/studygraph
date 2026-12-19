"""
e2e_roadmap.py - run the whole pipeline through the real HTTP API, once, and report.

Why this file exists:
- Unit tests fake the LLM and the database; this proves the real chain works end to end:
  POST /roadmaps -> background job (profiler, market analyst, architect, save) -> GET /jobs -> GET /roadmaps.
- It makes exactly ONE job: no retries, no loops. It gives up waiting after --max-minutes.
The key comes from backend/.env.dev (never printed) and is sent only as the X-LLM-Key header.

Start the server first, in another terminal, from backend/ with the venv active:
    uvicorn app.main:app
Then:  python -m scripts.e2e_roadmap [--base http://127.0.0.1:8000] [--max-minutes 20]
"""
import json
import sys
import time
import urllib.error
import urllib.request

from scripts.devkey import get_key
from scripts.server_check import require_fresh_server

BASE = sys.argv[sys.argv.index("--base") + 1] if "--base" in sys.argv else "http://127.0.0.1:8000"
MAX_MINUTES = float(sys.argv[sys.argv.index("--max-minutes") + 1]) if "--max-minutes" in sys.argv else 20
INTAKE = {
    "topics": ["retrieval-augmented generation (RAG)"], "goal": "placement", "target_role": "ML engineer",
    "background": "Final-year BTech CSE, comfortable with Python, took one ML course", "weekly_hours": 15,
}


def call(method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(
        BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"{}")


def main() -> None:
    require_fresh_server(BASE)
    key = get_key("gemini")
    status, created = call("POST", "/roadmaps", INTAKE, {"X-LLM-Key": key, "X-LLM-Provider": "gemini"})
    print(f"POST /roadmaps -> {status} {created}")
    if status != 202:
        raise SystemExit("Job was not started.")
    job_id, roadmap_id = created["job_id"], created["roadmap_id"]

    start, last = time.monotonic(), None
    job: dict = {}
    while time.monotonic() - start < MAX_MINUTES * 60:
        _, job = call("GET", f"/jobs/{job_id}")
        seen = (job["status"], job["stage"], json.dumps(job["counts"], sort_keys=True))
        if seen != last:
            print(f"  +{time.monotonic() - start:6.0f}s  status={job['status']:9} stage={job['stage']} counts={job['counts']}")
            last = seen
        if job["status"] in ("done", "failed", "needs_key"):
            break
        time.sleep(5)
    else:
        raise SystemExit(f"Gave up waiting after {MAX_MINUTES} min (the job may still be running on the server).")

    total = time.monotonic() - start
    print(f"\nJob finished: status={job['status']} in {total:.0f}s | error_kind={job['error_kind']} | error={job['error']}")
    code, roadmap = call("GET", f"/roadmaps/{roadmap_id}")
    print(f"GET /roadmaps/{{id}} -> {code}")
    if code == 200:
        missing = sum(1 for c in roadmap["concepts"] if not c["description"])
        print(f"  roadmap status={roadmap['status']} | {len(roadmap['modules'])} modules, {len(roadmap['concepts'])} concepts, "
              f"{len(roadmap['edges'])} edges, study order of {len(roadmap['study_order'])} | concepts without details: {missing}"
              f" | profile saved: {roadmap['learner_profile'] is not None}")
        print("  first 5 in study order:", roadmap["study_order"][:5])


if __name__ == "__main__":   # importable by e2e_retry.py without starting a job
    main()
