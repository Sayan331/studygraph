"""
curated_check.py - every check a curated roadmap file must pass, as pure functions.

Why this file exists:
- The file is written by a person with a chat model, so it can hold invented video ids, wrong timestamps or private details. Code checks what code
  can check and lists what a person has to look at.
- Nothing here touches the network or the database. The caller (scripts/import_roadmap.py) fetches the video facts and link answers and passes them in,
  so every check can be tested with made-up data.

Results come in two lists, "must" (the file cannot be imported) and "check" (a person decides), plus notes that need no action.
All problems are collected: one mistake never hides another. Links on sites that refuse scripts are kept in their own short list, "blocked".
A link or video stretch the person has confirmed by hand is not listed again; that never silences a "must" problem.
"""
import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher, get_close_matches
from urllib.parse import urlparse

from pydantic import BaseModel, ValidationError

from app.algorithms.toposort import find_cycle
from app.schemas.curated import (MAX_CONCEPTS, MAX_MODULES, ArticleResource, ConceptItem, ModuleItem, PracticeItem, RoadmapHeader, Source,
                                 StageItem, VideoResource)

FILE = "(file)"
LONG_SECONDS = 3600                # one video or stretch longer than this is listed for a person to look at
CHAPTER_TOLERANCE = 2              # seconds: a time this close to a chapter mark counts as on it
LOW_VIEWS = 5000                   # a video with fewer views is listed for a person to look at
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "m.youtube.com", "youtube-nocookie.com")
SCRIPT_BLOCKERS = ("leetcode.com", "medium.com", "geeksforgeeks.org")      # open in a browser, but usually refuse a script


@dataclass(frozen=True)
class Finding:
    where: str                     # concept id, "module x", "stage y" or "(file)"
    title: str
    problem: str
    fix: str
    key: str = ""                  # what to confirm by hand ("link URL", "video ID START END"); empty when it cannot be confirmed


@dataclass
class Report:
    must: list[Finding] = field(default_factory=list)
    check: list[Finding] = field(default_factory=list)
    notes: list[Finding] = field(default_factory=list)
    blocked: list[Finding] = field(default_factory=list)          # links on SCRIPT_BLOCKERS that did not open
    confirmed: frozenset[str] = frozenset()                       # keys the person has already confirmed
    skipped: set[str] = field(default_factory=set)                # those of them that would otherwise be listed

    def _known(self, key: str) -> bool:
        if key and key in self.confirmed:
            self.skipped.add(key)
            return True
        return False

    def fail(self, where: str, title: str, problem: str, fix: str) -> None:
        self.must.append(Finding(where, title, problem, fix))

    def ask(self, where: str, title: str, problem: str, fix: str, key: str = "") -> None:
        if not self._known(key):
            self.check.append(Finding(where, title, problem, fix, key))

    def block(self, where: str, title: str, url: str) -> None:
        if not self._known(f"link {url}"):
            self.blocked.append(Finding(where, title, url, "open it in your browser", f"link {url}"))

    def note(self, where: str, title: str, problem: str, fix: str = "nothing to do") -> None:
        self.notes.append(Finding(where, title, problem, fix))


@dataclass
class Stage:
    id: str
    title: str
    practice_minutes: int = 0
    author_hours: float | None = None
    project_url: str | None = None


@dataclass
class Module:
    id: str
    title: str
    stage: str | None


@dataclass
class Concept:
    """A concept as far as it could be read. Filled from the raw file, so the other checks still run when one of its fields is wrong."""
    id: str
    title: str
    module: str | None
    prerequisites: list[str]
    related: list[str]
    rank: int | None
    has_note: bool
    resource_count: int
    videos: list[VideoResource] = field(default_factory=list)
    articles: list[ArticleResource] = field(default_factory=list)
    practice: list[PracticeItem] = field(default_factory=list)


@dataclass
class Roadmap:
    title: str
    partial: bool
    author_hours: float | None
    stages: list[Stage]
    modules: list[Module]
    concepts: list[Concept]
    sources: list[Source] = field(default_factory=list)


@dataclass(frozen=True)
class VideoFacts:
    """What YouTube says about one video."""
    title: str
    channel: str
    duration_s: int
    chapters: tuple[tuple[int, str], ...] = ()      # (start second, chapter title), read from the description
    privacy: str = "public"
    upload_status: str = "processed"
    live: str = "none"                              # "live" or "upcoming" for a stream that is not a finished video
    blocked_in_india: bool = False
    age_restricted: bool = False
    views: int | None = None                        # None = YouTube gave no number


