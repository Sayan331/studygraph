"""
import_roadmap.py - checks a hand-written roadmap, shows what importing it would change, imports it, and goes back a version.

Why this file exists: before a hand-written roadmap goes near the database, every video id, timestamp, link and reference in it is checked, and it
is searched for private details, because the roadmap will be public. Importing again updates the stored roadmap by concept id, so ticks are kept.

Run from backend/:
    python -m scripts.import_roadmap stage-*.json                   check and preview; writes nothing
    python -m scripts.import_roadmap stage-*.json --import --owner EMAIL   (--owner only the first time)
    python -m scripts.import_roadmap --back                         show the version imported before this one
    python -m scripts.import_roadmap --publish                      anybody may read it (asks first)
    python -m scripts.import_roadmap --unpublish                    only its owner may read it again (asks first); ticks are kept
    python -m scripts.import_roadmap --confirm "https://..."        a link you opened yourself
    python -m scripts.import_roadmap --confirm VIDEO_ID START END   a video stretch you watched; or VIDEO_ID whole, or VIDEO_ID views
    python -m scripts.import_roadmap --confirm-report NAME.report.txt   everything that report asks you to check
Confirmed items are kept in hand-checked.txt in the same folder and are not listed again. A "must fix" problem cannot be confirmed away.
Files are names inside the private roadmap folder next to the repo (../studygraph-private/roadmap/). A file anywhere else is refused, so a roadmap
can never end up in the public repo by accident. The same folder must hold private-terms.txt (one word or phrase per line that must not appear in
the file: names, email, project names). It is kept there and not in this code, which is public.

A public roadmap stays public when imported again (or taken back a version): the preview says that everyone sees the change at once.

The files given together are the whole roadmap: a concept stored but in none of them would be hidden, after you agree. Writing needs migration 013
and happens in one transaction. Nothing is written to the tables other roadmaps search (videos, transcripts, judge scores).

It writes beside the files: NAME.report.txt (everything), NAME.must-fix.txt (to paste back to whoever writes the file), NAME.preview.txt and
NAME.low-views.txt. NAME is "combined" for several files.
Cost: 1 YouTube unit per 50 different videos.
Exit code: 0 nothing must be fixed, 1 something must be fixed, 2 it did not run.
"""
import asyncio
import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

import httpx

from app.algorithms import curated_check as checks
from app.algorithms.curated_plan import Changes, Desired, compare
from app.db import curated_repo
from app.ingestion.ledger import BudgetExceeded, Ledger
from app.ingestion.link_check import open_links
from app.ingestion.youtube import YouTubeClient, YouTubeError, parse_video
from app.limits import get_limits

REPO = Path(__file__).resolve().parents[2]
ROADMAP_DIR = REPO.parent / "studygraph-private" / "roadmap"
TERMS_NAME = "private-terms.txt"
CHECKED_NAME = "hand-checked.txt"
CHECKED_HEADER = "# Links and video stretches you have confirmed by hand. One per line: 'link URL', 'video ID START END', 'video ID whole' or 'views ID'.\n"
_KEY = re.compile(r"link https://\S+|video [A-Za-z0-9_-]{11} (\d+ \d+|whole)|views [A-Za-z0-9_-]{11}")
BLOCKED_TITLE = "SITES THAT BLOCK SCRIPTS"
PUBLIC_WARNING = "This roadmap is PUBLIC: everyone sees the change at once."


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
    elif len(args) == 2 and args[1] == "views":
        key = f"views {args[0]}"
    elif len(args) == 3:
        key = f"video {args[0]} {_seconds(args[1])} {_seconds(args[2])}"
    else:
        key = f"link {args[0]}" if len(args) == 1 else ""
    if not _KEY.fullmatch(key):
        raise Refused('Give an https link in quotes, or VIDEO_ID START END, or VIDEO_ID whole, or VIDEO_ID views.')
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
        age_restricted=details.get("contentRating", {}).get("ytRating") == "ytAgeRestricted",
        views=int(item["statistics"]["viewCount"]) if "viewCount" in item.get("statistics", {}) else None)


