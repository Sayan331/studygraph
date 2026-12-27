"""
subject_core.py - makes, checks, publishes and withdraws subject cores. It is the only way a core gets into the database.

Why this file exists: a core is copied into other people's roadmaps, so it is built from a file or a blank form on the owner's PC, read by the
owner, and published by the owner. The web app has no route for any of this.

Run from backend/:
    python -m scripts.subject_core make rag.recipe.json          build rag.core.json (and rag-changes.md when cut from a curated file)
    python -m scripts.subject_core check rag.core.json [--online]      list problems and warnings; writes nothing
    python -m scripts.subject_core publish rag.core.json         check again, ask, store the next version
    python -m scripts.subject_core withdraw rag [--version 2]    no new copies of it (asks); copies already made are untouched
    python -m scripts.subject_core list                          the stored versions
Recipes and core files are read from and written to the private folder beside the repo (../studygraph-private/roadmap/cores/), never the repo.

`make` from a curated file asks YouTube for the videos' titles, channels and lengths (about 1 unit per 50 videos). `make` with "plan_topic"
plans from a blank form and spends model calls with your dev key (asks first). Nothing else asks anything of anyone.
`check`, `publish`, `withdraw` and `list` use the database in DATABASE_URL; the host is printed first (never the password).
Exit code: 0 done, 1 refused or problems found, 2 it did not run.
"""
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

import httpx

from app.algorithms import core_check, core_make, curated_check
from app.db import core_repo
from app.db.session import SessionLocal
from app.ingestion.embedder import FastEmbedder
from app.ingestion.ledger import BudgetExceeded, DbLedger
from app.ingestion.link_check import open_links
from app.ingestion.youtube import YouTubeClient, YouTubeError
from app.limits import get_limits
from app.pipeline import core_planner
from app.schemas.cores import CoreFile, Recipe
from app.settings import get_settings
from scripts.devkey import get_key
from scripts.import_roadmap import ROADMAP_DIR, Refused, facts_from, locate, private_terms

CORES_DIR = ROADMAP_DIR / "cores"
BAD_PRIVACY = ("private", "privacyStatusUnspecified")


def _agreed(question: str) -> bool:
    return input(f"{question} Type yes> ").strip().lower() == "yes"


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def read_core(path: Path) -> CoreFile:
    core, problems = core_check.read(path.read_text(encoding="utf-8-sig"))
    if core is None:
        raise core_repo.CoreRefused("Not a core file:\n" + "\n".join(f"- {p}" for p in problems))
    return core


# ---------- YouTube and links ----------

async def video_facts(ids: list[str], youtube: YouTubeClient) -> tuple[dict[str, dict], list[str]]:
    """({id: title, channel, length} of the videos a learner can watch, why the others cannot be used)."""
    items = await youtube.video_items(ids, "snippet,contentDetails,status")
    found = {item["id"]: facts_from(item) for item in items}
    out, problems = {}, []
    for youtube_id in ids:
        facts = found.get(youtube_id)
        if facts is None:
            problems.append(f"Video {youtube_id}: YouTube does not know it (deleted or private).")
        elif facts.privacy in BAD_PRIVACY or facts.upload_status != "processed" or facts.live != "none" or facts.blocked_in_india:
            problems.append(f"Video {youtube_id} ({facts.title}): private, unfinished, live or blocked in India.")
        else:
            out[youtube_id] = {"title": facts.title, "channel": facts.channel, "duration_s": facts.duration_s}
    return out, problems


def _youtube() -> YouTubeClient:
    key = get_settings().youtube_api_key
    if not key:
        raise Refused("YOUTUBE_API_KEY is not set in backend/.env")
    return YouTubeClient(key, DbLedger(SessionLocal))