@dataclass(frozen=True)
class LinkResult:
    status: int | None = None                       # HTTP status of the last answer
    final_url: str | None = None
    error: str | None = None                        # "no_site", "timeout" or another short word


# ---------- reading the file ----------

def _describe(error: dict) -> tuple[str, str]:
    """One Pydantic error as (problem, suggested fix) in plain words."""
    name = ".".join(str(p) for p in error["loc"]) or "this item"
    kind, ctx = error["type"], error.get("ctx") or {}
    if kind == "missing":
        return f"the field '{name}' is missing", f"add '{name}'"
    if kind == "extra_forbidden":
        return f"'{name}' is not a field of this format", f"remove '{name}'"
    if kind == "string_too_long":
        return f"'{name}' is longer than {ctx['max_length']} characters", f"shorten '{name}' to {ctx['max_length']} characters or less"
    if kind == "too_long":
        return f"'{name}' has more than {ctx['max_length']} items", f"keep at most {ctx['max_length']}"
    if kind == "literal_error":
        return f"'{name}' must be {ctx['expected']}", f"use {ctx['expected']}"
    if kind == "string_pattern_mismatch":
        if name == "youtube_id":
            return "'youtube_id' is not an 11-character YouTube id", "copy the 11 characters after 'v=' in the video's address"
        return f"'{name}' is not a valid id", "use lowercase words joined by '-', '.' or '_'"
    if kind == "int_type":
        return f"'{name}' is not a whole number", f"write '{name}' as a whole number, without quotes or decimals"
    return f"'{name}': {error['msg']}", f"correct '{name}'"


def _validate(model: type[BaseModel], raw, report: Report, where: str, title: str, prefix: str = ""):
    """The validated item, or None after reporting every problem it has."""
    if not isinstance(raw, dict):
        report.fail(where, title, f"{prefix}this entry is not a JSON object", "write it as {...}")
        return None
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        for error in exc.errors():
            problem, fix = _describe(error)
            report.fail(where, title, prefix + problem, fix)
        return None


