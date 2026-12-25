"""
import_roadmap.py - CHECKS a curated roadmap file. It does not import anything yet.

Why this file exists: before a hand-written roadmap goes near the database, every video id, timestamp, link and reference in it is checked, and it
is searched for private details, because the roadmap will be public.

Run from backend/:
    python -m scripts.import_roadmap FILE
    python -m scripts.import_roadmap --confirm "https://..."            a link you opened yourself
    python -m scripts.import_roadmap --confirm VIDEO_ID START END       a video stretch you watched (seconds or 1:02:03); or VIDEO_ID whole
    python -m scripts.import_roadmap --confirm-report NAME.report.txt   everything that report asks you to check
Confirmed items are kept in hand-checked.txt in the same folder and are not listed again. A "must fix" problem cannot be confirmed away.
FILE is a name inside the private roadmap folder next to the repo (../studygraph-private/roadmap/). A file anywhere else is refused, so a roadmap
can never end up in the public repo by accident. The same folder must hold private-terms.txt (one word or phrase per line that must not appear in
the file: names, email, project names). It is kept there and not in this code, which is public.

It writes two files next to FILE: FILE-name.report.txt (everything) and FILE-name.must-fix.txt (text to paste back to whoever writes the file).
Cost: 1 YouTube unit per 50 different videos. The only thing written to the database is that unit counter.
Exit code: 0 nothing must be fixed, 1 something must be fixed, 2 the check did not run.
"""
import asyncio
import re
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
CHECKED_NAME = "hand-checked.txt"
CHECKED_HEADER = "# Links and video stretches you have confirmed by hand. One per line: 'link URL', 'video ID START END' or 'video ID whole'.\n"
_KEY = re.compile(r"link https://\S+|video [A-Za-z0-9_-]{11} (\d+ \d+|whole)")
BLOCKED_TITLE = "SITES THAT BLOCK SCRIPTS"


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


# ---------- confirmed by hand ----------

def read_confirmed(folder: Path) -> tuple[set[str], list[str]]:
    """The confirmed keys, and any line that is not one (so a typing mistake does not pass unnoticed)."""
    path = folder / CHECKED_NAME
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    entries = [" ".join(line.split()) for line in lines if line.strip() and not line.lstrip().startswith("#")]
    return {e for e in entries if _KEY.fullmatch(e)}, [e for e in entries if not _KEY.fullmatch(e)]


def add_confirmed(folder: Path, keys: list[str]) -> int:
    """Appends the keys that are not there yet and says how many were new. Existing lines are never rewritten."""
    path = folder / CHECKED_NAME
    known, _ = read_confirmed(folder)
    new = [key for key in dict.fromkeys(keys) if key not in known]
    if new:
        old = path.read_text(encoding="utf-8-sig") if path.is_file() else CHECKED_HEADER
        path.write_text(old + ("" if old.endswith("\n") else "\n") + "".join(f"{key}\n" for key in new), encoding="utf-8")
    return len(new)


def _seconds(text: str) -> str:
    if not re.fullmatch(r"\d+(:\d{1,2}){0,2}", text):
        raise Refused(f"'{text}' is not a time. Write seconds (1390) or a clock time (23:10).")
    total = 0
    for part in text.split(":"):
        total = total * 60 + int(part)
    return str(total)


def confirm_key(args: list[str]) -> str:
    """One line of hand-checked.txt from what was typed after --confirm."""
    if len(args) == 2 and args[1] == "whole":
        key = f"video {args[0]} whole"
    elif len(args) == 3:
        key = f"video {args[0]} {_seconds(args[1])} {_seconds(args[2])}"
    else:
        key = f"link {args[0]}" if len(args) == 1 else ""
    if not _KEY.fullmatch(key):
        raise Refused('Give an https link in quotes, or VIDEO_ID START END, or VIDEO_ID whole.')
    return key


def keys_in_report(text: str) -> tuple[list[str], int]:
    """(keys of everything the report asks to check, how many of its lines cannot be confirmed). Only the two "look at this" parts are read."""
    keys, others, part = [], 0, ""
    for line in text.splitlines():
        if not line.startswith("- "):
            part = "check" if line.startswith("CHECK BY HAND") else "blocked" if line.startswith(BLOCKED_TITLE) else ""
            continue
        if part == "blocked":
            key = "link " + line[2:].split(" | ")[0]
        elif part == "check":
            key = line.rsplit(" | confirm: ", 1)[1] if " | confirm: " in line else ""
        else:
            continue
        if _KEY.fullmatch(key):
            keys.append(key)
        else:
            others += 1
    return list(dict.fromkeys(keys)), others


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


