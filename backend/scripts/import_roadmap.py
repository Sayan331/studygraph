"""
import_roadmap.py - CHECKS a curated roadmap file. It does not import anything yet.

Why this file exists: before a hand-written roadmap goes near the database, every video id, timestamp, link and reference in it is checked, and it
is searched for private details, because the roadmap will be public.

Run from backend/:
    python -m scripts.import_roadmap FILE
FILE is a name inside the private roadmap folder next to the repo (../studygraph-private/roadmap/). A file anywhere else is refused, so a roadmap
can never end up in the public repo by accident. The same folder must hold private-terms.txt (one word or phrase per line that must not appear in
the file: names, email, project names). It is kept there and not in this code, which is public.

It writes two files next to FILE: FILE-name.report.txt (everything) and FILE-name.must-fix.txt (text to paste back to whoever writes the file).
Cost: 1 YouTube unit per 50 different videos. The only thing written to the database is that unit counter.
Exit code: 0 nothing must be fixed, 1 something must be fixed, 2 the check did not run.
"""
import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.algorithms import curated_check as checks
from app.ingestion.ledger import BudgetExceeded, Ledger
from app.ingestion.link_check import open_links
from app.ingestion.youtube import YouTubeClient, YouTubeError, parse_video
from app.limits import get_limits

REPO = Path(__file__).resolve().parents[2]
ROADMAP_DIR = REPO.parent / "studygraph-private" / "roadmap"
TERMS_NAME = "private-terms.txt"


class Refused(Exception):
    """The check must not run; the message says why."""


def locate(argument: str, folder: Path = ROADMAP_DIR, repo: Path = REPO) -> Path:
    given = Path(argument)
    path = (folder / given if len(given.parts) == 1 else given).resolve()
    if path.is_relative_to(repo.resolve()):
        raise Refused(f"{path} is inside the public repo. Roadmap files must not be there: move it to {folder}")
    if not path.is_relative_to(folder.resolve()):
        raise Refused(f"Only files in {folder} are read. Move the file there.")
    if not path.is_file():
        raise Refused(f"No such file: {path}")
    return path


def private_terms(folder: Path) -> list[str]:
    path = folder / TERMS_NAME
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    terms = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]
    if not terms:
        raise Refused(f"{path} is missing or empty, so private details cannot be searched for. Put one word or phrase per line.")
    return terms


def facts_from(item: dict) -> checks.VideoFacts:
    video = parse_video(item)
    status, details = item.get("status", {}), item.get("contentDetails", {})
    region = details.get("regionRestriction", {})
    return checks.VideoFacts(
        title=video.title, channel=video.channel_title, duration_s=video.duration_s,
        chapters=tuple((int(c.start_s), c.title) for c in video.chapters),
        privacy=status.get("privacyStatus", "public"), upload_status=status.get("uploadStatus", "processed"),
        live=item.get("snippet", {}).get("liveBroadcastContent", "none"),
        blocked_in_india="IN" in region.get("blocked", []) or ("allowed" in region and "IN" not in region["allowed"]),
        age_restricted=details.get("contentRating", {}).get("ytRating") == "ytAgeRestricted")


@dataclass
class Result:
    report: checks.Report
    roadmap: checks.Roadmap | None
    hours: list[checks.Hours]
    videos: int = 0
    links: int = 0


async def run_check(text: str, terms: list[str], *, youtube: YouTubeClient | None, links: httpx.AsyncClient) -> Result:
    report = checks.Report()
    data = checks.load_json(text, report)
    if data is None:
        return Result(report, None, [])
    roadmap = checks.read_roadmap(data, report)
    checks.check_private(data, terms, report)
    checks.check_structure(roadmap, report)

    ids = checks.video_ids(roadmap)
    facts: dict[str, checks.VideoFacts] | None = {}
    why_not = ""
    if ids:
        if youtube is None:
            facts, why_not = None, "YOUTUBE_API_KEY is not set in backend/.env"
        else:
            try:
                items = await youtube.video_items(ids, "snippet,contentDetails,status")
                facts = {item["id"]: facts_from(item) for item in items}
            except (YouTubeError, BudgetExceeded) as exc:          # both messages are written to be safe to show
                facts, why_not = None, str(exc)
    checks.check_videos(roadmap, facts, report, why_not)

    urls = checks.links_to_open(roadmap)
    answers = await open_links(urls, links)
    checks.check_links(roadmap, answers, get_limits().gap_fill.blocked_domains, report)
    return Result(report, roadmap, checks.hours(roadmap, facts), videos=len(ids), links=len(urls))


# ---------- writing the results ----------

def _line(finding: checks.Finding) -> str:
    name = f" | {finding.title}" if finding.title else ""
    return f"- {finding.where}{name} | {finding.problem} | fix: {finding.fix}"