def _str(raw, key: str, default: str) -> str:
    value = raw.get(key) if isinstance(raw, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else default


def _list(raw, key: str) -> list:
    value = raw.get(key) if isinstance(raw, dict) else None
    return value if isinstance(value, list) else []


def load_json(text: str, report: Report) -> dict | None:
    """The file as a dict, or None after reporting why it is not one. A repeated key is reported: JSON would silently keep only the last one."""
    def keep_pairs(pairs):
        seen: dict = {}
        for key, value in pairs:
            if key in seen:
                report.fail(FILE, "", f"the key '{key}' appears twice in one object (near id '{seen.get('id', '?')}')", "keep one of them")
            seen[key] = value
        return seen

    try:
        data = json.loads(text, object_pairs_hook=keep_pairs)
    except json.JSONDecodeError as exc:
        report.fail(FILE, "", f"not valid JSON: {exc.msg} at line {exc.lineno}, column {exc.colno}",
                    "send plain JSON: no ``` lines, no comments, no trailing commas")
        return None
    if not isinstance(data, dict):
        report.fail(FILE, "", "the file is not a JSON object", "the file must start with { and end with }")
        return None
    return data


def read_roadmap(data: dict, report: Report) -> Roadmap:
    """Validates item by item and returns everything that could be read."""
    header = _validate(RoadmapHeader, data, report, FILE, _str(data, "title", ""))

    sources: list[Source] = []
    for number, raw in enumerate(_list(data, "sources"), 1):
        source = _validate(Source, raw, report, FILE, _str(data, "title", ""), f"source {number}: ")
        if source:
            sources.append(source)

    stages: list[Stage] = []
    for index, raw in enumerate(_list(data, "stages")):
        sid = _str(raw, "id", f"stages[{index}]")
        title = _str(raw, "title", sid)
        item = _validate(StageItem, raw, report, f"stage {sid}", title)
        stage = Stage(sid, title, author_hours=item.author_hours if item else None)
        project = raw.get("project") if isinstance(raw, dict) else None
        if project is not None:
            practice = _validate(PracticeItem, project, report, f"stage {sid}", title, "project: ")
            if practice:
                if practice.type != "project":
                    report.fail(f"stage {sid}", title, f"the stage project has type '{practice.type}'", "use type 'project'")
                stage.practice_minutes, stage.project_url = practice.minutes, practice.url
        stages.append(stage)

    modules: list[Module] = []
    for index, raw in enumerate(_list(data, "modules")):
        mid = _str(raw, "id", f"modules[{index}]")
        title = _str(raw, "title", mid)
        _validate(ModuleItem, raw, report, f"module {mid}", title)
        modules.append(Module(mid, title, _str(raw, "stage", "") or None))

    concepts: list[Concept] = []
    for index, raw in enumerate(_list(data, "concepts")):
        cid = _str(raw, "id", f"concepts[{index}]")
        title = _str(raw, "title", cid)
        item = _validate(ConceptItem, raw, report, cid, title)
        concept = Concept(
            id=cid, title=title, module=_str(raw, "module", "") or None,
            prerequisites=[p for p in _list(raw, "prerequisites") if isinstance(p, str)],
            related=[r["concept"] for r in _list(raw, "related") if isinstance(r, dict) and isinstance(r.get("concept"), str)],
            rank=item.rank if item else None, has_note=bool(_str(raw, "note", "")), resource_count=len(_list(raw, "resources")))
        for number, resource in enumerate(_list(raw, "resources"), 1):
            kind = resource.get("type") if isinstance(resource, dict) else None
            prefix = f"resource {number}: "
            if kind == "video":
                video = _validate(VideoResource, resource, report, cid, title, prefix)
                if video:
                    concept.videos.append(video)
            elif kind == "article":
                article = _validate(ArticleResource, resource, report, cid, title, prefix)
                if article:
                    concept.articles.append(article)
            else:
                report.fail(cid, title, f"{prefix}'type' must be 'video' or 'article'", "set the type, or remove the resource")
        for number, raw_practice in enumerate(_list(raw, "practice"), 1):
            practice = _validate(PracticeItem, raw_practice, report, cid, title, f"practice {number}: ")
            if practice:
                concept.practice.append(practice)
        concepts.append(concept)

    return Roadmap(title=_str(data, "title", ""), partial=bool(header.partial if header else data.get("partial") is True),
                   author_hours=header.author_hours if header else None, stages=stages, modules=modules, concepts=concepts,
                   sources=sources)


# ---------- structure and order ----------

def _duplicates(ids: list[str]) -> list[str]:
    return sorted({i for i in ids if ids.count(i) > 1})


def check_structure(roadmap: Roadmap, report: Report) -> None:
    stages, modules, concepts = roadmap.stages, roadmap.modules, roadmap.concepts
    for kind, ids in (("stage", [s.id for s in stages]), ("module", [m.id for m in modules]), ("concept", [c.id for c in concepts])):
        for repeated in _duplicates(ids):
            report.fail(repeated if kind == "concept" else f"{kind} {repeated}", "", f"two {kind}s have the id '{repeated}'",
                        "give each one its own id")
    if len(modules) > MAX_MODULES:
        report.fail(FILE, roadmap.title, f"{len(modules)} modules, the limit is {MAX_MODULES}", "merge modules")
    if len(concepts) > MAX_CONCEPTS:
        report.fail(FILE, roadmap.title, f"{len(concepts)} concepts, the limit is {MAX_CONCEPTS}", "remove or merge concepts")

    stage_position = {s.id: i for i, s in reversed(list(enumerate(stages)))}
    module_position = {m.id: i for i, m in reversed(list(enumerate(modules)))}
    by_module = {m.id: m for m in modules}
    by_id = {c.id: c for c in reversed(concepts)}

    for module in modules:
        if module.stage and module.stage not in stage_position:
            report.fail(f"module {module.id}", module.title, f"names the stage '{module.stage}', which is not in 'stages'",
                        "add that stage or correct the id")
        if not any(c.module == module.id for c in concepts):
            report.fail(f"module {module.id}", module.title, "has no concepts", "add its concepts or remove the module")
    for stage in stages:
        if not any(m.stage == stage.id for m in modules):
            if roadmap.partial:
                report.note(f"stage {stage.id}", stage.title, "no modules in this partial file")
            else:
                report.fail(f"stage {stage.id}", stage.title, "has no modules", "add its modules, or set \"partial\": true if the file is one part")
    highest = -1
    for module in modules:
        position = stage_position.get(module.stage)
        if position is None:
            continue
        if position < highest:
            report.fail(f"module {module.id}", module.title, "comes after a module of a later stage",
                        "list modules stage by stage, in the order of 'stages'")
        highest = max(highest, position)

    edges: list[tuple[str, str]] = []
    for concept in concepts:
        if concept.module and concept.module not in module_position:
            report.fail(concept.id, concept.title, f"names the module '{concept.module}', which is not in 'modules'",
                        "add that module or correct the id")
        for kind, targets in (("prerequisite", concept.prerequisites), ("related concept", concept.related)):
            for target in dict.fromkeys(targets):
                if target == concept.id:
                    report.fail(concept.id, concept.title, f"is its own {kind}", "remove it")
                elif target not in by_id:
                    _missing_reference(roadmap, report, concept, kind, target, list(by_id))
                elif kind == "prerequisite":
                    edges.append((target, concept.id))
                    needed = by_id[target]
                    if module_position.get(needed.module, -1) > module_position.get(concept.module, len(modules)):
                        report.fail(concept.id, concept.title,
                                    f"needs '{target}', which is in the later module '{by_module[needed.module].id}'",
                                    "move one of them so the prerequisite comes first, or drop the prerequisite")

    nodes = list(by_id)
    for _ in range(20):                                        # each pass reports one loop, then breaks it to look for the next
        cycle = find_cycle(nodes, edges)
        if not cycle:
            break
        report.fail(cycle[0], by_id[cycle[0]].title, "prerequisites go in a circle: " + " -> ".join(cycle),
                    "remove one of these prerequisites (A -> B means A is learned before B)")
        edges.remove((cycle[-2], cycle[-1]))

    _check_repeats(roadmap, report)
    for concept in concepts:
        _check_resources(concept, report)


def _missing_reference(roadmap: Roadmap, report: Report, concept: Concept, kind: str, target: str, known: list[str]) -> None:
    if not roadmap.partial:
        report.fail(concept.id, concept.title, f"the {kind} '{target}' does not exist", "correct the id, add the concept, or remove it")
        return
    close = get_close_matches(target, known, n=1, cutoff=0.9)
    if close:
        report.ask(concept.id, concept.title, f"the {kind} '{target}' is not in this file, but '{close[0]}' looks like it",
                   f"if it is a typing mistake, use '{close[0]}'")
    else:
        report.note(concept.id, concept.title, f"{kind} '{target}' is not in this file (expected from another stage)")


def _check_repeats(roadmap: Roadmap, report: Report) -> None:
    titles: dict[str, str] = {}
    ranks: dict[int, str] = {}
    for concept in roadmap.concepts:
        key = " ".join(concept.title.casefold().split())
        if key in titles and titles[key] != concept.id:
            report.ask(concept.id, concept.title, f"has the same title as '{titles[key]}'", "rename one, or merge them if they are one idea")
        titles.setdefault(key, concept.id)
        if concept.rank is not None:
            if concept.rank in ranks:
                report.ask(concept.id, concept.title, f"has rank {concept.rank}, like '{ranks[concept.rank]}'", "give each rank once")
            ranks.setdefault(concept.rank, concept.id)


def _span(video: VideoResource) -> tuple[int, float]:
    """The part of the video that is watched; a video with no times is watched whole."""
    if video.start_s is None or video.end_s is None:
        return 0, float("inf")
    return video.start_s, video.end_s


def _check_resources(concept: Concept, report: Report) -> None:
    cid, title = concept.id, concept.title
    for video in concept.videos:
        if (video.start_s is None) != (video.end_s is None):
            report.fail(cid, title, f"video {video.youtube_id} has only one of start_s and end_s", "give both, or neither for the whole video")
        elif video.start_s is not None and video.start_s >= video.end_s:
            report.fail(cid, title, f"video {video.youtube_id}: start_s {video.start_s} is not before end_s {video.end_s}", "correct the times")
    primaries = [v for v in concept.videos if v.role == "primary"]
    follow_ups = [v for v in concept.videos if v.role == "follow_up"]
    if len(primaries) > 1:
        report.fail(cid, title, f"has {len(primaries)} primary videos", "keep one primary; one more may be 'follow_up'")
    if len(follow_ups) > 1:
        report.fail(cid, title, f"has {len(follow_ups)} follow-up videos", "keep at most one follow-up")
    if follow_ups and not primaries:
        report.fail(cid, title, "has a follow-up video but no primary", "make it the primary")
    for first in primaries[:1]:
        for second in follow_ups:
            (a, b), (c, d) = _span(first), _span(second)
            if first.youtube_id == second.youtube_id and max(a, c) < min(b, d):
                report.fail(cid, title, f"the follow-up repeats part of the primary (video {first.youtube_id})",
                            "choose a part that does not overlap, or remove the follow-up")
    if not concept.videos and not concept.articles and not concept.has_note and not concept.resource_count:
        report.ask(cid, title, "no video, article or note: the screen will say none was chosen", "add one, or accept it")


# ---------- videos ----------

def video_ids(roadmap: Roadmap) -> list[str]:
    return list(dict.fromkeys(v.youtube_id for c in roadmap.concepts for v in c.videos))


def _clock(seconds: int) -> str:
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _same(a: str, b: str) -> bool:
    return "".join(a.casefold().split()) == "".join(b.casefold().split())


def _near(a: str, b: str) -> bool:
    x, y = " ".join(a.casefold().split()), " ".join(b.casefold().split())
    short, long = sorted((x, y), key=len)
    return (len(short) >= 10 and short in long) or SequenceMatcher(None, x, y).ratio() >= 0.75


def _marks(facts: VideoFacts) -> str:
    listed = [f"{start} ({name[:40]})" for start, name in facts.chapters[:30]]
    more = f" and {len(facts.chapters) - 30} more" if len(facts.chapters) > 30 else ""
    return ", ".join(listed) + more + f"; the video ends at {facts.duration_s}"


def check_videos(roadmap: Roadmap, facts: dict[str, VideoFacts] | None, report: Report, why_not: str = "") -> None:
    """`facts` is None when YouTube could not be asked: then nothing is confirmed and every video is listed for later."""
    for concept in roadmap.concepts:
        for video in concept.videos:
            if facts is None:
                report.ask(concept.id, concept.title, f"video {video.youtube_id} was NOT checked: {why_not}", "run the check again")
            else:
                _check_video(concept, video, facts.get(video.youtube_id), report)


def _check_video(concept: Concept, video: VideoResource, facts: VideoFacts | None, report: Report) -> None:
    cid, title, vid = concept.id, concept.title, video.youtube_id
    replace = "replace it with a video you have opened, or remove it"
    key = f"video {vid} whole" if video.start_s is None else f"video {vid} {video.start_s} {video.end_s}"
    if facts is None:
        report.fail(cid, title, f"YouTube has no video with id {vid} (mistyped, deleted or private)", replace)
        return
    if facts.privacy != "public":
        report.fail(cid, title, f"video {vid} is {facts.privacy}, not public", replace)
    if facts.upload_status in ("rejected", "failed", "deleted"):
        report.fail(cid, title, f"video {vid} cannot be played ({facts.upload_status})", replace)
    if facts.live in ("live", "upcoming") or facts.duration_s <= 0:
        report.fail(cid, title, f"video {vid} is a live or upcoming stream", replace)
        return
    if facts.blocked_in_india:
        report.fail(cid, title, f"video {vid} is blocked in India", replace)
    if facts.age_restricted:
        report.ask(cid, title, f"video {vid} is age-restricted (viewers must sign in)", "open it, or choose another", key)

    if not _same(video.title, facts.title):
        if _near(video.title, facts.title):
            report.ask(cid, title, f"video {vid}: YouTube's title is '{facts.title}', the file says '{video.title}'",
                       "if it is the right video, copy YouTube's title")
        else:
            report.fail(cid, title, f"video {vid} is a different video: YouTube's title is '{facts.title}', the file says '{video.title}'",
                        "find the right id; if this video is the right one, copy its title")
    if not _same(video.channel, facts.channel):
        report.ask(cid, title, f"video {vid} is on the channel '{facts.channel}', the file says '{video.channel}'",
                   "open the video and correct the channel or the id")
    if facts.views is not None and facts.views < LOW_VIEWS:
        report.ask(cid, title, f"video {vid} has {facts.views:,} views (under {LOW_VIEWS:,}): '{facts.title}' on the channel '{facts.channel}'",
                   "open it and confirm it, or choose another", f"views {vid}")

    start, end = video.start_s, video.end_s
    timed = start is not None and end is not None and start < end
    if timed and end > facts.duration_s:
        report.fail(cid, title, f"video {vid}: end_s {end} is past the end of the video ({facts.duration_s}s, {_clock(facts.duration_s)})",
                    f"use an end of at most {facts.duration_s}")
        return
    if timed and facts.chapters:
        starts = [second for second, _ in facts.chapters]
        ends = starts[1:] + [facts.duration_s]
        wrong = []
        if min(abs(start - s) for s in starts) > CHAPTER_TOLERANCE:
            wrong.append(f"start_s {start}")
        if min(abs(end - e) for e in ends) > CHAPTER_TOLERANCE:
            wrong.append(f"end_s {end}")
        if wrong:
            report.fail(cid, title, f"video {vid}: {' and '.join(wrong)} matches no chapter mark",
                        "use chapter marks (seconds): " + _marks(facts))
    elif timed and not video.timestamps_checked:
        report.ask(cid, title, f"video {vid} has no chapter marks, so {_clock(start)}-{_clock(end)} cannot be confirmed by code",
                   f"watch https://youtu.be/{vid}?t={start} to {_clock(end)}, then confirm it or set timestamps_checked to true", key)

    watched = end - start if timed else facts.duration_s
    if watched > LONG_SECONDS:
        what = f"the stretch {_clock(start)}-{_clock(end)}" if timed else "the whole video"
        report.ask(cid, title, f"video {vid}: {what} is {_clock(watched)}, over 60 minutes", "choose a shorter stretch or video, or accept it", key)


@dataclass(frozen=True)
class LowViews:
    youtube_id: str
    title: str
    channel: str
    views: int
    topics: tuple[str, ...]        # titles of the concepts that use it


def low_views(roadmap: Roadmap, facts: dict[str, VideoFacts], confirmed: frozenset[str] = frozenset()) -> list[LowViews]:
    """Each video under LOW_VIEWS once, with every concept that uses it, fewest views first. Confirmed ones are left out."""
    used: dict[str, list[str]] = {}
    for concept in roadmap.concepts:
        for video in concept.videos:
            known = facts.get(video.youtube_id)
            if known and known.views is not None and known.views < LOW_VIEWS and f"views {video.youtube_id}" not in confirmed:
                used.setdefault(video.youtube_id, []).append(concept.title)
    found = [LowViews(vid, facts[vid].title, facts[vid].channel, facts[vid].views, tuple(dict.fromkeys(topics))) for vid, topics in used.items()]
    return sorted(found, key=lambda v: (v.views, v.youtube_id))


# ---------- several files as one roadmap ----------

def merge_files(parts: list[tuple[str, dict]], report: Report) -> tuple[dict, dict[str, str]]:
    """Several stage files as ONE roadmap: (merged data, which file each concept and module came from).

    The files together are the whole roadmap. Lists are joined in the order given; a stage or source written in more than one file is taken once.
    The title must be the same in every file. `author_hours` is added up here (only when every file gives it)."""
    merged: dict = {}
    origins: dict[str, str] = {}
    stages: dict[str, dict] = {}
    sources: dict[str, object] = {}
    topics: list = []
    hours: list = []
    first = parts[0][0]
    for name, data in parts:
        header = {**data, "stages": [{}], "modules": [{}], "concepts": [{}]}     # each file's own header, so a bad one is named
        _validate(RoadmapHeader, header, report, FILE, _str(data, "title", ""), f"{name}: ")
        for key in ("stages", "modules", "concepts"):
            if not _list(data, key):
                report.fail(FILE, "", f"{name}: '{key}' is missing or empty", f"add '{key}'")
        for key in ("format", "title"):
            merged.setdefault(key, data.get(key))
            if data.get(key) != merged[key]:
                report.fail(FILE, "", f"{name}: '{key}' differs from {first}", "give every file the same value")
        for key in ("label", "sources_note"):
            if data.get(key):
                merged.setdefault(key, data[key])
                if data[key] != merged[key]:
                    report.ask(FILE, "", f"{name}: '{key}' is '{data[key]}', another file says '{merged[key]}'; the first is used",
                               "make them the same")
        topics += [t for t in _list(data, "topics") if t not in topics]
        hours.append(data.get("author_hours"))
        for stage in _list(data, "stages"):
            ident = _str(stage, "id", f"{name} stage {len(stages)}")
            if stages.setdefault(ident, stage) != stage:
                report.fail(f"stage {ident}", "", f"{name} describes the stage '{ident}' differently from an earlier file", "keep one description")
        for source in _list(data, "sources"):
            sources.setdefault(_str(source, "url", f"{name} {len(sources)}"), source)
        for key, prefix in (("modules", "module "), ("concepts", "")):
            for item in _list(data, key):
                origins.setdefault(prefix + _str(item, "id", "?"), name)
            merged.setdefault(key, []).extend(_list(data, key))
    merged["topics"] = topics
    merged["stages"] = list(stages.values())
    if sources:
        merged["sources"] = list(sources.values())
    if all(isinstance(h, (int, float)) and not isinstance(h, bool) for h in hours):
        merged["author_hours"] = sum(hours)
    merged["partial"] = any(data.get("partial") is True for _, data in parts)
    return merged, origins


# ---------- links ----------

def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _matches(host: str, domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def openable(url: str) -> bool:
    """https to a named public site. Addresses of this computer or of a bare IP number are never opened."""
    host = _host(url)
    return (url.startswith("https://") and "." in host and not host.endswith((".local", ".localhost", ".internal"))
            and not re.fullmatch(r"[\d.]+", host) and ":" not in host)


def _links(roadmap: Roadmap):
    """(where, title, url, is_article) for every address the file asks a learner to open. A source is checked like an article."""
    for source in roadmap.sources:
        yield FILE, source.title, source.url, True
    for stage in roadmap.stages:
        if stage.project_url:
            yield f"stage {stage.id}", stage.title, stage.project_url, False
    for concept in roadmap.concepts:
        for article in concept.articles:
            yield concept.id, concept.title, article.url, True
        for practice in concept.practice:
            if practice.url:
                yield concept.id, concept.title, practice.url, False


def links_to_open(roadmap: Roadmap) -> list[str]:
    return list(dict.fromkeys(url for _, _, url, article in _links(roadmap)
                              if openable(url) and not (article and _matches(_host(url), YOUTUBE_HOSTS))))


def check_links(roadmap: Roadmap, results: dict[str, LinkResult], course_sites: list[str], report: Report) -> None:
    offline = len(results) >= 3 and all(r.error == "no_site" for r in results.values())
    for where, title, url, is_article in _links(roadmap):
        if not url.startswith("https://"):
            report.fail(where, title, f"link {url} is not https", "use the https address")
            continue
        if not openable(url):
            report.fail(where, title, f"link {url} is not a public web address", "use a public website")
            continue
        if is_article and _matches(_host(url), YOUTUBE_HOSTS):
            report.fail(where, title, f"a YouTube link is listed as {'a source' if where == FILE else 'an article'}: {url}", "add it as a resource of type 'video'" if where != FILE else "link a web page, not a video")
            continue
        key = f"link {url}"
        if _matches(_host(url), course_sites):
            report.ask(where, title, f"course site: {url}", "keep it only if the lesson opens without paying", key)
        result = results.get(url)
        if result is None:
            report.ask(where, title, f"link {url} was not opened", "run the check again", key)
        elif offline:
            report.ask(where, title, f"link {url}: no site could be reached", "check the internet connection and run again", key)
        elif result.error == "no_site":
            report.fail(where, title, f"there is no such site: {url}", "find the right address or remove the link")
        elif result.status in (404, 410):
            report.fail(where, title, f"page not found ({result.status}): {url}", "find the right address or remove the link")
        elif (result.error or not 200 <= result.status < 300) and _matches(_host(url), SCRIPT_BLOCKERS):
            report.block(where, title, url)
        elif result.error:
            report.ask(where, title, f"link {url} did not answer ({result.error})", "open it in a browser", key)
        elif not 200 <= result.status < 300:
            report.ask(where, title, f"link {url} answered {result.status}", "open it in a browser", key)
        elif result.final_url and urlparse(url).path.strip("/") and not urlparse(result.final_url).path.strip("/"):
            report.ask(where, title, f"link {url} leads to a home page ({result.final_url})", "open it and use the page's real address", key)


# ---------- private details ----------

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*[A-Za-z]")
_URL = re.compile(r"https?://\S+")
# +country numbers, 10-digit Indian mobile numbers, and 3-3-4 numbers. Long plain numbers (4294967296) do not match.
_PHONE = re.compile(r"(?<![\w.])(?:\+\d{1,3}[\s-]?\d(?:[\s-]?\d){7,11}|[6-9]\d{4}[\s-]?\d{5}|\(?\d{3}\)?[\s-]\d{3}[\s-]\d{4})(?!\w|\.\d)")


def _strings(value, path: str = ""):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from _strings(inner, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            yield from _strings(inner, f"{path}[{index}]")


def check_private(data: dict, terms: list[str], report: Report) -> None:
    """The file becomes public, so every text in it is searched: the caller's private terms (whole words, any case), emails and phone numbers."""
    patterns = [(t, re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, t.split())) + r"(?!\w)", re.IGNORECASE)) for t in terms if t.split()]
    groups: list[tuple[str, str, object]] = []
    for key, value in data.items():
        if key in ("concepts", "modules", "stages") and isinstance(value, list):
            prefix = {"concepts": "", "modules": "module ", "stages": "stage "}[key]
            for index, item in enumerate(value):
                ident = _str(item, "id", f"{key}[{index}]")
                groups.append((prefix + ident, _str(item, "title", ident), item))
        elif key != "format":
            groups.append((FILE, _str(data, "title", ""), {key: value}))

    for where, title, item in groups:
        for path, text in _strings(item):
            for term, pattern in patterns:
                if pattern.search(text):
                    report.fail(where, title, f"'{path}' contains \"{term}\", which must not be in a public file", "rewrite it without that")
            if _EMAIL.search(text):
                report.fail(where, title, f"'{path}' contains an email address", "remove it")
            if _PHONE.search(_URL.sub(" ", text)):
                report.fail(where, title, f"'{path}' contains what looks like a phone number", "remove it")