@dataclass
class Result:
    report: checks.Report
    roadmap: checks.Roadmap | None
    hours: list[checks.Hours]
    videos: int = 0
    links: int = 0
    data: dict | None = None                                # the roadmap as read (several files merged into one)
    facts: dict[str, checks.VideoFacts] | None = None       # None = YouTube could not be asked
    origins: dict[str, str] = field(default_factory=dict)   # which file each concept and module came from, when there are several
    low_views: list[checks.LowViews] = field(default_factory=list)


def _read(source: str | list[tuple[str, str]], report: checks.Report) -> tuple[dict | None, dict[str, str]]:
    """One file's text, or several (name, text) pairs that together are one roadmap."""
    if isinstance(source, str):
        return checks.load_json(source, report), {}
    parts = []
    for name, text in source:
        before = len(report.must)
        data = checks.load_json(text, report)
        report.must[before:] = [replace(f, problem=f"{name}: {f.problem}") for f in report.must[before:]]
        if data is not None:
            parts.append((name, data))
    if len(parts) != len(source):
        return None, {}
    return checks.merge_files(parts, report)


async def run_check(source: str | list[tuple[str, str]], terms: list[str], *, youtube: YouTubeClient | None, links: httpx.AsyncClient,
                    confirmed: frozenset[str] = frozenset(), ignored: tuple[str, ...] = ()) -> Result:
    report = checks.Report(confirmed=confirmed)
    for line in ignored:
        report.ask(checks.FILE, "", f"{CHECKED_NAME} has a line that was not understood: '{line}'", "write it as the file's first line shows")
    data, origins = _read(source, report)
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
                items = await youtube.video_items(ids, "snippet,contentDetails,status,statistics")
                facts = {item["id"]: facts_from(item) for item in items}
            except (YouTubeError, BudgetExceeded) as exc:          # both messages are written to be safe to show
                facts, why_not = None, str(exc)
    checks.check_videos(roadmap, facts, report, why_not)

    urls = checks.links_to_open(roadmap)
    answers = await open_links(urls, links)
    checks.check_links(roadmap, answers, get_limits().gap_fill.blocked_domains, report)
    return Result(report, roadmap, checks.hours(roadmap, facts), videos=len(ids), links=len(urls), data=data, facts=facts, origins=origins,
                  low_views=checks.low_views(roadmap, facts or {}, confirmed))


# ---------- writing the results ----------

def _line(finding: checks.Finding, origins: dict[str, str] | None = None) -> str:
    name = f" | {finding.title}" if finding.title else ""
    source = (origins or {}).get(finding.where)
    return f"- {finding.where}{name} | {finding.problem}{f' (in {source})' if source else ''} | fix: {finding.fix}"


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
    out += ["", f"MUST FIX ({len(report.must)})"] + [_line(f, result.origins) for f in _grouped(report.must, result)]
    out += ["", f"CHECK BY HAND ({len(report.check)})"]
    out += [_line(f, result.origins) + (f" | confirm: {f.key}" if f.key else "") for f in _grouped(report.check, result)]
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
    lines = [f"{number}. {_line(f, result.origins)[2:]}" for number, f in enumerate(must, 1)]
    return ("The roadmap file has these problems. Please fix every one and send the corrected JSON. "
            "Never invent a video id, a link or a timestamp: if you are not sure, remove the resource.\n\n" + "\n".join(lines) + "\n")


def render_low_views(result: Result) -> str:
    """Each video under the view limit once: fewest views first, with every concept that uses it."""
    lines = [f"Videos under {checks.LOW_VIEWS:,} views: {len(result.low_views)}. Watch each, then confirm with --confirm VIDEO_ID views.", ""]
    lines += [f"- {v.views:,} views | {v.title} | {v.channel} | used for: {'; '.join(v.topics)} | https://youtu.be/{v.youtube_id} "
              f"| confirm: views {v.youtube_id}" for v in result.low_views]
    return "\n".join(lines) + "\n"