async def run_check(text: str, terms: list[str], *, youtube: YouTubeClient | None, links: httpx.AsyncClient,
                    confirmed: frozenset[str] = frozenset(), ignored: tuple[str, ...] = ()) -> Result:
    report = checks.Report(confirmed=confirmed)
    for line in ignored:
        report.ask(checks.FILE, "", f"{CHECKED_NAME} has a line that was not understood: '{line}'", "write it as the file's first line shows")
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
    listed = {f.where for f in result.report.must + result.report.check + result.report.blocked}
    return [(c.id, c.title) for c in result.roadmap.concepts if c.id not in listed] if result.roadmap else []


def _grouped(findings: list[checks.Finding], result: Result) -> list[checks.Finding]:
    """Findings in the order of the file: the file itself, stages, modules, then concept by concept."""
    order = {c.id: i for i, c in enumerate(result.roadmap.concepts)} if result.roadmap else {}
    rank = {checks.FILE: 0, "stage": 1, "module": 2}
    return sorted(findings, key=lambda f: (rank.get(f.where.split(" ")[0], 3), order.get(f.where, 0)))


def _blocked_lines(result: Result) -> list[str]:
    """One line per address, with everywhere it is used."""
    used: dict[str, list[str]] = {}
    for f in _grouped(result.report.blocked, result):
        used.setdefault(f.problem, []).append(f.where)
    return [f"- {url} | {', '.join(dict.fromkeys(places))}" for url, places in used.items()]


def render_report(result: Result, name: str, *, list_fine: bool) -> str:
    report, fine, blocked = result.report, fine_concepts(result), _blocked_lines(result)
    out = [f"Check of {name}: {len(report.must)} must fix, {len(report.check)} to check by hand, "
           f"{f'{len(blocked)} links on sites that block scripts, ' if blocked else ''}{len(fine)} concepts fine."]
    if report.skipped:
        out.append(f"Confirmed by hand earlier and not listed again: {len(report.skipped)}.")
    if result.roadmap:
        r = result.roadmap
        out.append(f"{'Partial file' if r.partial else 'Whole roadmap'}: {len(r.stages)} stages, {len(r.modules)} modules, "
                   f"{len(r.concepts)} concepts, {result.videos} videos, {result.links} links.")
    out += ["", f"MUST FIX ({len(report.must)})"] + [_line(f) for f in _grouped(report.must, result)]
    out += ["", f"CHECK BY HAND ({len(report.check)})"]
    out += [_line(f) + (f" | confirm: {f.key}" if f.key else "") for f in _grouped(report.check, result)]
    if blocked:
        out += ["", f"{BLOCKED_TITLE} ({len(blocked)}): open each once in your browser"] + blocked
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
    confirmed, ignored = read_confirmed(path.parent)
    from app.db.session import SessionLocal, engine          # imported here so the tests need no database
    from app.ingestion.ledger import DbLedger
    from app.settings import get_settings

    key = get_settings().youtube_api_key
    ledger: Ledger = DbLedger(SessionLocal)                  # the one thing written: the day's YouTube unit count
    youtube = YouTubeClient(key, ledger) if key else None
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True, max_redirects=5) as links:
            return await run_check(text, terms, youtube=youtube, links=links, confirmed=frozenset(confirmed), ignored=tuple(ignored))
    finally:
        if youtube:
            await youtube.aclose()
        await engine.dispose()


def _confirm(option: str, args: list[str], folder: Path | None = None) -> int:
    folder = folder or ROADMAP_DIR
    if option == "--confirm":
        keys, others = [confirm_key(args)], 0
    else:
        if len(args) != 1:
            raise Refused("Give one report file.")
        keys, others = keys_in_report(locate(args[0], folder).read_text(encoding="utf-8-sig"))
    new = add_confirmed(folder, keys)
    print(f"Confirmed {new} new, {len(keys) - new} already there. Saved in {folder / CHECKED_NAME}")
    if others:
        print(f"Not confirmable (fix them in the roadmap file, or accept them): {others}")
    return 0


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")          # a title in any language must not crash the console
    if argv[:1] in (["--confirm"], ["--confirm-report"]) and len(argv) > 1:
        try:
            return _confirm(argv[0], argv[1:])
        except Refused as exc:
            print(f"REFUSED: {exc}")
            return 2
    if len(argv) != 1 or argv[0].startswith("-"):
        print("Usage: python -m scripts.import_roadmap FILE   (FILE is in the private roadmap folder; checking only)")
        print('       python -m scripts.import_roadmap --confirm "URL" | --confirm VIDEO_ID START END | --confirm VIDEO_ID whole')
        print("       python -m scripts.import_roadmap --confirm-report NAME.report.txt")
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