# ---------- hours ----------

@dataclass(frozen=True)
class Hours:
    name: str
    video_minutes: float
    practice_minutes: int
    articles: int
    videos_not_measured: int
    author_hours: float | None

    @property
    def total_hours(self) -> float:
        return (self.video_minutes + self.practice_minutes) / 60


def _watched_seconds(videos: list[VideoResource], facts: dict[str, VideoFacts]) -> tuple[float, int]:
    """Seconds of video, counting a stretch used by several concepts once; plus how many videos had no known length."""
    spans: dict[str, list[tuple[int, int]]] = {}
    unknown: set[str] = set()
    for video in videos:
        known = facts.get(video.youtube_id)
        timed = video.start_s is not None and video.end_s is not None and video.start_s < video.end_s
        if timed:
            span = (video.start_s, min(video.end_s, known.duration_s) if known else video.end_s)
        elif known:
            span = (0, known.duration_s)
        else:
            unknown.add(video.youtube_id)
            continue
        spans.setdefault(video.youtube_id, []).append(span)
    total = 0
    for parts in spans.values():
        reached = 0
        for start, end in sorted(parts):
            total += max(0, end - max(start, reached))
            reached = max(reached, end)
    return total, len(unknown)


def hours(roadmap: Roadmap, facts: dict[str, VideoFacts] | None) -> list[Hours]:
    """One line per stage that has modules, then the total of the file. Video is its running time; article reading is not counted."""
    facts = facts or {}
    stage_of = {m.id: m.stage for m in roadmap.modules}
    groups = [(s, [c for c in roadmap.concepts if stage_of.get(c.module) == s.id]) for s in roadmap.stages]

    def line(name: str, concepts: list[Concept], project_minutes: int, author: float | None) -> Hours:
        seconds, unknown = _watched_seconds([v for c in concepts for v in c.videos], facts)
        practice = project_minutes + sum(p.minutes for c in concepts for p in c.practice)
        return Hours(name, seconds / 60, practice, sum(len(c.articles) for c in concepts), unknown, author)

    lines = [line(f"stage {s.id}", concepts, s.practice_minutes, s.author_hours) for s, concepts in groups if concepts]
    lines.append(line("this file", roadmap.concepts, sum(s.practice_minutes for s in roadmap.stages), roadmap.author_hours))
    return lines