def write_outputs(path: Path, result: Result) -> tuple[Path, Path]:
    report_path, must_path = path.with_name(f"{path.stem}.report.txt"), path.with_name(f"{path.stem}.must-fix.txt")
    report_path.write_text(render_report(result, path.name, list_fine=True), encoding="utf-8")
    must_path.write_text(render_must_fix(result), encoding="utf-8")
    low = path.with_name(f"{path.stem}.low-views.txt")
    if result.low_views:
        low.write_text(render_low_views(result), encoding="utf-8")
    else:
        low.unlink(missing_ok=True)                       # an old list would be wrong now
    return report_path, must_path


# ---------- the preview ----------

def render_preview(desired: Desired, changes: Changes, state: curated_repo.State, note: str, *, full: bool) -> str:
    """What an import would do. `full` lists every item; otherwise the long lists are cut, but what would be HIDDEN is always listed."""
    title_of = {c["slug"]: c["title"] for c in desired.concepts}
    old_titles = {c["id"]: c["title"] for c in state.file["roadmap"]["concepts"]} if state.file else {}
    out = [f"PREVIEW: {desired.title}", note]
    out.append("Nothing to change: the database already shows this." if changes.empty and state.roadmap_id else
               f"Would add {len(changes.added)}, change {len(changes.changed)}, hide {len(changes.hidden)} and bring back "
               f"{len(changes.restored)} concepts; modules: add {len(changes.modules_added)}, change {len(changes.modules_changed)}, "
               f"hide {len(changes.modules_hidden)}.")
    out += ["", "BY STAGE (as it would be)"]
    stage_of = {m["slug"]: m["stage"] for m in desired.modules}
    for stage in desired.plan["stages"]:
        concepts = [c for c in desired.concepts if stage_of[c["module"]] == stage["id"]]
        shown = [r for c in concepts for r in c["resources"]]
        out.append(f"- {stage['title']}: {sum(m['stage'] == stage['id'] for m in desired.modules)} modules, {len(concepts)} concepts, "
                   f"{sum(r['kind'] == 'curated_video' for r in shown)} videos, {sum(r['kind'] == 'article' for r in shown)} articles, "
                   f"{sum(r['kind'] == 'note' for r in shown)} notes, {sum(len(c['practice']) for c in concepts)} practice items")
    listed = [
        ("WOULD HIDE (ticks are kept; a later file naming them brings them back)",
         [f"{s} | {old_titles.get(s, '')}" for s in changes.hidden], True),
        ("MODULES WOULD HIDE", changes.modules_hidden, True),
        ("WOULD BRING BACK", [f"{s} | {title_of[s]}" for s in changes.restored], False),
        ("WOULD CHANGE", [f"{s} | {title_of[s]} | {', '.join(names)}" for s, names in changes.changed.items()], False),
        ("MODULES WOULD CHANGE", changes.modules_changed, False),
        ("THE ROADMAP ITSELF WOULD CHANGE", changes.roadmap + (["study order"] if changes.order_changed else []), False),
        ("WOULD ADD", [f"{s} | {title_of[s]}" for s in changes.added], False),
    ]
    for heading, items, always in listed:
        if items:
            keep = len(items) if full or always else 10
            out += ["", f"{heading} ({len(items)})"] + [f"- {item}" for item in items[:keep]]
            if len(items) > keep:
                out.append(f"  ... and {len(items) - keep} more (all are in the preview file)")
    return "\n".join(out) + "\n"


# ---------- reading and writing the database ----------

def version_file(result: Result, names: list[str]) -> dict:
    """What is saved with the roadmap: the file, and what YouTube said about its videos (so going back needs no network)."""
    missing = sorted(set(checks.video_ids(result.roadmap)) - set(result.facts or {}))
    if missing:
        raise Refused(f"{len(missing)} videos could not be read from YouTube, so their titles and lengths are unknown. Run it again.")
    videos = {vid: {"title": f.title, "channel": f.channel, "duration_s": f.duration_s}
              for vid in checks.video_ids(result.roadmap) for f in [result.facts[vid]]}
    return {"roadmap": result.data, "videos": videos, "files": names}


