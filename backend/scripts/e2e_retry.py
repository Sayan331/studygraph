"""
e2e_retry.py - prove "failed job -> partial work kept -> retry resumes" live, through the real HTTP API.

Why this file exists:
- Unit tests fake everything; this shows the real chain once: a job that fails on purpose, what is left in
  the database, and a retry that builds only what was missing.
Start the server with a deliberate failure (see app/testing_hooks.py), from backend/ with the venv active:
    set STUDYGRAPH_TEST_FAIL_MODULE=3:2        (cmd; module 3 fails its first two details calls)
    uvicorn app.main:app
then run:  python -m scripts.e2e_retry
It makes exactly one job and one retry; no loops. The key comes from backend/.env.dev and is never printed.
"""
import json
import time

from scripts.devkey import get_key
from scripts.server_check import require_fresh_server
from scripts.e2e_roadmap import BASE, INTAKE, call

MAX_MINUTES = 15


def wait(job_id: str, label: str) -> dict:
    start, last = time.monotonic(), None
    while time.monotonic() - start < MAX_MINUTES * 60:
        _, job = call("GET", f"/jobs/{job_id}")
        seen = (job["status"], job["stage"], json.dumps(job["counts"], sort_keys=True))
        if seen != last:
            print(f"  [{label}] +{time.monotonic() - start:5.0f}s status={job['status']:9} stage={job['stage']} counts={job['counts']}")
            last = seen
        if job["status"] in ("done", "failed", "needs_key"):
            return job
        time.sleep(4)
    raise SystemExit(f"Gave up waiting for the {label} job after {MAX_MINUTES} min.")


def summary(roadmap_id: str) -> dict:
    code, r = call("GET", f"/roadmaps/{roadmap_id}")
    assert code == 200, code
    missing = [c["slug"] for c in r["concepts"] if not c["description"]]
    return {"status": r["status"], "modules": len(r["modules"]), "concepts": len(r["concepts"]), "edges": len(r["edges"]),
            "study_order": len(r["study_order"]), "concepts_without_details": len(missing)}


def main() -> None:
    require_fresh_server(BASE)
    key = get_key("gemini")
    headers = {"X-LLM-Key": key, "X-LLM-Provider": "gemini"}
    code, created = call("POST", "/roadmaps", INTAKE, headers)
    print(f"POST /roadmaps -> {code}")
    job = wait(created["job_id"], "first")
    print(f"First job: status={job['status']} error_kind={job['error_kind']}\n  error={job['error']}")
    print("Saved after the failure:", summary(created["roadmap_id"]))
    if job["status"] != "failed":
        raise SystemExit("The first job did not fail, so there is nothing to retry (is STUDYGRAPH_TEST_FAIL_MODULE set on the server?).")

    code, retry = call("POST", f"/jobs/{created['job_id']}/retry", None, headers)
    print(f"\nPOST /jobs/{{id}}/retry -> {code} {retry}")
    if code != 202:
        raise SystemExit("Retry was not started.")
    again = wait(retry["job_id"], "retry")
    print(f"Retry job: status={again['status']} error={again['error']}\n  counts={again['counts']}")
    print("Saved after the retry:", summary(created["roadmap_id"]))
    print("roadmap_id:", created["roadmap_id"])


if __name__ == "__main__":
    main()
