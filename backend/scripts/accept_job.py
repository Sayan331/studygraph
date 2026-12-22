"""
accept_job.py - server acceptance test 3: one real "Prepare this module" job, timed from start to finish.

Why this file exists:
- Ping and `select 1` numbers say little about what a learner feels. A prepare job makes many queries and calls LLMs; this runs one real
  job and reports how long it took, how many queries it made, how much of the time was spent inside the database, and how much of that is
  the extra cost of distance (query time minus what the same queries would take with the database next door, `LOCAL_ROUND_TRIP_S` each).
  Server and database are both in Mumbai, so this should be tiny; it is the check that the two really are close.
- It runs the same function the "Prepare this module" button starts (`run_roadmap_job`), inside the API container, on a module of YOUR
  roadmap. It writes real rows for that module (resources, path steps), exactly like the button, so it refuses the public sample.
- It spends nothing unless you say so: it refuses to run unless STUDYGRAPH_ZERO_BUDGET is set (`supadata` blocks only transcript credits),
  or you pass --spend. Your LLM key is asked for with a hidden prompt; it is never an argument, a file or part of the output.

Run on the server (first without credits; the LLM key is typed at the hidden prompt):
    docker compose exec -e STUDYGRAPH_ZERO_BUDGET=supadata api python -m scripts.accept_job --roadmap <roadmap id>
Add --module <module id> to choose the module; otherwise the first module that is not fully prepared is used.

Reading the result:
- query time is the sum of every query's duration. Queries that overlap are counted each, so the sum can exceed the elapsed time; and the
  connection health checks are not included. Treat the share as a good estimate of the distance cost, not an exact figure.
- Pass marks: the job finished ("done"), inside the 15-minute job deadline, and the distance cost is at most 10% of the elapsed time.
"""
import argparse
import asyncio
import getpass
import json
import os
import sys
import time
from pathlib import Path

from sqlalchemy import event, text

JOB_DEADLINE_SECONDS = 15 * 60       # the job deadline the server enforces
DISTANCE_SHARE_LIMIT = 0.10          # at most this share of the elapsed time may be extra time caused by the distance to the database
LOCAL_ROUND_TRIP_S = 0.003           # what one query costs when the database is in the same city
OUTPUT_DIR = Path(__file__).resolve().parent / "output"


def distance_cost_seconds(query_seconds: float, statements: int, local_round_trip_s: float = LOCAL_ROUND_TRIP_S) -> float:
    """Extra time caused by the distance: the time spent in queries minus what the same number of queries would take next door."""
    return max(0.0, query_seconds - statements * local_round_trip_s)


def job_verdict(status: str, elapsed_s: float, distance_s: float) -> dict:
    finished = status == "done"
    in_time = elapsed_s <= JOB_DEADLINE_SECONDS
    share = distance_s / elapsed_s if elapsed_s > 0 else 0.0
    share_ok = share <= DISTANCE_SHARE_LIMIT
    return {"finished": finished, "in_time": in_time, "distance_share": round(share, 3), "distance_ok": share_ok, "passed": finished and in_time and share_ok}


class QueryMeter:
    """Counts the database statements run through an engine and adds up how long each took."""

    def __init__(self, engine) -> None:
        self.statements = 0
        self.seconds = 0.0
        event.listen(engine.sync_engine, "before_cursor_execute", self._before)
        event.listen(engine.sync_engine, "after_cursor_execute", self._after)

    def _before(self, conn, cursor, statement, parameters, context, executemany) -> None:
        context._meter_started = time.perf_counter()

    def _after(self, conn, cursor, statement, parameters, context, executemany) -> None:
        self.statements += 1
        self.seconds += time.perf_counter() - context._meter_started


async def pick_module(session, roadmap_id: str, wanted: str | None) -> tuple[str, str]:
    """(module id, title): the wanted one, or the first module that still has steps to resolve or build."""
    from app.db import repo

    rows = (await session.execute(text("select id, title from modules where roadmap_id = cast(:r as uuid) order by position"), {"r": roadmap_id})).all()
    for module_id, title in rows:
        if wanted and str(module_id) != wanted:
            continue
        steps, resolved, built = await repo.module_progress(session, roadmap_id, str(module_id))
        if wanted or built < max(steps, 1):
            return str(module_id), title
    raise SystemExit("No such module, or every module of this roadmap is already prepared.")