async def choose_target(session, title: str, roadmap_id: str | None, new: bool) -> str | None:
    """Which stored roadmap the files are for (None = a new one). It never guesses between different titles."""
    if roadmap_id:
        return roadmap_id
    stored = await curated_repo.curated_roadmaps(session)
    if new or not stored:
        return None
    same = [i for i, name in stored if name == title]
    if len(same) == 1:
        return same[0]
    listing = "; ".join(f"{i} '{name}'" for i, name in stored)
    raise Refused(f"Say which roadmap with --roadmap ID (or --new for another one). Stored: {listing}")


def _agreed(question: str) -> bool:
    try:
        return input(question).strip().lower() == "yes"
    except EOFError:
        return False


async def import_step(sessions, desired: Desired, file: dict, *, write: bool, roadmap_id: str | None, new: bool, owner: str | None,
                      preview_path: Path) -> int:
    """Shows the preview; with `write`, asks and then imports in one transaction. `sessions` makes database sessions."""
    async with sessions() as session:
        if not await curated_repo.is_ready(session):
            state, changes = curated_repo.State(), compare(None, desired, (), (), ())
            note = "Migration 013 has not run, so nothing is stored yet: everything would be new."
            if write:
                raise Refused("Migration 013 has not run yet: python -m scripts.run_migration 013")
        else:
            target = await choose_target(session, desired.title, roadmap_id, new)
            state, changes = await curated_repo.preview(session, target, desired)
            note = f"Into the stored roadmap {target} (version {state.version})." if target else "Into a new, private roadmap."
            if target and (await curated_repo.audience(session, target)).public:
                note += " " + PUBLIC_WARNING
        owner_id = None
        if write and not state.roadmap_id:
            if not owner:
                raise Refused("A new roadmap is private to one account: add --owner THE_EMAIL_YOU_SIGN_IN_WITH")
            owner_id = await curated_repo.user_id_for_email(session, owner)
            if not owner_id:
                raise Refused("No account has that email. Sign in to the site once with it, then run this again.")
    preview_path.write_text(render_preview(desired, changes, state, note, full=True), encoding="utf-8")
    print(render_preview(desired, changes, state, note, full=False))
    print(f"Full preview:      {preview_path}")
    if not write:
        print("Nothing was written. Add --import to write it.")
        return 0
    if changes.empty and state.roadmap_id:
        return 0
    if not _agreed("Write this to the database? Type yes> ") or (
            changes.hidden and not _agreed(f"It HIDES the {len(changes.hidden)} concepts listed above. Type yes to hide them> ")):
        print("Nothing was written.")
        return 0
    async with sessions() as session, session.begin():
        written, version = await curated_repo.apply_import(session, state.roadmap_id, owner_id, file, seen_version=state.version)
    undo = ("To undo this import: python -m scripts.import_roadmap --back" if version > 1          # --back needs a version before this one
            else "There is no earlier version to go back to.")
    print(f"Imported: roadmap {written}, version {version}. {undo}")
    return 0


async def back_step(sessions, roadmap_id: str | None) -> int:
    async with sessions() as session:
        if not await curated_repo.is_ready(session):
            raise Refused("Migration 013 has not run, so there is nothing to go back to.")
        if not roadmap_id:
            stored = await curated_repo.curated_roadmaps(session)
            if len(stored) != 1:
                raise Refused(f"Say which roadmap with --roadmap ID. There are {len(stored)} curated roadmaps.")
            roadmap_id = stored[0][0]
        state = await curated_repo.load_state(session, roadmap_id)
        before = await curated_repo.version_before(session, roadmap_id, state.version)
        if before is None:
            raise Refused("There is no earlier version to go back to. (The first import can only be replaced by another.)")
        desired = curated_repo.desired_of(await curated_repo.load_file(session, roadmap_id, before))
        _, changes = await curated_repo.preview(session, roadmap_id, desired)
        public = (await curated_repo.audience(session, roadmap_id)).public
    note = f"Back from version {state.version} to version {before}." + (f" {PUBLIC_WARNING}" if public else "")
    print(render_preview(desired, changes, state, note, full=False))
    if not _agreed("Go back? Type yes> "):
        print("Nothing was written.")
        return 0
    async with sessions() as session, session.begin():
        await curated_repo.go_back(session, roadmap_id, seen_version=state.version)
    print(f"Done: the roadmap shows version {before} again.")
    return 0