async def online_problems(core: CoreFile) -> tuple[list[str], list[str]]:
    """(problems, warnings) from asking YouTube about every video and opening every article once."""
    problems, warnings = [], []
    ids = sorted({r.youtube_id for c in core.concepts for r in c.resources if r.type == "video"})
    if ids:
        youtube = _youtube()
        try:
            _, problems = await video_facts(ids, youtube)
        finally:
            await youtube.aclose()
    urls = sorted({r.url for c in core.concepts for r in c.resources if r.type == "article"})
    async with httpx.AsyncClient(follow_redirects=True, timeout=20) as client:
        answers = await open_links(urls, client)
    for url, answer in answers.items():
        if answer.error == "no_site" or answer.status in (404, 410):
            problems.append(f"Link does not open: {url} ({answer.error or answer.status}).")
        elif answer.status is None or answer.status >= 400:
            warnings.append(f"Open this link yourself: {url} ({answer.error or answer.status}).")
    return problems, warnings


# ---------- make ----------

async def make(recipe_path: Path) -> int:
    recipe = Recipe.model_validate_json(recipe_path.read_text(encoding="utf-8-sig"))
    if bool(recipe.from_curated) == bool(recipe.plan_topic):
        raise Refused("A recipe names exactly one source: from_curated, or plan_topic.")
    out = recipe_path.parent / f"{recipe.subject}.core.json"
    today = date.today().isoformat()

    if recipe.from_curated:
        source = locate(recipe.from_curated, ROADMAP_DIR)
        data = json.loads(source.read_text(encoding="utf-8-sig"))
        youtube = _youtube()
        try:
            videos, problems = await video_facts(core_make.video_ids(data, recipe), youtube)
        finally:
            await youtube.aclose()
        for problem in problems:
            print(f"- {problem}")
        built, changes = core_make.from_curated(data, recipe, videos, today)
        listing = recipe_path.parent / f"{recipe.subject}-changes.md"
        listing.write_text(core_make.changes_markdown(recipe.title, changes), encoding="utf-8")
        print(f"{len(changes)} changes listed in {listing}")
    else:
        if not _agreed(f"Planning '{recipe.plan_topic}' with the {recipe.planner} planner spends model calls on your own key. Go on?"):
            print("Nothing done.")
            return 0
        steps = recipe_path.parent / f"{recipe.subject}.plan.json"
        saved = json.loads(steps.read_text(encoding="utf-8")) if steps.is_file() else {}
        graph, order, priorities, models = await core_planner.plan_subject(
            recipe.plan_topic, planner=recipe.planner, provider="gemini", api_key=get_key("gemini"), embedder=FastEmbedder(), saved=saved,
            save=lambda value: _write(steps, value), must_share=get_limits().planner.must_know_share)
        built = core_make.from_plan(recipe, graph, order, priorities, today=today, models=models)

    _write(out, built)
    print(f"Written: {out}")
    return report(read_core(out), previous=None)


# ---------- check ----------

def report(core: CoreFile, previous: CoreFile | None, found: list[str] | None = None, warned: list[str] | None = None) -> int:
    limits = get_limits()
    problems = core_check.problems(core, must_share=limits.planner.must_know_share, private_terms=private_terms(ROADMAP_DIR))
    problems += [p for p in found or [] if p not in problems]
    warnings = core_check.warnings(core, previous) + (warned or [])
    must = sum(c.priority == "must" for c in core.concepts)
    print(f"\n{core.title} ({core.subject}): {len(core.modules)} modules, {len(core.concepts)} topics, {must} must-know, "
          f"{len(core.videos)} videos.")
    print(f"PROBLEMS ({len(problems)}):" + "".join(f"\n- {p}" for p in problems))
    print(f"TO LOOK AT ({len(warnings)}):" + "".join(f"\n- {w}" for w in warnings))
    return 1 if problems else 0


def _database() -> None:
    url = SessionLocal.kw["bind"].url
    print(f"Database: {url.host}:{url.port or 5432}/{url.database}")