async def owner_of(session, roadmap_id: str) -> str:
    """The roadmap's owner. Refuses the public sample: this script writes real rows to the roadmap it is given."""
    row = (await session.execute(text("select user_id, is_sample from roadmaps where id = cast(:r as uuid)"), {"r": roadmap_id})).first()
    if row is None:
        raise SystemExit("Roadmap not found.")
    if row[1]:
        raise SystemExit("That roadmap is the public sample. This script writes to the roadmap it is given, so it refuses the sample.")
    return str(row[0])


async def run(roadmap_id: str, wanted_module: str | None, provider: str, api_key: str, label: str) -> dict:
    from uuid import UUID

    from app.db import repo
    from app.db.session import SessionLocal, engine
    from app.pipeline.run_runner import run_roadmap_job

    meter = QueryMeter(engine)
    async with SessionLocal() as session:
        owner = await owner_of(session, roadmap_id)
        module_id, title = await pick_module(session, roadmap_id, wanted_module)
        before = await repo.module_progress(session, roadmap_id, module_id)
    meter.statements, meter.seconds = 0, 0.0                      # count only the job itself

    async with SessionLocal() as session, session.begin():
        job_id = await repo.create_fill_job(session, UUID(roadmap_id), str(owner), kind="run_roadmap")
    started = time.perf_counter()
    await run_roadmap_job(job_id=job_id, roadmap_id=UUID(roadmap_id), user_id=str(owner), provider=provider, api_key=api_key, module_id=UUID(module_id))
    elapsed = time.perf_counter() - started

    async with SessionLocal() as session:
        status = await repo.get_job(session, job_id, str(owner))
        after = await repo.module_progress(session, roadmap_id, module_id)
    await engine.dispose()

    distance = distance_cost_seconds(meter.seconds, meter.statements)
    verdict = job_verdict(status.status if status else "missing", elapsed, distance)
    return {
        "label": label, "finished_at": time.strftime("%Y-%m-%d %H:%M:%S %z"), "module": title,
        "steps_resolved_built_before": before, "steps_resolved_built_after": after,
        "job_status": status.status if status else "missing", "job_stage": status.stage if status else None,
        "job_error": (status.error_kind, status.error) if status and status.error else None,
        "elapsed_seconds": round(elapsed, 1), "statements": meter.statements, "query_seconds": round(meter.seconds, 1),
        "distance_cost_seconds": round(distance, 1), "verdict": verdict,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--roadmap", required=True, help="the id of a roadmap you own")
    parser.add_argument("--module", help="the module to prepare (default: the first one not fully prepared)")
    parser.add_argument("--provider", default="gemini", help="which LLM provider your key belongs to")
    parser.add_argument("--label", default="job")
    parser.add_argument("--spend", action="store_true", help="allow spending Supadata credits (otherwise STUDYGRAPH_ZERO_BUDGET must be set)")
    args = parser.parse_args()

    if not args.spend and not os.environ.get("STUDYGRAPH_ZERO_BUDGET"):
        raise SystemExit("Refusing to run: STUDYGRAPH_ZERO_BUDGET is not set, so this could spend transcript credits. "
                         "Run with `-e STUDYGRAPH_ZERO_BUDGET=supadata`, or pass --spend if you mean it.")
    api_key = getpass.getpass("LLM key (hidden; it is not saved or printed): ").strip()
    if not api_key:
        raise SystemExit("No key given.")

    result = asyncio.run(run(args.roadmap, args.module, args.provider, api_key, args.label))
    OUTPUT_DIR.mkdir(exist_ok=True)
    out = OUTPUT_DIR / f"accept_job_{args.label}.json"
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    v = result["verdict"]
    print(f"\nfinished: {v['finished']}   within 15 minutes: {v['in_time']}   distance cost {result['distance_cost_seconds']} s = "
          f"{v['distance_share'] * 100:.1f}% of the job (limit {DISTANCE_SHARE_LIMIT * 100:.0f}%): {v['distance_ok']}")
    print("PASSED" if v["passed"] else "FAILED")
    return 0 if v["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