def render_audience(now: "curated_repo.Audience", public: bool) -> str:
    """What publishing or unpublishing would do, shown before the question."""
    head = f"{now.title}\nRoadmap {now.roadmap_id}: {now.modules} modules, {now.concepts} concepts. Now: {'PUBLIC' if now.public else 'private'}."
    if public:
        what = ["Making it PUBLIC:",
                "- anybody can read all of it without signing in: titles, texts, videos, articles, notes, practice, questions, sources and their note",
                "- signed-in people can tick concepts; their ticks are their own and yours stay yours; nobody sees anybody else's",
                "- the home page offers it as the main button; it stays in your My roadmaps",
                "- what people have read or saved cannot be taken back"]
    else:
        what = ["Making it PRIVATE again:",
                "- only your account can open it; the home page stops offering it at once; no deploy is needed",
                f"- all ticks are kept, including those of {now.others_ticking} other learner(s), and show again if you publish again"]
    return "\n".join([head, "", *what]) + "\n"


async def publish_step(sessions, roadmap_id: str | None, public: bool) -> int:
    async with sessions() as session:
        if not await curated_repo.is_ready(session):
            raise Refused("Migration 013 has not run, so there is no curated roadmap.")
        if not roadmap_id:
            stored = await curated_repo.curated_roadmaps(session)
            if len(stored) != 1:
                raise Refused(f"Say which roadmap with --roadmap ID. There are {len(stored)} curated roadmaps.")
            roadmap_id = stored[0][0]
        now = await curated_repo.audience(session, roadmap_id)
    if now.public == public:
        print(f"Nothing to change: {now.title} is already {'public' if public else 'private'}.")
        return 0
    print(render_audience(now, public))
    if not _agreed(f"Make it {'public' if public else 'private'}? Type yes> "):
        print("Nothing was changed.")
        return 0
    async with sessions() as session, session.begin():
        await curated_repo.set_public(session, roadmap_id, public)
    if public:
        print(f"Public. It is at /c/{roadmap_id} on the site. To take it back: python -m scripts.import_roadmap --unpublish")
    else:
        print("Private again. To publish it again: python -m scripts.import_roadmap --publish")
    return 0


async def _check(folder: Path, source: str | list[tuple[str, str]], terms: list[str]) -> Result:
    confirmed, ignored = read_confirmed(folder)
    from app.db.session import SessionLocal                  # imported here so the tests need no database
    from app.ingestion.ledger import DbLedger
    from app.settings import get_settings

    key = get_settings().youtube_api_key
    ledger: Ledger = DbLedger(SessionLocal)                  # the one thing written: the day's YouTube unit count
    youtube = YouTubeClient(key, ledger) if key else None
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True, max_redirects=5) as links:
            return await run_check(source, terms, youtube=youtube, links=links, confirmed=frozenset(confirmed), ignored=tuple(ignored))
    finally:
        if youtube:
            await youtube.aclose()


async def _closing(work):
    """Runs one step and then closes the database connections (each asyncio.run needs fresh ones)."""
    from app.db.session import engine
    try:
        return await work
    finally:
        await engine.dispose()


def _sessions():
    from app.db.session import SessionLocal                  # imported here so the tests need no database
    return SessionLocal