async def against_published(session, core: CoreFile) -> tuple[dict, list[str], CoreFile | None]:
    """(how alike its topics are to other published cores, what stops publishing because of them, its own published version)."""
    current = await core_repo.current_cores(session)
    others = [p.core for subject, p in current.items() if subject != core.subject]
    similarity = await core_planner.topic_similarity(core, others, FastEmbedder())
    found = core_repo.publish_problems(core, current, similarity, private_terms=private_terms(ROADMAP_DIR))
    return similarity, found, current[core.subject].core if core.subject in current else None


async def _alike(core: CoreFile) -> list[str]:
    pairs = await core_planner.alike_within(core, FastEmbedder(), get_limits().cores.overlap_similarity)
    return [f"Two topics of this core look alike ({score:.2f}): '{a}' and '{b}'." for score, a, b in pairs]


async def check(path: Path, online: bool) -> int:
    core = read_core(path)
    _database()
    async with SessionLocal() as session:
        _, found, previous = await against_published(session, core)
    warned = await _alike(core)
    if online:
        problems, more = await online_problems(core)
        found, warned = found + problems, warned + more
    return report(core, previous, found, warned)


# ---------- publish, withdraw, list ----------

async def publish(path: Path) -> int:
    core = read_core(path)
    _database()
    async with SessionLocal() as session:
        similarity, found, previous = await against_published(session, core)
    problems, warned = await online_problems(core)
    if report(core, previous, found + problems, await _alike(core) + warned):
        print("Nothing was published.")
        return 1
    if not _agreed("Have you read this core (missing topics, wrong facts, wrong order)? Publish it?"):
        print("Nothing was published.")
        return 0
    async with SessionLocal() as session, session.begin():
        version = await core_repo.publish(session, core, similarity=similarity, private_terms=private_terms(ROADMAP_DIR), today=date.today())
    print(f"Published: {core.subject} version {version}.")
    return 0


async def withdraw(subject: str, version: int | None) -> int:
    _database()
    what = f"version {version} of '{subject}'" if version else f"every version of '{subject}'"
    if not _agreed(f"Stop new copies of {what}? Roadmaps that have a copy keep it."):
        print("Nothing changed.")
        return 0
    async with SessionLocal() as session, session.begin():
        marked = await core_repo.withdraw(session, subject, version)
        now = (await core_repo.current_cores(session)).get(subject)
    print(f"Withdrawn: version {', '.join(map(str, marked))}. " + (f"New copies get version {now.version}." if now else "No new copies now."))
    return 0


async def show_list() -> int:
    _database()
    async with SessionLocal() as session:
        stored = await core_repo.stored_versions(session)
    for c in stored:
        due = " - DUE FOR A CHECK" if c.state == "published" and c.check_again <= date.today() else ""
        print(f"{c.subject} v{c.version}: {c.state}, {len(c.core.concepts)} topics, published {c.published_on}, "
              f"check again {c.check_again}{due}")
    print(f"{len(stored)} stored version(s).")
    return 0


async def run(args: list[str]) -> int:
    command, rest = (args[0], args[1:]) if args else ("", [])
    if command == "make" and len(rest) == 1:
        return await make(locate(rest[0], CORES_DIR))
    if command == "check" and rest and rest[1:] in ([], ["--online"]):
        return await check(locate(rest[0], CORES_DIR), "--online" in rest)
    if command == "publish" and len(rest) == 1:
        return await publish(locate(rest[0], CORES_DIR))
    if command == "withdraw" and (len(rest) == 1 or (len(rest) == 3 and rest[1] == "--version" and rest[2].isdigit())):
        return await withdraw(rest[0], int(rest[2]) if len(rest) == 3 else None)
    if command == "list" and not rest:
        return await show_list()
    print(__doc__)
    return 2


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        sys.exit(asyncio.run(run(sys.argv[1:])))
    except core_repo.CoreRefused as exc:
        print(exc)
        sys.exit(1)
    except (Refused, core_make.MakeRefused, YouTubeError, BudgetExceeded, ValueError) as exc:     # written to be safe to show
        print(exc)
        sys.exit(2)


if __name__ == "__main__":
    main()