def fine_concepts(result: Result) -> list[tuple[str, str]]:
    listed = {f.where for f in result.report.must + result.report.check}
    return [(c.id, c.title) for c in result.roadmap.concepts if c.id not in listed] if result.roadmap else []


def _grouped(findings: list[checks.Finding], result: Result) -> list[checks.Finding]:
    """Findings in the order of the file: the file itself, stages, modules, then concept by concept."""
    order = {c.id: i for i, c in enumerate(result.roadmap.concepts)} if result.roadmap else {}
    rank = {checks.FILE: 0, "stage": 1, "module": 2}
    return sorted(findings, key=lambda f: (rank.get(f.where.split(" ")[0], 3), order.get(f.where, 0)))


def render_report(result: Result, name: str, *, list_fine: bool) -> str:
    report, fine = result.report, fine_concepts(result)
    out = [f"Check of {name}: {len(report.must)} must fix, {len(report.check)} to check by hand, {len(fine)} concepts fine."]
    if result.roadmap:
        r = result.roadmap
        out.append(f"{'Partial file' if r.partial else 'Whole roadmap'}: {len(r.stages)} stages, {len(r.modules)} modules, "
                   f"{len(r.concepts)} concepts, {result.videos} videos, {result.links} links.")
    out += ["", f"MUST FIX ({len(report.must)})"] + [_line(f) for f in _grouped(report.must, result)]
    out += ["", f"CHECK BY HAND ({len(report.check)})"] + [_line(f) for f in _grouped(report.check, result)]
    out += ["", f"FINE ({len(fine)} concepts)"] + [_line(f) for f in _grouped(report.notes, result)]
    if list_fine:
        out += [f"- {cid} | {title} | no problem found" for cid, title in fine]
    elif fine:
        out.append("  (each one is listed in the report file)")
    if result.hours:
        out += ["", "HOURS (video running time + practice minutes; article reading not counted)"]
        for h in result.hours:
            text = (f"- {h.name}: {h.total_hours:.1f} h (video {h.video_minutes / 60:.1f}, practice {h.practice_minutes / 60:.1f}); "
                    f"articles not counted: {h.articles}")
            if h.videos_not_measured:
                text += f"; videos not measured: {h.videos_not_measured}"
            if h.author_hours is not None:
                text += f"; author's estimate, including reading and revision: {h.author_hours:g} h"
            out.append(text)
    return "\n".join(out) + "\n"


def render_must_fix(result: Result) -> str:
    must = _grouped(result.report.must, result)
    if not must:
        return "Nothing must be fixed.\n"
    lines = [f"{number}. {_line(f)[2:]}" for number, f in enumerate(must, 1)]
    return ("The roadmap file has these problems. Please fix every one and send the corrected JSON. "
            "Never invent a video id, a link or a timestamp: if you are not sure, remove the resource.\n\n" + "\n".join(lines) + "\n")


def write_outputs(path: Path, result: Result) -> tuple[Path, Path]:
    report_path, must_path = path.with_name(f"{path.stem}.report.txt"), path.with_name(f"{path.stem}.must-fix.txt")
    report_path.write_text(render_report(result, path.name, list_fine=True), encoding="utf-8")
    must_path.write_text(render_must_fix(result), encoding="utf-8")
    return report_path, must_path


async def _main(path: Path, text: str, terms: list[str]) -> Result:
    from app.db.session import SessionLocal, engine          # imported here so the tests need no database
    from app.ingestion.ledger import DbLedger
    from app.settings import get_settings

    key = get_settings().youtube_api_key
    ledger: Ledger = DbLedger(SessionLocal)                  # the one thing written: the day's YouTube unit count
    youtube = YouTubeClient(key, ledger) if key else None
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True, max_redirects=5) as links:
            return await run_check(text, terms, youtube=youtube, links=links)
    finally:
        if youtube:
            await youtube.aclose()
        await engine.dispose()


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")          # a title in any language must not crash the console
    if len(argv) != 1 or argv[0].startswith("-"):
        print("Usage: python -m scripts.import_roadmap FILE   (FILE is in the private roadmap folder; checking only)")
        return 2
    try:
        path = locate(argv[0])
        terms = private_terms(ROADMAP_DIR)
        text = path.read_text(encoding="utf-8-sig")
    except Refused as exc:
        print(f"REFUSED: {exc}")
        return 2
    except UnicodeDecodeError:
        print("REFUSED: the file is not UTF-8 text. Save it as UTF-8.")
        return 2
    try:
        result = asyncio.run(_main(path, text, terms))
    except Exception as exc:                                             # the type only: a database error can quote the connection string
        print(f"The check could not finish ({type(exc).__name__}). Nothing was imported.")
        return 2
    report_path, must_path = write_outputs(path, result)
    print(render_report(result, path.name, list_fine=False))
    print(f"Full report:       {report_path}")
    print(f"Paste to the chat: {must_path}")
    return 1 if result.report.must else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