USAGE = """Usage (FILE is in the private roadmap folder; several files are ONE roadmap; stage-*.json works):
  python -m scripts.import_roadmap FILE [FILE ...]                 check and preview; writes nothing
  python -m scripts.import_roadmap FILE ... --import [--owner EMAIL] [--roadmap ID | --new]
  python -m scripts.import_roadmap --back [--roadmap ID]           show the version imported before this one
  python -m scripts.import_roadmap --publish | --unpublish [--roadmap ID]   anybody may read it | only its owner again
  python -m scripts.import_roadmap --confirm "URL" | --confirm VIDEO_ID START END | VIDEO_ID whole | VIDEO_ID views
  python -m scripts.import_roadmap --confirm-report NAME.report.txt"""


def parse(argv: list[str]) -> tuple[dict | None, list[str]]:
    """(options, file names); options is None for a command line that is not understood."""
    options: dict = {"import": False, "back": False, "new": False, "publish": False, "unpublish": False, "owner": None, "roadmap": None}
    names, rest = [], list(argv)
    while rest:
        word = rest.pop(0)
        if word in ("--import", "--back", "--new", "--publish", "--unpublish"):
            options[word[2:]] = True
        elif word in ("--owner", "--roadmap") and rest:
            options[word[2:]] = rest.pop(0)
        elif word.startswith("-"):
            return None, []
        else:
            names.append(word)
    return options, names


def by_number(path: Path) -> list:
    """Sort key: the numbers in a file name count as numbers, so stage-9 comes before stage-10 with or without leading zeros."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", path.name)]


def locate_all(names: list[str], folder: Path | None = None) -> list[Path]:
    """Every file named, `*` expanded in the private folder (cmd does not do it), in the order of the number in their names."""
    folder = folder or ROADMAP_DIR
    found: list[Path] = []
    for name in names:
        matches = sorted(p.name for p in folder.glob(name)) if "*" in name and Path(name).name == name else [name]
        if not matches:
            raise Refused(f"No file matches {name} in {folder}")
        found += [locate(match, folder) for match in matches]
    return sorted(dict.fromkeys(found), key=by_number)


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
    options, names = parse(argv)
    switches = 0 if options is None else sum(options[k] for k in ("back", "publish", "unpublish"))   # each stands alone, without files
    if options is None or switches > 1 or (not names and not switches) or (names and switches):
        print(USAGE)
        return 2
    try:
        if options["publish"] or options["unpublish"]:
            return asyncio.run(_closing(publish_step(_sessions(), options["roadmap"], options["publish"])))
        if options["back"]:
            return asyncio.run(_closing(back_step(_sessions(), options["roadmap"])))
        paths = locate_all(names)
        terms = private_terms(ROADMAP_DIR)
        texts = [(p.name, p.read_text(encoding="utf-8-sig")) for p in paths]
        result = asyncio.run(_closing(_check(paths[0].parent, texts[0][1] if len(texts) == 1 else texts, terms)))
        output = paths[0] if len(paths) == 1 else paths[0].with_name("combined.json")       # only its name is used, for the report files
        report_path, must_path = write_outputs(output, result)
        print(render_report(result, " + ".join(p.name for p in paths), list_fine=False))
        print(f"Full report:       {report_path}")
        print(f"Paste to the chat: {must_path}")
        if result.report.must:
            print("No preview: fix the 'must fix' problems first.")
            return 1
        file = version_file(result, [p.name for p in paths])
        return asyncio.run(_closing(import_step(_sessions(), curated_repo.desired_of(file), file, write=options["import"],
                                                roadmap_id=options["roadmap"], new=options["new"], owner=options["owner"],
                                                preview_path=output.with_name(f"{output.stem}.preview.txt"))))
    except (Refused, curated_repo.ImportRefused) as exc:
        print(f"REFUSED: {exc}")
        return 2
    except UnicodeDecodeError:
        print("REFUSED: a file is not UTF-8 text. Save it as UTF-8.")
        return 2
    except Exception as exc:                                             # the type only: a database error can quote the connection string
        print(f"It could not finish ({type(exc).__name__}). Nothing was written.")
        return 2

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
